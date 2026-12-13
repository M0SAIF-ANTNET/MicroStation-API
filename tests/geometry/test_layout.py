import unittest

from cadai.geometry import bbox, compile_spec
from cadai.layout import place_on_sheet, translate
from cadai.specification import Sheet, Spec


def primitives():
    return compile_spec(Spec.from_dict({"units": "mm", "operations": [
        {"op": "rectangle", "x": 100, "y": 50, "width": 100, "height": 60},
        {"op": "circle", "cx": 250, "cy": 80, "radius": 10},
        {"op": "text", "x": 100, "y": 130, "value": "A", "height": 5},
    ]}))


class LayoutTests(unittest.TestCase):
    def test_translation_moves_every_primitive(self):
        moved = translate(primitives(), 10, 20)
        self.assertEqual(bbox(moved), (110, 70, 270, 150))

    def test_sheet_placement_translates_to_the_margin_without_scaling(self):
        moved, report = place_on_sheet(primitives(), Sheet(width=420, height=297, margin=10))
        self.assertTrue(report["applied"])
        box = bbox(moved)
        self.assertAlmostEqual(box[0], 10, places=6)
        self.assertAlmostEqual(box[1], 10, places=6)
        self.assertAlmostEqual(box[2] - box[0], 160, places=6)  # size unchanged: no scaling
        self.assertTrue(report["fits"])

    def test_oversized_drawing_is_reported_as_not_fitting(self):
        _, report = place_on_sheet(primitives(), Sheet(width=100, height=100, margin=5))
        self.assertFalse(report["fits"])

    def test_no_sheet_means_no_change(self):
        original = primitives()
        moved, report = place_on_sheet(original, None)
        self.assertFalse(report["applied"])
        self.assertEqual(bbox(moved), bbox(original))


if __name__ == "__main__":
    unittest.main()
