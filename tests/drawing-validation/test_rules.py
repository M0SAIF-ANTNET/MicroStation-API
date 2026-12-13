import json
import tempfile
import unittest
from pathlib import Path

from cadai.knowledge import DEFAULT_RULES, apply_rules, load_rules
from cadai.specification import Spec


def spec(**extra):
    data = {"units": "mm", "operations": [
        {"op": "rectangle", "x": 0, "y": 0, "width": 100, "height": 60},
        {"op": "text", "x": 5, "y": 70, "value": "PLAN"},
    ]}
    data.update(extra)
    return Spec.from_dict(data)


class RuleTests(unittest.TestCase):
    def test_layers_and_text_height_are_filled(self):
        adjusted, report = apply_rules(spec(), DEFAULT_RULES)
        self.assertTrue(report.ok)
        self.assertEqual(adjusted.operations[0]["layer"], "0")
        self.assertEqual(adjusted.operations[1]["layer"], "ANNOTATION")
        self.assertGreaterEqual(adjusted.operations[1]["height"], 2.0)

    def test_units_allowlist_blocks(self):
        rules = dict(DEFAULT_RULES, units_allowed=["m"])
        _, report = apply_rules(spec(), rules)
        self.assertFalse(report.ok)
        self.assertIn("units", report.errors[0])

    def test_small_text_is_raised_with_a_warning(self):
        adjusted, report = apply_rules(spec(operations=[
            {"op": "text", "x": 0, "y": 0, "value": "A", "height": 0.5}]), DEFAULT_RULES)
        self.assertTrue(report.ok)
        self.assertTrue(report.warnings)
        self.assertEqual(adjusted.operations[0]["height"], 2.0)

    def test_sheet_overflow_warns(self):
        _, report = apply_rules(spec(sheet={"width": 50, "height": 50, "margin": 5}), DEFAULT_RULES)
        self.assertTrue(report.ok)
        self.assertTrue(any("does not fit" in warning for warning in report.warnings))

    def test_rule_file_rejects_unknown_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rules.json"
            path.write_text(json.dumps({"unknown_rule": 1}), encoding="utf-8")
            with self.assertRaises(Exception):
                load_rules(path)


if __name__ == "__main__":
    unittest.main()
