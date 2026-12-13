"""What an Arabic request becomes, word by word.

The bug that started this work was a reading bug, not a drawing bug: «نص دائرة»
contains the word «دائرة», the parser matched the circle and ignored «نص». These
tests pin the reading down for every curve wording, in the words an engineer
actually types, and pin the refusals too: a half circle with no size is a
question, not a licence to pick a radius.
"""
import unittest

from cadai.planner.base import PlannerError
from cadai.planner.rule_based import parse
from cadai.specification import Spec


def operations(prompt):
    raw, notes = parse(prompt)
    spec = Spec.from_dict(raw)  # every parser result must also validate
    return spec.operations, notes


class SemicircleWordingTests(unittest.TestCase):
    def test_the_reported_prompt_no_longer_draws_a_circle(self):
        # The exact request from 0.3.1. It has no size, so the honest answer is a
        # refusal that says what is missing: never a full circle, and never a
        # half circle at a guessed radius.
        with self.assertRaises(PlannerError) as caught:
            parse("ارسم نص دائرة")
        message = str(caught.exception)
        self.assertIn("radius", message)
        self.assertIn("نص دائرة نصف قطر 20", message)

    def test_a_sized_semicircle_is_an_open_arc_and_says_so(self):
        parsed, notes = operations("ارسم نص دائرة نصف قطر 20 في (0,0)")
        self.assertEqual(parsed[0]["op"], "semicircle")
        self.assertEqual(parsed[0]["radius"], 20.0)
        self.assertFalse(parsed[0]["closed"])
        self.assertTrue(any("OPEN" in note for note in notes))

    def test_the_closed_words_close_it(self):
        for prompt in ("نص دائرة نصف قطر 20 في (0,0) مقفولة",
                       "نص دائرة نصف قطر 20 في (0,0) مغلقة",
                       "نص دائرة نصف قطر 20 في (0,0) بالقطر",
                       "semicircle r 20 at (0,0) closed"):
            with self.subTest(prompt=prompt):
                parsed, notes = operations(prompt)
                self.assertTrue(parsed[0]["closed"])
                self.assertFalse(any("OPEN" in note for note in notes))

    def test_the_open_word_keeps_it_open_without_an_assumption(self):
        parsed, notes = operations("نص دائرة نصف قطر 20 في (0,0) مفتوحة")
        self.assertFalse(parsed[0]["closed"])
        self.assertFalse(any("OPEN" in note for note in notes))

    def test_a_start_angle_rotates_the_half_circle(self):
        parsed, _ = operations("نص دائرة نصف قطر 20 في (0,0) من 180")
        self.assertEqual(parsed[0]["start_deg"], 180.0)


class FractionCircleTests(unittest.TestCase):
    def test_a_quarter_circle_is_a_ninety_degree_arc(self):
        parsed, _ = operations("ربع دائرة نصف قطر 20 في (0,0)")
        self.assertEqual(parsed[0]["op"], "arc")
        self.assertEqual((parsed[0]["start_deg"], parsed[0]["end_deg"]), (0.0, 90.0))

    def test_three_quarters_of_a_circle(self):
        parsed, _ = operations("ثلاثة أرباع دائرة نصف قطر 10")
        self.assertEqual(parsed[0]["end_deg"], 270.0)

    def test_a_quarter_circle_with_no_radius_is_refused(self):
        with self.assertRaises(PlannerError):
            parse("ربع دائرة")


class ArcWordingTests(unittest.TestCase):
    def test_an_arc_reads_both_angles(self):
        parsed, _ = operations("قوس نصف قطر 20 في (0,0) من 30 إلى 120")
        self.assertEqual((parsed[0]["start_deg"], parsed[0]["end_deg"]), (30.0, 120.0))
        self.assertEqual(parsed[0]["direction"], "ccw")

    def test_clockwise_wording(self):
        parsed, _ = operations("قوس نصف قطر 20 في (0,0) من 120 إلى 30 مع عقارب الساعة")
        self.assertEqual(parsed[0]["direction"], "cw")

    def test_an_arc_without_angles_is_refused(self):
        with self.assertRaises(PlannerError) as caught:
            parse("قوس نصف قطر 20 في (0,0)")
        self.assertIn("start and end angles", str(caught.exception))


class CompositeWordingTests(unittest.TestCase):
    def test_a_slot(self):
        parsed, _ = operations("فتحة طول 44 وعرض 14 في (45,50) بزاوية 15")
        self.assertEqual((parsed[0]["length"], parsed[0]["width"], parsed[0]["angle"]), (44.0, 14.0, 15.0))

    def test_a_bolt_circle_is_not_a_circle(self):
        parsed, _ = operations("دائرة براغي في (120,50) نصف قطر 24 عدد 6 قطر الفتحة 8")
        self.assertEqual(parsed[0]["op"], "bolt_circle")
        self.assertEqual((parsed[0]["count"], parsed[0]["hole_radius"]), (6, 4.0))

    def test_a_rounded_rectangle(self):
        parsed, _ = operations("مستطيل 160x100 في (0,0) بأركان دائرية نصف قطر 10")
        self.assertEqual(parsed[0]["op"], "rounded_rectangle")
        self.assertEqual(parsed[0]["radius"], 10.0)

    def test_a_dimension(self):
        parsed, _ = operations("بعد من (160,0) إلى (0,0) إزاحة 12")
        self.assertEqual(parsed[0]["op"], "dimension")
        self.assertEqual((parsed[0]["x1"], parsed[0]["offset"]), (160.0, 12.0))

    def test_a_plain_circle_is_still_a_circle(self):
        parsed, _ = operations("دائرة نصف قطر 25 في (50,50)")
        self.assertEqual(parsed[0]["op"], "circle")


class UnsupportedWordingTests(unittest.TestCase):
    def test_a_shape_this_version_does_not_draw_is_named(self):
        for prompt in ("ارسم قطع ناقص 120x80 في (0,0)", "spline through (0,0) (10,10)",
                       "اعمل مجسم ثلاثي الأبعاد", "تهشير المنطقة"):
            with self.subTest(prompt=prompt):
                with self.assertRaises(PlannerError) as caught:
                    parse(prompt)
                message = str(caught.exception)
                self.assertIn("not supported", message)
                self.assertIn("semicircle", message)  # the hint lists what is supported


if __name__ == "__main__":
    unittest.main()
