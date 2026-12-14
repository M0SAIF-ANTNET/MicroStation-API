"""A request that mixes coordinates with prose: parse what can be parsed, hand the rest on.

The failure this covers: a ten-item request where items 1-7 carry their own
numbers and items 8-10 are prose sat at "Reading numbered requirements (no
model)" for fifteen minutes. The parse stage was reading numbers and asking a
model at the same time, with no deadline, and the card kept the label of the
work it had already finished.
"""
import json
import time
import unittest

from cadai.auto import AutoPlanner, drawable_ops, items_of, occupied_boxes, overlap_area, regions
from cadai.planner.base import PlanRequest
from cadai.requirements import extract, split_items

MIXED = """Mixed test sheet, A1, all mm:

1) border rectangle at (0,0) size 841x594
2) title block 250x60 at (575,10), text "MIXED TEST SHEET" height 8 at (580,50), "DWG MIX-001" height 5 at (580,34), "REV A" height 5 at (580,20)
3) sheet title "PUMP HOUSE - LAYOUT AND SCHEMATIC" height 10 at (20,558)
4) unit card: rectangle 80x40 at (700,520) with text "UNIT: mm" height 5 at (705,545)
5) north arrow: line from (800,520) to (800,560) and text "N" height 6 at (797,568)
6) dimension line from (0,4) to (841,4) with text "841" height 5 at (400,12)
7) notes: "NOTES:" height 6 at (20,150), "1. ALL DIMENSIONS IN mm" height 4 at (20,138), "2. DO NOT SCALE DRAWING" height 4 at (20,128)
8) draw a schematic of a pump house: a suction line entering from the left, two pumps side by side, an isolating valve on each side of each pump, a common discharge header running to the right, and a non-return valve on each pump outlet. Label the pumps P-1 and P-2.
9) draw a small plan view of the pump house room: four walls, a door on the south wall, and the two pumps inside it. Label the room "PUMP ROOM".
10) add a legend box in the middle right area explaining the symbols used: pump, valve, non-return valve.
"""

STRUCTURE = {"nodes": [{"id": "n1", "label": "PUMP P-1"}, {"id": "n2", "label": "VALVE"},
                       {"id": "n3", "label": "HEADER"}],
             "links": [{"from": "n1", "to": "n2"}, {"from": "n2", "to": "n3"}]}


class ScriptedModel:
    """The transport a local Ollama planner uses, answering with a structure."""

    name = "ollama"
    timeout = 0

    def __init__(self, structure=None, tag="model-a:7b", reply=None):
        self.structure = structure or STRUCTURE
        self.model = tag
        self.reply = reply
        self.asked = []
        self.waits = []

    def _endpoint(self):
        return "http://127.0.0.1:1/api/chat"

    def _model(self, model):
        return model or self.model

    def _post(self, url, payload, timeout):
        self.asked.append(" ".join(str(message.get("content") or "")
                                   for message in payload.get("messages") or []))
        self.waits.append(timeout)
        content = self.reply if self.reply is not None else json.dumps(self.structure)
        body = json.dumps({"model": self.model, "message": {"role": "assistant", "content": content}})
        return body.encode(), "", "ok", 0.01


class SilentModel(ScriptedModel):
    """A server that takes the request and never finishes it before the deadline."""

    def _post(self, url, payload, timeout):
        self.asked.append("x")
        self.waits.append(timeout)
        if timeout:
            time.sleep(min(timeout, 0.3))
        return None, "timed out", "timeout", float(timeout or 0)


