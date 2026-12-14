"""Sheet furniture: the parts of a drawing sheet that are not the drawing.

A brief that asks for a title block, a notes block, a north arrow, a unit card
and a dimension line is asking for a sheet, and none of that needs a model: the
size and position of a title block are a convention, not a judgement. Drawing it
here means the model is asked only about the diagram, and the diagram gets the
middle of the sheet instead of sharing it with blocks that were placed by
guesswork.

Every value that the brief did not give is left blank ("-") rather than invented.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

BOTTOM_BAND = 85.0     # title block, notes and the dimension line live here
TOP_BAND = 70.0        # sheet title, north arrow and the unit card
MARGIN = 20.0

TITLE_WORDS = re.compile(r"\b(title block|ta?i?tle|تايتل|بلوك عنوان)\b", re.I)
NOTES_WORDS = re.compile(r"\b(notes?|ملاحظات)\b", re.I)
NORTH_WORDS = re.compile(r"\b(north|سهم\s*شمال|شمال)\b", re.I)
UNIT_WORDS = re.compile(r"\b(units?|كارت\s*وحدات|وحدات)\b", re.I)
DIM_WORDS = re.compile(r"\b(dimension|مقاس)\b", re.I)
SHEET_WORDS = re.compile(r"\b(A[0-4])\b")
SLD_WORDS = re.compile(r"\b(single\s*line|sld|single-line)\b|مخطط\s*single", re.I)
QUOTED = re.compile(r"[\"\u201c\u201d]([^\"\u201c\u201d]{2,60})[\"\u201c\u201d]")
TITLE_BLOCK_NAME = re.compile(r"(?:title|اسم الرسمة|اسم الرسم)\D{0,20}([A-Za-z0-9][A-Za-z0-9 /-]{2,40})")


def wants(prompt: str, pattern: re.Pattern) -> bool:
    return bool(pattern.search(prompt or ""))


def drawing_title(prompt: str) -> str:
    """The drawing's name when the brief gives one, else a neutral label."""
    quoted = QUOTED.search(prompt or "")
    if quoted:
        return quoted.group(1).strip()[:40]
    if SLD_WORDS.search(prompt or ""):
        return "SINGLE LINE DIAGRAM"
    return "DRAWING"


def furniture(prompt: str, sheet: Mapping[str, Any] | None) -> tuple[list[dict], list[tuple[float, float, float, float]], list[str]]:
    """The sheet's blocks and marks, and the boxes they occupy.

    Only what the brief names is drawn: a brief that asks for no title block does
    not get one. A named sheet always gets its border, because the border is what
    makes it a sheet.
    """
    width = float((sheet or {"width": 841.0, "height": 594.0})["width"])
    height = float((sheet or {"width": 841.0, "height": 594.0})["height"])
    ops: list[dict] = []
    boxes: list[tuple[float, float, float, float]] = []
    notes: list[str] = []

    def box(x: float, y: float, w: float, h: float) -> None:
        boxes.append((x, y, x + w, y + h))

    if wants(prompt, SHEET_WORDS) or sheet:
        ops.append({"op": "rectangle", "x": 0.0, "y": 0.0, "width": width, "height": height})
        notes.append("sheet border")

    if wants(prompt, TITLE_WORDS):
        x, y, w, h = width - 266.0, 10.0, 250.0, 60.0
        ops.append({"op": "rectangle", "x": x, "y": y, "width": w, "height": h})
        ops.append({"op": "text", "value": drawing_title(prompt), "height": 8.0, "x": x + 6, "y": y + 48})
        # The brief named the block but gave no number or revision: say so with a
        # dash instead of inventing a drawing number.
        ops.append({"op": "text", "value": "DWG -", "height": 5.0, "x": x + 6, "y": y + 32})
        ops.append({"op": "text", "value": "REV -", "height": 5.0, "x": x + 6, "y": y + 18})
        box(x, y, w, h)
        notes.append("title block")

    if wants(prompt, NOTES_WORDS):
        x, y, w, h = MARGIN, 10.0, 220.0, 60.0
        ops.append({"op": "rectangle", "x": x, "y": y, "width": w, "height": h})
        ops.append({"op": "text", "value": "NOTES:", "height": 5.0, "x": x + 5, "y": y + 50})
        if re.search(r"مليمتر|mm\b", prompt or "", re.I):
            ops.append({"op": "text", "value": "1. ALL DIMENSIONS IN mm", "height": 3.5,
                        "x": x + 5, "y": y + 38})
        ops.append({"op": "text", "value": "2. DO NOT SCALE DRAWING", "height": 3.5,
                    "x": x + 5, "y": y + 28})
        box(x, y, w, h)
        notes.append("notes block")

    if wants(prompt, NORTH_WORDS):
        cx, y0 = width - 60.0, height - 62.0
        ops.append({"op": "line", "x1": cx, "y1": y0, "x2": cx, "y2": y0 + 30})
        ops.append({"op": "line", "x1": cx, "y1": y0 + 30, "x2": cx - 5, "y2": y0 + 20})
        ops.append({"op": "line", "x1": cx, "y1": y0 + 30, "x2": cx + 5, "y2": y0 + 20})
        ops.append({"op": "text", "value": "N", "height": 6.0, "x": cx - 3, "y": y0 + 34})
        box(cx - 12, y0 - 4, 24, 44)
        notes.append("north arrow")

    if wants(prompt, UNIT_WORDS):
        x, y, w, h = width - 176.0, height - 60.0, 90.0, 40.0
        ops.append({"op": "rectangle", "x": x, "y": y, "width": w, "height": h})
        ops.append({"op": "text", "value": "UNIT: mm", "height": 5.0, "x": x + 6, "y": y + 22})
        box(x, y, w, h)
        notes.append("unit card")

    if wants(prompt, DIM_WORDS):
        y = 4.0
        ops.append({"op": "dimension", "x1": MARGIN, "y1": y, "x2": width - MARGIN, "y2": y,
                    "value": f"{width - 2 * MARGIN:g}"})
        box(MARGIN, y - 8, width - 2 * MARGIN, 16)
        notes.append("dimension line")

    if wants(prompt, SHEET_WORDS) or wants(prompt, TITLE_WORDS):
        ops.append({"op": "text", "value": drawing_title(prompt), "height": 10.0,
                    "x": MARGIN, "y": height - 26})
        box(MARGIN, height - 36, 420, 26)
        notes.append("sheet title")

    return ops, boxes, notes


def diagram_area(sheet: Mapping[str, Any] | None,
                 boxes: list[tuple[float, float, float, float]]) -> tuple[float, float, float, float]:
    """The part of the sheet left for the drawing itself.

    The furniture sits in bands at the top and bottom edges, so the drawing gets
    one clean rectangle between them: no element of it can land on the title
    block or the notes, whatever the model describes.
    """
    width = float((sheet or {"width": 841.0, "height": 594.0})["width"])
    height = float((sheet or {"width": 841.0, "height": 594.0})["height"])
    bottom, top = BOTTOM_BAND, height - TOP_BAND
    if not boxes:
        bottom, top = 34.0, height - 34.0
    return (MARGIN, bottom, width - MARGIN, top)


__all__ = ["furniture", "diagram_area", "drawing_title", "wants", "BOTTOM_BAND", "TOP_BAND"]
