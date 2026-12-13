"""The drawing specification: the single intermediate representation (IR).

A planner (an LLM, a rule-based parser, or a hand-written JSON file) produces a
spec. Everything downstream - rules, geometry, backends - reads only this IR,
so adding a new CAD program never touches the planner side.

The wire format is JSON and stays compatible with the first starter's
``plan.schema.json``: ``{"operations": [...]}`` with ``line`` and
``rectangle`` operations. Circles, polylines, text, symbols, arcs and the
parameterised composites (semicircle, slot, bolt circle, rounded rectangle,
linear dimension) are additive.

Angles are degrees, measured counter-clockwise from the +X axis, with +Y up
(the drafting convention). An arc runs from ``start_deg`` to ``end_deg`` in
``direction`` and never travels a whole turn: a 360 degree arc is a circle, and
:class:`SpecError` says so instead of drawing a round shape quietly.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping

SPEC_VERSION = 1
MAX_COORD = 100_000.0
MIN_LENGTH = 1e-6
MAX_OPERATIONS = 500
MAX_POINTS = 200
MAX_TEXT = 200

UNITS_TO_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8, "unitless": 1.0}
UNITS = tuple(UNITS_TO_MM)

LAYER_RE = re.compile(r"[A-Za-z0-9_.\- ]{1,32}\Z")
SYMBOL_RE = re.compile(r"[A-Za-z0-9_\-]{1,64}\Z")

# Patterns as they are handed to a model in the JSON Schema. Two separate
# server rules apply, and both cost a whole request when broken:
#
# 1. the pattern must be anchored with ^...$;
# 2. it must survive the server's regex-to-grammar step. A backslash-escaped
#    hyphen inside a character class (``\-``) fails that step, and the server
#    answers HTTP 400 "grammar parser initialization failure" before the model
#    runs. Writing the hyphen last in the class needs no escape and converts
#    cleanly. Verified against Ollama: ``\-`` refused, hyphen last accepted,
#    same drawings.
#
# These are the wire patterns only. Validation in this module is unchanged: a
# model reply is still checked against LAYER_RE and SYMBOL_RE, so an out-of-rule
# name is refused exactly as before.
SCHEMA_LAYER_PATTERN = r"^[A-Za-z0-9_. -]{1,32}$"
SCHEMA_SYMBOL_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"

# Two profiles of the same schema. ``full`` is the tightest description; a
# server whose schema-to-grammar step refuses a keyword it does not implement
# gets ``plain`` instead, which keeps the drawing shape and drops the keywords
# that can be refused. Neither profile changes validation in this module.
SCHEMA_PROFILES = ("full", "plain")

# Arc direction, measured the drafting way: counter-clockwise is positive.
DIRECTIONS = ("ccw", "cw")
MIN_SWEEP_DEG = 1e-6
MAX_ANGLE = 1e7
MAX_BOLT_COUNT = 64

REQUIRED_FIELDS = {
    "line": ("op", "x1", "y1", "x2", "y2"),
    "rectangle": ("op", "x", "y", "width", "height"),
    "circle": ("op", "cx", "cy", "radius"),
    "polyline": ("op", "points"),
    "text": ("op", "x", "y", "value"),
    "symbol": ("op", "name", "x", "y"),
    # An arc must say whether it is open or closed: "closed" draws the chord
    # from the arc's start point to its end point, which is the diameter of a
    # semicircle. Leaving that to a default is how a half circle silently
    # becomes a full one, so the field is required.
    "arc": ("op", "cx", "cy", "radius", "start_deg", "end_deg", "closed"),
    "semicircle": ("op", "cx", "cy", "radius", "closed"),
    "slot": ("op", "cx", "cy", "length", "width"),
    "bolt_circle": ("op", "cx", "cy", "radius", "count", "hole_radius"),
    "rounded_rectangle": ("op", "x", "y", "width", "height", "radius"),
    "dimension": ("op", "x1", "y1", "x2", "y2"),
}
OPTIONAL_FIELDS = {
    "line": ("layer",),
    "rectangle": ("layer",),
    "circle": ("layer",),
    "polyline": ("layer", "closed"),
    "text": ("layer", "height", "rotation"),
    "symbol": ("layer", "scale", "rotation"),
    "arc": ("layer", "direction"),
    "semicircle": ("layer", "direction", "start_deg"),
    "slot": ("layer", "angle"),
    "bolt_circle": ("layer", "start_deg"),
    "rounded_rectangle": ("layer",),
    "dimension": ("layer", "offset", "value", "height"),
}
# Every operation may say which requirement it satisfies, and which element a
# position was resolved from. Both are traceability, not geometry.
EXTRA_FIELDS = ("requirement", "resolved_from")
REQUIREMENT_ID_RE = re.compile(r"R\d{1,3}\Z")
for _kind, _fields in list(OPTIONAL_FIELDS.items()):
    OPTIONAL_FIELDS[_kind] = tuple(_fields) + EXTRA_FIELDS
OPERATION_KINDS = tuple(REQUIRED_FIELDS)
TOP_LEVEL_FIELDS = ("spec_version", "version", "operations", "units", "sheet", "meta")
SHEET_FIELDS = ("width", "height", "margin")


class SpecError(ValueError):
    """Raised when a drawing specification is invalid. The message is shown to engineers."""


def _number(value: Any, name: str, *, maximum: float = MAX_COORD) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SpecError(f"{name} must be a number, got {type(value).__name__}.")
    number = float(value)
    if not math.isfinite(number):
        raise SpecError(f"{name} must be a finite number.")
    if abs(number) > maximum:
        raise SpecError(f"{name} must be within +/-{maximum:g}.")
    return round(number, 6)


def _layer(value: Any, name: str = "layer") -> str:
    if not isinstance(value, str) or not LAYER_RE.match(value):
        raise SpecError(f"{name} must be 1-32 characters of letters, digits, space, dot, dash or underscore.")
    return value


def _boolean(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise SpecError(f"{name} must be true or false.")
    return value


def normalize_angle(value: Any, name: str) -> float:
    """Reduce an angle to [0, 360) degrees; -90 becomes 270."""
    number = _number(value, name, maximum=MAX_ANGLE)
    reduced = math.fmod(number, 360.0)
    if reduced < 0:
        reduced += 360.0
    return round(reduced, 6)


def _direction(value: Any, name: str = "direction") -> str:
    if value not in DIRECTIONS:
        raise SpecError(f"{name} must be one of: {', '.join(DIRECTIONS)}.")
    return str(value)


def arc_sweep(start_deg: float, end_deg: float, direction: str = "ccw") -> float:
    """Degrees travelled from start to end in that direction, always in (0, 360).

    A start equal to the end, or a whole turn apart, is refused: that shape is a
    circle, and drawing it as an arc would answer a different question than the
    one asked.
    """
    if direction not in DIRECTIONS:
        raise SpecError(f"direction must be one of: {', '.join(DIRECTIONS)}.")
    delta = (start_deg - end_deg) if direction == "cw" else (end_deg - start_deg)
    sweep = math.fmod(delta, 360.0)
    if sweep < 0:
        sweep += 360.0
    if sweep < MIN_SWEEP_DEG or 360.0 - sweep < MIN_SWEEP_DEG:
        raise SpecError(
            f"an arc from {start_deg:g} deg to {end_deg:g} deg is a full circle; use the circle operation for a "
            "complete round, or give two different angles for an arc."
        )
    return round(sweep, 6)


def _check_fields(op: Mapping[str, Any], kind: str) -> None:
    allowed = set(REQUIRED_FIELDS[kind]) | set(OPTIONAL_FIELDS[kind])
    missing = [name for name in REQUIRED_FIELDS[kind] if name not in op]
    if missing:
        raise SpecError(f"{kind} operation is missing: {', '.join(missing)}.")
    extra = sorted(set(op) - allowed)
    if extra:
        raise SpecError(f"{kind} operation has unsupported fields: {', '.join(extra)}.")


def _points(raw: Any) -> list[list[float]]:
    if not isinstance(raw, list) or not 2 <= len(raw) <= MAX_POINTS:
        raise SpecError(f"polyline points must be a list of 2-{MAX_POINTS} [x, y] pairs.")
    points: list[list[float]] = []
    for index, pair in enumerate(raw):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise SpecError(f"polyline point {index} must be [x, y].")
        points.append([_number(pair[0], f"points[{index}].x"), _number(pair[1], f"points[{index}].y")])
    for index in range(1, len(points)):
        if points[index] == points[index - 1]:
            raise SpecError(f"polyline point {index} repeats the previous point.")
    return points


def normalize_operation(raw: Any) -> dict:
    """Validate one operation and return a normalised copy (numbers rounded to 6 dp)."""
    if not isinstance(raw, Mapping):
        raise SpecError("each operation must be a JSON object.")
    kind = raw.get("op")
    if kind not in REQUIRED_FIELDS:
        raise SpecError(f"unsupported operation {kind!r}; supported: {', '.join(REQUIRED_FIELDS)}.")
    _check_fields(raw, kind)
    op: dict[str, Any] = {"op": kind}
    if kind == "line":
        x1, y1 = _number(raw["x1"], "x1"), _number(raw["y1"], "y1")
        x2, y2 = _number(raw["x2"], "x2"), _number(raw["y2"], "y2")
        if (x1, y1) == (x2, y2) or math.dist((x1, y1), (x2, y2)) < MIN_LENGTH:
            raise SpecError("line has zero length.")
        op.update(x1=x1, y1=y1, x2=x2, y2=y2)
    elif kind == "rectangle":
        x, y = _number(raw["x"], "x"), _number(raw["y"], "y")
        width, height = _number(raw["width"], "width"), _number(raw["height"], "height")
        if width <= 0 or height <= 0:
            raise SpecError("rectangle width and height must be positive.")
        op.update(x=x, y=y, width=width, height=height)
    elif kind == "circle":
        cx, cy = _number(raw["cx"], "cx"), _number(raw["cy"], "cy")
        radius = _number(raw["radius"], "radius")
        if radius <= 0:
            raise SpecError("circle radius must be positive.")
        op.update(cx=cx, cy=cy, radius=radius)
    elif kind == "polyline":
        op["points"] = _points(raw["points"])
        closed = raw.get("closed", False)
        if not isinstance(closed, bool):
            raise SpecError("polyline closed must be true or false.")
        op["closed"] = closed
    elif kind == "text":
        value = raw["value"]
        if not isinstance(value, str) or not 1 <= len(value) <= MAX_TEXT:
            raise SpecError(f"text value must be 1-{MAX_TEXT} characters.")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise SpecError("text value must not contain control characters.")
        op.update(x=_number(raw["x"], "x"), y=_number(raw["y"], "y"), value=value)
        if "height" in raw:
            height = _number(raw["height"], "height")
            if height <= 0:
                raise SpecError("text height must be positive.")
            op["height"] = height
        rotation = _number(raw.get("rotation", 0), "rotation", maximum=360)
        if abs(rotation) > 360:
            raise SpecError("text rotation must be within +/-360 degrees.")
        op["rotation"] = rotation
    elif kind == "symbol":
        name = raw["name"]
        if not isinstance(name, str) or not SYMBOL_RE.match(name):
            raise SpecError("symbol name must be 1-64 characters of letters, digits, dash or underscore.")
        scale = _number(raw.get("scale", 1), "scale", maximum=1000)
        if scale <= 0:
            raise SpecError("symbol scale must be positive.")
        rotation = _number(raw.get("rotation", 0), "rotation", maximum=360)
        op.update(name=name, x=_number(raw["x"], "x"), y=_number(raw["y"], "y"), scale=scale, rotation=rotation)
    elif kind == "arc":
        cx, cy = _number(raw["cx"], "cx"), _number(raw["cy"], "cy")
        radius = _number(raw["radius"], "radius")
        if radius <= 0:
            raise SpecError("arc radius must be positive.")
        start = normalize_angle(raw["start_deg"], "start_deg")
        end = normalize_angle(raw["end_deg"], "end_deg")
        direction = _direction(raw.get("direction", "ccw"))
        closed = _boolean(raw["closed"], "closed")
        arc_sweep(start, end, direction)  # refuses a whole turn here, not at the backend
        op.update(cx=cx, cy=cy, radius=radius, start_deg=start, end_deg=end, direction=direction, closed=closed)
    elif kind == "semicircle":
        cx, cy = _number(raw["cx"], "cx"), _number(raw["cy"], "cy")
        radius = _number(raw["radius"], "radius")
        if radius <= 0:
            raise SpecError("semicircle radius must be positive.")
        op.update(cx=cx, cy=cy, radius=radius, start_deg=normalize_angle(raw.get("start_deg", 0), "start_deg"),
                  direction=_direction(raw.get("direction", "ccw")), closed=_boolean(raw["closed"], "closed"))
    elif kind == "slot":
        cx, cy = _number(raw["cx"], "cx"), _number(raw["cy"], "cy")
        length = _number(raw["length"], "length")
        width = _number(raw["width"], "width")
        if width <= 0:
            raise SpecError("slot width must be positive.")
        if length <= width:
            raise SpecError("slot length must be greater than its width; use circle for a round hole.")
        op.update(cx=cx, cy=cy, length=length, width=width,
                  angle=normalize_angle(raw.get("angle", 0), "angle"))
    elif kind == "bolt_circle":
        cx, cy = _number(raw["cx"], "cx"), _number(raw["cy"], "cy")
        radius = _number(raw["radius"], "radius")
        hole = _number(raw["hole_radius"], "hole_radius")
        count = raw["count"]
        if isinstance(count, bool) or not isinstance(count, int):
            raise SpecError("bolt_circle count must be a whole number.")
        if not 2 <= count <= MAX_BOLT_COUNT:
            raise SpecError(f"bolt_circle count must be between 2 and {MAX_BOLT_COUNT}.")
        if radius <= 0:
            raise SpecError("bolt_circle pitch radius must be positive.")
        if hole <= 0:
            raise SpecError("bolt_circle hole_radius must be positive.")
        if hole >= radius:
            raise SpecError("bolt_circle hole_radius must be smaller than the pitch radius.")
        op.update(cx=cx, cy=cy, radius=radius, count=count, hole_radius=hole,
                  start_deg=normalize_angle(raw.get("start_deg", 0), "start_deg"))
    elif kind == "rounded_rectangle":
        x, y = _number(raw["x"], "x"), _number(raw["y"], "y")
        width, height = _number(raw["width"], "width"), _number(raw["height"], "height")
        radius = _number(raw["radius"], "radius")
        if width <= 0 or height <= 0:
            raise SpecError("rounded_rectangle width and height must be positive.")
        if radius <= 0:
            raise SpecError("rounded_rectangle radius must be positive; use rectangle for square corners.")
        if radius > min(width, height) / 2 + 1e-9:
            raise SpecError("rounded_rectangle radius must not exceed half of its shortest side.")
        op.update(x=x, y=y, width=width, height=height, radius=radius)
    elif kind == "dimension":
        x1, y1 = _number(raw["x1"], "x1"), _number(raw["y1"], "y1")
        x2, y2 = _number(raw["x2"], "x2"), _number(raw["y2"], "y2")
        if math.dist((x1, y1), (x2, y2)) < MIN_LENGTH:
            raise SpecError("dimension has zero length: its two points are the same.")
        op.update(x1=x1, y1=y1, x2=x2, y2=y2)
        if "offset" in raw:
            offset = _number(raw["offset"], "offset")
            if offset <= 0:
                raise SpecError("dimension offset must be positive.")
            op["offset"] = offset
        if "value" in raw:
            value = raw["value"]
            if not isinstance(value, str) or not 1 <= len(value) <= MAX_TEXT:
                raise SpecError(f"dimension value must be 1-{MAX_TEXT} characters.")
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
                raise SpecError("dimension value must not contain control characters.")
            op["value"] = value
        if "height" in raw:
            height = _number(raw["height"], "height")
            if height <= 0:
                raise SpecError("dimension height must be positive.")
            op["height"] = height
    if "layer" in raw:
        op["layer"] = _layer(raw["layer"])
    for key in EXTRA_FIELDS:
        if key in raw:
            value = raw[key]
            if not isinstance(value, str) or not REQUIREMENT_ID_RE.match(value):
                raise SpecError(f"{key} must be a requirement id such as R3.")
            op[key] = value
    return op


@dataclass(frozen=True)
class Sheet:
    width: float
    height: float
    margin: float = 0.0

    @staticmethod
    def from_dict(raw: Any) -> "Sheet":
        if not isinstance(raw, Mapping):
            raise SpecError("sheet must be an object with width, height and optional margin.")
        extra = sorted(set(raw) - set(SHEET_FIELDS))
        if extra:
            raise SpecError(f"sheet has unsupported fields: {', '.join(extra)}.")
        if "width" not in raw or "height" not in raw:
            raise SpecError("sheet needs width and height.")
        width = _number(raw["width"], "sheet.width")
        height = _number(raw["height"], "sheet.height")
        margin = _number(raw.get("margin", 0), "sheet.margin")
        if width <= 0 or height <= 0:
            raise SpecError("sheet width and height must be positive.")
        if margin < 0 or margin * 2 >= min(width, height):
            raise SpecError("sheet margin must be >= 0 and smaller than half the sheet.")
        return Sheet(width=width, height=height, margin=margin)

    def to_dict(self) -> dict:
        return {"width": self.width, "height": self.height, "margin": self.margin}


@dataclass(frozen=True)
class Spec:
    """A validated, immutable drawing specification."""

    operations: tuple[dict, ...]
    units: str = "unitless"
    sheet: Sheet | None = None
    meta: Mapping[str, Any] = field(default_factory=dict)
    spec_version: int = SPEC_VERSION

    # -- construction --------------------------------------------------
    @staticmethod
    def from_dict(raw: Any, *, max_operations: int = MAX_OPERATIONS) -> "Spec":
        if not isinstance(raw, Mapping):
            raise SpecError("the drawing spec must be a JSON object.")
        extra = sorted(set(raw) - set(TOP_LEVEL_FIELDS))
        if extra:
            raise SpecError(f"unsupported top-level fields: {', '.join(extra)}.")
        operations = raw.get("operations")
        if not isinstance(operations, list):
            raise SpecError("the spec needs an 'operations' list.")
        if not 1 <= len(operations) <= max_operations:
            raise SpecError(
                f"expected 1-{max_operations} operations, got {len(operations)}. "
                "An empty plan means the request was not understood or needs information."
            )
        units = raw.get("units", "unitless")
        if units not in UNITS_TO_MM:
            raise SpecError(f"units must be one of: {', '.join(UNITS)}.")
        sheet = Sheet.from_dict(raw["sheet"]) if raw.get("sheet") is not None else None
        meta = raw.get("meta") or {}
        if not isinstance(meta, Mapping):
            raise SpecError("meta must be an object.")
        return Spec(
            operations=tuple(normalize_operation(op) for op in operations),
            units=units,
            sheet=sheet,
            meta=dict(meta),
        )

    @staticmethod
    def from_json(text: str | bytes, *, max_bytes: int = 256 * 1024) -> "Spec":
        if isinstance(text, bytes):
            if len(text) > max_bytes:
                raise SpecError("the spec JSON is too large.")
            text = text.decode("utf-8")
        elif len(text.encode("utf-8")) > max_bytes:
            raise SpecError("the spec JSON is too large.")
        try:
            raw = json.loads(text, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
        except json.JSONDecodeError as exc:
            raise SpecError(f"invalid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}.") from exc
        return Spec.from_dict(raw)

    # -- helpers -------------------------------------------------------
    def to_dict(self) -> dict:
        data: dict[str, Any] = {"spec_version": self.spec_version, "units": self.units, "operations": [dict(op) for op in self.operations]}
        if self.sheet is not None:
            data["sheet"] = self.sheet.to_dict()
        if self.meta:
            data["meta"] = dict(self.meta)
        return data

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent) + "\n"

    def with_operations(self, operations: Iterable[Mapping[str, Any]]) -> "Spec":
        return replace(self, operations=tuple(normalize_operation(op) for op in operations))

    def with_units(self, units: str) -> "Spec":
        if units not in UNITS_TO_MM:
            raise SpecError(f"units must be one of: {', '.join(UNITS)}.")
        return replace(self, units=units)

    @property
    def op_count(self) -> int:
        return len(self.operations)

    def kinds(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for op in self.operations:
            counts[op["op"]] = counts.get(op["op"], 0) + 1
        return counts

    def unit_scale_to_mm(self) -> float:
        return UNITS_TO_MM[self.units]


def _unique_pairs(pairs):
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise SpecError(f"duplicate JSON field: {key}.")
        result[key] = value
    return result


def _reject_constant(token: str):
    raise SpecError(f"invalid numeric constant: {token}.")


def schema(profile: str = "full") -> dict:
    """JSON Schema for the spec, handed to a model as its structured-output format.

    ``profile="full"`` describes the rules most tightly: anchored ``pattern``,
    ``const``, ``exclusiveMinimum`` and a ``$schema`` declaration.
    ``profile="plain"`` keeps the same drawing shape and drops the keywords a
    server's schema-to-grammar step can refuse: no ``pattern``, ``const``
    written as a one-value ``enum``, ``exclusiveMinimum`` written as
    ``minimum``, and no ``$schema`` or ``title``.

    Validation does not move with the profile. A reply is checked against
    :data:`LAYER_RE`, :data:`SYMBOL_RE` and the numeric rules in this module
    whatever the model was shown, so the plain profile cannot let an
    out-of-rule layer name or a zero width through. ``cadai probe`` reports
    which profile a server accepts.
    """
    if profile not in SCHEMA_PROFILES:
        raise ValueError(f"unknown schema profile {profile!r}; choose one of {', '.join(SCHEMA_PROFILES)}")
    plain = profile == "plain"
    number = {"type": "number", "minimum": -MAX_COORD, "maximum": MAX_COORD}
    point = {"type": "array", "items": number, "minItems": 2, "maxItems": 2}
    layer = {"type": "string"} if plain else {"type": "string", "pattern": SCHEMA_LAYER_PATTERN}
    symbol = {"type": "string"} if plain else {"type": "string", "pattern": SCHEMA_SYMBOL_PATTERN}

    def positive(maximum: float) -> dict:
        if plain:
            return {"type": "number", "minimum": 0, "maximum": maximum}
        return {"type": "number", "exclusiveMinimum": 0, "maximum": maximum}

    def kind(value: str) -> dict:
        return {"enum": [value]} if plain else {"const": value}

    document = {
        "type": "object",
        "additionalProperties": False,
        "required": ["operations"],
        "properties": {
            "spec_version": {"type": "integer", "enum": [SPEC_VERSION]},
            "units": {"type": "string", "enum": list(UNITS)},
            "sheet": {
                "type": "object",
                "additionalProperties": False,
                "required": ["width", "height"],
                "properties": {"width": positive(MAX_COORD), "height": positive(MAX_COORD),
                               "margin": {"type": "number", "minimum": 0}},
            },
            "meta": {"type": "object"},
            "operations": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_OPERATIONS,
                "items": {
                    "anyOf": [
                        {"type": "object", "additionalProperties": False, "required": ["op", "x1", "y1", "x2", "y2"],
                         "properties": {"op": kind("line"), "x1": number, "y1": number, "x2": number,
                                        "y2": number, "layer": layer}},
                        {"type": "object", "additionalProperties": False, "required": ["op", "x", "y", "width", "height"],
                         "properties": {"op": kind("rectangle"), "x": number, "y": number,
                                        "width": positive(MAX_COORD), "height": positive(MAX_COORD), "layer": layer}},
                        {"type": "object", "additionalProperties": False, "required": ["op", "cx", "cy", "radius"],
                         "properties": {"op": kind("circle"), "cx": number, "cy": number,
                                        "radius": positive(MAX_COORD), "layer": layer}},
                        {"type": "object", "additionalProperties": False, "required": ["op", "points"],
                         "properties": {"op": kind("polyline"),
                                        "points": {"type": "array", "minItems": 2, "maxItems": MAX_POINTS, "items": point},
                                        "closed": {"type": "boolean"}, "layer": layer}},
                        {"type": "object", "additionalProperties": False, "required": ["op", "x", "y", "value"],
                         "properties": {"op": kind("text"), "x": number, "y": number,
                                        "value": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT},
                                        "height": positive(MAX_COORD),
                                        "rotation": {"type": "number", "minimum": -360, "maximum": 360}, "layer": layer}},
                        {"type": "object", "additionalProperties": False, "required": ["op", "name", "x", "y"],
                         "properties": {"op": kind("symbol"), "name": symbol, "x": number, "y": number,
                                        "scale": positive(1000),
                                        "rotation": {"type": "number", "minimum": -360, "maximum": 360}, "layer": layer}},
                        # Arcs and the composites. The wire schema describes the
                        # same rules validation enforces: "closed" is required on
                        # an arc so a half circle cannot arrive without saying
                        # whether it is open or closed with its diameter.
                        {"type": "object", "additionalProperties": False,
                         "required": ["op", "cx", "cy", "radius", "start_deg", "end_deg", "closed"],
                         "properties": {"op": kind("arc"), "cx": number, "cy": number, "radius": positive(MAX_COORD),
                                        "start_deg": {"type": "number"}, "end_deg": {"type": "number"},
                                        "direction": {"enum": list(DIRECTIONS)},
                                        "closed": {"type": "boolean"}, "layer": layer}},
                        {"type": "object", "additionalProperties": False,
                         "required": ["op", "cx", "cy", "radius", "closed"],
                         "properties": {"op": kind("semicircle"), "cx": number, "cy": number,
                                        "radius": positive(MAX_COORD), "start_deg": {"type": "number"},
                                        "direction": {"enum": list(DIRECTIONS)},
                                        "closed": {"type": "boolean"}, "layer": layer}},
                        {"type": "object", "additionalProperties": False,
                         "required": ["op", "cx", "cy", "length", "width"],
                         "properties": {"op": kind("slot"), "cx": number, "cy": number,
                                        "length": positive(MAX_COORD), "width": positive(MAX_COORD),
                                        "angle": {"type": "number"}, "layer": layer}},
                        {"type": "object", "additionalProperties": False,
                         "required": ["op", "cx", "cy", "radius", "count", "hole_radius"],
                         "properties": {"op": kind("bolt_circle"), "cx": number, "cy": number,
                                        "radius": positive(MAX_COORD),
                                        "count": {"type": "integer", "minimum": 2, "maximum": MAX_BOLT_COUNT},
                                        "hole_radius": positive(MAX_COORD), "start_deg": {"type": "number"},
                                        "layer": layer}},
                        {"type": "object", "additionalProperties": False,
                         "required": ["op", "x", "y", "width", "height", "radius"],
                         "properties": {"op": kind("rounded_rectangle"), "x": number, "y": number,
                                        "width": positive(MAX_COORD), "height": positive(MAX_COORD),
                                        "radius": positive(MAX_COORD), "layer": layer}},
                        {"type": "object", "additionalProperties": False,
                         "required": ["op", "x1", "y1", "x2", "y2"],
                         "properties": {"op": kind("dimension"), "x1": number, "y1": number,
                                        "x2": number, "y2": number, "offset": positive(MAX_COORD),
                                        "value": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT},
                                        "height": positive(MAX_COORD), "layer": layer}},
                    ]
                },
            },
        },
    }
    if plain:
        return document
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": "cadai drawing spec", **document}

def schema_patterns(node: Any | None = None, *, profile: str = "full") -> list[str]:
    """Every ``pattern`` string in the model-facing schema, in document order.

    ``cadai probe`` uses this to prove the schema a server receives is
    acceptable before an engineer blames the model for a 400.
    """
    found: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            pattern = value.get("pattern")
            if isinstance(pattern, str):
                found.append(pattern)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(schema(profile) if node is None else node)
    return found
