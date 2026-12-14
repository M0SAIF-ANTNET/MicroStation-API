"""The mixed request as a job: it splits, it finishes, and its counters add up.

This is the job-level half of the fifteen-minute hang. The card showed
"Reading numbered requirements (no model)" for the whole wait, and while it
waited the counters read "18 of 10 items" and 167%, because two item counters
were summed and the percentage was never clamped.
"""
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cadai.jobs import JobRequest, route_request
from tests._support import make_manager, temp_config
from tests.routing.test_mixed_request import MIXED, STRUCTURE

NUMBERED_ONLY = "\n".join(line for line in MIXED.splitlines()
                          if line[:3] in ("1) ", "2) ", "3) ", "4) ", "5) ", "6) ", "7) "))


class _Stub(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    delay = 0.05

    def log_message(self, *args):
        pass

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        time.sleep(self.delay)
        body = json.dumps({"message": {"role": "assistant", "content": json.dumps(STRUCTURE)}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _StubServer:
    def __init__(self, delay=0.05):
        handler = type("BoundStub", (_Stub,), {"delay": delay})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def _run_and_watch(manager, request, timeout=30.0):
    """Run a job on its own thread and keep every status snapshot it writes."""
    job_id, job_dir, status = manager.create(request)
    seen = []

    def watch():
        deadline = time.time() + timeout
        while time.time() < deadline:
            path = job_dir / "status.json"
            try:
                seen.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
            if seen and seen[-1].get("state") not in ("queued", "running"):
                return
            time.sleep(0.02)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    final = manager.run_job(job_id, job_dir, request, status)
    watcher.join(timeout=5)
    return final, seen


class MixedJobTest(unittest.TestCase):
    def setUp(self):
        self.stub = _StubServer()
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.stub.stop()
        self.tmp.cleanup()

    def _manager(self):
        config = temp_config(Path(self.tmp.name))
        config.data["network"]["local_model"] = {"host": "127.0.0.1", "port": self.stub.port}
        config.data["planner"]["structure_timeout"] = 30
        config.data["planner"]["structure_budget"] = 60
        return make_manager(Path(self.tmp.name), config=config)

    def test_the_mixed_prompt_finishes_and_splits(self):
        manager = self._manager()
        request = JobRequest(prompt=MIXED, units="mm", planner="auto", model="qwen2.5-coder:7b",
                             backend="svg")
        started = time.time()
        final, seen = _run_and_watch(manager, request)
        elapsed = time.time() - started
        self.assertEqual(final["state"], "succeeded", final.get("error"))
        self.assertLess(elapsed, 20, elapsed)
        rows = final["subtasks"]
        self.assertEqual(len(rows), 10)
        self.assertEqual(sum(1 for row in rows if row["route"] == "deterministic"), 7)
        self.assertEqual(sum(1 for row in rows if row["route"] == "local_model"), 3)
        stages = [row["stage"] for row in final["stages"]]
        self.assertIn("structure", stages)
        self.assertLess(stages.index("structure"), stages.index("compiled"))

    def test_the_counters_never_pass_what_they_count(self):
        manager = self._manager()
        request = JobRequest(prompt=MIXED, units="mm", planner="auto", model="qwen2.5-coder:7b",
                             backend="svg")
        final, seen = _run_and_watch(manager, request)
        self.assertTrue(seen)
        for snapshot in seen:
            progress = snapshot.get("progress") or {}
            if progress.get("total"):
                self.assertLessEqual(progress["done"], progress["total"], progress)
            if progress.get("percent") is not None:
                self.assertLessEqual(progress["percent"], 100, progress)
                self.assertGreaterEqual(progress["percent"], 0, progress)
        self.assertEqual(final["items"], {"total": 10, "drawn": 10, "failed": 0})

    def test_a_numbered_request_on_the_old_parser_still_reaches_auto(self):
        manager = self._manager()
        routed = route_request(JobRequest(prompt=MIXED, units="mm", planner="rule_based",
                                          model="qwen2.5-coder:7b"), manager.config)
        self.assertEqual(routed["model_items"], 3)
        self.assertEqual(routed["fallback_model"], "qwen2.5-coder:7b")
        request = JobRequest(prompt=MIXED, units="mm", planner="rule_based", model="qwen2.5-coder:7b",
                             backend="svg")
        final, _ = _run_and_watch(manager, request)
        self.assertEqual(final["state"], "succeeded", final.get("error"))
        self.assertEqual(sum(1 for row in final["subtasks"] if row["route"] == "deterministic"), 7)
        self.assertEqual(sum(1 for row in final["subtasks"] if row["route"] == "local_model"), 3)
        self.assertIn("state no geometry", final.get("route_note") or "")

    def test_a_numbered_request_with_no_tag_fails_fast_and_names_the_item(self):
        manager = self._manager()
        request = JobRequest(prompt=MIXED, units="mm", planner="rule_based", model="", backend="svg")
        started = time.time()
        final, _ = _run_and_watch(manager, request)
        self.assertLess(time.time() - started, 5)
        self.assertEqual(final["state"], "failed")
        self.assertIn("No model was called", final["error"])
        self.assertIn("#8", final["error"])
        self.assertIsNone(final.get("artifact"))

    def test_a_plan_that_fails_the_gate_fails_once_and_writes_nothing(self):
        manager = self._manager()
        prompt = ("Sheet A1, all mm:\n1) border rectangle at (0,0) size 841x594\n"
                  "2) text \"FIRST LABEL\" height 8 at (100,300)\n"
                  "3) text \"SECOND LABEL\" height 8 at (100,300)\n"
                  "4) circle r 40 at (500,300)\n")
        request = JobRequest(prompt=prompt, units="mm", planner="auto", model="qwen2.5-coder:7b",
                             backend="svg")
        started = time.time()
        final, _ = _run_and_watch(manager, request)
        self.assertLess(time.time() - started, 5)
        self.assertEqual(final["state"], "failed")
        self.assertIn("on top of each other", final["error"])
        self.assertIn("rejected 1 time", final["error"])
        self.assertIsNone(final.get("artifact"))
        self.assertIsNone(final.get("preview"))

    def test_an_unexpected_error_never_leaves_a_job_running(self):
        class Exploding:
            name = "ollama"
            model = "m:7b"
            timeout = 0

            def _endpoint(self):
                return "http://127.0.0.1:1/api/chat"

            def _model(self, model):
                return model or self.model

            def _post(self, url, payload, timeout):
                raise RuntimeError("the transport did something nobody planned for")

        manager = make_manager(Path(self.tmp.name), config=temp_config(Path(self.tmp.name)),
                               planner=Exploding())
        request = JobRequest(prompt="Draw a single line diagram of a pump house with two pumps.",
                             units="mm", planner="auto", model="m:7b", backend="svg")
        final, _ = _run_and_watch(manager, request)
        self.assertEqual(final["state"], "failed")
        self.assertIn("unexpected error", final["error"])
        self.assertEqual(final["progress"]["percent"], 0)

    def test_a_numbered_request_that_states_all_its_geometry_asks_no_model(self):
        manager = self._manager()
        request = JobRequest(prompt=NUMBERED_ONLY, units="mm", planner="auto",
                             model="qwen2.5-coder:7b", backend="svg")
        started = time.time()
        final, _ = _run_and_watch(manager, request)
        self.assertLess(time.time() - started, 5)
        self.assertEqual(final["state"], "succeeded", final.get("error"))
        self.assertEqual({row["route"] for row in final["subtasks"]}, {"deterministic"})
        self.assertNotIn("structure", [row["stage"] for row in final["stages"]])


if __name__ == "__main__":
    unittest.main()
