#!/usr/bin/env python3
"""Entry point for the Windows CAD station.

Drops a job request file in ``queue/`` (from the API machine or by hand), the worker draws it on
this machine and writes ``<name>.status.json`` next to it.

    python windows-worker/worker.py --queue windows-worker/queue --once
    python windows-worker/worker.py --queue windows-worker/queue
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cadai.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["worker", *sys.argv[1:]]))
