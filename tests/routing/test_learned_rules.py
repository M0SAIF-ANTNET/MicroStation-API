"""Feedback on a finished drawing has to change the next drawing.

A local model does not train, so a note is not fed back as text: it becomes a
structured rule that the rule engine applies to every later job in the project.
These tests prove the rule reaches the drawing rather than a prompt, and that a
rule the engine cannot enforce is refused instead of stored and ignored.
"""
import json
import tempfile
import unittest
from pathlib import Path

from cadai.knowledge import SpecError, apply_rules
from cadai.learned import LearnedRules
from cadai.specification import Spec
from tests._support import make_manager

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


if __name__ == "__main__":
    unittest.main()
