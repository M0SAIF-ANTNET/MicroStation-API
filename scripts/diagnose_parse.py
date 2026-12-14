"""Why does each item of a request fall through to the model?

    python3 scripts/diagnose_parse.py prompt.txt
    python3 scripts/diagnose_parse.py --battery

For every numbered item it prints what the requirement reader found, what text it
could not account for, and the exact reason the item is or is not drawable. No
model is called and nothing is drawn.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from cadai.auto import drawable_ops, item_need, items_of  # noqa: E402
from cadai.requirements import _parse_item, split_items  # noqa: E402


def diagnose(prompt: str) -> list[dict]:
    rows: list[dict] = []
    so_far: list = []
    for item in split_items(prompt):
        found = _parse_item(item["index"], item["text"], so_far)
        so_far.extend(found)
        ops, why = drawable_ops(item["text"], item["index"])
        rows.append({
            "item": item["index"],
            "text": item["text"][:110],
            "kinds": [req.kind for req in found],
            "unparsed": [req.params.get("remaining", "") for req in found if req.kind == "unparsed"],
            "drawable": bool(ops),
            "ops": len(ops),
            "why": why,
            "need_mm2": round(item_need(item["text"])),
        })
    return rows


BATTERY = [
    # Coordinate forms that must never reach a model.
    "rectangle at (10,20) size 100x50",
    "rectangle 100x50 at (10,20)",
    "rectangle at 10,20 size 100x50",
    "rectangle at (10, 20), 100 x 50 mm",
    "line from (10,20) to (100,120)",
    "line from 10,20 to 100,120",
    "line (10,20) - (100,120)",
    "circle r 25 at (100,100)",
    "circle radius 25 at (100,100)",
    "circle at (100,100) r 25",
    "text \"TANK\" height 5 at (10,20)",
    "\"TANK\" height 5 at (10,20)",
    "title \"PUMP ROOM\" height 8 at (10,20)",
    "dimension from (0,0) to (200,0)",
    "dimension line from (0,4) to (841,4) with text \"841\" height 5 at (400,12)",
    "north arrow: line from (800,520) to (800,560) and text \"N\" height 6 at (797,568)",
    "notes: \"NOTES:\" height 6 at (20,150), \"1. ALL DIMENSIONS IN mm\" height 4 at (20,138)",
    "unit card: rectangle 80x40 at (700,520) with text \"UNIT: mm\" height 5 at (705,545)",
    "3 circles r 10 at (20,30), (50,60), (80,90)",
    # Arabic, the way he writes coordinates in his own prompts.
    "مستطيل 100x50 عند (10,20)",
    "خط من (10,20) إلى (100,120)",
    "دائرة نصف قطرها 25 عند (100,100)",
    "نص \"TANK\" ارتفاع 5 عند (10,20)",
    # Prose that should go to the model.
    "a schematic of the pump house with two pumps and a header",
    "draw a plan view of the room with a door on the south wall",
]


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--battery":
        for line in BATTERY:
            rows = diagnose("Sheet, all mm:\n1) " + line + "\n")
            row = rows[0]
            mark = "OK  " if row["drawable"] else "MISS"
            print(f"{mark} {line}")
            print(f"     kinds={row['kinds']} unparsed={row['unparsed']} why={row['why'][:90]}")
        return 0
    if len(sys.argv) > 1:
        prompt = Path(sys.argv[1]).read_text(encoding="utf-8")
    else:
        prompt = sys.stdin.read()
    rows = diagnose(prompt)
    drawable = sum(1 for row in rows if row["drawable"])
    for row in rows:
        mark = "OK  " if row["drawable"] else "MISS"
        print(f"{mark} #{row['item']:<3} ops={row['ops']:<2} need={row['need_mm2']:>7} kinds={','.join(row['kinds'])}")
        print(f"     {row['text']}")
        if not row["drawable"]:
            print(f"     why: {row['why']}")
        if row["unparsed"]:
            print(f"     left over: {' '.join(row['unparsed'])[:200]}")
    print(f"\n{drawable} of {len(rows)} item(s) drawable from their own numbers, "
          f"{len(rows) - drawable} would go to a model")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
