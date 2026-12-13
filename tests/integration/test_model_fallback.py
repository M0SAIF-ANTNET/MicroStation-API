"""A refused request must say why, and the plain schema must still draw.

The stub below behaves like a local server that refuses a schema keyword it does
not implement (the field failure was an HTTP 400 before the model ran). What is
asserted here is the behaviour an engineer depends on afterwards: the server's
own words reach the error, the plain profile is tried, and validation still
refuses an out-of-rule name whichever profile the model was shown.
"""
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cadai.jobs import JobRequest
from cadai.planner.base import PlanRequest
from cadai.planner.ollama import OllamaPlanner
from cadai.specification import Spec, SpecError, schema
from tests._support import make_manager, temp_config

SPEC = {"operations": [{"op": "rectangle", "x": 0, "y": 0, "width": 100, "height": 60}]}
REFUSAL = "invalid JSON schema: pattern must be anchored with ^ and $"


class _Stub(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    refuse: tuple[str, ...] = ()
    refusal_text = REFUSAL

    def log_message(self, *args):  # keep the test output clean
        pass

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path.endswith("/tags"):
            self._send(200, {"models": [{"name": "qwen2.5-coder:7b"}]})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        payload = json.loads(raw)
        shown = json.dumps(payload.get("format") or {})
        for token in self.refuse:
            if token in shown:
                self._send(400, {"error": self.refusal_text})
                return
        self._send(200, {"message": {"role": "assistant", "content": json.dumps(SPEC)}, "done": True})


class _StubServer:
    def __init__(self, refuse=(), refusal_text=REFUSAL):
        handler = type("BoundStub", (_Stub,), {"refuse": tuple(refuse), "refusal_text": refusal_text})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class SchemaFallbackTests(unittest.TestCase):
    def planner(self, port, **kwargs):
        return OllamaPlanner(port=port, model="qwen2.5-coder:7b", timeout=10, **kwargs)

    def test_full_schema_refused_then_plain_accepted(self):
        stub = _StubServer(refuse=("pattern",))
        self.addCleanup(stub.stop)
        planner = self.planner(stub.port)
        result = planner.plan(PlanRequest(prompt="rectangle 100x60 at (0,0)", units="mm"))
        self.assertEqual(result.raw, SPEC)
        self.assertEqual(planner.accepted_profile, "plain")
        self.assertTrue(any("plain schema was accepted" in note for note in result.notes), result.notes)
        self.assertTrue(any("schema profile plain" in note for note in result.notes), result.notes)

    def test_a_known_good_profile_is_reused_first(self):
        stub = _StubServer(refuse=("pattern",))
        self.addCleanup(stub.stop)
        planner = self.planner(stub.port)
        planner.plan(PlanRequest(prompt="rectangle 100x60 at (0,0)", units="mm"))
        second = planner.plan(PlanRequest(prompt="rectangle 10x10 at (0,0)", units="mm"))
        self.assertEqual(second.raw, SPEC)
        self.assertFalse(any("plain schema was accepted" in note for note in second.notes), second.notes)

    def test_the_servers_own_words_reach_the_error(self):
        stub = _StubServer(refuse=("pattern", "const", "exclusiveMinimum", "$schema", "enum", "anyOf"))
        self.addCleanup(stub.stop)
        planner = self.planner(stub.port)
        with self.assertRaises(Exception) as caught:
            planner.plan(PlanRequest(prompt="rectangle 100x60 at (0,0)", units="mm"))
        message = str(caught.exception)
        self.assertIn("HTTP 400", message)
        self.assertIn("pattern must be anchored", message)
        self.assertIn("full schema", message)
        self.assertIn("plain schema", message)
        self.assertNotIn("Check that Ollama is running", message)

    def test_an_unreachable_server_keeps_the_running_hint(self):
        planner = OllamaPlanner(port=11499, model="qwen2.5-coder:7b", timeout=2)
        with self.assertRaises(Exception) as caught:
            planner.plan(PlanRequest(prompt="rectangle 100x60 at (0,0)", units="mm"))
        message = str(caught.exception)
        self.assertIn("did not answer", message)
        self.assertIn("Check that Ollama is running locally", message)

    def test_probe_reports_the_profile_and_the_refusal(self):
        stub = _StubServer(refuse=("pattern",))
        self.addCleanup(stub.stop)
        report = self.planner(stub.port).probe(model="qwen2.5-coder:7b", timeout=10)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["accepted_profile"], "plain")
        self.assertEqual([item["profile"] for item in report["profiles"]], ["full", "plain"])
        self.assertFalse(report["profiles"][0]["accepted"])
        self.assertIn("pattern must be anchored", report["profiles"][0]["detail"])
        self.assertTrue(report["model_installed"])

    def test_probe_names_every_refusal_when_nothing_is_accepted(self):
        stub = _StubServer(refuse=("pattern", "const", "exclusiveMinimum", "$schema", "enum", "anyOf"))
        self.addCleanup(stub.stop)
        report = self.planner(stub.port).probe(model="qwen2.5-coder:7b", timeout=10)
        self.assertFalse(report["ok"])
        self.assertEqual(report["accepted_profile"], "")
        self.assertIn("refused every schema profile", report["error"])
        self.assertIn("pattern must be anchored", report["error"])

    def test_a_job_succeeds_on_the_plain_profile(self):
        stub = _StubServer(refuse=("pattern",))
        self.addCleanup(stub.stop)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = temp_config(root)
            manager = make_manager(root, config=config, planner=self.planner(stub.port))
            status = manager.submit(JobRequest(prompt="rectangle 100x60 at (0,0)", units="mm",
                                               backend="svg", planner="ollama", model="qwen2.5-coder:7b"))
            self.assertEqual(status["state"], "succeeded", status.get("error"))
            self.assertTrue(any("plain" in note for note in status["notes"]), status["notes"])

    def test_validation_is_unchanged_by_the_plain_profile(self):
        # The plain profile carries no pattern; the Python rules still refuse.
        self.assertNotIn("pattern", json.dumps(schema("plain")))
        with self.assertRaises(SpecError):
            Spec.from_dict({"operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 1, "y2": 1, "layer": "a" * 40}]})
        with self.assertRaises(SpecError):
            Spec.from_dict({"operations": [{"op": "rectangle", "x": 0, "y": 0, "width": 0, "height": 10}]})


if __name__ == "__main__":
    unittest.main()
