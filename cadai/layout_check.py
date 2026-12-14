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

import math
import re
from typing import Any, Mapping, Sequence

ADVANCE = 0.6        # monospace advance per unit of text height
ASCENT = 0.80        # baseline to the top of the tallest glyph
DESCENT = 0.20       # baseline to the bottom of a descender
PILE_SHARE = 0.4     # share of the smaller label's box that counts as a pile-up
BAND_SHARE = 0.10    # height/width below which a drawing is one line, not a layout
MIN_OPS = 8
SHEET_TOLERANCE = 2.0   # mm a produced sheet may differ from the one asked for
MIN_SHARE = 0.25        # share of the sheet's width and height a drawing must use
SHEET_NAMES = {"A0": (1189.0, 841.0), "A1": (841.0, 594.0), "A2": (594.0, 420.0),
               "A3": (420.0, 297.0), "A4": (297.0, 210.0)}
SHEET_WORDS = re.compile(r"\b(A[0-4])\b")


def _kind(item: Mapping[str, Any]) -> str:
    return str(item.get("kind") or item.get("op") or "")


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
    texts = [op for op in operations if _kind(op) == "text"]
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
        kind = _kind(op)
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


def asked_sheet(prompt: str = "", sheet: Mapping[str, Any] | None = None) -> tuple[float, float] | None:
    """The sheet the request asks for, from the job sheet or a named paper size."""
    if sheet and sheet.get("width") and sheet.get("height"):
        return (float(sheet["width"]), float(sheet["height"]))
    found = SHEET_WORDS.search(prompt or "")
    if found:
        return SHEET_NAMES[found.group(1)]
    return None


def extent(operations: Sequence[Mapping[str, Any]]) -> tuple[float, float, float, float] | None:
    points: list[tuple[float, float]] = []
    for op in operations:
        points += _op_points(op)
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _op_points(op: Mapping[str, Any]) -> list[tuple[float, float]]:
    """The points that bound one element, whether it is a spec op or a primitive."""
    kind = op.get("kind") or op.get("op")
    if kind == "line":
        return [(float(op["x1"]), float(op["y1"])), (float(op["x2"]), float(op["y2"]))]
    if kind == "rectangle":
        x, y = float(op["x"]), float(op["y"])
        return [(x, y), (x + float(op["width"]), y + float(op["height"]))]
    if kind in ("circle", "arc", "semicircle"):
        cx, cy = float(op["cx"]), float(op["cy"])
        radius = float(op.get("radius") or 0.0)
        return [(cx - radius, cy - radius), (cx + radius, cy + radius)]
    if kind == "polyline":
        return [(float(x), float(y)) for x, y in op.get("points") or []]
    if kind == "text":
        return list(_text_points(op))
    return []


def _text_points(op: Mapping[str, Any]) -> list[tuple[float, float]]:
    box = text_box(op)
    return [(box[0], box[1]), (box[2], box[3])]


def sheet_problems(operations: Sequence[Mapping[str, Any]], *, prompt: str = "",
                   sheet: Mapping[str, Any] | None = None,
                   declared: Mapping[str, Any] | None = None) -> list[str]:
    """Did the plan produce the sheet the request asked for, and fill it?

    Three ways a plan fails this, in the order they are worth naming:

    * it declares a page that is not the one the request asked for;
    * an element falls off that page;
    * the drawing sits in a strip of the page instead of being laid out on it.
    """
    wanted = asked_sheet(prompt, sheet)
    box = extent(operations)
    if box is None:
        return ["the plan draws nothing"]
    width, height = box[2] - box[0], box[3] - box[1]
    out: list[str] = []
    declared_page = None
    if declared and declared.get("width") and declared.get("height"):
        declared_page = (float(declared["width"]), float(declared["height"]))
        if wanted and (abs(declared_page[0] - wanted[0]) > SHEET_TOLERANCE
                       or abs(declared_page[1] - wanted[1]) > SHEET_TOLERANCE):
            return [f"the request asks for a {wanted[0]:g} x {wanted[1]:g} mm sheet, and the plan declares "
                    f"{declared_page[0]:g} x {declared_page[1]:g} mm"]
    page = declared_page or wanted
    if page is None:
        return out
    page_w, page_h = page
    # An element off the page is named first: it is the most specific finding,
    # and it would otherwise show up only as a wrong overall size.
    outside = [op for op in operations
               if any(not (-SHEET_TOLERANCE <= x <= page_w + SHEET_TOLERANCE
                           and -SHEET_TOLERANCE <= y <= page_h + SHEET_TOLERANCE)
                      for x, y in _op_points(op))]
    if outside:
        out.append(f"{len(outside)} element(s) sit outside the {page_w:g} x {page_h:g} mm page")
    if declared_page is None and (abs(width - page_w) > SHEET_TOLERANCE
                                  or abs(height - page_h) > SHEET_TOLERANCE):
        out.append(f"the request asks for a {page_w:g} x {page_h:g} mm sheet, and the plan produces "
                   f"{width:.0f} x {height:.0f} mm")
        return out
    share_w, share_h = width / page_w, height / page_h
    if share_w < MIN_SHARE or share_h < MIN_SHARE:
        out.append(f"the drawing uses {share_w * 100:.0f}% of the sheet's width and {share_h * 100:.0f}% "
                   f"of its height, so it is a strip rather than a laid-out sheet")
    return out


