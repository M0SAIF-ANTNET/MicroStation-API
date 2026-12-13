"""A read timeout is a slow run, and the message has to say so.

The field report was a long project that failed with "the local model did not
answer (timed out). Check that Ollama is running locally." Every word of that was
wrong for the case: the server had taken the request, the model was still
working, and the remedy was a longer deadline or a smaller call. These tests pin
the classification, the message and the routing decision that follows it.
"""
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cadai.planner.base import PlanRequest, PlannerTimeout, PlannerUnavailable
from cadai.planner.ollama import OllamaPlanner
from cadai.project.orchestrator import _failure_code
from cadai.routing import LOCAL_TIMEOUT, RETRY_LOCAL, RouteContext, decide


class _SlowServer(BaseHTTPRequestHandler):
    """Answers /tags, then stalls on /api/chat longer than the deadline."""

    protocol_version = "HTTP/1.1"
    stall: float = 3.0

    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802
        if self.path.endswith("/tags"):
            body = json.dumps({"models": [{"name": "qwen2.5-coder:7b"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        time.sleep(self.stall)
        try:
            self.send_error(503)
        except OSError:
            pass


class _Server:
    def __init__(self, stall=3.0):
        handler = type("Bound", (_SlowServer,), {"stall": stall})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def _request():
    return PlanRequest(prompt="rectangle 100x60 at (0,0)", units="mm")


class TimeoutClassificationTests(unittest.TestCase):
    def test_a_slow_model_raises_a_timeout_not_a_missing_service(self):
        stub = _Server(stall=3.0)
        self.addCleanup(stub.stop)
        planner = OllamaPlanner(port=stub.port, model="qwen2.5-coder:7b", timeout=1)
        started = time.monotonic()
        with self.assertRaises(PlannerTimeout) as caught:
            planner.plan(_request())
        elapsed = time.monotonic() - started
        error = caught.exception
        self.assertIsInstance(error, PlannerUnavailable)  # still "nothing to draw"
        message = str(error)
        self.assertIn("did not finish within 1s", message)
        self.assertIn("qwen2.5-coder:7b", message)
        self.assertIn("not proof that Ollama is down", message)
        self.assertIn("planner.timeout", message)
        self.assertNotIn("Check that Ollama is running locally", message)
        self.assertEqual(error.timeout, 1)
        self.assertGreaterEqual(error.elapsed, 0.5)
        self.assertLess(elapsed, 3.0)
        self.assertEqual(error.prompt_chars, len("Units: mm.\nRequest: rectangle 100x60 at (0,0)"))

    def test_a_refused_connection_still_says_the_service_is_missing(self):
        planner = OllamaPlanner(port=11499, model="qwen2.5-coder:7b", timeout=2)
        with self.assertRaises(PlannerUnavailable) as caught:
            planner.plan(_request())
        self.assertNotIsInstance(caught.exception, PlannerTimeout)
        self.assertIn("did not answer", str(caught.exception))
        self.assertIn("Check that Ollama is running locally", str(caught.exception))

    def test_the_probe_reports_a_timeout_with_advice(self):
        stub = _Server(stall=2.5)
        self.addCleanup(stub.stop)
        report = OllamaPlanner(port=stub.port, model="qwen2.5-coder:7b").probe(model="qwen2.5-coder:7b",
                                                                              timeout=1)
        self.assertFalse(report["ok"])
        self.assertEqual(report.get("kind"), "timeout")
        self.assertIn("slow run", report.get("advice", ""))
        self.assertEqual(report["timeout_s"], 1)

    def test_a_timeout_is_its_own_section_failure_and_routing_reason(self):
        self.assertEqual(_failure_code(PlannerTimeout("slow")), LOCAL_TIMEOUT)
        self.assertEqual(_failure_code(PlannerUnavailable("down")), "local_unavailable")
        route = decide(LOCAL_TIMEOUT, RouteContext(content_class="public", online_mode="public_demo",
                                                   provider_configured=True, key_configured=True,
                                                   host_allowed=True, network_allowed=True))
        self.assertEqual(route["action"], RETRY_LOCAL)
        self.assertFalse(route["routable"])
        self.assertIn("deadline", route["why"])
        self.assertEqual(route["blockers"][0]["code"], "local_timeout")


if __name__ == "__main__":
    unittest.main()
