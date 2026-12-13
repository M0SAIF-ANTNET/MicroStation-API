"""MicroStation V8i readiness: what this build can do, and what needs your install.

The drawing engine already speaks V8i's side of the job: it copies the configured
blank seed, writes ``plan.dat`` and ``startup.txt``, launches ``ustation.exe``
with the imported VBA module, and accepts a result only when two receipts agree
with the plan (see ``cadai/backends/microstation_v8i.py``).

What it cannot do here is *run* it: V8i is a licensed Windows program, and the
machine this package is built on is Linux. So this module answers one question
honestly - what is configured, what is missing, and what stays unverified until
the engineer runs it on the machine that has V8i - instead of reporting a DGN
that was never written.

No DGN is ever claimed without a real run: the backend refuses to hand back
``result.dgn`` unless the draw and the read-back both match the plan.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping

BACKEND = "microstation_v8i"


def settings(config: Any) -> dict:
    block = {}
    if config is not None and hasattr(config, "get"):
        block = dict(config.get(f"backend.{BACKEND}", {}) or {})
    return {"exe": str(block.get("exe") or ""), "mvba": str(block.get("mvba") or ""),
            "seed": str(block.get("seed") or ""), "timeout": int(block.get("timeout") or 180)}


def status(config: Any) -> dict:
    values = settings(config)
    files = {name: (str(path) if path else "") for name, path in values.items() if name in ("exe", "mvba", "seed")}
    present = {name: bool(path) and Path(path).expanduser().exists() for name, path in files.items()}
    missing = [name for name, ok in present.items() if not ok]
    configured = not missing
    return {
        "backend": BACKEND,
        "configured": configured,
        "files": [{"field": name, "path": path, "exists": present[name]} for name, path in files.items()],
        "missing": missing,
        "platform": sys.platform,
        "can_run_here": sys.platform.startswith("win"),
        "dgn_supported": True,
        "dgn_written_by_this_build": False,
        "state": ("configured; the draw itself is unverified until it runs on your V8i machine"
                  if configured else "not configured"),
        "note": ("set backend.microstation_v8i.exe, .mvba and .seed in config/cadai.config.json. "
                 "The seed is never opened for writing: each job copies it to work.dgn first."),
    }


def probe(config: Any) -> dict:
    """The full honest picture: what works today and what needs the install."""
    report = status(config)
    report["works_today"] = [
        "the plan is written to plan.dat and startup.txt in the job folder",
        "the blank seed is copied to work.dgn; the seed itself is never written",
        "the launch command and the startup script are produced and checked",
        "the receipts protocol is exercised offline against a fake station",
    ]
    report["needs_v8i"] = [
        "running ustation.exe with the imported VBA module (needs a licensed Windows install)",
        "drawing and saving work.dgn",
        "the read-back pass that verifies the geometry",
    ]
    report["unverified_here"] = [
        "the real DGN bytes",
        "the VBA module's behaviour on your V8i build",
        "the read-back receipt matching a real file",
    ]
    if not report["can_run_here"]:
        report["state"] = report["state"] + f" (this build runs on {sys.platform}, not Windows)"
    return report
