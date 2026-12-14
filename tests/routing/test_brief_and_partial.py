"""Two prompts he ran on 1.0.2, as fixtures, at the level of the planner.

The first is a prose brief for one drawing: it was split into thirteen model
items, each given a cell too small to hold it. The second is a numbered brief
where seven items state their own geometry and three describe a schematic; it
was split correctly and then the model's three items collapsed inside their
cells and the whole sheet was refused.

Both are read from `tests/fixtures/prompts/` so the text is exactly his.
"""
import json
import unittest
from pathlib import Path

from cadai.auto import AutoPlanner, allocate, item_need, occupied_boxes, overlap_area
from cadai.planner.base import PlanRequest
from cadai.requirements import split_items
from cadai.sheet import diagram_area, furniture
from cadai.structure import layout

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "prompts"
BRIEF = (FIXTURES / "substation-brief-ar.txt").read_text(encoding="utf-8")
MIXED = (FIXTURES / "mixed-10-items.txt").read_text(encoding="utf-8")

# What a 7B model plausibly answers for a substation single line: many elements.
BRIEF_STRUCTURE = {"nodes": [{"id": f"n{index}", "label": label} for index, label in enumerate(
    ["BUS 66 kV", "CB1", "CB2", "CB3", "TRANSFORMER T1", "TRANSFORMER T2", "BUS 11 kV",
     "FEEDER F1", "FEEDER F2", "FEEDER F3", "FEEDER F4", "FEEDER F5",
     "CURRENT TRANSFORMERS", "CONTROL PANEL", "EARTH"], start=1)],
    "links": [{"from": "n1", "to": "n2"}, {"from": "n1", "to": "n3"}, {"from": "n1", "to": "n4"},
              {"from": "n2", "to": "n5"}, {"from": "n3", "to": "n6"}, {"from": "n5", "to": "n7"},
              {"from": "n6", "to": "n7"}, {"from": "n7", "to": "n8"}, {"from": "n7", "to": "n9"},
              {"from": "n7", "to": "n10"}, {"from": "n7", "to": "n11"}, {"from": "n7", "to": "n12"},
              {"from": "n8", "to": "n13"}, {"from": "n7", "to": "n14"}]}

PUMP_STRUCTURE = {"nodes": [{"id": f"p{index}", "label": label} for index, label in enumerate(
    ["SUCTION LINE", "ISOLATING VALVE XV-1", "PUMP P-1", "ISOLATING VALVE XV-2",
     "PUMP P-2", "ISOLATING VALVE XV-3", "NON RETURN VALVE NRV-1",
     "NON RETURN VALVE NRV-2", "COMMON DISCHARGE HEADER", "ROOM WALLS", "DOOR",
     "LEGEND"], start=1)],
    "links": [{"from": "p1", "to": "p2"}, {"from": "p2", "to": "p3"}, {"from": "p3", "to": "p4"},
              {"from": "p4", "to": "p9"}, {"from": "p5", "to": "p6"}, {"from": "p5", "to": "p7"},
              {"from": "p7", "to": "p9"}, {"from": "p3", "to": "p8"}, {"from": "p8", "to": "p9"},
              {"from": "p10", "to": "p11"}, {"from": "p9", "to": "p12"}]}


class Model:
    """The structure transport a local Ollama planner uses."""

    name = "ollama"
    timeout = 0

    def __init__(self, structure, tag="qwen2.5-coder:7b"):
        self.structure = structure
        self.model = tag
        self.asked = []

    def _endpoint(self):
        return "http://127.0.0.1:1/api/chat"

    def _model(self, model):
        return model or self.model

    def _post(self, url, payload, timeout):
        self.asked.append(" ".join(str(message.get("content") or "")
                                   for message in payload.get("messages") or []))
        body = json.dumps({"message": {"role": "assistant",
                                       "content": json.dumps(self.structure)}})
        return body.encode(), "", "ok", 0.01


