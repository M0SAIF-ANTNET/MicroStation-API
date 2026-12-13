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

Since 0.4.0 the same grammar draws curves and composites. Each of these reads
the words for what they mean, so a half circle is never answered with a circle:

    semicircle r <r> at <x>,<y> [from <deg>] [closed|open]
                                             نص دائرة نصف قطر 20 في (0,0) مقفولة
    quarter / three-quarter circle           ربع دائرة نصف قطر 20 في (0,0)
    arc        r <r> at <x>,<y> from <a> to <b> [cw|ccw] [closed]
                                             قوس نصف قطر 20 في (0,0) من 0 إلى 90
    slot       length <l> width <w> at <x>,<y> [angle <deg>]
                                             فتحة طول 40 وعرض 12 في (0,0)
    bolt circle at <x>,<y> radius <R> count <n> hole <d>
                                             دائرة براغي في (0,0) نصف قطر 30 عدد 6 قطر الفتحة 8
    rounded rectangle <w>x<h> at <x>,<y> radius <r>
                                             مستطيل 120x80 في (0,0) بأركان دائرية نصف قطر 8
    dimension  (x1,y1) to (x2,y2) [offset <n>]
                                             بعد من (0,0) إلى (120,0) إزاحة 10

Two habits matter more than the grammar:

* An arc must say whether it is open or closed. When the request does not say,
  the parser draws the open arc (the plain meaning of «نص دائرة») and records
  the assumption as a note, so the engineer sees what was assumed instead of
  discovering it on the sheet.
* A missing dimension is never invented. A half circle with no radius is
  refused with the sentence that would work, not drawn at some default size.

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
    r"|\s+و\s+(?=(?:line|rect|circle|polyline|text|arc|slot|semicircle|dimension"
    r"|خط|مستطيل|دايرة|دائرة|مضلع|نص|قوس|فتحة|بعد)\b)"
    r"|(?<=[\s)])و(?=(?:line|rect|circle|polyline|text|خط|مستطيل|دايرة|دائرة|دائره|مضلع|نص|اكتب|قوس|فتحة))",
    re.I,
)
RECT_WORDS = re.compile(r"rectangle|rect\b|مستطيل", re.I)
LINE_WORDS = re.compile(r"\bline\b|segment|خط", re.I)
CIRCLE_WORDS = re.compile(r"circle|دايرة|دائرة|دائره", re.I)
POLY_WORDS = re.compile(r"polyline|مضلع|خط متعدد", re.I)
TEXT_WORDS = re.compile(r"\btext\b|\blabel\b|نص|اكتب|عنوان", re.I)

# Curve and composite vocabulary. The order these are tried in matters: a
# request for «نص دائرة» contains the word «دائرة», and a bolt circle contains
# the word «دائرة» too. Both must be read as what they are, not as a circle.
SEMI_WORDS = re.compile(r"نص\s*دائرة|نصف\s*دائرة|نص\s*دايرة|نصف\s*دايرة|نص\s*دائره|نصف\s*دائره"
                        r"|semi-?\s*circle|half\s*circle", re.I)
QUARTER_WORDS = re.compile(r"ربع\s*دائرة|ربع\s*دايرة|quarter\s*circle", re.I)
THREE_QUARTER_WORDS = re.compile(r"(?:ثلاثة|ثلاث)\s*أرباع\s*دائرة|three[-\s]?quarter\s*circle", re.I)
ARC_WORDS = re.compile(r"\barc\b|قوس", re.I)
SLOT_WORDS = re.compile(r"\bslot\b|فتحة|مجرى|مجري", re.I)
BOLT_WORDS = re.compile(r"bolt\s*circle|دائرة\s*براغي|دايرة\s*براغي|دائرة\s*مسامير|توزيع\s*براغي", re.I)
ROUND_RECT_WORDS = re.compile(r"rounded\s*rect(?:angle)?|(?:بأركان|باركان|بزوايا|أركان|اركان)\s*دائرية", re.I)
DIM_WORDS = re.compile(r"\bdimension\b|بُعد|بعد\s+من|قياس\s+من", re.I)
CLOSED_WORDS = re.compile(r"مقفول|مغلق|بقاعدة|بالقطر|قطر\s*القاعدة|closed|with\s+(?:the\s+)?diameter", re.I)
OPEN_WORDS = re.compile(r"مفتوح|open|بدون\s*قاعدة|arc\s*only", re.I)
CW_WORDS = re.compile(r"مع\s*عقارب|في\s*اتجاه\s*عقارب|clockwise|\bcw\b", re.I)
CCW_WORDS = re.compile(r"عكس\s*عقارب|counter-?\s*clockwise|\bccw\b", re.I)

