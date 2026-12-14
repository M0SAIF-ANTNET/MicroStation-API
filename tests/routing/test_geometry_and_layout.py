"""The two questions the router and the layout gate ask, on their own.

`states_geometry` decides whether a request can be laid out from its own numbers.
`layout_check` decides whether a plan that came back is a drawing. Both are small
on purpose: they are the difference between "the tool drew what I asked" and "the
tool drew something that validates".
"""
import unittest

from cadai.layout_check import asked_sheet, collapsed, extent, piled_labels, problems, sheet_problems
from cadai.requirements import states_geometry


class StatesGeometryTest(unittest.TestCase):
    def test_a_point_is_geometry(self):
        self.assertTrue(states_geometry("ارسم مستطيل في (30,300)"))
        self.assertTrue(states_geometry("draw a line from (0,0) to (100,60)"))

    def test_a_size_is_geometry(self):
        self.assertTrue(states_geometry("مستطيل 90x60 في الركن"))
        self.assertTrue(states_geometry("a 120 x 80 plate"))

    def test_prose_with_numbers_is_not_geometry(self):
        self.assertFalse(states_geometry(
            "ارسم مخطط single line لمحطة محولات 66/11 ك.ف على شيت A1. "
            "باصبار 66 ك.ف وباصبار 11 ك.ف، تلات مغذيات داخلة، محولين 30 ميجا فولت أمبير."))

    def test_a_quoted_label_does_not_count(self):
        self.assertFalse(states_geometry('اكتب "REV A" و "DWG ELE-001" على الشيت'))

    def test_empty_prompt(self):
        self.assertFalse(states_geometry(""))


class LayoutCheckTest(unittest.TestCase):
    def test_labels_on_top_of_each_other_are_named(self):
        ops = [{"op": "text", "value": "CB1", "x": 100, "y": 300, "height": 5},
               {"op": "text", "value": "CB2", "x": 100, "y": 300, "height": 5},
               {"op": "text", "value": "CB3", "x": 101, "y": 300, "height": 5}]
        found = piled_labels(ops)
        self.assertEqual(len(found), 3)
        self.assertIn("over", found[0])

    def test_labels_beside_each_other_are_fine(self):
        ops = [{"op": "text", "value": "CB1", "x": 100, "y": 300, "height": 5},
               {"op": "text", "value": "CB2", "x": 160, "y": 300, "height": 5}]
        self.assertEqual(piled_labels(ops), [])

    def test_a_band_one_line_tall_is_collapsed(self):
        ops = [{"op": "line", "x1": 100, "y1": 300 + index, "x2": 700, "y2": 300 + index}
               for index in range(10)]
        self.assertIn("one line", collapsed(ops))

    def test_a_real_layout_is_not_collapsed(self):
        ops = [{"op": "rectangle", "x": 20, "y": 300, "width": 90, "height": 60},
               {"op": "rectangle", "x": 300, "y": 60, "width": 90, "height": 60},
               {"op": "line", "x1": 110, "y1": 330, "x2": 300, "y2": 330}]
        self.assertEqual(collapsed(ops), "")

    def test_a_strip_is_refused_when_the_request_asks_for_a1(self):
        # The reported failure: A1 asked for, 810 x 110 returned, labels in rows.
        strip = [{"op": "line", "x1": 0, "y1": 40 + index * 3, "x2": 810, "y2": 40 + index * 3}
                 for index in range(10)]
        strip += [{"op": "text", "value": f"ROW {index}", "x": 10 + index * 60, "y": 70, "height": 5}
                  for index in range(10)]
        found = problems(strip, prompt="محطة محولات 66/11 على شيت A1، كله بالمليمتر")
        self.assertTrue(any("841 x 594" in row and "810 x" in row for row in found), found)

    def test_a_plan_that_uses_a_sliver_of_the_sheet_is_refused(self):
        # the plan declares the A1 page, then draws in one corner of it
        sliver = [{"op": "rectangle", "x": 20, "y": 20, "width": 200, "height": 40},
                  {"op": "line", "x1": 20, "y1": 70, "x2": 220, "y2": 70}]
        found = sheet_problems(sliver, prompt="sheet A1", declared={"width": 841, "height": 594})
        self.assertTrue(any("strip" in row for row in found), found)

    def test_an_element_off_the_page_is_refused(self):
        off = [{"op": "rectangle", "x": 0, "y": 0, "width": 841, "height": 594},
               {"op": "line", "x1": 10, "y1": 10, "x2": 900, "y2": 10}]
        found = sheet_problems(off, prompt="sheet A1")
        self.assertTrue(any("outside the 841 x 594 mm page" in row for row in found), found)

    def test_a_real_a1_layout_passes_the_sheet_check(self):
        plan = [{"op": "rectangle", "x": 0, "y": 0, "width": 841, "height": 594},
                {"op": "rectangle", "x": 30, "y": 300, "width": 90, "height": 60},
                {"op": "text", "value": "INTAKE", "x": 40, "y": 340, "height": 6},
                {"op": "rectangle", "x": 575, "y": 10, "width": 250, "height": 60},
                {"op": "text", "value": "TITLE", "x": 580, "y": 50, "height": 6}]
        self.assertEqual(sheet_problems(plan, prompt="sheet A1"), [])

    def test_the_sheet_asked_for_is_read_from_the_request(self):
        self.assertEqual(asked_sheet("شيت A1 على V8i"), (841.0, 594.0))
        self.assertEqual(asked_sheet("A3 sheet please"), (420.0, 297.0))
        self.assertIsNone(asked_sheet("draw a plate"))
        self.assertEqual(asked_sheet("", {"width": 600, "height": 400}), (600.0, 400.0))

    def test_a_clean_plan_has_no_problems(self):
        ops = [{"op": "rectangle", "x": 20, "y": 300, "width": 90, "height": 60},
               {"op": "text", "value": "INTAKE", "x": 30, "y": 340, "height": 6},
               {"op": "rectangle", "x": 200, "y": 300, "width": 90, "height": 60},
               {"op": "text", "value": "MIXER", "x": 210, "y": 340, "height": 6},
               {"op": "line", "x1": 110, "y1": 330, "x2": 200, "y2": 330}]
        self.assertEqual(problems(ops), [])


if __name__ == "__main__":
    unittest.main()
