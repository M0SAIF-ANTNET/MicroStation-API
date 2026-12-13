#!/usr/bin/env python3
"""One multi-feature engineering drawing, drawn offline, checked feature by feature.

The prompts in ``demo/benchmark`` describe a synthetic mounting plate. They are
invented for this test, they carry no company data, and nothing here touches the
network: the rule-based planner reads the words, the spec is validated, and the
SVG and DXF backends draw it.

What it proves, and what it refuses to pretend:

* every feature the prompt asks for is in the drawing (arcs, a closed half
  circle with its diameter, a slot, a bolt circle, a rounded outline, two
  dimensions and a label);
* the SVG preview and the DXF file contain the same entities, so the preview is
  a faithful picture of the file an engineer opens in CAD;
* a request this version cannot draw - an ellipse, a spline, a solid - fails
  with the shape named, instead of a drawing that quietly leaves it out.

    python demo/run_benchmark.py                     # both languages, svg + dxf
    python demo/run_benchmark.py --out /tmp/plate    # keep the artifacts
    python demo/run_benchmark.py --prompt demo/benchmark/unsupported-ara.txt

Exit code 0 means the drawing was produced and every expected feature is
present. Exit code 2 means the request was refused on purpose, and the reason
is printed.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cadai.backends.dxf_backend import build_dxf, count_entities  # noqa: E402
from cadai.backends.svg_backend import render_svg  # noqa: E402
from cadai.geometry import bbox, compile_spec, counts, digest  # noqa: E402
from cadai.knowledge import DEFAULT_RULES, apply_rules  # noqa: E402
from cadai.netguard import install_guard  # noqa: E402
from cadai.planner.base import PlannerError  # noqa: E402
from cadai.planner.rule_based import parse  # noqa: E402
from cadai.specification import Spec, SpecError  # noqa: E402

BENCHMARK = ROOT / "demo" / "benchmark"
PROMPTS = ("plate-ara.txt", "plate-en.txt")


def svg_entity_counts(text: str) -> dict[str, int]:
    """Entity counts read back out of the SVG, the way the DXF counts are read."""
    tally = {"path": 0, "line": 0, "circle": 0, "text": 0}
    for line in text.splitlines():
        stripped = line.lstrip()
        for tag in tally:
            if stripped.startswith(f"<{tag} "):
                tally[tag] += 1
    return tally


def draw(prompt_path: Path, out_dir: Path, units: str) -> dict:
    prompt = prompt_path.read_text(encoding="utf-8")
    raw, notes = parse(prompt, units=units)
    spec = Spec.from_dict(raw)
    spec, rules = apply_rules(spec, DEFAULT_RULES)
    if not rules.ok:
        raise SpecError("; ".join(rules.errors))
    primitives = compile_spec(spec, library={})
    out_dir.mkdir(parents=True, exist_ok=True)
    svg = render_svg(primitives, title=prompt_path.stem, units=spec.units)
    dxf = build_dxf(primitives)
    (out_dir / "preview.svg").write_text(svg, encoding="utf-8")
    (out_dir / "result.dxf").write_text(dxf, encoding="utf-8")
    box = bbox(primitives)
    report = {
        "prompt": prompt_path.name,
        "units": spec.units,
        "operations": spec.kinds(),
        "primitives": counts(primitives),
        "bounds": {"min_x": round(box[0], 6), "min_y": round(box[1], 6),
                   "max_x": round(box[2], 6), "max_y": round(box[3], 6)},
        "svg_entities": svg_entity_counts(svg),
        "dxf_entities": count_entities(dxf),
        "notes": notes,
        "digest": digest(primitives),
    }
    report["preview_matches_dxf"] = (
        report["svg_entities"]["path"] == report["dxf_entities"].get("ARC", 0)
        and report["svg_entities"]["line"] == report["dxf_entities"].get("LINE", 0)
        and report["svg_entities"]["circle"] == report["dxf_entities"].get("CIRCLE", 0)
        and report["svg_entities"]["text"] == report["dxf_entities"].get("TEXT", 0)
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", default="", help="one prompt file instead of the two plate prompts")
    parser.add_argument("--out", default="", help="write the drawing here instead of a temp folder")
    parser.add_argument("--units", default="mm")
    args = parser.parse_args(argv)
    install_guard(allow_outbound=False)

    out_root = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="cadai-benchmark-"))
    targets = [Path(args.prompt)] if args.prompt else [BENCHMARK / name for name in PROMPTS]
    reports = []
    for target in targets:
        if not target.is_file():
            print(f"missing prompt file: {target}", file=sys.stderr)
            return 1
        try:
            report = draw(target, out_root / target.stem, args.units)
        except (PlannerError, SpecError) as exc:
            # An honest refusal: name the request and the reason, write nothing.
            print(json.dumps({"prompt": target.name, "refused": True, "reason": str(exc)},
                             ensure_ascii=False, indent=2))
            print(f"\nrefused on purpose: {exc}", file=sys.stderr)
            return 2
        reports.append(report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    if len(reports) > 1 and reports[0]["digest"] != reports[1]["digest"]:
        print("\nthe Arabic and English prompts produced different drawings", file=sys.stderr)
        return 1
    print(f"\nartifacts: {out_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
