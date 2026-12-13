"""The preview is inlined into a right-to-left page, so its text must not inherit rtl.

An inherited rtl direction anchors SVG text at its right edge: every label shifts
left and is cut at the sheet edge, which is what the composed project sheet looked
like before 0.3.1.
"""
import unittest

from cadai.backends.svg_backend import render_svg
from cadai.geometry import compile_spec
from cadai.specification import Spec


def preview(operations):
    spec = Spec.from_dict({"units": "mm", "operations": operations})
    return render_svg(compile_spec(spec, library={}), title="t", units="mm")


class PreviewTextDirectionTests(unittest.TestCase):
    def test_the_root_svg_pins_ltr(self):
        svg = preview([{"op": "line", "x1": 0, "y1": 0, "x2": 10, "y2": 10}])
        root = [line for line in svg.splitlines() if line.startswith("<svg")][0]
        self.assertIn('direction="ltr"', root)

    def test_every_text_element_is_left_anchored(self):
        svg = preview([{"op": "text", "x": 10, "y": 10, "value": "MOUNTING PLATE", "height": 5}])
        texts = [line for line in svg.splitlines() if line.startswith("<text")]
        self.assertEqual(len(texts), 1)
        self.assertIn('text-anchor="start"', texts[0])
        self.assertIn("MOUNTING PLATE", texts[0])


if __name__ == "__main__":
    unittest.main()
