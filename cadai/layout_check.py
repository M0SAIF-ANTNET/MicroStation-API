"""Is this plan a drawing, or a pile of lines on top of each other?

A local model asked to lay out a sheet it was never given coordinates for returns
a legal spec: valid operations, plausible numbers, and every element drawn along
the same band with all the labels on top of each other. Schema validation cannot
see that, so the job reported success and showed it.

Two checks catch that shape of failure, and both are about the drawing rather
than the request:

* labels drawn on top of each other, which no readable sheet has;
* the whole drawing squeezed into a thin band, which means the elements were
  never placed in two dimensions.

A plan that fails either is fed back to the planner like any other validation
error, and only the second failure ends the run. Nothing here looks at what the
request meant: a dense drawing is not a wrong drawing.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

ADVANCE = 0.6        # monospace advance per unit of text height
ASCENT = 0.80        # baseline to the top of the tallest glyph
DESCENT = 0.20       # baseline to the bottom of a descender
PILE_SHARE = 0.4     # share of the smaller label's box that counts as a pile-up
BAND_SHARE = 0.10    # height/width below which a drawing is one line, not a layout
MIN_OPS = 8


def text_box(op: Mapping[str, Any]) -> tuple[float, float, float, float]:
    height = float(op.get("height") or 3.0)
    width = ADVANCE * height * len(str(op.get("value") or ""))
    x, y = float(op.get("x") or 0.0), float(op.get("y") or 0.0)
    return (x, y - ASCENT * height, x + width, y + DESCENT * height)


def _area(box: Sequence[float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _overlap(a: Sequence[float], b: Sequence[float]) -> float:
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    return width * height


def piled_labels(operations: Sequence[Mapping[str, Any]]) -> list[str]:
    """Label pairs drawn over each other, worst first, as readable sentences."""
    texts = [op for op in operations if op.get("op") == "text"]
    rows: list[tuple[float, str]] = []
    for index, one in enumerate(texts):
        box = text_box(one)
        for other in texts[index + 1:]:
            hit = _overlap(box, text_box(other))
            smaller = min(_area(box), _area(text_box(other))) or 1.0
            share = hit / smaller
            if share >= PILE_SHARE:
                rows.append((share, f'"{one.get("value")}" at ({float(one.get("x")):g},{float(one.get("y")):g}) '
                                    f'over "{other.get("value")}" at ({float(other.get("x")):g},{float(other.get("y")):g})'))
    rows.sort(reverse=True)
    return [row[1] for row in rows]


def collapsed(operations: Sequence[Mapping[str, Any]]) -> str:
    """The band the whole drawing sits in, when that band is one line thick."""
    points: list[tuple[float, float]] = []
    for op in operations:
        kind = op.get("op")
        if kind == "line":
            points += [(float(op["x1"]), float(op["y1"])), (float(op["x2"]), float(op["y2"]))]
        elif kind == "rectangle":
            x, y = float(op["x"]), float(op["y"])
            points += [(x, y), (x + float(op["width"]), y + float(op["height"]))]
        elif kind == "circle":
            cx, cy, r = float(op["cx"]), float(op["cy"]), float(op["radius"])
            points += [(cx - r, cy - r), (cx + r, cy + r)]
        elif kind == "text":
            box = text_box(op)
            points += [(box[0], box[1]), (box[2], box[3])]
    if len(points) < MIN_OPS:
        return ""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    width, height = max(xs) - min(xs), max(ys) - min(ys)
    if width <= 0:
        return ""
    if height < BAND_SHARE * width:
        return (f"the whole drawing is {height:.0f} mm tall across {width:.0f} mm, so every element sits "
                "on one line instead of being laid out on the sheet")
    return ""


def problems(operations: Sequence[Mapping[str, Any]]) -> list[str]:
    """What makes this plan unreadable as a drawing, in the order to fix it."""
    out: list[str] = []
    pile = piled_labels(operations)
    if pile:
        out.append(f"{len(pile)} label(s) are drawn on top of each other, first: {pile[0]}")
    band = collapsed(operations)
    if band:
        out.append(band)
    return out
