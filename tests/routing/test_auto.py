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
from cadai.layout_check import nonsense
from cadai.planner.base import PlanRequest, PlannerResult
from tests._support import make_manager

MIXED = """Mixed sheet, A1, all mm:
1) border rectangle at (0,0) size 841x594
2) title block 250x60 at (575,10), text "MIXED SHEET" height 6 at (580,50)
3) a schematic of the plant with the feeder arrangement and the control panel
4) notes text "NOTES:" height 5 at (20,150)
"""


class ScriptedModel:
    """A local model that answers with a structure, and records what it was asked.

    Since 1.0.0 the model is asked for structure only, over the same transport a
    real Ollama planner uses, so this double implements that transport.
    """

    name = "ollama"

    def __init__(self, structure=None, fail=False, tag="model-a:7b"):
        self.structure = structure or {"nodes": [{"id": "a", "label": "PANEL"},
                                                 {"id": "b", "label": "FEEDER"}],
                                       "links": [{"from": "a", "to": "b"}]}
        self.fail = fail
        self.asked: list[str] = []
        self.model = tag
        self.timeout = 0

    def _endpoint(self) -> str:
        return "http://127.0.0.1:1/api/chat"

    def _model(self, model: str) -> str:
        return model or self.model

    def _post(self, url, payload, timeout):
        text = " ".join(str(message.get("content") or "") for message in payload.get("messages") or [])
        self.asked.append(text)
        if self.fail:
            return None, "the model did not answer", "network", 0.0
        body = json.dumps({"model": self.model,
                           "message": {"role": "assistant", "content": json.dumps(self.structure)}})
        return body.encode(), "", "ok", 0.01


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
            one, two = ScriptedModel(tag="model-a:7b"), ScriptedModel(tag="model-b:7b")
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

    def test_the_layout_stays_inside_the_reserved_area(self):
        structure = {"nodes": [{"id": str(index), "label": f"NODE {index}"} for index in range(6)],
                     "links": [{"from": "0", "to": "1"}, {"from": "1", "to": "2"},
                               {"from": "3", "to": "4"}]}
        planner = AutoPlanner(models=["m:7b"], planner_for=lambda tag: ScriptedModel(structure))
        region = (20, 90, 300, 260)
        ops = planner._ask("m:7b", {"text": "a schematic of six things"}, region, PlanRequest(prompt="", units="mm"))
        self.assertTrue(ops)
        for op in ops:
            points = [(op["x1"], op["y1"]), (op["x2"], op["y2"])] if op["op"] == "line" else \
                     [(op["x"], op["y"]), (op["x"] + op.get("width", 0), op["y"] + op.get("height", 0))] \
                     if op["op"] == "rectangle" else \
                     [(op["x"], op["y"] - 0.8 * op.get("height", 3)),
                      (op["x"] + 0.6 * op.get("height", 3) * len(op.get("value", "")), op["y"] + 0.2 * op.get("height", 3))]
            for x, y in points:
                self.assertTrue(region[0] - 0.5 <= x <= region[2] + 0.5 and region[1] - 0.5 <= y <= region[3] + 0.5,
                                (op, x, y))

    def test_a_reply_that_is_not_a_structure_fails_that_item(self):
        class Chatty(ScriptedModel):
            def _post(self, url, payload, timeout):
                self.asked.append("x")
                body = json.dumps({"message": {"content": "I cannot draw that."}})
                return body.encode(), "", "ok", 0.0

        planner = AutoPlanner(models=["m:7b"], planner_for=lambda tag: Chatty())
        result = planner.plan(PlanRequest(prompt=MIXED, units="mm"))
        row = next(row for row in result.steps if row["route"] == "local_model")
        self.assertEqual(row["state"], "failed")
        self.assertIn("did not answer with JSON", row["reason"])

    def test_a_floating_diagonal_is_nonsense(self):
        page = (841.0, 594.0)
        self.assertTrue(nonsense([{"kind": "line", "x1": 0, "y1": 0, "x2": 841, "y2": 594}], page))
        self.assertTrue(nonsense([{"kind": "line", "x1": 5, "y1": 5, "x2": 5, "y2": 5}], page))
        self.assertTrue(nonsense([{"kind": "rectangle", "x": 0, "y": 0, "width": 2000, "height": 40}], page))
        self.assertEqual(nonsense([{"kind": "line", "x1": 10, "y1": 10, "x2": 200, "y2": 10}], page), [])

    def test_a_job_with_most_items_failed_still_writes_the_items_it_drew(self):
        """One item of four is worth having; only an empty sheet is refused.

        This used to throw the drawn items away, which is how a 13-item brief
        with five drawn items showed him nothing at all.
        """
        class HalfFails(ScriptedModel):
            def _post(self, url, payload, timeout):
                text = " ".join(str(message.get("content") or "")
                                for message in payload.get("messages") or [])
                if any(word in text for word in ("blower", "leachate", "tank farm")):
                    self.asked.append(text)
                    return None, "the model did not answer", "network", 0.0
                return super()._post(url, payload, timeout)

        prompt = ("Sheet, A1, all mm:\n"
                  "1) border rectangle at (0,0) size 841x594\n"
                  "2) a schematic of the blower room\n"
                  "3) a schematic of the tank farm\n"
                  "4) a schematic of the leachate area\n")
        planner = AutoPlanner(models=["m:7b"], planner_for=lambda tag: HalfFails())
        result = planner.plan(PlanRequest(prompt=prompt, units="mm"))
        states = [row["state"] for row in result.steps]
        self.assertEqual(states.count("drawn"), 1, result.steps)
        self.assertEqual(states.count("failed"), 3, result.steps)
        self.assertTrue(result.raw["operations"])
        self.assertIn("items not drawn", " ".join(result.notes))

    def test_a_job_that_drew_nothing_is_still_refused(self):
        class AllFail(ScriptedModel):
            def _post(self, url, payload, timeout):
                self.asked.append("x")
                return None, "the model did not answer", "network", 0.0

        prompt = ("Sheet, A1, all mm:\n"
                  "1) a schematic of the blower room\n"
                  "2) a schematic of the tank farm\n")
        planner = AutoPlanner(models=["m:7b"], planner_for=lambda tag: AllFail())
        with self.assertRaises(Exception) as caught:
            planner.plan(PlanRequest(prompt=prompt, units="mm"))
        self.assertIn("no item could be drawn", str(caught.exception))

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
