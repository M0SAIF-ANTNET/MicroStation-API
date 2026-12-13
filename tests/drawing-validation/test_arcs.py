"""Arcs are real curves, and a half circle is never answered with a circle.

The failure this guards against was reported on 0.3.1: «ارسم نص دائرة» came back
as a full circle, because the word «دائرة» was read and the word «نص» was not.
These tests pin the shape down in every place it can go wrong - validation,
geometry, bounds, the SVG preview and the DXF file.
"""
import math
import re
import unittest

from cadai.backends.dxf_backend import build_dxf, count_entities
from cadai.backends.svg_backend import render_svg
from cadai.geometry import arc_sweep, bbox, compile_spec, counts, total_length
from cadai.layout import place_on_sheet
from cadai.specification import Sheet, Spec, SpecError


def compile_ops(operations, units="mm"):
    return compile_spec(Spec.from_dict({"units": units, "operations": operations}))


def svg_of(operations):
    return render_svg(compile_ops(operations))


def path_flags(svg_text):
    """(large-arc, sweep) flags of the first arc path in an SVG."""
    path = [line for line in svg_text.splitlines() if line.startswith("<path")][0]
    match = re.search(r"A\s+[\d.]+\s+[\d.]+\s+(\d+)\s+(\d+)\s+(\d+)\s", path)
    return int(match.group(2)), int(match.group(3))


def dxf_entities(text):
    """Entities of the ENTITIES section, as {'type': ..., 'codes': {...}}."""
    lines = [line.strip() for line in text.splitlines()]
    pairs = list(zip(lines[0::2], lines[1::2]))
    entities: list[dict] = []
    inside = False
    for code, value in pairs:
        if code == "2" and value == "ENTITIES":
            inside = True
            continue
        if not inside:
            continue
        if code == "0":
            if value == "ENDSEC":
                break
            entities.append({"type": value, "codes": {}})
        elif entities:
            entities[-1]["codes"].setdefault(code, value)
    return entities


def semicircle(closed=False, start=None):
    op = {"op": "semicircle", "cx": 0, "cy": 0, "radius": 20, "closed": closed}
    if start is not None:
        op["start_deg"] = start
    return op


class SemicircleTests(unittest.TestCase):
    def test_an_open_semicircle_is_half_a_circle(self):
        primitives = compile_ops([semicircle()])
        self.assertEqual(counts(primitives), {"arc": 1})
        self.assertEqual(bbox(primitives), (-20.0, 0.0, 20.0, 20.0))
        self.assertAlmostEqual(total_length(primitives), math.pi * 20, places=4)

    def test_the_preview_draws_one_path_and_no_circle_element(self):
        text = svg_of([semicircle()])
        self.assertNotIn("<circle", text)
        self.assertEqual(len([line for line in text.splitlines() if line.startswith("<path")]), 1)
        self.assertEqual(path_flags(text), (0, 0))

    def test_a_closed_semicircle_adds_its_diameter(self):
        primitives = compile_ops([semicircle(closed=True)])
        self.assertEqual(counts(primitives), {"arc": 1, "line": 1})
        self.assertAlmostEqual(total_length(primitives), math.pi * 20 + 40, places=4)
        text = svg_of([semicircle(closed=True)])
        self.assertEqual(len([line for line in text.splitlines() if line.startswith("<line")]), 1)

    def test_the_dxf_keeps_the_arc_and_the_chord(self):
        text = build_dxf(compile_ops([semicircle(closed=True)]))
        self.assertEqual(count_entities(text), {"ARC": 1, "LINE": 1})
        arc = [entity for entity in dxf_entities(text) if entity["type"] == "ARC"][0]
        self.assertEqual(float(arc["codes"]["50"]), 0.0)
        self.assertEqual(float(arc["codes"]["51"]), 180.0)
        self.assertEqual(float(arc["codes"]["40"]), 20.0)

    def test_the_lower_half_starts_at_180_degrees(self):
        primitives = compile_ops([semicircle(start=180)])
        self.assertEqual(bbox(primitives), (-20.0, -20.0, 20.0, 0.0))

    def test_a_whole_turn_is_refused_rather_than_drawn_as_a_circle(self):
        for end in (0, 360, 720):
            with self.subTest(end=end), self.assertRaises(SpecError):
                Spec.from_dict({"operations": [{"op": "arc", "cx": 0, "cy": 0, "radius": 5,
                                                "start_deg": 0, "end_deg": end, "closed": False}]})

    def test_open_or_closed_must_be_stated(self):
        with self.assertRaises(SpecError):
            Spec.from_dict({"operations": [{"op": "semicircle", "cx": 0, "cy": 0, "radius": 5}]})
        with self.assertRaises(SpecError):
            Spec.from_dict({"operations": [{"op": "arc", "cx": 0, "cy": 0, "radius": 5,
                                            "start_deg": 0, "end_deg": 90}]})

    def test_a_radius_is_required(self):
        with self.assertRaises(SpecError):
            Spec.from_dict({"operations": [{"op": "semicircle", "cx": 0, "cy": 0, "radius": 0, "closed": False}]})


