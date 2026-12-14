"""Auto routes each item, and several models share the work.

The engineer should not have to decide which item goes to which planner. An item
that states its own geometry is drawn from its numbers; an item that states an
intention goes to a model; the online route is refused inside the decision. With
more than one model tag registered, the model-bound items are split across them
and each row says which model drew it.
"""
import json
import tempfile
import unittest
from pathlib import Path

from cadai.auto import AutoPlanner, drawable_ops, items_of, regions, outside
from cadai.planner.base import PlanRequest, PlannerResult
from tests._support import make_manager

MIXED = """Mixed sheet, A1, all mm:
1) border rectangle at (0,0) size 841x594
2) title block 250x60 at (575,10), text "MIXED SHEET" height 6 at (580,50)
3) a schematic of the plant with the feeder arrangement and the control panel
4) notes text "NOTES:" height 5 at (20,150)
"""


class ScriptedModel:
    """A model that returns whatever it is told, and records what it was asked."""

    name = "ollama"

    def __init__(self, spec, fail=False, obey_region=True):
        self.spec = spec
        self.fail = fail
        self.obey_region = obey_region
        self.asked: list[str] = []
        self.model = ""

    def plan(self, request, **kwargs):
        self.asked.append(request.prompt)
        if self.fail:
            from cadai.planner.base import PlannerError
            raise PlannerError("the model did not answer")
        # A real model is told the reserved rectangle; this one reads it back so
        # the test proves the area is enforced, not that the stub guessed it.
        import re
        found = re.search(r"x=(-?\d+) y=(-?\d+) to x=(-?\d+) y=(-?\d+)", request.prompt)
        spec = self.spec
        if found and self.obey_region:
            x0, y0, x1, y1 = (float(value) for value in found.groups())
            spec = inside((x0, y0, x1, y1))
        return PlannerResult(raw=json.loads(json.dumps(spec)), planner="ollama", model=self.model)


def inside(region):
    x0, y0, x1, y1 = region
    return {"spec_version": 1, "units": "mm", "operations": [
        {"op": "rectangle", "x": x0 + 2, "y": y0 + 2, "width": min(60, (x1 - x0) - 4), "height": min(40, (y1 - y0) - 4)},
        {"op": "text", "value": "PANEL", "x": x0 + 4, "y": y0 + 16, "height": 4}]}


class AutoTest(unittest.TestCase):
    def test_items_are_numbered_lines_or_sentences(self):
        self.assertEqual([row["index"] for row in items_of(MIXED)], [1, 2, 3, 4])
        prose = items_of("Draw a single line diagram. It has two busbars and five feeders. Add a panel.")
        self.assertEqual(len(prose), 3)

    def test_an_item_that_states_geometry_is_drawn_from_it(self):
        ops, why = drawable_ops("border rectangle at (0,0) size 841x594", 1)
        self.assertEqual(why, "")
        self.assertEqual(ops[0]["op"], "rectangle")

    def test_an_item_that_states_no_geometry_needs_a_model(self):
        ops, why = drawable_ops("a schematic of the plant with the feeder arrangement", 3)
        self.assertEqual(ops, [])
        self.assertIn("not stated as geometry", why)

    def test_regions_do_not_overlap(self):
        grid = regions({"width": 841, "height": 594}, 4)
        for index, one in enumerate(grid):
            for other in grid[index + 1:]:
                self.assertTrue(one[2] <= other[0] or other[2] <= one[0]
                                or one[3] <= other[1] or other[3] <= one[1], (one, other))

    def test_an_element_outside_its_region_is_caught(self):
        region = (20, 90, 200, 200)
        self.assertTrue(outside({"op": "line", "x1": 10, "y1": 100, "x2": 30, "y2": 100}, region))
        self.assertFalse(outside({"op": "line", "x1": 30, "y1": 100, "x2": 90, "y2": 100}, region))

    def test_auto_splits_the_model_items_across_two_models(self):
        with tempfile.TemporaryDirectory() as directory:
            one, two = ScriptedModel(inside((20, 90, 400, 500))), ScriptedModel(inside((20, 90, 400, 500)))
            seen = []

            def planner_for(tag):
                seen.append(tag)
                return one if tag == "model-a:7b" else two

            planner = AutoPlanner(models=["model-a:7b", "model-b:7b"], planner_for=planner_for)
            prompt = MIXED + ("5) a second schematic of the blower room\n6) a third schematic of the tank farm\n")
            result = planner.plan(PlanRequest(prompt=prompt, units="mm"))
            rows = result.steps
            routes = [row["route"] for row in rows]
            self.assertEqual(routes.count("deterministic"), 3, rows)
            self.assertEqual(routes.count("local_model"), 3, rows)
            # three model items, two models, round robin: a, b, a
            self.assertEqual(seen, ["model-a:7b", "model-b:7b", "model-a:7b"])
            self.assertEqual(len(one.asked), 2)
            self.assertEqual(len(two.asked), 1)
            self.assertIn("model-a:7b", result.model or "")
            self.assertIn("model-b:7b", result.model or "")
            self.assertTrue(all(row["state"] == "drawn" for row in rows))

    def test_auto_without_a_model_tag_leaves_the_model_items_undrawn(self):
        planner = AutoPlanner(models=[])
        result = planner.plan(PlanRequest(prompt=MIXED, units="mm"))
        states = [row["state"] for row in result.steps]
        self.assertEqual(states.count("drawn"), 3)
        self.assertEqual(states.count("needs_input"), 1)

    def test_a_model_that_draws_outside_its_area_is_not_merged(self):
        wide = {"spec_version": 1, "units": "mm", "operations": [
            {"op": "line", "x1": 5, "y1": 5, "x2": 830, "y2": 5}]}
        planner = AutoPlanner(models=["m:7b"],
                              planner_for=lambda tag: ScriptedModel(wide, obey_region=False))
        result = planner.plan(PlanRequest(prompt=MIXED, units="mm"))
        row = next(row for row in result.steps if row["route"] == "local_model")
        self.assertEqual(row["state"], "failed")
        self.assertIn("outside the area reserved", row["reason"])

    def test_auto_job_through_the_manager(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = make_manager(Path(directory))
            status = manager.submit(dict(prompt=MIXED, units="mm", backend="svg",
                                         planner="auto", model=""))
            self.assertIn(status["state"], ("succeeded", "partial"), status.get("error"))
            self.assertEqual(status["spec_summary"]["planner"], "auto")
            self.assertEqual(len(status["subtasks"]), 4)
            self.assertEqual({row["route"] for row in status["subtasks"]},
                             {"deterministic", "not run"})
            self.assertIsNotNone(status.get("artifact"))


if __name__ == "__main__":
    unittest.main()
