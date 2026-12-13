"""Each scarce resource has its own queue, so one backlog cannot stop another.

The bug this pins: the first pool submitted every job to one thread pool and
only took the per-resource slot inside the worker. Four local-model jobs filled
all four worker threads waiting for the single model slot, and a local drawing
that needed no model could not start at all. Queue isolation is the property
that a local job starts while local-model jobs are still queued, and that a
queued job can say what it is waiting for.
"""
import threading
import time
import unittest

from cadai.executor import DEFAULT_LIMITS, JobPool, normalise_limits


def _recorder():
    state = {"now": 0, "max": 0}
    lock = threading.Lock()

    def work(seconds):
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
        time.sleep(seconds)
        with lock:
            state["now"] -= 1

    return state, lock, work


class QueueIsolationTests(unittest.TestCase):
    def test_a_local_job_starts_while_model_jobs_are_queued(self):
        pool = JobPool(limits={"local": 1, "ollama": 1})
        self.addCleanup(pool.shutdown)
        order = []
        gate = threading.Event()

        def model_work():
            order.append("model-start")
            gate.wait(3)

        for index in range(4):
            pool.submit(f"model-{index}", model_work, resource="ollama")
        time.sleep(0.2)
        # Three model jobs must still be queued, and the local queue must be free.
        self.assertEqual(pool.info("model-1")["state"], "queued")
        pool.submit("draw", lambda: order.append("draw"), resource="local")
        self.assertTrue(pool.wait("draw", timeout=2))
        self.assertEqual(order[0], "model-start")
        self.assertIn("draw", order)
        self.assertEqual(pool.info("model-3")["state"], "queued")
        gate.set()
        for index in range(4):
            self.assertTrue(pool.wait(f"model-{index}", timeout=3))

    def test_the_model_still_runs_one_at_a_time(self):
        pool = JobPool(limits={"ollama": 1})
        self.addCleanup(pool.shutdown)
        state, _lock, work = _recorder()
        for index in range(4):
            pool.submit(f"m-{index}", lambda: work(0.05), resource="ollama")
        for index in range(4):
            self.assertTrue(pool.wait(f"m-{index}", timeout=5))
        self.assertEqual(state["max"], 1)

    def test_two_local_jobs_still_overlap(self):
        pool = JobPool(limits={"local": 2})
        self.addCleanup(pool.shutdown)
        state, _lock, work = _recorder()
        for index in range(4):
            pool.submit(f"d-{index}", lambda: work(0.1), resource="local")
        for index in range(4):
            self.assertTrue(pool.wait(f"d-{index}", timeout=5))
        self.assertEqual(state["max"], 2)

    def test_a_queued_job_says_what_it_waits_for_and_how_many_are_ahead(self):
        pool = JobPool(limits={"ollama": 1})
        self.addCleanup(pool.shutdown)
        gate = threading.Event()
        pool.submit("first", lambda: gate.wait(3), resource="ollama")
        pool.submit("second", lambda: None, resource="ollama")
        pool.submit("third", lambda: None, resource="ollama")
        time.sleep(0.15)
        first, second, third = pool.info("first"), pool.info("second"), pool.info("third")
        self.assertEqual(first["state"], "running")
        self.assertIn("running on the local model", first["queue_reason"])
        self.assertEqual(second["state"], "queued")
        self.assertEqual(second["position"], 1)
        self.assertIn("waiting for the local model", second["queue_reason"])
        self.assertIn("1 job(s) ahead", second["queue_reason"])
        self.assertEqual(third["position"], 2)
        self.assertIn("2 job(s) ahead", third["queue_reason"])
        gate.set()
        for name in ("first", "second", "third"):
            self.assertTrue(pool.wait(name, timeout=3))

    def test_the_v8i_queue_stays_one_at_a_time_and_isolated(self):
        pool = JobPool(limits={"v8i": 1, "local": 1})
        self.addCleanup(pool.shutdown)
        gate = threading.Event()
        pool.submit("v8i-1", lambda: gate.wait(3), resource="v8i")
        pool.submit("v8i-2", lambda: None, resource="v8i")
        time.sleep(0.15)
        self.assertEqual(pool.info("v8i-2")["state"], "queued")
        pool.submit("local-1", lambda: None, resource="local")
        self.assertTrue(pool.wait("local-1", timeout=2))
        gate.set()
        self.assertTrue(pool.wait("v8i-1", timeout=3))
        self.assertTrue(pool.wait("v8i-2", timeout=3))

    def test_stats_show_every_resource(self):
        pool = JobPool(limits={"local": 2, "ollama": 1, "v8i": 1})
        self.addCleanup(pool.shutdown)
        gate = threading.Event()
        pool.submit("busy", lambda: gate.wait(2), resource="ollama")
        pool.submit("waiting", lambda: None, resource="ollama")
        time.sleep(0.1)
        stats = pool.stats()
        self.assertEqual(stats["resources"]["ollama"]["running"], 1)
        self.assertEqual(stats["resources"]["ollama"]["queued"], 1)
        self.assertEqual(stats["resources"]["local"]["limit"], 2)
        self.assertEqual(stats["queued"], 1)
        gate.set()
        pool.wait("busy", timeout=3)


class LimitConfigurationTests(unittest.TestCase):
    def test_defaults_are_unchanged(self):
        self.assertEqual(normalise_limits(None), DEFAULT_LIMITS)
        self.assertEqual(DEFAULT_LIMITS, {"local": 2, "ollama": 1, "v8i": 1})

    def test_a_configured_limit_is_used_and_clamped(self):
        self.assertEqual(normalise_limits({"local": 3})["local"], 3)
        self.assertEqual(normalise_limits({"local": 0})["local"], 1)
        self.assertEqual(normalise_limits({"ollama": 99})["ollama"], 8)
        self.assertEqual(normalise_limits({"ollama": "two"})["ollama"], 1)
        self.assertNotIn("gpu", normalise_limits({"gpu": 2}))

    def test_one_at_a_time_v8i_cannot_be_configured_away_by_a_typo(self):
        self.assertEqual(normalise_limits({"v8i": -3})["v8i"], 1)


if __name__ == "__main__":
    unittest.main()
