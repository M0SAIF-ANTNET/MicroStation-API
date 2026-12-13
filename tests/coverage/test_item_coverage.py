"""Every requested item is drawn, or the job says which one was not.

The field report was a twelve-item pump station prompt: the local model returned
a legal spec that left two items off the sheet (the "600" on the dimension and
the note lines under NOTES:) and drew one wrong (the drop lines came out
diagonal to the header's ends). The job still said succeeded, 100%, artifact
written. These tests pin the audit, the repair and the job state.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from cadai import coverage
from cadai.jobs import JobRequest
from cadai.planner import repair
from cadai.planner.base import PlannerResult
from cadai.specification import Spec
from tests._support import make_manager

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "pump_station_model_spec.json"

PROMPT = """Draw a pump station on a 600x400 mm sheet, all mm:
1) border rectangle at (0,0) size 600x400
2) title block 200x50 at (390,10), text "PUMP STATION P-06" height 6 at (395,45), text "SHEET 1 OF 1" height 4 at (395,25)
3) two pump circles r 45 at (120,280) and (300,280), each with a concentric circle r 20 at the same centre
4) a suction header line from (60,180) to (420,180)
5) vertical drop lines from each pump centre down to that header
6) a discharge line from (420,180) to (540,180) then up to (540,340)
7) a control panel rectangle 80x120 at (480,40)
8) text "PANEL" height 5 at (490,150)
9) three valve circles r 8 on the suction header at x = 100, 200 and 340
10) a dimension line under the drawing from (0,20) to (600,20) labelled "600"
11) a vertical line from (560,340) to (560,375) with text "N" height 6 at (558,382)
12) text "NOTES:" height 5 at (20,60), then three lines of text height 3 below it at 8 mm spacing
"""


def _spec() -> Spec:
    return Spec.from_dict(json.loads(FIXTURE.read_text(encoding="utf-8")))


class _ModelOutput:
    """Stands in for the local model: it returns the spec that shipped the bug."""

    name = "ollama"

    def __init__(self, raw: dict) -> None:
        self.raw = raw
        self.model = "qwen2.5-coder:7b"

    def plan(self, request, **kwargs) -> PlannerResult:
        return PlannerResult(raw=self.raw, planner="ollama", model=self.model, notes=[])


class AuditTest(unittest.TestCase):
    def test_the_three_bad_items_are_named(self):
        report = coverage.audit(PROMPT, _spec())
        self.assertTrue(report["applicable"])
        self.assertEqual(report["counts"]["requested"], 12)
        bad = {row["index"]: row for row in report["items"] if row["status"] != "verified"}
        self.assertEqual(sorted(bad), [5, 10, 12])
        self.assertEqual(bad[5]["status"], "missing")
        self.assertIn("diagonal", " ".join(bad[5]["problems"]))
        self.assertEqual(bad[10]["status"], "missing")
        self.assertIn('"600"', " ".join(bad[10]["problems"]))
        self.assertEqual(bad[12]["status"], "needs_input")

    def test_a_prose_request_is_not_audited(self):
        report = coverage.audit("rectangle 400x300 mm at (0,0), two circles r 60 mm at (100,150) and (300,150)",
                                _spec())
        self.assertFalse(report["applicable"])

    def test_a_diagonal_line_does_not_count_as_a_vertical_drop(self):
        spec = _spec()
        ops = [dict(op) for op in spec.operations if op["op"] != "dimension"]
        report = coverage.audit(PROMPT, spec.with_operations(ops))
        item5 = next(row for row in report["items"] if row["index"] == 5)
        self.assertEqual(item5["status"], "missing")


class RepairTest(unittest.TestCase):
    def test_drop_lines_and_label_are_put_back(self):
        report = coverage.audit(PROMPT, _spec())
        repaired, repairs = repair.complete(PROMPT, _spec(), report)
        self.assertEqual(sorted(row["item"] for row in repairs), [5, 10])
        drops = [op for op in repaired.operations
                 if op["op"] == "line" and op["x1"] == op["x2"] and op["y1"] == 280]
        self.assertEqual(sorted(op["x1"] for op in drops), [120, 300])
        for op in drops:
            self.assertEqual(op["y2"], 180)
        diagonal = [op for op in repaired.operations if op["op"] == "line"
                    and {(op["x1"], op["y1"]), (op["x2"], op["y2"])} == {(120, 280), (60, 180)}]
        self.assertEqual(diagonal, [], "the diagonal was replaced, not kept beside the vertical")
        self.assertEqual(repaired.op_count, _spec().op_count)
        dimension = next(op for op in repaired.operations if op["op"] == "dimension")
        self.assertEqual(dimension["value"], "600")
        after = coverage.audit(PROMPT, repaired)
        self.assertEqual(after["counts"]["missing"], 0)
        self.assertEqual(after["counts"]["needs_input"], 1)
        self.assertEqual(after["counts"]["verified"], 11)

    def test_note_text_is_never_invented(self):
        report = coverage.audit(PROMPT, _spec())
        repaired, _ = repair.complete(PROMPT, _spec(), report)
        added = [op for op in repaired.operations
                 if op["op"] == "text" and op["x"] <= 25 and op["y"] < 60]
        self.assertEqual(added, [])


class JobStateTest(unittest.TestCase):
    def test_the_requirement_executor_draws_it_without_a_model(self):
        """The twelve-item request never reaches a model: the requirements are the plan."""
        with tempfile.TemporaryDirectory() as tmp:
            manager = make_manager(Path(tmp))
            status = manager.submit(JobRequest(prompt=PROMPT, units="mm",
                                               sheet={"width": 600, "height": 400}, backend="svg"))
            self.assertEqual(status["spec_summary"]["planner"], "requirement_executor")
            self.assertEqual(status["state"], "partial")
            self.assertEqual(status["coverage"]["counts"]["verified"], 11)
            self.assertEqual(status["coverage"]["counts"]["missing"], 0)
            self.assertEqual([row["index"] for row in status["coverage"]["items"]], [12])
            job_dir = manager.jobs_root / status["job_id"]
            spec = json.loads((job_dir / "spec.json").read_text(encoding="utf-8"))
            drops = [op for op in spec["operations"]
                     if op["op"] == "line" and op["x1"] == op["x2"] and op["y1"] == 280]
            self.assertEqual(sorted(op["x1"] for op in drops), [120, 300])
            for op in drops:
                self.assertEqual(op["y2"], 180)
                self.assertTrue(op.get("requirement"), "every operation carries its requirement id")
            dimension = next(op for op in spec["operations"] if op["op"] == "dimension")
            self.assertEqual(dimension["value"], "600")
            saved = json.loads((job_dir / "coverage.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["mode"], "declared")
            self.assertTrue(all(op.get("requirement") for op in spec["operations"]))

    def test_a_model_plan_is_repaired_when_the_executor_cannot_draw(self):
        """A prose item sends the request to the planner; the audit and the one
        bounded repair round still apply to what the model returns."""
        prompt = "\n".join(line for line in PROMPT.splitlines() if not line.startswith("12)")) + \
            "\n12) a general note block under the drawing, with no numbers at all\n"
        raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            manager = make_manager(Path(tmp), planner=_ModelOutput(raw))
            status = manager.submit(JobRequest(prompt=prompt, units="mm",
                                               sheet={"width": 600, "height": 400},
                                               backend="svg", planner="ollama"))
            self.assertEqual(status["spec_summary"]["planner"], "ollama")
            job_dir = manager.jobs_root / status["job_id"]
            saved = json.loads((job_dir / "coverage.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["repairs"])
            self.assertEqual(saved["repairs"][0]["item"], 5)
            spec = json.loads((job_dir / "spec.json").read_text(encoding="utf-8"))
            verticals = [op for op in spec["operations"]
                         if op["op"] == "line" and op["x1"] == op["x2"] and op["y1"] == 280]
            self.assertEqual(len(verticals), 2)

    def test_a_fully_drawn_request_still_succeeds(self):
        prompt = """1) rectangle 200x120 at (0,0)
