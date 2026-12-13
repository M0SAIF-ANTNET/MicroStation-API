#!/usr/bin/env python3
"""Run every offline check in one go: compile, unit tests, demo evaluation, selftest, doctor."""
from __future__ import annotations

import compileall
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(name: str, command: list[str]) -> bool:
    print(f"\n=== {name}: {' '.join(command)}")
    completed = subprocess.run(command, cwd=ROOT)
    print(f"--- {name}: {'ok' if completed.returncode == 0 else 'FAILED'}")
    return completed.returncode == 0


def main() -> int:
    results = {
        "compile": compileall.compile_dir(str(ROOT / "cadai"), quiet=1),
        "unittest": run("unit tests", [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."]),
        "demo": run("demo evaluation", [sys.executable, "demo/evaluate.py"]),
        "selftest": run("selftest", [sys.executable, "-m", "cadai.cli", "selftest"]),
        "doctor": run("doctor", [sys.executable, "-m", "cadai.cli", "doctor"]),
    }
    print("\n=== summary")
    for name, ok in results.items():
        print(f"{name:10} {'ok' if ok else 'FAILED'}")
    print("\nNote: MicroStation V8i itself is not exercised here. See docs/testing.md.")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