class MixedRequestTest(unittest.TestCase):
    def test_a_quoted_label_with_a_point_is_geometry_not_prose(self):
        # "REV A" height 5 at (580,20) states its own point; it used to be read
        # as prose because the line did not start with the word "text".
        ops, why = drawable_ops('sheet title "PUMP HOUSE - LAYOUT AND SCHEMATIC" height 10 at (20,558)', 3)
        self.assertEqual(why, "")
        self.assertEqual(ops[0]["op"], "text")
        self.assertEqual(ops[0]["value"], "PUMP HOUSE - LAYOUT AND SCHEMATIC")
        self.assertEqual((ops[0]["x"], ops[0]["y"], ops[0]["height"]), (20.0, 558.0, 10.0))

    def test_a_notes_item_with_three_labels_is_read_whole(self):
        ops, why = drawable_ops('notes: "NOTES:" height 6 at (20,150), "1. ALL DIMENSIONS IN mm" '
                                'height 4 at (20,138), "2. DO NOT SCALE DRAWING" height 4 at (20,128)', 7)
        self.assertEqual(why, "")
        self.assertEqual([op["value"] for op in ops],
                         ["NOTES:", "1. ALL DIMENSIONS IN mm", "2. DO NOT SCALE DRAWING"])

    def test_the_mixed_prompt_splits_seven_items_from_three(self):
        model = ScriptedModel()
        planner = AutoPlanner(models=["model-a:7b"], planner_for=lambda tag: model)
        result = planner.plan(PlanRequest(prompt=MIXED, units="mm"))
        routes = [row["route"] for row in result.steps]
        self.assertEqual(len(result.steps), 10)
        self.assertEqual(routes.count("deterministic"), 7, result.steps)
        self.assertEqual(routes.count("local_model"), 3, result.steps)
        # Only the three prose items reach the model.
        self.assertEqual(len(model.asked), 3)
        self.assertTrue(all("pump house" in text or "legend box" in text for text in model.asked), model.asked)

    def test_progress_never_counts_more_than_it_has(self):
        seen = []
        planner = AutoPlanner(models=["model-a:7b"], planner_for=lambda tag: ScriptedModel(),
                              progress=lambda done, total: seen.append((done, total)))
        planner.plan(PlanRequest(prompt=MIXED, units="mm"))
        self.assertTrue(seen)
        for done, total in seen:
            self.assertLessEqual(done, total, seen)
            self.assertGreaterEqual(done, 0, seen)
        self.assertEqual(seen[-1], (10, 10), seen)

    def test_the_stage_moves_off_the_parse_when_the_model_is_asked(self):
        stages = []
        planner = AutoPlanner(models=["model-a:7b"], planner_for=lambda tag: ScriptedModel(),
                              on_stage=lambda name, detail: stages.append((name, detail)))
        planner.plan(PlanRequest(prompt=MIXED, units="mm"))
        self.assertTrue(stages)
        self.assertEqual(stages[0][0], "structure")
        self.assertIn("7 of 10", stages[0][1])
        self.assertIn("3 that state no geometry", stages[0][1])
        self.assertIn("item 8 of 10", stages[1][1])

    def test_a_model_that_never_answers_loses_only_its_own_items(self):
        planner = AutoPlanner(models=["slow:7b"], planner_for=lambda tag: SilentModel(),
                              structure_timeout=1, structure_budget=5)
        started = time.monotonic()
        result = planner.plan(PlanRequest(prompt=MIXED, units="mm"))
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 5.0, elapsed)
        drawn = [row for row in result.steps if row["state"] == "drawn"]
        failed = [row for row in result.steps if row["state"] != "drawn"]
        self.assertEqual(len(drawn), 7, result.steps)
        self.assertEqual(len(failed), 3, result.steps)
        self.assertIn("did not finish within 1s", failed[0]["reason"])
        self.assertTrue(result.raw["operations"])

    def test_the_budget_stops_the_model_phase(self):
        planner = AutoPlanner(models=["slow:7b"], planner_for=lambda tag: SilentModel(),
                              structure_timeout=30, structure_budget=1)
        started = time.monotonic()
        result = planner.plan(PlanRequest(prompt=MIXED, units="mm"))
        self.assertLess(time.monotonic() - started, 4.0)
        reasons = " ".join(row["reason"] for row in result.steps if row["state"] != "drawn")
        self.assertIn("budget for model items", reasons)

    def test_a_model_region_keeps_off_the_items_the_request_placed(self):
        operations = []
        for index in (1, 2, 3, 4, 5, 6, 7):
            text = split_items(MIXED)[index - 1]["text"]
            operations.extend(drawable_ops(text, index)[0])
        avoid = occupied_boxes(operations, {"width": 841, "height": 594})
        self.assertTrue(avoid)
        grid = regions({"width": 841, "height": 594}, 3, avoid=avoid)
        self.assertEqual(len(grid), 3)
        for cell in grid:
            for box in avoid:
                self.assertEqual(overlap_area(cell, box), 0.0, (cell, box))

    def test_a_fully_numbered_request_asks_no_model(self):
        model = ScriptedModel()
        planner = AutoPlanner(models=["model-a:7b"], planner_for=lambda tag: model)
        numbered = "\n".join(line for line in MIXED.splitlines() if line[:2] in
                             ("1)", "2)", "3)", "4)", "5)", "6)", "7)"))
        result = planner.plan(PlanRequest(prompt=numbered, units="mm"))
        self.assertEqual(model.asked, [])
        self.assertEqual({row["route"] for row in result.steps}, {"deterministic"})


if __name__ == "__main__":
    unittest.main()