2) circle r 8 at (30,30)
3) text "PLATE" height 6 at (20,100)
"""
        with tempfile.TemporaryDirectory() as tmp:
            manager = make_manager(Path(tmp))
            status = manager.submit(JobRequest(prompt=prompt, units="mm", backend="svg"))
            self.assertEqual(status["state"], "succeeded")
            self.assertEqual(status["coverage"]["not_drawn"], 0)
            self.assertEqual(status["coverage"]["counts"]["verified"], 3)


if __name__ == "__main__":
    unittest.main()


class DeclaredRequirementTest(unittest.TestCase):
    """When the plan says which requirement each operation satisfies, coverage
    is a set comparison and a missing requirement cannot hide."""

    PROMPT = """Three parts, all mm:
1) rectangle 200x120 at (0,0)
2) circle r 8 at (30,30)
3) text "PLATE" height 6 at (20,100)
"""

    def test_an_unreferenced_requirement_is_missing(self):
        from cadai import requirements as rq
        requirements = rq.extract(self.PROMPT)
        self.assertEqual([req.id for req in requirements], ["R1", "R2", "R3"])
        raw = {"spec_version": 1, "units": "mm", "operations": [
            {"op": "rectangle", "x": 0, "y": 0, "width": 200, "height": 120, "requirement": "R1"},
            {"op": "circle", "cx": 30, "cy": 30, "radius": 8, "requirement": "R2"},
        ]}
        report = rq.audit(self.PROMPT, Spec.from_dict(raw))
        self.assertEqual(report["mode"], "declared")
        self.assertEqual(report["counts"]["missing"], 1)
        item = next(row for row in report["items"] if row["index"] == 3)
        self.assertEqual(item["status"], "missing")
        self.assertIn("declares no operation", " ".join(item["problems"]))

    def test_a_reference_and_offset_is_resolved_before_validation(self):
        from cadai import requirements as rq
        prompt = """Three parts, all mm:
