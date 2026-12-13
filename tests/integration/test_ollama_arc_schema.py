"""The schema a local model actually receives, with arcs in it.

The field failure in 0.3.0 was an HTTP 400 from the schema-to-grammar step
before the model ran, so the shape of the wire schema is a real compatibility
surface, not a detail. This test captures the exact request body the Ollama
adapter sends, and checks both halves of the promise:

* the body is acceptable in shape: every operation branch is a closed object
  with its required fields, every pattern is anchored, and no pattern needs a
  backslash escape (the thing the grammar step refuses);
* an arc reply the model could send is accepted and drawn as an arc.
"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cadai.geometry import compile_spec, counts
from cadai.planner.base import PlanRequest
from cadai.planner.ollama import OllamaPlanner
from cadai.specification import Spec, schema, schema_patterns

SEMICIRCLE_REPLY = {"operations": [{"op": "semicircle", "cx": 0, "cy": 0, "radius": 20, "closed": False}]}


class _Recorder(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    payloads: list = []
    reply: dict = SEMICIRCLE_REPLY

    def log_message(self, *args):
        pass

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        _Recorder.payloads.append(json.loads(self.rfile.read(length)))
        self._send(200, {"message": {"role": "assistant", "content": json.dumps(_Recorder.reply)}, "done": True})


class OllamaArcSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _Recorder.payloads = []
        _Recorder.reply = SEMICIRCLE_REPLY

    def _plan(self, prompt):
        planner = OllamaPlanner(host="127.0.0.1", port=self.port, model="qwen2.5-coder:7b", timeout=10)
        return planner.plan(PlanRequest(prompt=prompt, units="mm"))

    def test_the_body_carries_the_schema_the_drawing_shape_and_the_request(self):
        self._plan("ارسم نص دائرة نصف قطر 20")
        payload = _Recorder.payloads[0]
        self.assertEqual(payload["format"], schema("full"))
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["messages"][0]["role"], "system")
        self.assertIn("arc", payload["messages"][0]["content"])
        self.assertIn("نص دائرة", payload["messages"][1]["content"])

    def test_every_operation_branch_is_a_closed_object_with_required_fields(self):
        for branch in schema()["properties"]["operations"]["items"]["anyOf"]:
            self.assertEqual(branch["additionalProperties"], False)
            self.assertIn("required", branch)
            for name in branch["required"]:
                self.assertIn(name, branch["properties"], name)

    def test_the_arc_branches_state_open_or_closed_and_the_direction(self):
        branches = {branch["properties"]["op"]["const"]: branch
                    for branch in schema()["properties"]["operations"]["items"]["anyOf"]}
        for kind in ("arc", "semicircle"):
            self.assertIn("closed", branches[kind]["required"], kind)
            self.assertEqual(branches[kind]["properties"]["closed"]["type"], "boolean")
        self.assertEqual(branches["arc"]["properties"]["direction"]["enum"], ["ccw", "cw"])

    def test_no_wire_pattern_needs_an_escape_in_either_profile(self):
        for profile in ("full", "plain"):
            body = json.dumps(schema(profile))
            self.assertNotIn("\\\\", body)
            for pattern in schema_patterns(profile=profile):
                self.assertTrue(pattern.startswith("^") and pattern.endswith("$"), pattern)

    def test_the_plain_profile_still_describes_arcs(self):
        plain = schema("plain")
        kinds = [branch["properties"]["op"]["enum"][0]
                 for branch in plain["properties"]["operations"]["items"]["anyOf"]]
        self.assertIn("arc", kinds)
        self.assertIn("semicircle", kinds)
        self.assertNotIn("pattern", json.dumps(plain))

    def test_a_semicircle_reply_is_drawn_as_an_arc(self):
        result = self._plan("ارسم نص دائرة نصف قطر 20")
        spec = Spec.from_dict(result.raw)
        self.assertEqual(spec.kinds(), {"semicircle": 1})
        primitives = compile_spec(spec)
        self.assertEqual(counts(primitives), {"arc": 1})
        self.assertNotIn("circle", counts(primitives))


if __name__ == "__main__":
    unittest.main()