# Things a request may ask for that this version deliberately does not draw.
# Naming them is better than a generic "did not understand": the engineer learns
# what the tool can do instead of guessing whether the wording was wrong.
UNSUPPORTED_TERMS = (
    (re.compile(r"ellipse|بيضاوي|بيضاوى|قطع\s*ناقص", re.I), "an ellipse"),
    (re.compile(r"spline|سبلاين|منحنى\s*حر", re.I), "a spline"),
    (re.compile(r"\b3d\b|three[-\s]?dimensional|ثلاثي\s*الأبعاد|solid|extrude|بثق|مجسم", re.I),
     "3D or solid modelling"),
    (re.compile(r"hatch|تهشير|تظليل", re.I), "hatching"),
    (re.compile(r"fillet|chamfer|شطف|تشامفر|تدوير\s*الأركان", re.I), "a fillet or chamfer"),
)
SUPPORTED_HINT = (
    "supported: rectangle, rounded rectangle, line, circle, arc, semicircle, slot, "
    "bolt circle, polyline, dimension, text"
)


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


def _closed_flag(clause: str) -> tuple[bool, bool]:
    """(closed, stated) for an arc: closed draws the chord, stated means the words said so."""
    if CLOSED_WORDS.search(clause):
        return True, True
    if OPEN_WORDS.search(clause):
        return False, True
    return False, False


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


def _parse_semicircle(clause: str, notes: list[str]) -> dict:
    radius = _first(r"(?:نصف\s*قطر|radius|\br)\s*[:=]?\s*(" + NUM + ")", clause)
    if radius is None:
        raise PlannerError(
            "a semicircle needs a radius, for example: نص دائرة نصف قطر 20 في (0,0) "
            "(a half circle with no size is not drawn at a guessed size)"
        )
    points = _points(clause)
    center = points[0] if points else [0.0, 0.0]
    if not points:
        notes.append("semicircle centre defaulted to (0,0)")
    start = _first(r"(?:من|from|starting\s+at)\s*(" + NUM + r")\s*(?:°|درجة|درجه|deg)?", clause)
    if start is None:
        start = 0.0
        notes.append("semicircle starts at 0 deg (the upper half); add «من <angle>» to rotate it")
    closed, stated = _closed_flag(clause)
    if not stated:
        notes.append("assumed an OPEN semicircle (arc only); say «مقفولة» or «closed» to add the diameter")
    return {"op": "semicircle", "cx": center[0], "cy": center[1], "radius": radius,
            "start_deg": start, "closed": closed}


def _parse_fraction_circle(clause: str, notes: list[str], sweep: float) -> dict:
    """A quarter or three-quarter circle is an arc, never a circle."""
    radius = _first(r"(?:نصف\s*قطر|radius|\br)\s*[:=]?\s*(" + NUM + ")", clause)
    if radius is None:
        raise PlannerError(f"a {sweep:g} degree arc needs a radius, for example: ربع دائرة نصف قطر 20 في (0,0)")
    points = _points(clause)
    center = points[0] if points else [0.0, 0.0]
    if not points:
        notes.append("centre defaulted to (0,0)")
    start = _first(r"(?:من|from|starting\s+at)\s*(" + NUM + r")\s*(?:°|درجة|درجه|deg)?", clause)
    if start is None:
        start = 0.0
        notes.append(f"read as a {sweep:g} degree arc starting at 0 deg")
    direction = "cw" if (CW_WORDS.search(clause) and not CCW_WORDS.search(clause)) else "ccw"
    closed, stated = _closed_flag(clause)
    if not stated:
        notes.append("assumed an OPEN arc; add «مقفول» or «closed» to draw its chord")
    return {"op": "arc", "cx": center[0], "cy": center[1], "radius": radius, "start_deg": start,
            "end_deg": (start + sweep) % 360.0, "direction": direction, "closed": closed}


