"""Deterministic prompt parser: the zero-model path.

This is what makes the tool useful before any local LLM is installed. It reads
a small, documented grammar in English or Egyptian Arabic and produces a spec.
It refuses anything it does not fully understand rather than drawing a guess.

Grammar (one operation per clause, clauses separated by newline, ; ، . or " و "):

    rectangle  <w> x <h> [at <x>,<y>]        مستطيل 100x60 في (0,0)
    rectangle  width <w> height <h>          مستطيل عرض 100 وارتفاع 60 عند (10,10)
    line       <x1>,<y1> to <x2>,<y2>        خط من (0,0) إلى (100,60)
    circle     r <radius> at <x>,<y>         دايرة نصف قطر 25 في (50,50)
    polyline   (0,0) (10,0) (10,10)          مضلع (0,0) (10,0) (10,10)
    text       "COVER" at <x>,<y> [h <n>]    نص "غطاء" عند (5,5) ارتفاع 3

Points may be written (x,y), (x y) or x,y. Arabic-Indic digits are accepted.
"""
from __future__ import annotations

import re
from typing import Any

from .base import PlanRequest, PlannerError, PlannerResult

NAME = "rule_based"

NUM = r"[-+]?\d+(?:[.,]\d+)?"
POINT = rf"\(\s*({NUM})\s*[,،\s]\s*({NUM})\s*\)"
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

UNIT_WORDS = [
    (re.compile(r"(?<![\w])(mm|مم|ملليمتر|مللي)(?![\w])", re.I), "mm"),
    (re.compile(r"(?<![\w])(cm|سم|سنتيمتر)(?![\w])", re.I), "cm"),
    (re.compile(r"(?<![\w])(m|متر|امتار|أمتار)(?![\w])", re.I), "m"),
    (re.compile(r"(?<![\w])(in|inch|بوصة|انش|إنش)(?![\w])", re.I), "in"),
    (re.compile(r"(?<![\w])(ft|feet|قدم)(?![\w])", re.I), "ft"),
]
CLAUSE_SPLIT = re.compile(
    r"[\n;؛،.]+"
    r"|\s+و\s+(?=(?:line|rect|circle|polyline|text|خط|مستطيل|دايرة|دائرة|مضلع|نص)\b)"
    r"|(?<=[\s)])و(?=(?:line|rect|circle|polyline|text|خط|مستطيل|دايرة|دائرة|دائره|مضلع|نص|اكتب))",
    re.I,
)
RECT_WORDS = re.compile(r"rectangle|rect\b|مستطيل", re.I)
LINE_WORDS = re.compile(r"\bline\b|segment|خط", re.I)
CIRCLE_WORDS = re.compile(r"circle|دايرة|دائرة|دائره", re.I)
POLY_WORDS = re.compile(r"polyline|مضلع|خط متعدد", re.I)
TEXT_WORDS = re.compile(r"\btext\b|\blabel\b|نص|اكتب|عنوان", re.I)


def _number(text: str) -> float:
    return float(text.replace("،", ",").replace(",", "."))


def _points(clause: str) -> list[list[float]]:
    return [[_number(x), _number(y)] for x, y in re.findall(POINT, clause)]


def _first(pattern: str, clause: str, flags: int = re.I) -> float | None:
    found = re.search(pattern, clause, flags)
    return _number(found.group(1)) if found else None


def _units_in(text: str) -> str | None:
    for pattern, unit in UNIT_WORDS:
        if pattern.search(text):
            return unit
    return None


def _parse_rectangle(clause: str, notes: list[str]) -> dict:
    size = re.search(rf"({NUM})\s*[x×*]\s*({NUM})", clause)
    if size:
        width, height = _number(size.group(1)), _number(size.group(2))
    else:
        width = _first(r"(?:width|عرض)\s*[:=]?\s*(" + NUM + ")", clause)
        height = _first(r"(?:height|ارتفاع|طول)\s*[:=]?\s*(" + NUM + ")", clause)
    if width is None or height is None:
        raise PlannerError("a rectangle needs a width and a height, for example: rectangle 100x60 at (0,0)")
    points = _points(clause)
    origin = points[0] if points else [0.0, 0.0]
    if not points:
        notes.append("rectangle origin defaulted to (0,0)")
    return {"op": "rectangle", "x": origin[0], "y": origin[1], "width": width, "height": height}


def _parse_line(clause: str) -> dict:
    points = _points(clause)
    if len(points) < 2:
        raise PlannerError("a line needs two points, for example: line (0,0) to (100,60)")
    return {"op": "line", "x1": points[0][0], "y1": points[0][1], "x2": points[1][0], "y2": points[1][1]}


def _parse_circle(clause: str, notes: list[str]) -> dict:
    radius = _first(r"(?:radius|نصف\s*قطر|نق|r)\s*[:=]?\s*(" + NUM + ")", clause)
    if radius is None:
        raise PlannerError("a circle needs a radius, for example: circle r 25 at (50,50)")
    points = _points(clause)
    center = points[0] if points else [0.0, 0.0]
    if not points:
        notes.append("circle center defaulted to (0,0)")
    return {"op": "circle", "cx": center[0], "cy": center[1], "radius": radius}


