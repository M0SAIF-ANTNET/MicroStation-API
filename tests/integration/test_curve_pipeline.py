"""The curve work through the real job path: plan, rules, preview, SVG, DXF, V8i.

These tests go through the job manager rather than calling geometry directly,
because the promises made to the engineer are about the job: the preview shows
the curve, the DXF contains it, the assumptions are listed, an unsized request
fails instead of drawing something else, and the V8i backend refuses an arc
instead of dropping it on the way to the DGN.
"""
import tempfile
import unittest
from pathlib import Path

from cadai.geometry import compile_spec, counts
from cadai.jobs import JobRequest
from cadai.knowledge import DEFAULT_RULES
from cadai.planner.base import PlannerError, PlannerResult
from cadai.planner.pipeline import PlannerPipeline
from cadai.project.compose import compose
from cadai.project.section import SectionResult
from cadai.project.validate import validate_project
from cadai.specification import Spec
from tests._support import make_manager, temp_config

SEMICIRCLE = "نص دائرة نصف قطر 20 في (0,0) مقفولة"


class CurveJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = temp_config(self.root)
        self.manager = make_manager(self.root, config=self.config)

    def test_an_arabic_semicircle_job_draws_an_arc(self):
        status = self.manager.submit(JobRequest(prompt=SEMICIRCLE, units="mm", backend="svg"))
        self.assertEqual(status["state"], "succeeded", status.get("error"))
        self.assertEqual(status["spec_summary"]["operations"], {"semicircle": 1})
        preview = self.manager.preview(status["job_id"]).read_text(encoding="utf-8")
        self.assertIn("<path", preview)
        self.assertNotIn("<circle", preview)
        self.assertEqual(len([line for line in preview.splitlines() if line.startswith("<line ")]), 1)

    def test_the_same_prompt_writes_a_real_dxf_arc(self):
        status = self.manager.submit(JobRequest(prompt=SEMICIRCLE, units="mm", backend="dxf"))
        self.assertEqual(status["state"], "succeeded", status.get("error"))
        text = self.manager.artifact(status["job_id"]).read_text(encoding="utf-8")
        self.assertIn("\nARC\n", text)
        self.assertIn("\nLINE\n", text)  # the diameter

    def test_the_assumption_reaches_the_engineer(self):
        status = self.manager.submit(JobRequest(prompt="نص دائرة نصف قطر 20 في (0,0)", units="mm",
                                                backend="svg", dry_run=True))
        self.assertEqual(status["state"], "planned", status.get("error"))
        self.assertTrue(any("OPEN" in note for note in status["notes"]), status["notes"])

    def test_an_unsized_semicircle_fails_instead_of_drawing_a_circle(self):
        status = self.manager.submit(JobRequest(prompt="ارسم نص دائرة", units="mm", backend="svg"))
        self.assertEqual(status["state"], "failed")
        self.assertIn("radius", status["error"])
        self.assertIsNone(self.manager.artifact(status["job_id"]))

    def test_v8i_refuses_an_arc_instead_of_dropping_it(self):
        status = self.manager.submit(JobRequest(prompt=SEMICIRCLE, units="mm", backend="microstation_v8i"))
        self.assertEqual(status["state"], "failed")
        self.assertIn("cannot draw: arc", status["error"])

    def test_v8i_still_draws_what_it_can(self):
        status = self.manager.submit(JobRequest(prompt="rectangle 100x60 at (0,0)", units="mm",
                                                backend="microstation_v8i", dry_run=True))
        # No V8i install on this machine, so the job stops at the drawing plan:
        # what matters is that the capability check did not refuse a line drawing.
        self.assertIn(status["state"], {"planned", "failed"})
        if status["state"] == "failed":
            self.assertNotIn("cannot draw", status["error"])


class CircleForSemicircle:
    """A model that answers a half circle with a full circle: valid, and wrong."""

    name = "scripted"

    def plan(self, request, **kwargs):
        return PlannerResult(raw={"operations": [{"op": "circle", "cx": 0, "cy": 0, "radius": 20}]},
                             planner=self.name)