def _parse_arc(clause: str, notes: list[str]) -> dict:
    radius = _first(r"(?:نصف\s*قطر|radius|\br)\s*[:=]?\s*(" + NUM + ")", clause)
    if radius is None:
        raise PlannerError(
            "an arc needs a radius, for example: قوس نصف قطر 20 في (0,0) من 0 إلى 90"
        )
    span = re.search(
        r"(?:من|from)\s*(" + NUM + r")\s*(?:°|درجة|درجه|deg)?\s*(?:إلى|الى|الي|to|[-–])\s*(" + NUM + ")",
        clause, re.I,
    )
    if not span:
        raise PlannerError(
            "an arc needs its start and end angles, for example: قوس نصف قطر 20 في (0,0) من 0 إلى 90"
        )
    start, end = _number(span.group(1)), _number(span.group(2))
    if CW_WORDS.search(clause) and not CCW_WORDS.search(clause):
        direction = "cw"
    else:
        direction = "ccw"
        if not CCW_WORDS.search(clause):
            notes.append("arc direction assumed counter-clockwise; say «مع عقارب الساعة» for clockwise")
    points = _points(clause)
    center = points[0] if points else [0.0, 0.0]
    if not points:
        notes.append("arc centre defaulted to (0,0)")
    closed, stated = _closed_flag(clause)
    if not stated:
        notes.append("assumed an OPEN arc; add «مقفول» or «closed» to draw its chord")
    return {"op": "arc", "cx": center[0], "cy": center[1], "radius": radius,
            "start_deg": start, "end_deg": end, "direction": direction, "closed": closed}


def _parse_slot(clause: str, notes: list[str]) -> dict:
    length = _first(r"(?:طول|length)\s*[:=]?\s*(" + NUM + ")", clause)
    width = _first(r"(?:عرض|width)\s*[:=]?\s*(" + NUM + ")", clause)
    if length is None or width is None:
        raise PlannerError("a slot needs a length and a width, for example: فتحة طول 40 وعرض 12 في (0,0)")
    angle = _first(r"(?:بزاوية|بزاويه|angle)\s*[:=]?\s*(" + NUM + ")", clause)
    points = _points(clause)
    center = points[0] if points else [0.0, 0.0]
    if not points:
        notes.append("slot centre defaulted to (0,0)")
    op: dict[str, Any] = {"op": "slot", "cx": center[0], "cy": center[1], "length": length, "width": width}
    if angle is not None:
        op["angle"] = angle
    return op


def _parse_bolt_circle(clause: str, notes: list[str]) -> dict:
    radius = _first(r"(?:نصف\s*قطر|pitch\s*radius|radius)\s*[:=]?\s*(" + NUM + ")", clause)
    count = _first(r"(?:عدد|count)\s*[:=]?\s*(" + NUM + ")", clause)
    hole = _first(r"(?:قطر\s*الفتحة|hole\s*(?:diameter|dia)|hole)\s*[:=]?\s*(" + NUM + ")", clause)
    if radius is None or count is None or hole is None:
        raise PlannerError(
            "a bolt circle needs a pitch radius, a hole count and a hole diameter, for example: "
            "دائرة براغي في (0,0) نصف قطر 30 عدد 6 قطر الفتحة 8"
        )
    if abs(count - round(count)) > 1e-9:
        raise PlannerError("a bolt circle count must be a whole number")
    points = _points(clause)
    center = points[0] if points else [0.0, 0.0]
    if not points:
        notes.append("bolt circle centre defaulted to (0,0)")
    start = _first(r"(?:بدءا\s*من|يبدأ\s*من|starting\s+at|start)\s*[:=]?\s*(" + NUM + ")", clause)
    op: dict[str, Any] = {"op": "bolt_circle", "cx": center[0], "cy": center[1], "radius": radius,
                          "count": int(round(count)), "hole_radius": hole / 2.0}
    if start is not None:
        op["start_deg"] = start
    return op


