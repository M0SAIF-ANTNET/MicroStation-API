import json
import re
import unittest

from cadai.planner.ollama import OllamaPlanner, schema_compat
from cadai.specification import (LAYER_RE, SCHEMA_LAYER_PATTERN, SCHEMA_SYMBOL_PATTERN, SYMBOL_RE, Spec, SpecError,
                                 schema, schema_patterns)


class SchemaCompatTests(unittest.TestCase):
    def test_every_schema_pattern_is_anchored(self):
        patterns = schema_patterns()
        # Every operation branch that carries a layer or a symbol name adds one.
        branches = schema()["properties"]["operations"]["items"]["anyOf"]
        self.assertGreaterEqual(len(patterns), len(branches))
        self.assertEqual(set(patterns), {SCHEMA_LAYER_PATTERN, SCHEMA_SYMBOL_PATTERN})
        for pattern in patterns:
            self.assertTrue(pattern.startswith("^"), pattern)
            self.assertTrue(pattern.endswith("$"), pattern)

    def test_no_wire_pattern_needs_a_backslash_escape(self):
        # A regex-to-grammar step refuses "\-" inside a character class and
        # answers HTTP 400 before the model runs. Keeping the hyphen last needs
        # no escape, so no wire pattern may carry a backslash at all.
        for pattern in schema_patterns():
            self.assertNotIn("\\", pattern, pattern)

    def test_the_wire_patterns_are_the_grammar_safe_form(self):
        self.assertEqual(SCHEMA_LAYER_PATTERN, r"^[A-Za-z0-9_. -]{1,32}$")
        self.assertEqual(SCHEMA_SYMBOL_PATTERN, r"^[A-Za-z0-9_-]{1,64}$")

    def test_the_plain_profile_carries_no_pattern(self):
        self.assertEqual(schema_patterns(profile="plain"), [])
        self.assertNotIn("pattern", json.dumps(schema("plain")))
        self.assertNotIn("$schema", json.dumps(schema("plain")))

    def test_the_wire_patterns_match_the_validation_rules(self):
        for pattern, rule in ((SCHEMA_LAYER_PATTERN, LAYER_RE), (SCHEMA_SYMBOL_PATTERN, SYMBOL_RE)):
            for sample in ("0", "A-1", "a b.c", "x" * 40, "a/b", "", "naïve", "line\nbreak"):
                with self.subTest(pattern=pattern, sample=sample):
                    self.assertEqual(bool(re.fullmatch(pattern, sample)), bool(rule.match(sample)))

    def test_a_layer_outside_the_rule_is_still_refused(self):
        with self.assertRaises(SpecError):
            Spec.from_dict({"operations": [{"op": "line", "x1": 0, "y1": 0, "x2": 1, "y2": 1, "layer": "bad/layer"}]})

    def test_schema_still_describes_the_operations(self):
        document = schema()
        kinds = [option["properties"]["op"]["const"] for option in document["properties"]["operations"]["items"]["anyOf"]]
        self.assertEqual(sorted(kinds), ["arc", "bolt_circle", "circle", "dimension", "line", "polyline",
                                         "rectangle", "rounded_rectangle", "semicircle", "slot", "symbol", "text"])

    def test_schema_compat_reports_ok(self):
        report = schema_compat()
        self.assertTrue(report["anchored"])
        self.assertEqual(report["unanchored"], [])

    def test_probe_without_a_model_checks_only_the_schema(self):
        report = OllamaPlanner(model="").probe()
        self.assertTrue(report["ok"])
        self.assertFalse(report["model_requested"])
        self.assertTrue(report["schema"]["anchored"])

    def test_probe_fails_closed_when_the_server_is_not_there(self):
        report = OllamaPlanner(host="127.0.0.1", port=11499, model="qwen2.5-coder:7b").probe(timeout=2)
        self.assertFalse(report["ok"])
        self.assertIn("did not answer", report.get("error", ""))


if __name__ == "__main__":
    unittest.main()
