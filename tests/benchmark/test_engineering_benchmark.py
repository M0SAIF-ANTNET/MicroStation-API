"""One multi-feature drawing, planned from words, drawn to SVG and DXF.

This is the benchmark the 0.4.0 work is measured by: a synthetic mounting plate
that needs a rounded outline, a closed half circle with its diameter, an open
arc, a slot, a bolt circle, a centre line, two dimensions and a label. It is
planned by the rule parser from the Arabic prompt and from the English one, and
both must produce the same drawing.

It also pins the honest failure: a feature this version does not draw is refused
with the shape named, and nothing is written.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cadai.backends.dxf_backend import build_dxf, count_entities
from cadai.backends.svg_backend import render_svg
from cadai.geometry import bbox, compile_spec, counts, digest
from cadai.knowledge import DEFAULT_RULES, apply_rules
from cadai.planner.base import PlannerError
from cadai.planner.rule_based import parse
from cadai.specification import Spec

ROOT = Path(__file__).resolve().parents[2]
BENCHMARK = ROOT / "demo" / "benchmark"
EXPECTED_OPERATIONS = {"rounded_rectangle": 1, "semicircle": 1, "arc": 1, "slot": 1,
                       "bolt_circle": 1, "line": 1, "dimension": 2, "text": 1}
EXPECTED_PRIMITIVES = {"line": 18, "arc": 8, "circle": 6, "text": 3}


def plate(name):
    prompt = (BENCHMARK / name).read_text(encoding="utf-8")
    raw, notes = parse(prompt, units="mm")
    spec = Spec.from_dict(raw)
    spec, report = apply_rules(spec, DEFAULT_RULES)
    assert report.ok, report.errors
    return spec, compile_spec(spec, library={}), notes


class PlateBenchmarkTests(unittest.TestCase):
    def test_every_feature_in_the_prompt_is_in_the_drawing(self):
        spec, primitives, notes = plate("plate-ara.txt")
        self.assertEqual(spec.kinds(), EXPECTED_OPERATIONS)
        self.assertEqual(counts(primitives), EXPECTED_PRIMITIVES)
        self.assertTrue(notes)  # the assumptions it made are stated, not hidden

    def test_the_two_languages_produce_the_same_drawing(self):
        arabic = plate("plate-ara.txt")
        english = plate("plate-en.txt")
        self.assertEqual(digest(arabic[1]), digest(english[1]))

    def test_the_features_land_where_the_prompt_put_them(self):
        _, primitives, _ = plate("plate-ara.txt")
        boss = [prim for prim in primitives if prim["kind"] == "arc" and prim["radius"] == 25.0][0]
        self.assertEqual((boss["cx"], boss["cy"], boss["start_deg"], boss["end_deg"]), (80.0, 100.0, 0.0, 180.0))
        boss_box = bbox([boss])
        self.assertEqual(boss_box, (55.0, 100.0, 105.0, 125.0))  # a half disc above the top edge
        notch = [prim for prim in primitives if prim["kind"] == "arc" and prim["radius"] == 18.0][0]
        self.assertEqual(bbox([notch]), (62.0, 0.0, 98.0, 18.0))
        holes = [prim for prim in primitives if prim["kind"] == "circle"]
        self.assertEqual(len(holes), 6)
        self.assertTrue(all(abs(prim["cx"] - 120.0) < 25 and abs(prim["cy"] - 50.0) < 25 for prim in holes))
        self.assertTrue(all(prim["radius"] == 4.0 for prim in holes))

    def test_the_preview_and_the_dxf_carry_the_same_entities(self):
        _, primitives, _ = plate("plate-ara.txt")
        svg = render_svg(primitives, title="plate", units="mm")
        dxf = build_dxf(primitives)
        paths = len([line for line in svg.splitlines() if line.startswith("<path ")])
        lines = len([line for line in svg.splitlines() if line.startswith("<line ")])
        circles = len([line for line in svg.splitlines() if line.startswith("<circle ")])
        texts = len([line for line in svg.splitlines() if line.startswith("<text ")])
        entities = count_entities(dxf)
        self.assertEqual((paths, lines, circles, texts), (8, 18, 6, 3))
        self.assertEqual(entities.get("ARC"), paths)
        self.assertEqual(entities.get("LINE"), lines)
        self.assertEqual(entities.get("CIRCLE"), circles)
        self.assertEqual(entities.get("TEXT"), texts)

    def test_a_feature_this_version_cannot_draw_is_refused(self):
        with self.assertRaises(PlannerError) as caught:
            parse((BENCHMARK / "unsupported-ara.txt").read_text(encoding="utf-8"), units="mm")
        self.assertIn("ellipse", str(caught.exception))


class BenchmarkScriptTests(unittest.TestCase):
    def test_the_script_draws_both_prompts_and_writes_the_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, str(ROOT / "demo" / "run_benchmark.py"), "--out", tmp],
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stderr[-800:])
            for name in ("plate-ara", "plate-en"):
                self.assertTrue((Path(tmp) / name / "preview.svg").is_file())
                self.assertTrue((Path(tmp) / name / "result.dxf").is_file())

    def test_the_script_refuses_the_unsupported_prompt_with_exit_code_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, str(ROOT / "demo" / "run_benchmark.py"),
                                     "--prompt", str(BENCHMARK / "unsupported-ara.txt"), "--out", tmp],
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(result.returncode, 2, result.stdout[-500:])
            self.assertIn("refused", result.stdout)
            self.assertFalse(list(Path(tmp).glob("*/preview.svg")))


if __name__ == "__main__":
    unittest.main()
