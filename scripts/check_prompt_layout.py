"""Audit an enumerated prompt for coordinate collisions before anyone draws it.

The substation request put an 841 mm dimension line across the title block and
nobody noticed until it was on the sheet. This script reads the same numbered
prompt the composer will read, takes the operations the requirement executor
would draw, and reports every place two authored coordinates fight:

* text over text,
* text over a line or a rectangle edge,
* a line running through the inside of a rectangle it does not belong to,
* text that spills outside the box it sits in,
* anything inside the title block or the bottom dimension band,
* anything outside the sheet.

Text is measured the way the SVG backend draws it: monospace, advance 0.6 of the
font height, baseline at (x, y). Nothing here is a rendering test; the render is
inspected separately.

    python3 scripts/check_prompt_layout.py tests/fixtures/composting-line-numbered-ar.txt
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from cadai.planner.base import PlanRequest  # noqa: E402
from cadai.planner.direct import direct_raw  # noqa: E402

ADVANCE = 0.6      # monospace advance per unit of font height
ASCENT = 0.80      # baseline to top of the tallest glyph
DESCENT = 0.20     # baseline to the bottom of a descender
SHEET = (0.0, 0.0, 841.0, 594.0)
TITLE_BLOCK = (575.0, 10.0, 825.0, 70.0)
BOTTOM_BAND_Y = 12.0


def text_box(op):
    h = float(op.get("height") or 3.0)
    width = ADVANCE * h * len(str(op["value"]))
    x, y = float(op["x"]), float(op["y"])
    return (x, y - ASCENT * h, x + width, y + DESCENT * h)


def rect_box(op):
    x, y = float(op["x"]), float(op["y"])
    return (x, y, x + float(op["width"]), y + float(op["height"]))


def edges(box):
    x0, y0, x1, y1 = box
    return [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))]


def boxes_meet(a, b, pad=0.0):
    return not (a[2] + pad <= b[0] or b[2] + pad <= a[0] or a[3] + pad <= b[1] or b[3] + pad <= a[1])


def point_in_box(p, box, pad=0.0):
    return box[0] + pad < p[0] < box[2] - pad and box[1] + pad < p[1] < box[3] - pad


def segment_hits_box(a, b, box, *, samples=240, pad=0.02, skip_ends=0.02):
    """True when the open middle of segment a-b runs through the box's inside."""
    length = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
    if length <= 0:
        return False
    for index in range(1, samples):
        t = index / samples
        p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        if ((p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2) ** 0.5 < skip_ends:
            continue
        if ((p[0] - b[0]) ** 2 + (p[1] - b[1]) ** 2) ** 0.5 < skip_ends:
            continue
        if point_in_box(p, box, pad):
            return True
    return False


def segment_hits_box_area(a, b, box, *, samples=240, pad=0.0):
    """True when any part of segment a-b (endpoints included) is inside the box."""
    for index in range(samples + 1):
        t = index / samples
        p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        if point_in_box(p, box, pad):
            return True
    return False


def distance_to_box(p, box):
    dx = max(box[0] - p[0], 0.0, p[0] - box[2])
    dy = max(box[1] - p[1], 0.0, p[1] - box[3])
    return (dx * dx + dy * dy) ** 0.5


def distance_to_segment(p, a, b):
    ax, ay = a
    bx, by = b
    vx, vy = bx - ax, by - ay
    length2 = vx * vx + vy * vy
    if length2 == 0:
        return ((p[0] - ax) ** 2 + (p[1] - ay) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((p[0] - ax) * vx + (p[1] - ay) * vy) / length2))
    return ((p[0] - (ax + vx * t)) ** 2 + (p[1] - (ay + vy * t)) ** 2) ** 0.5


