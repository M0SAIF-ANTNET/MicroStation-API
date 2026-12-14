"""Feedback on a finished drawing has to change the next drawing.

A local model does not train, so a note is not fed back as text: it becomes a
structured rule that the rule engine applies to every later job in the project.
These tests prove the rule reaches the drawing rather than a prompt, and that a
rule the engine cannot enforce is refused instead of stored and ignored.
"""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cadai.knowledge import SpecError, apply_rules
from cadai.learned import LearnedRules
from cadai.specification import Spec
from cadai.api.server import create_server
from tests._support import make_manager, temp_config

NUMBERED = (Path(__file__).parent.parent / "fixtures" / "composting-line-numbered-ar.txt").read_text(encoding="utf-8")


class LearnedRulesStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "learned-rules.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_rule_survives_a_new_store_and_is_in_force(self):
        store = LearnedRules(self.path)
        entry = store.add({"min_text_height_mm": 6}, job_id="job-1", rating=2, note="text too small")
        self.assertTrue(entry["id"].startswith("rule-"))
        again = LearnedRules(self.path)
        self.assertEqual(again.overrides(), {"min_text_height_mm": 6.0})
        self.assertEqual(len(again.entries()), 1)

    def test_later_feedback_wins_and_delete_removes_it(self):
        store = LearnedRules(self.path)
        store.add({"min_text_height_mm": 6})
        store.add({"min_text_height_mm": 9})
        self.assertEqual(store.overrides()["min_text_height_mm"], 9.0)
        self.assertTrue(store.remove(store.entries()[0]["id"]))
        self.assertEqual(LearnedRules(self.path).overrides(), {"min_text_height_mm": 9.0})

    def test_a_rule_the_engine_cannot_enforce_is_refused(self):
        store = LearnedRules(self.path)
        with self.assertRaises(SpecError):
            store.add({"title_block": "bottom-right"})
        with self.assertRaises(SpecError):
            store.add({"max_operations": 9999})
        with self.assertRaises(SpecError):
            store.add({})
        self.assertEqual(store.entries(), [])

    def test_a_silly_text_height_is_refused(self):
        store = LearnedRules(self.path)
        for bad in (0, -2, 500, "tall"):
            with self.assertRaises(SpecError):
                store.add({"min_text_height_mm": bad})


class RulesReachTheDrawing(unittest.TestCase):
    def test_feedback_raises_text_on_the_next_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = make_manager(Path(tmp))
            manager.learned.add({"min_text_height_mm": 6}, job_id="job-old", rating=2, note="text too small")
            self.assertEqual(manager.apply_learned_rules(), {"min_text_height_mm": 6.0})
            result = manager.submit({"prompt": NUMBERED, "planner": "rule_based", "units": "mm", "title": "learned"})
            self.assertIn(result.get("state"), ("succeeded", "partial"), result.get("error"))
            svg = ""
            for path in sorted(Path(manager.jobs_root).rglob("*.svg")):
                body = path.read_text(encoding="utf-8", errors="replace")
                if "<svg" in body:
                    svg = body
                    break
            self.assertIn("<svg", svg, "the job wrote no drawing")
            heights = [float(value) for value in __import__("re").findall(r'font-size="([0-9.]+)"', svg)]
            self.assertTrue(heights, "the drawing has no text at all")
            self.assertGreaterEqual(min(heights), 5.9, f"a label came out at {min(heights)} mm with a 6 mm rule in force")

    def test_without_feedback_the_company_default_stands(self):
        spec = Spec.from_dict({"spec_version": 1, "units": "mm", "operations": [
            {"op": "text", "value": "A", "x": 10, "y": 10, "height": 1.2}]})
        adjusted, report = apply_rules(spec, {})
        self.assertAlmostEqual(adjusted.operations[0]["height"], 2.0, places=3)
        adjusted, report = apply_rules(spec, {"min_text_height_mm": 6})
        self.assertAlmostEqual(adjusted.operations[0]["height"], 6.0, places=3)
        self.assertTrue(any("6" in line for line in report.warnings), report.warnings)


class RulesOverTheApi(unittest.TestCase):
    """The feedback form talks to the server, so the server path is tested too."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<html><body>cadai</body></html>", encoding="utf-8")
        cls.config = temp_config(root, web=str(web))
        cls.manager = make_manager(root, config=cls.config)
        cls.server = create_server(cls.config, manager=cls.manager, port=0)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def call(self, path, payload=None, method="GET"):
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"}
        if method == "DELETE":
            headers["X-Cadai-Csrf"] = "1"
        request = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=20) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def test_save_list_and_delete(self):
        status, body = self.call("/api/rules", {"job_id": "job-api", "rating": 2, "note": "too small",
                                                "rules": {"min_text_height_mm": 7}}, "POST")
        self.assertEqual(status, 200, body)
        rule_id = body["saved"]["id"]
        self.assertEqual(self.manager.learned.overrides(), {"min_text_height_mm": 7.0})
        status, listed = self.call("/api/rules")
        self.assertEqual(status, 200)
        self.assertTrue(any(entry["id"] == rule_id for entry in listed["entries"]))
        self.assertEqual(listed["active"]["min_text_height_mm"], 7.0)
        status, gone = self.call(f"/api/rules?id={rule_id}", method="DELETE")
        self.assertEqual(status, 200, gone)
        self.assertFalse(gone["removed"] is False)
        self.assertEqual(self.manager.learned.overrides(), {})

    def test_a_rule_the_engine_cannot_enforce_is_a_400_not_a_silent_save(self):
        status, body = self.call("/api/rules", {"rules": {"title_block": "bottom-right"}}, "POST")
        self.assertEqual(status, 400)
        self.assertIn("title_block", body.get("error", ""))
        self.assertEqual(self.manager.learned.entries(), [])


if __name__ == "__main__":
    unittest.main()
