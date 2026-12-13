#!/usr/bin/env python3
"""Run one whole synthetic project offline: folder -> brief -> sections -> drawing.

The project in ``demo/synthetic-project`` is invented for this test. It carries
no company data, and nothing here touches the network.

    python demo/run_project.py                 # svg + dxf, rule-based planner
    python demo/run_project.py --planner ollama --model qwen2.5-coder:7b

Exit code 0 means every section was drawn and the artifact was written.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cadai.config import load_config  # noqa: E402
from cadai.intake import run_intake  # noqa: E402
from cadai.intake.brief import ProjectBrief  # noqa: E402
from cadai.netguard import install_guard  # noqa: E402
from cadai.project import ProjectRunner  # noqa: E402

PROJECT = ROOT / "demo" / "synthetic-project"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--planner", default="rule_based")
    parser.add_argument("--model", default="")
    parser.add_argument("--backend", default="dxf")
    parser.add_argument("--keep", default="", help="write the job here instead of a temp folder")
    args = parser.parse_args(argv)
    install_guard(allow_outbound=False)

    base = Path(args.keep) if args.keep else Path(tempfile.mkdtemp(prefix="cadai-project-"))
    config = load_config(None, overrides={
        "paths": {"jobs": str(base / "jobs"), "logs": str(base / "logs"), "storage": "memory://",
                  "rules": "", "symbols": [], "web": "", "seed": ""},
        "intake": {"roots": [{"label": "synthetic", "path": str(PROJECT), "content": "synthetic"}]},
    })
    manifest = run_intake([{"label": "synthetic", "path": str(PROJECT)}], out_dir=base / "intake")
    brief = ProjectBrief.from_dict(manifest["brief"])
    print(f"brief: {brief.title} | units {brief.units} | {len(brief.requirements)} requirements "
          f"| {len(brief.sections)} sections")
    for section in brief.sections:
        print(f"  - {section.id}: {section.title} ({len(section.requirement_ids)} traced facts)")

    runner = ProjectRunner(config)
    status = runner.submit(brief, backend=args.backend, planner_names=[args.planner],
                           learning_ids=["ezdxf", "svg2"])
    for section in status.get("sections", []):
        print(f"  [{section['status']:<10}] {section['id']} via {section['planner'] or '-':<12} "
              f"{section['op_count']} op(s) {section['error'][:60]}")
    print(f"state: {status['state']}  artifact: {(status.get('artifact') or {}).get('name')}")
    validation = status.get("validation") or {}
    print(f"validation ok: {validation.get('ok')}  not drawn: {validation.get('not_drawn')}")
    for warning in validation.get("warnings") or []:
        print(f"  warning: {warning}")
    job = base / "jobs" / status["job_id"]
    print(f"job folder: {job}")
    print(json.dumps({"state": status["state"], "job": str(job),
                      "preview": str(job / "preview.svg"),
                      "artifact": str(job / (status.get("artifact") or {}).get("name", ""))}, indent=2))
    ok = status["state"] in ("succeeded", "partial") and status.get("artifact") is not None
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
