import json
import unittest

from cadai.specification import Spec, SpecError, schema


class SpecificationTests(unittest.TestCase):
    def test_round_trip(self):
        spec = Spec.from_dict({"units": "mm", "operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 10, "y2": 0}]})
        again = Spec.from_json(spec.to_json())
        self.assertEqual(again.to_dict()["operations"], spec.to_dict()["operations"])

    def test_rejections(self):
        cases = [
            {},
            {"operations": []},
            {"operations": [{"op": "keyin", "value": "exit"}]},
            {"operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 0, "y2": 0}]},
            {"operations": [{"op": "line", "x1": True, "y1": 0, "x2": 1, "y2": 0}]},
            {"operations": [{"op": "line", "x1": "1", "y1": 0, "x2": 1, "y2": 0}]},
            {"operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 1, "y2": 0, "path": "x"}]},
            {"operations": [{"op": "rectangle", "x": 0, "y": 0, "width": -1, "height": 5}]},
            {"operations": [{"op": "rectangle", "x": 0, "y": 0, "width": 1, "height": 5, "layer": "bad,comma"}]},
            {"operations": [{"op": "polyline", "points": [[0, 0], [0, 0]]}]},
            {"operations": [{"op": "polyline", "points": [[0, 0]]}]},
            {"operations": [{"op": "circle", "cx": 0, "cy": 0, "radius": 0}]},
            {"operations": [{"op": "text", "x": 0, "y": 0, "value": ""}]},
            {"operations": [{"op": "text", "x": 0, "y": 0, "value": "a\nb"}]},
            {"operations": [{"op": "symbol", "name": "bad name!", "x": 0, "y": 0}]},
            {"operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 1, "y2": 0}], "units": "furlong"},
            {"operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 1, "y2": 0}], "extra": 1},
            {"operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 1e9, "y2": 0}]},
            {"operations": [{"op": "rectangle", "x": 0, "y": 0, "width": 1, "height": 1}] * 501},
        ]
        for case in cases:
            with self.subTest(case=str(case)[:80]), self.assertRaises(SpecError):
                Spec.from_dict(case)

    def test_rejects_json_tricks(self):
        for raw in ('{"operations":[],"operations":[]}', '{"operations":[{"op":"line","x1":NaN,"y1":0,"x2":1,"y2":0}]}'):
            with self.assertRaises(SpecError):
                Spec.from_json(raw)

    def test_sheet_validation(self):
        good = Spec.from_dict({"sheet": {"width": 420, "height": 297, "margin": 10},
                               "operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 1, "y2": 1}]})
        self.assertEqual(good.sheet.width, 420)
        with self.assertRaises(SpecError):
            Spec.from_dict({"sheet": {"width": 10, "height": 10, "margin": 6},
                            "operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 1, "y2": 1}]})

    def test_schema_matches_operations(self):
        doc = schema()
        kinds = {option["properties"]["op"]["const"] for option in doc["properties"]["operations"]["items"]["anyOf"]}
        self.assertEqual(kinds, {"line", "rectangle", "circle", "polyline", "text", "symbol",
                                 "arc", "semicircle", "slot", "bolt_circle", "rounded_rectangle", "dimension"})
        self.assertEqual(doc["properties"]["operations"]["maxItems"], 500)

    def test_compatible_with_the_first_starter_plan(self):
        legacy = {"operations": [
            {"op": "line", "x1": 0, "y1": 0, "x2": 100, "y2": 60},
            {"op": "rectangle", "x": 0, "y": 0, "width": 100, "height": 60}]}
        spec = Spec.from_json(json.dumps(legacy))
        self.assertEqual(spec.op_count, 2)


if __name__ == "__main__":
    unittest.main()
