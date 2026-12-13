"""The parameterised composites expand into primitives every backend can draw.

A slot, a bolt circle, a rounded rectangle and a dimension are not new backend
features: each one is lines, arcs, circles and text arranged by arithmetic that
is checked here. If the arithmetic is right, every backend draws the shape.
"""
import math
import unittest

from cadai.geometry import arc_sweep, bbox, compile_spec, counts
from cadai.specification import Spec, SpecError


def compile_ops(operations, units="mm"):
    return compile_spec(Spec.from_dict({"units": units, "operations": operations}))


def _distance_to_line(x, y, line):
    """Perpendicular distance from a point to the infinite line a LINE primitive lies on."""
    dx, dy = line["x2"] - line["x1"], line["y2"] - line["y1"]
    length = math.hypot(dx, dy) or 1.0
    return abs(dy * (x - line["x1"]) - dx * (y - line["y1"])) / length


class SlotTests(unittest.TestCase):
    def test_a_horizontal_slot_is_two_lines_and_two_half_circles(self):
        primitives = compile_ops([{"op": "slot", "cx": 0, "cy": 0, "length": 40, "width": 12}])
        self.assertEqual(counts(primitives), {"line": 2, "arc": 2})
        self.assertEqual(bbox(primitives), (-20.0, -6.0, 20.0, 6.0))
        self.assertTrue(all(arc_sweep(prim) == 180.0 for prim in primitives if prim["kind"] == "arc"))

    def test_rotating_a_slot_rotates_its_ends(self):
        primitives = compile_ops([{"op": "slot", "cx": 0, "cy": 0, "length": 40, "width": 12, "angle": 90}])
        self.assertEqual(bbox(primitives), (-6.0, -20.0, 6.0, 20.0))
        starts = sorted(prim["start_deg"] for prim in primitives if prim["kind"] == "arc")
        self.assertEqual(starts, [0.0, 180.0])

    def test_a_slot_must_be_longer_than_it_is_wide(self):
        with self.assertRaises(SpecError):
            Spec.from_dict({"operations": [{"op": "slot", "cx": 0, "cy": 0, "length": 12, "width": 12}]})


class BoltCircleTests(unittest.TestCase):
    def test_six_holes_on_a_pitch_circle(self):
        primitives = compile_ops([{"op": "bolt_circle", "cx": 0, "cy": 0, "radius": 30,
                                   "count": 6, "hole_radius": 4}])
        self.assertEqual(counts(primitives), {"circle": 6})
        centers = [(round(prim["cx"], 3), round(prim["cy"], 3)) for prim in primitives]
        self.assertIn((30.0, 0.0), centers)
        for center in centers:
            self.assertAlmostEqual(math.dist(center, (0, 0)), 30.0, places=3)
        self.assertTrue(all(prim["radius"] == 4.0 for prim in primitives))

    def test_a_start_angle_rotates_the_pattern(self):
        primitives = compile_ops([{"op": "bolt_circle", "cx": 0, "cy": 0, "radius": 10,
                                   "count": 4, "hole_radius": 1, "start_deg": 45}])
        centers = sorted((round(prim["cx"], 3), round(prim["cy"], 3)) for prim in primitives)
        self.assertEqual(centers[0], (-7.071, -7.071))

    def test_the_count_and_the_hole_size_are_checked(self):
        for operation in (
            {"op": "bolt_circle", "cx": 0, "cy": 0, "radius": 30, "count": 1, "hole_radius": 4},
            {"op": "bolt_circle", "cx": 0, "cy": 0, "radius": 30, "count": 65, "hole_radius": 4},
            {"op": "bolt_circle", "cx": 0, "cy": 0, "radius": 30, "count": 6, "hole_radius": 30},
        ):
            with self.subTest(operation=operation), self.assertRaises(SpecError):
                Spec.from_dict({"operations": [operation]})