def _parse_rounded_rectangle(clause: str, notes: list[str]) -> dict:
    size = re.search(rf"({NUM})\s*[x×*]\s*({NUM})", clause)
    if not size:
        raise PlannerError("a rounded rectangle needs a width and a height, for example: "
                           "مستطيل 120x80 في (0,0) بأركان دائرية نصف قطر 8")
    width, height = _number(size.group(1)), _number(size.group(2))
    radius = _first(r"(?:نصف\s*قطر|radius)\s*[:=]?\s*(" + NUM + ")", clause)
    if radius is None:
        raise PlannerError("a rounded rectangle needs a corner radius, for example: "
                           "مستطيل 120x80 في (0,0) بأركان دائرية نصف قطر 8")
    points = _points(clause)
    origin = points[0] if points else [0.0, 0.0]
    if not points:
        notes.append("rounded rectangle origin defaulted to (0,0)")
    return {"op": "rounded_rectangle", "x": origin[0], "y": origin[1], "width": width,
            "height": height, "radius": radius}


def _parse_dimension(clause: str, notes: list[str]) -> dict:
    points = _points(clause)
    if len(points) < 2:
        raise PlannerError("a dimension needs two points, for example: بعد من (0,0) إلى (120,0) إزاحة 10")
    offset = _first(r"(?:إزاحة|offset)\s*[:=]?\s*(" + NUM + ")", clause)
    op: dict[str, Any] = {"op": "dimension", "x1": points[0][0], "y1": points[0][1],
                          "x2": points[1][0], "y2": points[1][1]}
    if offset is not None:
        op["offset"] = offset
    quoted = re.search(r'["«\']([^"»\']{1,200})["»\']', clause)
    if quoted:
        op["value"] = quoted.group(1)
    return op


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


def _unsupported_label(clause: str) -> str | None:
    for pattern, label in UNSUPPORTED_TERMS:
        if pattern.search(clause):
            return label
    return None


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
            if THREE_QUARTER_WORDS.search(clause):
                operations.append(_parse_fraction_circle(clause, notes, 270.0))
            elif QUARTER_WORDS.search(clause):
                operations.append(_parse_fraction_circle(clause, notes, 90.0))
            elif SEMI_WORDS.search(clause):
                operations.append(_parse_semicircle(clause, notes))
            elif ROUND_RECT_WORDS.search(clause):
                operations.append(_parse_rounded_rectangle(clause, notes))
            elif BOLT_WORDS.search(clause):
                operations.append(_parse_bolt_circle(clause, notes))
            elif SLOT_WORDS.search(clause):
                operations.append(_parse_slot(clause, notes))
            elif ARC_WORDS.search(clause):
                operations.append(_parse_arc(clause, notes))
            elif DIM_WORDS.search(clause):
                operations.append(_parse_dimension(clause, notes))
            elif RECT_WORDS.search(clause):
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
                label = _unsupported_label(clause)
                if label:
                    raise PlannerError(f"{label} is not supported by this version of cadai; {SUPPORTED_HINT}")
                unsupported.append(clause)
        except PlannerError as exc:
            raise PlannerError(f"could not read this part: {clause!r} ({exc})") from exc
    if unsupported:
        raise PlannerError(
            "the offline parser did not understand: " + "; ".join(repr(item) for item in unsupported) +
            ". " + SUPPORTED_HINT + ", or install a local model and pick the ollama planner."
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

    def plan(self, request: PlanRequest, *, feedback: str = "") -> PlannerResult:
        # ``feedback`` is accepted for the pipeline's retry contract. A
        # deterministic parser would read the same words the same way, so the
        # retry simply reports the same refusal with the real reason.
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

    def plan(self, request: PlanRequest, *, feedback: str = "") -> PlannerResult:
        # See SectionRuleBasedPlanner.plan: the retry contract needs the
        # parameter even though a deterministic parser cannot use it.
        raw, notes = parse(request.prompt, units=request.units)
        return PlannerResult(raw=raw, planner=NAME, model=None, notes=notes)