def nonsense(operations: Sequence[Mapping[str, Any]],
             page: tuple[float, float] | None = None) -> list[str]:
    """Elements whose geometry cannot mean anything on a sheet.

    A model asked to lay out a sheet sometimes returns one element on its own:
    a diagonal across the page, a zero-length line, a rectangle the size of the
    page. Those are not drawing mistakes to be judged, they are arithmetic that
    does not describe a shape, so they are refused before anything is merged.
    """
    out: list[str] = []
    page_diagonal = math.hypot(*page) if page else None
    axis = lambda a, b: abs(a[0] - b[0]) < 1e-6 or abs(a[1] - b[1]) < 1e-6
    all_points: list[tuple[float, float]] = []
    for op in operations:
        all_points += _op_points(op)
    for op in operations:
        kind = _kind(op)
        if kind == "line":
            a = (float(op["x1"]), float(op["y1"]))
            b = (float(op["x2"]), float(op["y2"]))
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            if length < 1e-6:
                out.append(f"a line from ({a[0]:g},{a[1]:g}) to itself")
                continue
            if page_diagonal and length > 0.9 * page_diagonal:
                out.append(f"a line {length:.0f} mm long, longer than the page diagonal")
                continue
            if (page_diagonal and length > 0.25 * page_diagonal and not axis(a, b)
                    and not _near_any(a, all_points, a, b) and not _near_any(b, all_points, a, b)):
                out.append(f"a floating diagonal from ({a[0]:g},{a[1]:g}) to ({b[0]:g},{b[1]:g}) "
                           "with nothing at either end")
        elif kind == "rectangle":
            width, height = float(op["width"]), float(op["height"])
            if width <= 1e-6 or height <= 1e-6:
                out.append(f"a rectangle {width:g} x {height:g} mm at "
                           f"({float(op['x']):g},{float(op['y']):g})")
            elif page and (width > page[0] + SHEET_TOLERANCE or height > page[1] + SHEET_TOLERANCE):
                out.append(f"a rectangle {width:g} x {height:g} mm, larger than the page")
        elif kind in ("circle", "arc", "semicircle"):
            radius = float(op.get("radius") or 0.0)
            if radius <= 1e-6:
                out.append(f"a circle of radius {radius:g} mm")
            elif page and radius > max(page) / 2:
                out.append(f"a circle of radius {radius:g} mm, larger than the page")
        elif kind == "text":
            if not str(op.get("value") or "").strip():
                out.append("an empty label")
    return out


def _near_any(point: tuple[float, float], points: Sequence[tuple[float, float]],
              a: tuple[float, float], b: tuple[float, float], tol: float = 3.0) -> bool:
    """Is this endpoint within tol of any point that is not its own line's ends?"""
    for other in points:
        if abs(other[0] - a[0]) < 1e-9 and abs(other[1] - a[1]) < 1e-9:
            continue
        if abs(other[0] - b[0]) < 1e-9 and abs(other[1] - b[1]) < 1e-9:
            continue
        if math.hypot(other[0] - point[0], other[1] - point[1]) <= tol:
            return True
    return False


def problems(operations: Sequence[Mapping[str, Any]], *, prompt: str = "",
             sheet: Mapping[str, Any] | None = None, declared: Mapping[str, Any] | None = None,
             check_sheet: bool = True) -> list[str]:
    """What makes this plan unreadable as a drawing, in the order to fix it."""
    page = asked_sheet(prompt, sheet)
    out: list[str] = (list(sheet_problems(operations, prompt=prompt, sheet=sheet, declared=declared))
                      if check_sheet else [])
    out.extend(nonsense(operations, page))
    pile = piled_labels(operations)
    if pile:
        out.append(f"{len(pile)} label(s) are drawn on top of each other, first: {pile[0]}")
    band = collapsed(operations)
    if band:
        out.append(band)
    return out
