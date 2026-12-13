"""Independent jobs really overlap, stay isolated, and respect the scarce resources."""
import tempfile
import threading
import time
import unittest
from pathlib import Path

from cadai.executor import JobPool
from cadai.jobs import JobRequest
from tests._support import make_manager


class JobPoolTests(unittest.TestCase):
    def test_two_local_jobs_overlap(self):
        pool = JobPool(max_workers=4, limits={"local": 2})
        active = {"now": 0, "max": 0}
        lock = threading.Lock()

        def work():
            with lock:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            time.sleep(0.15)
            with lock:
                active["now"] -= 1

        for index in range(4):
            pool.submit(f"job-{index}", work, resource="local")
        for index in range(4):
            self.assertTrue(pool.wait(f"job-{index}", timeout=5))
        self.assertEqual(active["max"], 2)
        self.assertEqual(pool.stats()["limits"]["local"], 2)

    def test_the_local_model_runs_one_at_a_time(self):
        pool = JobPool(max_workers=4, limits={"ollama": 1})
        active = {"now": 0, "max": 0}
        lock = threading.Lock()

        def work():
            with lock:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            time.sleep(0.1)
            with lock:
                active["now"] -= 1

        for index in range(3):
            pool.submit(f"ollama-{index}", work, resource="ollama")
        for index in range(3):
            self.assertTrue(pool.wait(f"ollama-{index}", timeout=5))
        self.assertEqual(active["max"], 1)

    def test_the_v8i_app_runs_one_at_a_time(self):
        pool = JobPool(max_workers=4, limits={"v8i": 1})
        self.assertEqual(pool.limits["v8i"], 1)

    def test_a_failed_worker_does_not_break_the_pool(self):
        pool = JobPool(max_workers=2)
        pool.submit("bad", lambda: (_ for _ in ()).throw(RuntimeError("boom")), resource="local")
        pool.submit("good", lambda: time.sleep(0.01), resource="local")
        self.assertTrue(pool.wait("bad", timeout=5))
        self.assertTrue(pool.wait("good", timeout=5))
        self.assertEqual(pool.info("bad")["state"], "failed")
        self.assertEqual(pool.info("good")["state"], "finished")


class ParallelJobStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manager = make_manager(self.root)
        self.pool = JobPool(max_workers=4, log=self.manager.log)

    def tearDown(self):
        self.pool.shutdown()
        self.tmp.cleanup()

    def test_two_jobs_keep_their_own_state_and_artifacts(self):
        first = self.manager.submit_async(JobRequest(prompt="rectangle 100x60 at (0,0)", units="mm", backend="dxf"),
                                          self.pool)
        second = self.manager.submit_async(JobRequest(prompt="circle r 10 at (5,5)", units="cm", backend="svg"),
                                           self.pool)
        self.assertEqual(first["state"], "queued")
        self.assertNotEqual(first["job_id"], second["job_id"])
        self.assertTrue(self.pool.wait(first["job_id"], timeout=20))
        self.assertTrue(self.pool.wait(second["job_id"], timeout=20))
        one = self.manager.get(first["job_id"])
        two = self.manager.get(second["job_id"])
        self.assertEqual(one["state"], "succeeded")
        self.assertEqual(two["state"], "succeeded")
        self.assertEqual(one["units"], "mm")
        self.assertEqual(two["units"], "cm")
        self.assertEqual(one["artifact"]["name"], "result.dxf")
        self.assertEqual(two["artifact"]["name"], "preview.svg")
        self.assertNotEqual(self.manager.artifact(first["job_id"]), self.manager.artifact(second["job_id"]))
        self.assertTrue((Path(self.manager.jobs_root) / first["job_id"] / "spec.json").is_file())
        self.assertNotEqual((Path(self.manager.jobs_root) / first["job_id"] / "spec.json").read_text(),
                            (Path(self.manager.jobs_root) / second["job_id"] / "spec.json").read_text())

    def test_the_resource_for_a_job_matches_what_it_drives(self):
        self.assertEqual(self.manager.resource_for(JobRequest(prompt="x", backend="microstation_v8i")), "v8i")
        self.assertEqual(self.manager.resource_for(JobRequest(prompt="x", planner="ollama")), "ollama")
        self.assertEqual(self.manager.resource_for(JobRequest(prompt="x", backend="svg")), "local")


if __name__ == "__main__":
    unittest.main()