class RoundedRectangleTests(unittest.TestCase):
    def test_four_sides_and_four_quarter_arcs(self):
        primitives = compile_ops([{"op": "rounded_rectangle", "x": 0, "y": 0, "width": 120,
                                   "height": 80, "radius": 8}])
        self.assertEqual(counts(primitives), {"line": 4, "arc": 4})
        self.assertEqual(bbox(primitives), (0.0, 0.0, 120.0, 80.0))
        self.assertTrue(all(arc_sweep(prim) == 90.0 for prim in primitives if prim["kind"] == "arc"))

    def test_the_corner_radius_must_fit_the_shortest_side(self):
        with self.assertRaises(SpecError):
            Spec.from_dict({"operations": [{"op": "rounded_rectangle", "x": 0, "y": 0, "width": 120,
                                            "height": 80, "radius": 50}]})
        with self.assertRaises(SpecError):
            Spec.from_dict({"operations": [{"op": "rounded_rectangle", "x": 0, "y": 0, "width": 120,
                                            "height": 80, "radius": 0}]})


class DimensionTests(unittest.TestCase):
    def test_a_dimension_measures_the_distance_between_its_points(self):
        primitives = compile_ops([{"op": "dimension", "x1": 0, "y1": 0, "x2": 120, "y2": 0, "offset": 10}])
        self.assertEqual(counts(primitives), {"line": 5, "text": 1})
        text = [prim for prim in primitives if prim["kind"] == "text"][0]
        self.assertEqual(text["value"], "120")
        self.assertEqual(text["rotation"], 0.0)
        self.assertGreater(text["y"], 10.0)
        dimension_line = [prim for prim in primitives
                          if prim["kind"] == "line" and prim["y1"] == 10.0 and prim["y2"] == 10.0]
        self.assertEqual(len(dimension_line), 1)

    def test_a_vertical_dimension_reads_upwards(self):
        primitives = compile_ops([{"op": "dimension", "x1": 0, "y1": 0, "x2": 0, "y2": 50}])
        text = [prim for prim in primitives if prim["kind"] == "text"][0]
        self.assertEqual(text["value"], "50")
        self.assertEqual(text["rotation"], 90.0)

    def test_a_written_value_is_kept_but_never_invented(self):
        primitives = compile_ops([{"op": "dimension", "x1": 0, "y1": 0, "x2": 0, "y2": 50, "value": "50 NOM"}])
        text = [prim for prim in primitives if prim["kind"] == "text"][0]
        self.assertEqual(text["value"], "50 NOM")

    def test_the_default_offset_and_text_height_follow_the_units(self):
        millimetres = compile_ops([{"op": "dimension", "x1": 0, "y1": 0, "x2": 100, "y2": 0}], units="mm")
        metres = compile_ops([{"op": "dimension", "x1": 0, "y1": 0, "x2": 100, "y2": 0}], units="m")
        mm_text = [prim for prim in millimetres if prim["kind"] == "text"][0]
        m_text = [prim for prim in metres if prim["kind"] == "text"][0]
        self.assertEqual(mm_text["height"], 3.5)
        self.assertEqual(m_text["height"], 0.0035)
        self.assertAlmostEqual(m_text["y"], 0.01 + 0.0035 * 1.15, places=6)

    def test_the_number_never_sits_on_its_own_dimension_line(self):
        # A baseline closer than a text height leaves the glyph bodies straddling
        # the dimension line: the "160" read as if it had been struck through.
        for operation in (
            {"op": "dimension", "x1": 0, "y1": 0, "x2": 120, "y2": 0, "offset": 10},
            {"op": "dimension", "x1": 160, "y1": 0, "x2": 0, "y2": 0, "offset": 12},
            {"op": "dimension", "x1": 0, "y1": 0, "x2": 0, "y2": 100, "offset": 12},
            {"op": "dimension", "x1": 0, "y1": 100, "x2": 0, "y2": 0, "offset": 12},
            {"op": "dimension", "x1": 0, "y1": 0, "x2": 80, "y2": 80, "offset": 10},
        ):
            with self.subTest(operation=operation):
                primitives = compile_ops([operation])
                text = [prim for prim in primitives if prim["kind"] == "text"][0]
                clearance = min(_distance_to_line(text["x"], text["y"], prim)
                                for prim in primitives if prim["kind"] == "line")
                self.assertGreaterEqual(clearance, text["height"])

    def test_two_identical_points_are_refused(self):
        with self.assertRaises(SpecError):
            Spec.from_dict({"operations": [{"op": "dimension", "x1": 5, "y1": 5, "x2": 5, "y2": 5}]})


if __name__ == "__main__":
    unittest.main()
