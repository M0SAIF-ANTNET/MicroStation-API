"""The two questions the router and the layout gate ask, on their own.

`states_geometry` decides whether a request can be laid out from its own numbers.
`layout_check` decides whether a plan that came back is a drawing. Both are small
on purpose: they are the difference between "the tool drew what I asked" and "the
tool drew something that validates".
"""
import unittest

from cadai.layout_check import collapsed, piled_labels, problems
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

    def test_a_clean_plan_has_no_problems(self):
        ops = [{"op": "rectangle", "x": 20, "y": 300, "width": 90, "height": 60},
               {"op": "text", "value": "INTAKE", "x": 30, "y": 340, "height": 6},
               {"op": "rectangle", "x": 200, "y": 300, "width": 90, "height": 60},
               {"op": "text", "value": "MIXER", "x": 210, "y": 340, "height": 6},
               {"op": "line", "x1": 110, "y1": 330, "x2": 200, "y2": 330}]
        self.assertEqual(problems(ops), [])


if __name__ == "__main__":
    unittest.main()
