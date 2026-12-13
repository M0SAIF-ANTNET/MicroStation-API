"""No deadline, and a cancel that releases the slot honestly.

The engineer asked for the deadline to go: a run should wait for the model for as
long as the task takes. A timer is not the way out of a run that will never
finish - an explicit cancel is. These tests pin both halves.
"""
from __future__ import annotations

import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cadai.config import load_config
from cadai.executor import JobPool
from cadai.planner import build_planner
from cadai.planner.base import PlanRequest, PlannerTimeout
from cadai.planner.ollama import OllamaPlanner

SPEC = {"spec_version": 1, "units": "mm", "operations": [
    {"op": "rectangle", "x": 0, "y": 0, "width": 100, "height": 60}]}


class _SlowModel(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    delay = 2.0

    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802
        body = json.dumps({"models": [{"name": "qwen2.5-coder:7b"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        time.sleep(self.delay)
        body = json.dumps({"message": {"content": json.dumps(SPEC)}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Server:
    def __init__(self, delay=2.0):
        handler = type("Bound", (_SlowModel,), {"delay": delay})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class NoDeadlineTest(unittest.TestCase):
    def test_the_default_is_no_deadline(self):
        self.assertEqual(build_planner("ollama", load_config(None)).timeout, 0)

    def test_a_slow_model_is_waited_for_instead_of_failing(self):
        server = _Server(delay=2.0)
        try:
            planner = OllamaPlanner(port=server.port, timeout=0)
            planner.model = "qwen2.5-coder:7b"
            result = planner.plan(PlanRequest(prompt="a rectangle 100x60", units="mm"))
            self.assertEqual(result.raw["operations"][0]["op"], "rectangle")
        finally:
            server.stop()

    def test_a_deadline_still_works_when_one_is_asked_for(self):
        server = _Server(delay=2.0)
        try:
            planner = OllamaPlanner(port=server.port, timeout=1)
            planner.model = "qwen2.5-coder:7b"
            with self.assertRaises(PlannerTimeout):
                planner.plan(PlanRequest(prompt="a rectangle 100x60", units="mm"))
        finally:
            server.stop()


class CancelTest(unittest.TestCase):
    def test_cancelling_a_queued_job_frees_its_slot(self):
        pool = JobPool(limits={"local": 1, "model": 1})
        release = threading.Event()
        pool.submit("first", lambda: release.wait(5), resource="local")
        pool.submit("second", lambda: None, resource="local")
        time.sleep(0.2)
        self.assertEqual(pool.stats()["queued"], 1)
        result = pool.cancel("second")
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["state"], "queued")
        self.assertEqual(pool.stats()["queued"], 0)
        self.assertIn("never taken", result["reason"])
        release.set()
        pool.shutdown()

    def test_cancelling_a_running_job_sets_the_flag_the_job_checks(self):
        pool = JobPool(limits={"local": 1})
        release = threading.Event()
        seen = {}

        def work():
            seen["event"] = pool.cancel_event("job").wait(5)

        pool.submit("job", work, resource="local")
        time.sleep(0.2)
        result = pool.cancel("job")
        self.assertTrue(result["cancelled"])
        self.assertEqual(result["state"], "running")
        for _ in range(50):
            if "event" in seen:
                break
            time.sleep(0.05)
        self.assertTrue(seen.get("event"), "the job saw the cancel flag")
        release.set()
        pool.shutdown()


if __name__ == "__main__":
    unittest.main()