def audit(prompt: str):
    raw, note = direct_raw(PlanRequest(prompt=prompt, units="mm"))
    if raw is None:
        return None, [f"the requirement executor refused the prompt: {note}"]
    ops = raw["operations"]
    texts = [op for op in ops if op["op"] == "text"]
    rects = [op for op in ops if op["op"] == "rectangle"]
    lines = [op for op in ops if op["op"] == "line"]

    problems: list[str] = []
    clearances: list[tuple[float, str]] = []

    # text against text
    for i, one in enumerate(texts):
        for other in texts[i + 1:]:
            if boxes_meet(text_box(one), text_box(other), pad=0.8):
                problems.append(f'text "{one["value"]}" at ({one["x"]:g},{one["y"]:g}) overlaps '
                                f'text "{other["value"]}" at ({other["x"]:g},{other["y"]:g})')

    # text against every line and rectangle edge
    segments = []
    for line in lines:
        segments.append(((line["x1"], line["y1"]), (line["x2"], line["y2"]), f'line ({line["x1"]:g},{line["y1"]:g})-({line["x2"]:g},{line["y2"]:g})'))
    for rect in rects:
        for a, b in edges(rect_box(rect)):
            segments.append((a, b, f'rectangle edge ({rect["x"]:g},{rect["y"]:g}) {rect["width"]:g}x{rect["height"]:g}'))

    for text in texts:
        box = text_box(text)
        for a, b, name in segments:
            if segment_hits_box_area(a, b, box, pad=0.2):
                problems.append(f'text "{text["value"]}" at ({text["x"]:g},{text["y"]:g}) is crossed by {name}')
        nearest = min((distance_to_segment((text["x"], text["y"]), a, b), name) for a, b, name in segments)
        clearances.append((nearest[0], f'text "{text["value"]}" to {nearest[1]}'))

    # text must sit inside the rectangle it labels
    for text in texts:
        box = text_box(text)
        centre = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        for rect in rects:
            outer = rect_box(rect)
            if point_in_box(centre, outer):
                if not (box[0] >= outer[0] + 2 and box[2] <= outer[2] - 2
                        and box[1] >= outer[1] + 2 and box[3] <= outer[3] - 2):
                    problems.append(f'text "{text["value"]}" at ({text["x"]:g},{text["y"]:g}) spills outside '
                                    f'its box ({rect["x"]:g},{rect["y"]:g}) {rect["width"]:g}x{rect["height"]:g}')

    # a line must not cut through a rectangle it does not belong to
    for line in lines:
        a = (line["x1"], line["y1"])
        b = (line["x2"], line["y2"])
        for rect in rects:
            box = rect_box(rect)
            if segment_hits_box(a, b, box):
                on_edge = any(distance_to_segment(p, *edge) < 0.05 for p in (a, b) for edge in edges(box))
                inside = any(point_in_box(p, box, 0.05) for p in (a, b))
                if not (on_edge or inside):
                    problems.append(f'line ({line["x1"]:g},{line["y1"]:g})-({line["x2"]:g},{line["y2"]:g}) '
                                    f'runs through box ({rect["x"]:g},{rect["y"]:g}) '
                                    f'{rect["width"]:g}x{rect["height"]:g}')

    # title block and the bottom dimension band stay clear
    for text in texts:
        box = text_box(text)
        if boxes_meet(box, TITLE_BLOCK, pad=-0.5):
            inside_block = (box[0] >= TITLE_BLOCK[0] + 2 and box[2] <= TITLE_BLOCK[2] - 2
                            and box[1] >= TITLE_BLOCK[1] + 2 and box[3] <= TITLE_BLOCK[3] - 2)
            if not inside_block:
                problems.append(f'text "{text["value"]}" at ({text["x"]:g},{text["y"]:g}) touches the title block')
        if box[1] < BOTTOM_BAND_Y and str(text["value"]) not in ("841",):
            problems.append(f'text "{text["value"]}" at ({text["x"]:g},{text["y"]:g}) is inside the bottom dimension band')
    for line in lines:
        a = (line["x1"], line["y1"])
        b = (line["x2"], line["y2"])
        if max(a[1], b[1]) < BOTTOM_BAND_Y and not (a[1] == b[1] == 4.0):
            problems.append(f'line ({line["x1"]:g},{line["y1"]:g})-({line["x2"]:g},{line["y2"]:g}) '
                            f'is inside the bottom dimension band')
        if segment_hits_box(a, b, TITLE_BLOCK, pad=0.5) and not (
                (a[1] == b[1] and abs(a[1] - TITLE_BLOCK[1]) < 0.05) or (a[0] == b[0] and abs(a[0] - TITLE_BLOCK[0]) < 0.05)):
            # the title block's own outline is a rectangle, not a line; any line inside it is foreign
            problems.append(f'line ({line["x1"]:g},{line["y1"]:g})-({line["x2"]:g},{line["y2"]:g}) crosses the title block')

    # sheet containment
    for text in texts:
        box = text_box(text)
        if box[0] < SHEET[0] or box[1] < SHEET[1] or box[2] > SHEET[2] or box[3] > SHEET[3]:
            problems.append(f'text "{text["value"]}" at ({text["x"]:g},{text["y"]:g}) leaves the sheet')
    for rect in rects:
        box = rect_box(rect)
        if box[0] < SHEET[0] or box[1] < SHEET[1] or box[2] > SHEET[2] or box[3] > SHEET[3]:
            problems.append(f'rectangle ({rect["x"]:g},{rect["y"]:g}) leaves the sheet')
    for line in lines:
        for x, y in ((line["x1"], line["y1"]), (line["x2"], line["y2"])):
            if not (SHEET[0] <= x <= SHEET[2] and SHEET[1] <= y <= SHEET[3]):
                problems.append(f'line endpoint ({x:g},{y:g}) leaves the sheet')

    counts = {"text": len(texts), "rectangle": len(rects), "line": len(lines), "operations": len(ops)}
    return (counts, clearances, note), problems


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else REPO / "tests" / "fixtures" / "composting-line-numbered-ar.txt"
    prompt = path.read_text(encoding="utf-8").strip()
    result, problems = audit(prompt)
    if result is None:
        for problem in problems:
            print("REFUSED:", problem)
        return 1
    counts, clearances, note = result
    print(f"{note}; {counts}")
    clearances.sort()
    for distance, label in clearances[:6]:
        print(f"  tightest: {distance:.1f} mm  {label}")
    if problems:
        print(f"\n{len(problems)} problem(s):")
        for problem in problems:
            print("  -", problem)
        return 1
    print("no coordinate collisions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