class DirectionTests(unittest.TestCase):
    def test_clockwise_mirrors_counter_clockwise(self):
        counter = compile_ops([{"op": "arc", "cx": 0, "cy": 0, "radius": 10,
                                "start_deg": 0, "end_deg": 90, "closed": False}])
        clockwise = compile_ops([{"op": "arc", "cx": 0, "cy": 0, "radius": 10, "start_deg": 0,
                                  "end_deg": 270, "direction": "cw", "closed": False}])
        self.assertEqual(arc_sweep(counter[0]), 90.0)
        self.assertEqual(arc_sweep(clockwise[0]), 90.0)
        self.assertEqual(bbox(counter), (0.0, 0.0, 10.0, 10.0))
        self.assertEqual(bbox(clockwise), (0.0, -10.0, 10.0, 0.0))

    def test_a_long_arc_sets_the_large_arc_flag(self):
        small = svg_of([{"op": "arc", "cx": 0, "cy": 0, "radius": 10, "start_deg": 0, "end_deg": 30, "closed": False}])
        large = svg_of([{"op": "arc", "cx": 0, "cy": 0, "radius": 10, "start_deg": 0, "end_deg": 330, "closed": False}])
        self.assertEqual(path_flags(small), (0, 0))
        self.assertEqual(path_flags(large), (1, 0))

    def test_a_clockwise_arc_flips_the_sweep_flag(self):
        text = svg_of([{"op": "arc", "cx": 0, "cy": 0, "radius": 10, "start_deg": 0,
                        "end_deg": 270, "direction": "cw", "closed": False}])
        self.assertEqual(path_flags(text), (0, 1))

    def test_dxf_writes_a_clockwise_arc_as_the_equivalent_counter_clockwise_one(self):
        text = build_dxf(compile_ops([{"op": "arc", "cx": 0, "cy": 0, "radius": 10, "start_deg": 0,
                                       "end_deg": 270, "direction": "cw", "closed": False}]))
        arc = [entity for entity in dxf_entities(text) if entity["type"] == "ARC"][0]
        self.assertEqual((float(arc["codes"]["50"]), float(arc["codes"]["51"])), (270.0, 0.0))


class BoundsTests(unittest.TestCase):
    def test_an_arc_bounds_only_the_part_it_draws(self):
        quarter = compile_ops([{"op": "arc", "cx": 0, "cy": 0, "radius": 10, "start_deg": 0, "end_deg": 90, "closed": False}])
        three_quarters = compile_ops([{"op": "arc", "cx": 0, "cy": 0, "radius": 10, "start_deg": 0, "end_deg": 270, "closed": False}])
        self.assertEqual(bbox(quarter), (0.0, 0.0, 10.0, 10.0))
        self.assertEqual(bbox(three_quarters), (-10.0, -10.0, 10.0, 10.0))

    def test_placing_on_a_sheet_moves_an_arc_without_rotating_it(self):
        primitives = compile_ops([semicircle()])
        moved, report = place_on_sheet(primitives, Sheet(width=100, height=100, margin=10))
        self.assertTrue(report["fits"])
        self.assertEqual((moved[0]["cx"], moved[0]["cy"]), (30.0, 10.0))
        self.assertEqual((moved[0]["start_deg"], moved[0]["end_deg"]), (0.0, 180.0))


if __name__ == "__main__":
    unittest.main()
