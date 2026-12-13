import unittest

from cadai.knowledge import DEFAULT_RULES
from cadai.planner.base import PlannerError, PlannerResult
from cadai.planner.pipeline import PlannerPipeline
from cadai.planner.rule_based import parse


class RuleBasedTests(unittest.TestCase):
    def test_english_rectangle_and_line(self):
        raw, _ = parse("rectangle 100x60 at (0,0); line (0,0) to (100,60)")
        self.assertEqual([op["op"] for op in raw["operations"]], ["rectangle", "line"])
        self.assertEqual(raw["operations"][0]["width"], 100)

    def test_arabic_request(self):
        raw, _ = parse("ارسم مستطيل ١٠٠x٦٠ في (0,0) وخط من (0,0) إلى (100,60)")
        self.assertEqual([op["op"] for op in raw["operations"]], ["rectangle", "line"])
        self.assertEqual(raw["operations"][0]["width"], 100)

    def test_units_are_read_from_the_request(self):
        raw, notes = parse("rectangle 100x60 mm at (0,0)")
        self.assertEqual(raw["units"], "mm")
        self.assertTrue(notes)

    def test_circle_polyline_and_text(self):
        raw, _ = parse('circle r 25 at (50,50) ونص "COVER" عند (5,5) ارتفاع 3 ومضلع (0,0) (10,0) (10,10)')
        self.assertEqual([op["op"] for op in raw["operations"]], ["circle", "text", "polyline"])
        self.assertEqual(raw["operations"][1]["value"], "COVER")

    def test_refuses_what_it_cannot_read(self):
        for prompt in ("please make it look nice", "rectangle at (0,0)", ""):
            with self.subTest(prompt=prompt), self.assertRaises(PlannerError):
                parse(prompt)


class ScriptedPlanner:
    name = "scripted"

    def __init__(self, plans):
        self.plans = list(plans)
        self.calls = 0

    def plan(self, request, *, feedback="", **kwargs):
        self.calls += 1
        return PlannerResult(raw=self.plans.pop(0), planner=self.name, notes=[f"call {self.calls}"])


class PipelineTests(unittest.TestCase):
    def test_retry_after_validation_error(self):
        planner = ScriptedPlanner([
            {"operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 0, "y2": 0}]},
            {"operations": [{"op": "rectangle", "x": 0, "y": 0, "width": 10, "height": 10}]},
        ])
        plan = PlannerPipeline(planner, rules=DEFAULT_RULES, max_attempts=2).plan("rectangle", units="mm")
        self.assertEqual(plan.attempts, 2)
        self.assertEqual(planner.calls, 2)
        self.assertEqual(plan.spec.kinds(), {"rectangle": 1})

    def test_gives_up_with_a_clear_error(self):
        planner = ScriptedPlanner([{"operations": []}])
        with self.assertRaises(PlannerError):
            PlannerPipeline(planner, rules=DEFAULT_RULES, max_attempts=1).plan("rectangle", units="mm")

    def test_capabilities_are_enforced_as_an_engine_limit(self):
        from cadai.backends.base import CapabilityError
        planner = ScriptedPlanner([{"operations": [{"op": "circle", "cx": 0, "cy": 0, "radius": 5}]}])
        with self.assertRaises(CapabilityError):
            PlannerPipeline(planner, rules=DEFAULT_RULES, max_attempts=1).plan(
                "circle", units="mm", capabilities=("line",))

    def test_retrieval_context_reaches_the_planner(self):
        class Store:
            def search(self, query, limit=3):
                return [{"id": "hist-1", "title": "old drawing",
                         "spec": {"operations": [{"op": "rectangle", "x": 0, "y": 0, "width": 1, "height": 1}]}}]

        seen = {}

        class Recorder(ScriptedPlanner):
            def plan(self, request, **kwargs):
                seen["context"] = list(request.context)
                return super().plan(request, **kwargs)

        planner = Recorder([{"operations": [{"op": "rectangle", "x": 0, "y": 0, "width": 10, "height": 10}]}])
        plan = PlannerPipeline(planner, rules=DEFAULT_RULES, store=Store(), max_attempts=1).plan("rectangle", units="mm")
        self.assertEqual(seen["context"][0]["id"], "hist-1")
        self.assertEqual(plan.context[0]["id"], "hist-1")


if __name__ == "__main__":
    unittest.main()
