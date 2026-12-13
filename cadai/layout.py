"""Sheet placement.

Dimensions on an engineering drawing are load-bearing, so nothing here scales
geometry. Placement only translates the drawing so its bounding box starts at
the sheet margin, and reports when the drawing cannot fit.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .geometry import bbox
from .specification import Sheet


def translate(primitives: Sequence[Mapping[str, Any]], dx: float, dy: float) -> list[dict]:
    moved: list[dict] = []
    for prim in primitives:
        item = dict(prim)
        kind = item["kind"]
        if kind == "line":
            item["x1"] += dx
            item["y1"] += dy
            item["x2"] += dx
            item["y2"] += dy
        elif kind in ("circle", "arc"):
            # An arc keeps its angles: moving it must never rotate it.
            item["cx"] += dx
            item["cy"] += dy
        elif kind == "polyline":
            item["points"] = [[point[0] + dx, point[1] + dy] for point in item["points"]]
        elif kind == "text":
            item["x"] += dx
            item["y"] += dy
        moved.append(item)
    return moved


def place_on_sheet(primitives: Sequence[Mapping[str, Any]], sheet: Sheet | None) -> tuple[list[dict], dict]:
    """Move the drawing to the sheet margin. Never scales, never clips."""
    report: dict[str, Any] = {"applied": False, "sheet": sheet.to_dict() if sheet else None}
    if sheet is None:
        return list(primitives), report
    box = bbox(primitives)
    if box is None:
        return list(primitives), report
    min_x, min_y, max_x, max_y = box
    report["drawing_width"] = round(max_x - min_x, 6)
    report["drawing_height"] = round(max_y - min_y, 6)
    fits = (max_x - min_x) <= sheet.width - 2 * sheet.margin and (max_y - min_y) <= sheet.height - 2 * sheet.margin
    report["fits"] = fits
    dx, dy = sheet.margin - min_x, sheet.margin - min_y
    report.update(applied=True, dx=round(dx, 6), dy=round(dy, 6))
    return translate(primitives, dx, dy), report