def _parse_polyline(clause: str) -> dict:
    points = _points(clause)
    if len(points) < 2:
        raise PlannerError("a polyline needs at least two points, for example: polyline (0,0) (10,0) (10,10)")
    return {"op": "polyline", "points": points, "closed": bool(re.search(r"closed|مغلق", clause, re.I))}


def _parse_text(clause: str, notes: list[str]) -> dict:
    quoted = re.search(r'["«\']([^"»\']{1,200})["»\']', clause)
    if not quoted:
        raise PlannerError('text needs the string in quotes, for example: text "COVER" at (5,5)')
    height = _first(r"(?:height|\bh\b|ارتفاع)\s*[:=]?\s*(" + NUM + ")", clause)
    points = _points(clause)
    origin = points[0] if points else [0.0, 0.0]
    if not points:
        notes.append("text origin defaulted to (0,0)")
    op: dict[str, Any] = {"op": "text", "x": origin[0], "y": origin[1], "value": quoted.group(1)}
    if height is not None:
        op["height"] = height
    return op


def parse(prompt: str, *, units: str = "unitless") -> tuple[dict, list[str]]:
    """Parse a prompt into a raw spec dict. Raises PlannerError on anything unclear."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise PlannerError("the request is empty")
    text = prompt.translate(ARABIC_DIGITS)
    notes: list[str] = []
    detected = _units_in(text)
    if detected:
        if units != "unitless" and detected != units:
            notes.append(f"request mentions {detected} but the job declares {units}; the job setting wins")
        elif units == "unitless":
            units = detected
            notes.append(f"units read from the request: {units}")
    operations: list[dict] = []
    unsupported: list[str] = []
    for clause in (part.strip(" :،-") for part in CLAUSE_SPLIT.split(text)):
        if not clause:
            continue
        try:
            if RECT_WORDS.search(clause):
                operations.append(_parse_rectangle(clause, notes))
            elif CIRCLE_WORDS.search(clause):
                operations.append(_parse_circle(clause, notes))
            elif POLY_WORDS.search(clause):
                operations.append(_parse_polyline(clause))
            elif TEXT_WORDS.search(clause):
                operations.append(_parse_text(clause, notes))
            elif LINE_WORDS.search(clause):
                operations.append(_parse_line(clause))
            else:
                unsupported.append(clause)
        except PlannerError as exc:
            raise PlannerError(f"could not read this part: {clause!r} ({exc})") from exc
    if unsupported:
        raise PlannerError(
            "the offline parser did not understand: " + "; ".join(repr(item) for item in unsupported) +
            ". Use rectangle/line/circle/polyline/text, or install a local model and pick the ollama planner."
        )
    if not operations:
        raise PlannerError("no drawing operation was found in the request")
    return {"operations": operations, "units": units}, notes


def parse_lines(prompt: str, *, units: str = "unitless") -> tuple[dict, list[str], list[str]]:
    """Read a section line by line, keeping what is understood and naming what is not.

    A section of a real project mixes drawing lines with prose ("plate thickness
    6 mm"). The whole-section parser refuses the mix; this reads each line on its
    own and returns the lines it could not read, so the caller can report them
    instead of drawing a guess.
    """
    operations: list[dict] = []
    notes: list[str] = []
    skipped: list[str] = []
    active_units = units
    for line in (prompt or "").splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            raw, line_notes = parse(text, units=active_units)
        except PlannerError:
            skipped.append(text[:160])
            continue
        operations.extend(raw["operations"])
        notes.extend(line_notes)
        if raw.get("units") and raw["units"] != "unitless":
            active_units = raw["units"]
    if not operations:
        raise PlannerError("no drawing operation was found in any line of this section")
    return {"operations": operations, "units": active_units}, notes, skipped


class SectionRuleBasedPlanner:
    """Rule-based planner used for one section of a project.

    It tries the section as one request first (strict), then line by line. What
    it could not read is returned as notes starting with ``skipped line:`` so the
    job can list it; nothing is invented and nothing is silently dropped.
    """

    name = NAME

    def plan(self, request: PlanRequest) -> PlannerResult:
        try:
            raw, notes = parse(request.prompt, units=request.units)
            return PlannerResult(raw=raw, planner=NAME, model=None, notes=notes)
        except PlannerError as whole_error:
            raw, notes, skipped = parse_lines(request.prompt, units=request.units)
            notes = [f"read line by line after the whole section was refused: {whole_error}"] + notes
            notes.extend(f"skipped line: {line}" for line in skipped)
            return PlannerResult(raw=raw, planner=NAME, model=None, notes=notes)


class RuleBasedPlanner:
    name = NAME

    def plan(self, request: PlanRequest) -> PlannerResult:
        raw, notes = parse(request.prompt, units=request.units)
        return PlannerResult(raw=raw, planner=NAME, model=None, notes=notes)
