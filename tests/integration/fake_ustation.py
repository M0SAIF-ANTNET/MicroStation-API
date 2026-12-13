#!/usr/bin/env python3
"""A fake MicroStation V8i station for offline tests.

It emulates only the receipts protocol our VBA module implements: parse
``plan.dat``, draw nothing, write ``status.txt`` (AUTO) or re-read the plan and
write ``verified.txt`` (VERIFY). It proves the Python side of the contract -
argument passing, the plan format, receipt checking, fail-closed behaviour -
and nothing about real V8i. Set FAKE_USTATION_FAIL to exercise failures:

    no-status   do not write status.txt
    no-save     do not touch work.dgn
    bad-count   report one element fewer
    bad-bbox    report a shifted bounding box
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

FAIL = os.environ.get("FAKE_USTATION_FAIL", "")


def main(argv: list[str]) -> int:
    script = next((arg[2:] for arg in argv if arg.startswith("-S")), None)
    dgn = next((arg for arg in argv if arg.lower().endswith(".dgn")), None)
    if not script or not dgn:
        print("fake station: missing -S script or design file", file=sys.stderr)
        return 2
    job = Path(dgn).parent
    startup = Path(script).read_text(encoding="ascii")
    line = next((row for row in startup.splitlines() if "DrawJob" in row), "")
    parts = line.split()
    if len(parts) < 2:
        print("fake station: startup script has no DrawJob command", file=sys.stderr)
        return 3
    token, mode = parts[-2], parts[-1]
    rows = (job / "plan.dat").read_text(encoding="utf-16").splitlines()
    header = rows[0].split(",")
    if header[0] != "CADAI1" or header[1] != token:
        print("fake station: plan header does not match the job token", file=sys.stderr)
        return 4
    count = int(header[2])
    body = rows[1:1 + count]
    if len(body) != count:
        print("fake station: plan row count mismatch", file=sys.stderr)
        return 5

    if mode == "AUTO":
        if FAIL == "no-status":
            return 0
        reported = count - 1 if FAIL == "bad-count" else count
        (job / "status.txt").write_text(f"OK,{token},{reported}\n", encoding="ascii")
        if FAIL != "no-save":
            with open(dgn, "ab") as stream:
                stream.write(b"FAKE-DRAW\n")
        return 0

    counts = {"lines": 0, "linestrings": 0, "circles": 0, "texts": 0}
    xs: list[float] = []
    ys: list[float] = []
    for row in body:
        head = row.split(",", 3)
        kind = head[0]
        if kind == "LINE":
            counts["lines"] += 1
            fields = row.split(",")
            xs += [float(fields[2]), float(fields[4])]
            ys += [float(fields[3]), float(fields[5])]
        elif kind == "CIRCLE":
            counts["circles"] += 1
            fields = row.split(",")
            cx, cy, radius = float(fields[2]), float(fields[3]), float(fields[4])
            xs += [cx - radius, cx + radius]
            ys += [cy - radius, cy + radius]
        elif kind == "POLY":
            counts["linestrings"] += 1
            numbers = head[3].split(",")
            points = int(head[2])
            for index in range(points):
                xs.append(float(numbers[2 * index]))
                ys.append(float(numbers[2 * index + 1]))
        elif kind == "TEXT":
            counts["texts"] += 1
            fields = row.split(",", 6)
            xs.append(float(fields[2]))
            ys.append(float(fields[3]))
    shift = 5.0 if FAIL == "bad-bbox" else 0.0
    box = f"{min(xs) + shift:.6f},{min(ys) + shift:.6f},{max(xs) + shift:.6f},{max(ys) + shift:.6f}"
    (job / "verified.txt").write_text(
        f"OK,{token},{counts['lines']},{counts['linestrings']},{counts['circles']},{counts['texts']},{box}\n",
        encoding="ascii",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
