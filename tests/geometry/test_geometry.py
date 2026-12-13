import unittest

from cadai.geometry import bbox, compile_spec, counts, digest, total_length
from cadai.specification import Spec, SpecError
from cadai.symbols import expand_symbol, load_library


def spec(**extra):
    base = {"units": "mm", "operations": [
        {"op": "rectangle", "x": 0, "y": 0, "width": 100, "height": 60, "layer": "STRUCTURE"},
        {"op": "circle", "cx": 200, "cy": 30, "radius": 10, "layer": "STRUCTURE"},
        {"op": "polyline", "points": [[0, 0], [50, 0], [50, 50]], "layer": "PIPING"},
        {"op": "text", "x": 5, "y": 70, "value": "PLAN", "height": 5, "layer": "ANNOTATION"},
    ]}
    base.update(extra)
    return Spec.from_dict(base)


class GeometryTests(unittest.TestCase):
    def test_rectangle_expands_to_four_lines(self):
        primitives = compile_spec(spec())
        lines = [prim for prim in primitives if prim["kind"] == "line"]
        self.assertEqual(len(lines), 4)
        self.assertEqual((lines[0]["x1"], lines[0]["y1"], lines[0]["x2"], lines[0]["y2"]), (0, 0, 100, 0))
        self.assertEqual((lines[2]["x1"], lines[2]["y1"]), (100, 60))

    def test_counts_and_bounds(self):
        primitives = compile_spec(spec())
        self.assertEqual(counts(primitives), {"line": 4, "circle": 1, "polyline": 1, "text": 1})
        box = bbox(primitives)
        self.assertEqual(box[:2], (0, 0))
        self.assertEqual(box[2], 210)
        self.assertEqual(box[3], 70)

    def test_total_length_and_digest_are_deterministic(self):
        first = compile_spec(spec())
        second = compile_spec(spec())
        self.assertEqual(digest(first), digest(second))
        self.assertAlmostEqual(total_length(first), 100 + 60 + 100 + 60 + 2 * 3.141592653589793 * 10 + 100, places=4)

    def test_closed_polyline_is_closed(self):
        primitives = compile_spec(Spec.from_dict({"operations": [
            {"op": "polyline", "points": [[0, 0], [10, 0], [10, 10]], "closed": True}]}))
        self.assertEqual(primitives[0]["points"][0], primitives[0]["points"][-1])

    def test_text_without_height_is_refused_by_geometry(self):
        with self.assertRaises(SpecError):
            compile_spec(Spec.from_dict({"operations": [{"op": "text", "x": 0, "y": 0, "value": "A"}]}))

    def test_symbol_expansion_rotates_and_scales(self):
        library = load_library(["drawing-engine/symbols/library/basic.json"])
        primitives = expand_symbol({"op": "symbol", "name": "north_arrow", "x": 100, "y": 100, "scale": 2, "rotation": 90}, library)
        self.assertTrue(all(prim["kind"] in ("polyline", "text") for prim in primitives))
        box = bbox(primitives)
        self.assertLess(box[2], 200)
        with self.assertRaises(SpecError):
            expand_symbol({"op": "symbol", "name": "missing", "x": 0, "y": 0}, library)


if __name__ == "__main__":
    unittest.main()