class ArcForSemicircle:
    name = "scripted"

    def plan(self, request, **kwargs):
        return PlannerResult(raw={"operations": [{"op": "semicircle", "cx": 0, "cy": 0,
                                                  "radius": 20, "closed": False}]}, planner=self.name)


class IntentGuardTests(unittest.TestCase):
    def test_a_circle_answer_to_a_half_circle_request_is_rejected(self):
        with self.assertRaises(PlannerError) as caught:
            PlannerPipeline(CircleForSemicircle(), rules=DEFAULT_RULES, max_attempts=1).plan(
                "ارسم نص دائرة نصف قطر 20", units="mm")
        self.assertIn("half circle", str(caught.exception))

    def test_an_arc_answer_passes(self):
        plan = PlannerPipeline(ArcForSemicircle(), rules=DEFAULT_RULES, max_attempts=1).plan(
            "ارسم نص دائرة نصف قطر 20", units="mm")
        self.assertEqual(plan.spec.kinds(), {"semicircle": 1})

    def test_a_plain_circle_request_is_left_alone(self):
        plan = PlannerPipeline(CircleForSemicircle(), rules=DEFAULT_RULES, max_attempts=1).plan(
            "circle r 20 at (0,0)", units="mm")
        self.assertEqual(plan.spec.kinds(), {"circle": 1})


class ComposedSheetTests(unittest.TestCase):
    def _section(self, section_id, title, operations):
        spec = {"units": "mm", "operations": operations}
        return {"id": section_id, "title": title, "spec": spec,
                "primitives": compile_spec(Spec.from_dict(spec))}

    def test_a_composed_sheet_moves_arcs_without_changing_them(self):
        sections = [
            self._section("a", "Boss", [{"op": "semicircle", "cx": 0, "cy": 0, "radius": 20, "closed": True}]),
            self._section("b", "Slot", [{"op": "slot", "cx": 0, "cy": 0, "length": 40, "width": 12}]),
        ]
        composed = compose(sections, units="mm")
        semicircles = [op for op in composed.spec.operations if op["op"] == "semicircle"]
        self.assertEqual(len(semicircles), 1)
        self.assertNotEqual(semicircles[0]["cx"], 0.0)  # it was moved onto its panel
        self.assertEqual((semicircles[0]["start_deg"], semicircles[0]["closed"]), (0.0, True))
        self.assertEqual(semicircles[0]["radius"], 20.0)  # and never scaled
        slots = [op for op in composed.spec.operations if op["op"] == "slot"]
        self.assertEqual(slots[0]["length"], 40.0)
        primitives = compile_spec(composed.spec)
        boss_arc = [prim for prim in primitives if prim["kind"] == "arc" and prim["radius"] == 20.0][0]
        self.assertEqual((boss_arc["start_deg"], boss_arc["end_deg"]), (0.0, 180.0))
        # boss arc + its diameter, two slot arcs, two frames and two captions
        self.assertEqual(counts(primitives)["arc"], 3)
        self.assertEqual(counts(primitives)["text"], 2)

    def test_project_validation_accepts_a_sheet_with_curves(self):
        sections = [
            self._section("a", "Boss", [{"op": "semicircle", "cx": 0, "cy": 0, "radius": 20, "closed": True}]),
            self._section("b", "Holes", [{"op": "bolt_circle", "cx": 0, "cy": 0, "radius": 24,
                                          "count": 6, "hole_radius": 4}]),
        ]
        composed = compose(sections, units="mm")
        results = [SectionResult(id=section["id"], title=section["title"], status="planned",
                                 spec=section["spec"], primitives=section["primitives"], notes=["synthetic"])
                   for section in sections]
        report = validate_project(sections=results, composed=composed, brief=None)
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["not_drawn"], 0)


if __name__ == "__main__":
    unittest.main()
