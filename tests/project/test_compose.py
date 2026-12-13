import unittest

from cadai.project.compose import compose
from cadai.specification import SpecError


def section(section_id: str, title: str, width: float, height: float) -> dict:
    spec = {"units": "mm", "operations": [{"op": "rectangle", "x": 0, "y": 0, "width": width, "height": height}]}
    primitives = [
        {"kind": "line", "x1": 0, "y1": 0, "x2": width, "y2": 0, "layer": "0"},
        {"kind": "line", "x1": width, "y1": 0, "x2": width, "y2": height, "layer": "0"},
        {"kind": "line", "x1": width, "y1": height, "x2": 0, "y2": height, "layer": "0"},
        {"kind": "line", "x1": 0, "y1": height, "x2": 0, "y2": 0, "layer": "0"},
    ]
    return {"id": section_id, "title": title, "spec": spec, "primitives": primitives}


class ComposeTests(unittest.TestCase):
    def test_two_sections_become_two_panels(self):
        composed = compose([section("a", "Plate", 120, 80), section("b", "Cover", 60, 40)], units="mm")
        self.assertEqual(len(composed.panels), 2)
        self.assertEqual(composed.report["columns"], 2)
        self.assertFalse(composed.report["scaled"])

    def test_geometry_is_translated_never_scaled(self):
        composed = compose([section("a", "Plate", 120, 80)], units="mm")
        widths = [op["width"] for op in composed.spec.operations if op["op"] == "rectangle"]
        self.assertIn(120.0, widths)  # the section's own rectangle kept its size
        self.assertIn(80.0, [op["height"] for op in composed.spec.operations if op["op"] == "rectangle"])

    def test_panels_do_not_overlap(self):
        composed = compose([section("a", "A", 100, 60), section("b", "B", 100, 60), section("c", "C", 100, 60)],
                           units="mm")
        boxes = [(panel.x, panel.y, panel.x + panel.width, panel.y + panel.height) for panel in composed.panels]
        for index, first in enumerate(boxes):
            for second in boxes[index + 1:]:
                overlap = not (first[2] <= second[0] or second[2] <= first[0] or first[3] <= second[1] or second[3] <= first[1])
                self.assertFalse(overlap, (first, second))

    def test_sheet_is_grown_rather_than_shrinking_the_drawing(self):
        composed = compose([section("a", "Plate", 200, 150)], units="mm",
                           sheet={"width": 210, "height": 297, "margin": 10})
        self.assertTrue(composed.report["resized"])
        used = composed.report["sheet_used"]
        self.assertGreater(used["width"], 210)
        self.assertIn("requested_sheet", composed.report)
        self.assertFalse(composed.report["scaled"])

    def test_a_sheet_that_fits_is_kept(self):
        composed = compose([section("a", "Plate", 100, 60)], units="mm",
                           sheet={"width": 420, "height": 297, "margin": 10})
        self.assertFalse(composed.report["resized"])
        self.assertEqual(composed.report["sheet_used"]["width"], 420)

    def test_empty_input_is_refused(self):
        with self.assertRaises(SpecError):
            compose([], units="mm")

    def test_every_panel_has_a_frame_and_a_title(self):
        composed = compose([section("a", "Plate", 100, 60)], units="mm")
        texts = [op["value"] for op in composed.spec.operations if op["op"] == "text"]
        self.assertIn("Plate", texts)
        self.assertGreaterEqual(len([op for op in composed.spec.operations if op["op"] == "rectangle"]), 2)


if __name__ == "__main__":
    unittest.main()


class PanelCaptionTests(unittest.TestCase):
    """A caption must sit inside its own panel, clear of the frame line."""

    def _composed(self):
        from cadai.project.compose import compose
        section = {"id": "sec-01", "title": "Mounting plate",
                   "spec": {"units": "mm", "operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 100, "y2": 60}]},
                   "primitives": [{"kind": "line", "x1": 0, "y1": 0, "x2": 100, "y2": 60}]}
        return compose([section], units="mm", text_height=3.5)

    def test_the_caption_body_and_its_descenders_stay_inside_the_panel(self):
        composed = self._composed()
        panel = composed.panels[0]
        captions = [op for op in composed.spec.operations
                    if op["op"] == "text" and op["value"] == "Mounting plate"]
        self.assertEqual(len(captions), 1, [op for op in composed.spec.operations if op["op"] == "text"])
        caption = captions[0]
        height = caption["height"]
        # The baseline is one text height above the bottom edge, so the glyph body
        # (0.7 * height above the baseline) and its descenders (0.25 * height
        # below) both stay inside the frame.
        self.assertGreater(caption["y"], panel.y + height * 0.75)
        self.assertLess(caption["y"] + height * 0.7, panel.y + panel.height)
        self.assertGreater(caption["x"], panel.x)
        self.assertLess(caption["x"], panel.x + panel.width)

    def test_the_caption_does_not_reach_the_drawing_area(self):
        composed = self._composed()
        panel = composed.panels[0]
        caption = [op for op in composed.spec.operations if op["op"] == "text" and op["value"] == "Mounting plate"][0]
        drawing = [op for op in composed.spec.operations if op["op"] == "line"]
        lowest_drawing_y = min(min(op["y1"], op["y2"]) for op in drawing)
        self.assertLess(caption["y"], lowest_drawing_y)
        self.assertGreaterEqual(caption["y"], panel.y)