1) text "NOTES:" height 5 at (20,60)
2) three lines of text height 3 below it at 8 mm spacing, reading "ONE", "TWO" and "THREE"
3) rectangle 200x120 at (0,0)
"""
        requirements = rq.extract(prompt)
        lines = next(req for req in requirements if req.kind == "text_lines")
        self.assertEqual(lines.params["values"], ["ONE", "TWO", "THREE"])
        self.assertFalse(lines.needs_input)
        raw = {"spec_version": 1, "units": "mm", "operations": [
            {"op": "text", "x": 20, "y": 60, "value": "NOTES:", "height": 5, "requirement": "R1"},
            {"op": "text", "ref": "R1", "dy": -8, "value": "ONE", "height": 3, "requirement": "R2"},
            {"op": "text", "ref": "R1", "dy": -16, "value": "TWO", "height": 3, "requirement": "R2"},
            {"op": "text", "ref": "R1", "dy": -24, "value": "THREE", "height": 3, "requirement": "R2"},
            {"op": "rectangle", "x": 0, "y": 0, "width": 200, "height": 120, "requirement": "R3"},
        ]}
        resolved = rq.resolve_raw(raw, requirements)
        ys = [op["y"] for op in resolved["operations"] if op.get("value") in ("ONE", "TWO", "THREE")]
        self.assertEqual(ys, [52.0, 44.0, 36.0])
        report = rq.audit(prompt, Spec.from_dict(resolved))
        self.assertEqual(report["counts"]["missing"], 0)
        self.assertEqual(report["counts"]["needs_input"], 0)
        self.assertEqual(report["counts"]["verified"], 3)