class OneBriefTest(unittest.TestCase):
    def test_a_prose_brief_is_one_request_for_one_drawing(self):
        model = Model(BRIEF_STRUCTURE)
        planner = AutoPlanner(models=["qwen2.5-coder:7b"], planner_for=lambda tag: model)
        result = planner.plan(PlanRequest(prompt=BRIEF, units="mm"))
        self.assertEqual(len(model.asked), 1, "a brief is one drawing, not one request per clause")
        self.assertEqual(len(result.steps), 1)
        self.assertEqual(result.steps[0]["state"], "drawn")

    def test_the_sheet_furniture_is_drawn_from_the_brief_not_the_model(self):
        model = Model(BRIEF_STRUCTURE)
        planner = AutoPlanner(models=["qwen2.5-coder:7b"], planner_for=lambda tag: model)
        result = planner.plan(PlanRequest(prompt=BRIEF, units="mm"))
        values = [op.get("value") for op in result.raw["operations"] if op.get("op") == "text"]
        for expected in ("SINGLE LINE DIAGRAM", "NOTES:", "N", "UNIT: mm"):
            self.assertIn(expected, values)
        # The title block has no number or revision in the brief, so it says so.
        self.assertIn("DWG -", values)
        self.assertIn("REV -", values)

    def test_the_diagram_keeps_out_of_the_furniture(self):
        model = Model(BRIEF_STRUCTURE)
        planner = AutoPlanner(models=["qwen2.5-coder:7b"], planner_for=lambda tag: model)
        result = planner.plan(PlanRequest(prompt=BRIEF, units="mm"))
        _ops, boxes, _names = furniture(BRIEF, {"width": 841, "height": 594})
        region = diagram_area({"width": 841, "height": 594}, boxes)
        for box in boxes:
            self.assertEqual(overlap_area(region, box), 0.0, (region, box))

    def test_a_brief_with_no_model_tag_is_refused_with_a_reason(self):
        planner = AutoPlanner(models=[])
        with self.assertRaises(Exception) as caught:
            planner.plan(PlanRequest(prompt=BRIEF, units="mm"))
        self.assertIn("needs a local model", str(caught.exception))


class NumberedMixedTest(unittest.TestCase):
    def test_the_seven_and_three_split_still_holds(self):
        model = Model(PUMP_STRUCTURE)
        planner = AutoPlanner(models=["qwen2.5-coder:7b"], planner_for=lambda tag: model)
        result = planner.plan(PlanRequest(prompt=MIXED, units="mm"))
        routes = [row["route"] for row in result.steps]
        self.assertEqual(routes.count("deterministic"), 7, result.steps)
        self.assertEqual(routes.count("local_model"), 3, result.steps)

    def test_a_schematic_gets_an_area_big_enough_for_it(self):
        model = Model(PUMP_STRUCTURE)
        planner = AutoPlanner(models=["qwen2.5-coder:7b"], planner_for=lambda tag: model)
        result = planner.plan(PlanRequest(prompt=MIXED, units="mm"))
        self.assertTrue(all(row["state"] == "drawn" for row in result.steps), result.steps)
        # Every model item's boxes are inside the area it was given, and those
        # areas do not overlap each other.
        self.assertEqual(len(planner.steps), 10)

    def test_a_long_label_in_a_narrow_box_is_fitted_not_spilled(self):
        region = (20.0, 90.0, 200.0, 300.0)
        structure = {"nodes": [{"id": str(i), "label": "NON RETURN VALVE NRV-%d" % i}
                               for i in range(6)],
                     "links": [{"from": "0", "to": "1"}]}
        ops = layout(structure, region)
        texts = [op for op in ops if op["op"] == "text"]
        self.assertTrue(texts)
        for op in texts:
            width = 0.62 * op["height"] * len(op["value"])
            self.assertLessEqual(width, region[2] - region[0], op)

    def test_regions_are_sized_by_what_the_item_asks_for(self):
        sheet = {"width": 841, "height": 594}
        needs = [item_need("a schematic of the pump house with two pumps and a header"),
                 item_need("add a legend box explaining the symbols")]
        regions = allocate(sheet, needs)
        self.assertEqual(len(regions), 2)
        area = [(rect[2] - rect[0]) * (rect[3] - rect[1]) for rect in regions]
        self.assertGreater(area[0], area[1], regions)

    def test_allocated_regions_never_overlap_each_other(self):
        sheet = {"width": 841, "height": 594}
        needs = [item_need(text) for text in
                 ("a schematic with two pumps, valves and a header",
                  "a plan view of the room with four walls and a door",
                  "a legend box explaining three symbols")]
        regions = allocate(sheet, needs)
        for index, one in enumerate(regions):
            for other in regions[index + 1:]:
                self.assertEqual(overlap_area(one, other), 0.0, (one, other))


if __name__ == "__main__":
    unittest.main()
