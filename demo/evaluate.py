#!/usr/bin/env python3
"""Evaluate the offline pipeline on example prompts.

This is an evaluation harness, not training. The first version deliberately uses
retrieval (similar approved drawings are shown to the planner as context) instead
of fine-tuning a model: nothing leaves the machine, no GPU is needed, and an
engineer can see which past drawing influenced a result.

    python demo/evaluate.py                       # rule-based planner, no model
    python demo/evaluate.py --store fixtures      # also show retrieval context
    python demo/evaluate.py --planner ollama --model qwen2.5-coder:7b

Exit code 0 means every case matched its expectation.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cadai.geometry import bbox  # noqa: E402
from cadai.knowledge import DEFAULT_RULES, load_rules  # noqa: E402
from cadai.netguard import OfflineViolation, install_guard  # noqa: E402
from cadai.planner import PlannerError, PlannerPipeline, build_planner  # noqa: E402
from cadai.retrieval import index_fixtures, open_store  # noqa: E402

FIXTURES = ROOT / "backend" / "retrieval" / "fixtures" / "historical_projects"


def compare(case: dict, plan, error: str | None) -> tuple[bool, list[str]]:
    expect = case.get("expect", {})
    notes: list[str] = []
    if expect.get("must_fail"):
        if error:
            return True, [f"refused as expected: {error[:120]}"]
        return False, ["the pipeline drew something instead of refusing"]
    if error:
        return False, [f"failed: {error}"]
    ok = True
    if "kinds" in expect:
        actual = plan.spec.kinds()
        if actual != expect["kinds"]:
            ok = False
            notes.append(f"operations {actual} != {expect['kinds']}")
    if "units" in expect and plan.spec.units != expect["units"]:
        ok = False
        notes.append(f"units {plan.spec.units} != {expect['units']}")
    if "bbox" in expect:
        got = bbox(plan.primitives)
        if got is None:
            ok = False
            notes.append("no geometry")
        else:
            rounded = [round(value, 6) for value in got]
            if any(abs(a - b) > 1e-6 for a, b in zip(rounded, expect["bbox"])):
                ok = False
                notes.append(f"bbox {rounded} != {expect['bbox']}")
    if not notes:
        notes.append("matched")
    return ok, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompts", default=str(Path(__file__).parent / "example_prompts.json"))
    parser.add_argument("--planner", default="rule_based")
    parser.add_argument("--model", default="")
    parser.add_argument("--store", default="none", help="none, fixtures, or a store URL")
    parser.add_argument("--rules", default=str(ROOT / "backend/engineering-knowledge/rules/default_rules.json"))
    parser.add_argument("--out", default=str(Path(__file__).parent / "results"))
    parser.add_argument("--allow-network", action="store_true", help="only for a local model on this machine")
    args = parser.parse_args(argv)

    install_guard(allow_outbound=args.allow_network)

    rules = load_rules(args.rules if Path(args.rules).exists() else None) if args.rules else DEFAULT_RULES
    store = None
    if args.store == "fixtures":
        store = open_store("memory://")
        index_fixtures(FIXTURES, store)
    elif args.store not in ("none", ""):
        store = open_store(args.store)

    planner = build_planner(args.planner)
    if args.model and hasattr(planner, "model"):
        planner.model = args.model
    pipeline = PlannerPipeline(planner, rules=rules, store=store, max_attempts=2, retrieval_results=2)

    cases = json.loads(Path(args.prompts).read_text(encoding="utf-8"))
    rows = []
    failures = 0
    for case in cases:
        error = None
        plan = None
        try:
            plan = pipeline.plan(case["prompt"], units=case.get("units", "unitless"))
        except (PlannerError, OfflineViolation) as exc:
            error = str(exc)
        ok, notes = compare(case, plan, error)
        failures += 0 if ok else 1
        rows.append({
            "id": case["id"],
            "prompt": case["prompt"],
            "units": case.get("units", "unitless"),
            "ok": ok,
            "notes": notes,
            "attempts": getattr(plan, "attempts", None),
            "context_used": [item.get("id") for item in (plan.context if plan else [])],
            "operations": plan.spec.kinds() if plan else None,
        })
        status = "PASS" if ok else "FAIL"
        print(f"{status}  {case['id']:<22} {case['prompt'][:60]:<60} {'; '.join(notes)[:90]}")

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "planner": planner.name,
        "model": getattr(planner, "model", "") or None,
        "retrieval": store.stats() if store else {"adapter": "none"},
        "note": "offline evaluation with retrieval context; no model training or fine-tuning is performed",
        "passed": len(rows) - failures,
        "failed": failures,
        "cases": rows,
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "latest.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [f"# Demo evaluation ({summary['generated_at']})", "",
             f"Planner: `{summary['planner']}`  |  model: `{summary['model'] or 'none'}`  |  "
             f"retrieval: `{summary['retrieval'].get('adapter')}`", "",
             "| case | prompt | result | notes |", "|---|---|---|---|"]
    for row in rows:
        lines.append(f"| {row['id']} | `{row['prompt'][:50]}` | {'pass' if row['ok'] else 'fail'} | {'; '.join(row['notes'])[:100]} |")
    (out / "latest.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n{summary['passed']}/{len(rows)} cases passed. Wrote {out / 'latest.json'}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
