"""Backend-neutral geometry: spec operations -> drawable primitives.

Primitives are plain dicts so a backend written in any language can consume
them. A primitive is one of:

    {"kind": "line", "x1", "y1", "x2", "y2", "layer"}
    {"kind": "circle", "cx", "cy", "radius", "layer"}
    {"kind": "arc", "cx", "cy", "radius", "start_deg", "end_deg", "direction", "closed", "layer"}
    {"kind": "polyline", "points": [[x, y], ...], "closed": bool, "layer"}
    {"kind": "text", "x", "y", "value", "height", "rotation", "layer"}

Rectangles are expanded into four independent lines: every backend that can
draw a line can therefore draw a rectangle, and V8i line creation is the API
surface that is best documented.

Arcs stay arcs. An arc is one curve, not a fan of short lines, so a DXF reader
shows one ARC entity, the SVG shows one path and the drawing stays small. A
closed arc also emits its chord as a line: that is what makes a closed
semicircle a half disc with its diameter drawn, and it is why the difference
between an open and a closed half circle is visible in every backend.

The parameterised composites - semicircle, slot, bolt circle, rounded rectangle
and linear dimension - are expanded here, once. Every backend that can draw a
line, an arc, a circle and text can therefore draw all of them.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Iterable, Mapping, Sequence

from .specification import UNITS_TO_MM, Spec, SpecError
from .specification import arc_sweep as _arc_sweep

DEFAULT_LAYER = "0"
KINDS = ("line", "circle", "arc", "polyline", "text")

# Annotation sizes in millimetres, converted to the drawing's units when a
# composite does not carry its own height or offset.
MM_TEXT_HEIGHT = 3.5
MM_DIMENSION_OFFSET = 10.0


def _layer(op: Mapping[str, Any]) -> str:
    return op.get("layer") or DEFAULT_LAYER


def _polar(cx: float, cy: float, radius: float, degrees: float) -> tuple[float, float]:
    angle = math.radians(degrees)
    return round(cx + radius * math.cos(angle), 6), round(cy + radius * math.sin(angle), 6)


def _arc_primitive(cx: float, cy: float, radius: float, start_deg: float, end_deg: float, *,
                   direction: str, layer: str) -> dict:
    return {"kind": "arc", "cx": round(cx, 6), "cy": round(cy, 6), "radius": round(radius, 6),
            "start_deg": round(start_deg % 360.0, 6), "end_deg": round(end_deg % 360.0, 6),
            "direction": direction, "layer": layer}


def _arc_with_chord(cx: float, cy: float, radius: float, start_deg: float, end_deg: float, *,
                    direction: str, closed: bool, layer: str) -> list[dict]:
    """An arc, plus its chord as a separate line when the arc is closed.

    The chord is geometry, not a backend convention: a closed half circle is an
    arc and a diameter, and every backend that can draw a line and an arc draws
    both without knowing anything about arcs being "closed".
    """
    primitives = [_arc_primitive(cx, cy, radius, start_deg, end_deg, direction=direction, layer=layer)]
    if closed:
        x0, y0 = _polar(cx, cy, radius, start_deg)
        x1, y1 = _polar(cx, cy, radius, end_deg)
        primitives.append({"kind": "line", "x1": x0, "y1": y0, "x2": x1, "y2": y1, "layer": layer})
    return primitives


def arc_sweep(prim: Mapping[str, Any]) -> float:
    """Degrees travelled by an arc primitive (shared by every backend)."""
    return _arc_sweep(float(prim["start_deg"]), float(prim["end_deg"]), prim.get("direction", "ccw"))


def expand_rectangle(op: Mapping[str, Any]) -> list[dict]:
    x, y, w, h = op["x"], op["y"], op["width"], op["height"]
    layer = _layer(op)
    corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    return [
        {"kind": "line", "x1": a[0], "y1": a[1], "x2": b[0], "y2": b[1], "layer": layer}
        for a, b in zip(corners, corners[1:] + corners[:1])
    ]


def expand_arc(op: Mapping[str, Any]) -> list[dict]:
    return _arc_with_chord(op["cx"], op["cy"], op["radius"], op["start_deg"], op["end_deg"],
                           direction=op.get("direction", "ccw"), closed=bool(op["closed"]), layer=_layer(op))


def expand_semicircle(op: Mapping[str, Any]) -> list[dict]:
    start = float(op.get("start_deg", 0.0))
    return _arc_with_chord(op["cx"], op["cy"], op["radius"], start, (start + 180.0) % 360.0,
                           direction=op.get("direction", "ccw"), closed=bool(op["closed"]), layer=_layer(op))


def expand_slot(op: Mapping[str, Any]) -> list[dict]:
    """An obround: two straight sides and two half-circle ends."""
    cx, cy = op["cx"], op["cy"]
    length, width = op["length"], op["width"]
    radius = width / 2.0
    half = length / 2.0 - radius
    angle = float(op.get("angle", 0.0))
    layer = _layer(op)
    ux, uy = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    nx, ny = -uy, ux
    left = (cx - ux * half, cy - uy * half)
    right = (cx + ux * half, cy + uy * half)
    primitives = [
        {"kind": "line", "x1": round(left[0] + nx * radius, 6), "y1": round(left[1] + ny * radius, 6),
         "x2": round(right[0] + nx * radius, 6), "y2": round(right[1] + ny * radius, 6), "layer": layer},
        {"kind": "line", "x1": round(left[0] - nx * radius, 6), "y1": round(left[1] - ny * radius, 6),
         "x2": round(right[0] - nx * radius, 6), "y2": round(right[1] - ny * radius, 6), "layer": layer},
    ]
    primitives.append(_arc_primitive(left[0], left[1], radius, angle + 90.0, angle + 270.0,
                                     direction="ccw", layer=layer))
    primitives.append(_arc_primitive(right[0], right[1], radius, angle + 270.0, angle + 90.0,
                                     direction="ccw", layer=layer))
    return primitives


def expand_bolt_circle(op: Mapping[str, Any]) -> list[dict]:
    cx, cy, pitch = op["cx"], op["cy"], op["radius"]
    count = int(op["count"])
    start = float(op.get("start_deg", 0.0))
    layer = _layer(op)
    step = 360.0 / count
    holes = []
    for index in range(count):
        hx, hy = _polar(cx, cy, pitch, start + index * step)
        holes.append({"kind": "circle", "cx": hx, "cy": hy, "radius": round(float(op["hole_radius"]), 6),
                      "layer": layer})
    return holes


def expand_rounded_rectangle(op: Mapping[str, Any]) -> list[dict]:
    x, y, w, h, r = op["x"], op["y"], op["width"], op["height"], op["radius"]
    layer = _layer(op)
    primitives: list[dict] = []
    edges = [
        ((x + r, y), (x + w - r, y)),
        ((x + w, y + r), (x + w, y + h - r)),
        ((x + w - r, y + h), (x + r, y + h)),
        ((x, y + h - r), (x, y + r)),
    ]
    for a, b in edges:
        if math.dist(a, b) < 1e-9:
            continue  # a fully rounded side: the two corner arcs meet
        primitives.append({"kind": "line", "x1": round(a[0], 6), "y1": round(a[1], 6),
                           "x2": round(b[0], 6), "y2": round(b[1], 6), "layer": layer})
    corners = [
        (x + w - r, y + r, -90.0, 0.0),
        (x + w - r, y + h - r, 0.0, 90.0),
        (x + r, y + h - r, 90.0, 180.0),
        (x + r, y + r, 180.0, 270.0),
    ]
    for ccx, ccy, start, end in corners:
        primitives.append(_arc_primitive(ccx, ccy, r, start, end, direction="ccw", layer=layer))
    return primitives


def _format_length(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text or "0"


def expand_dimension(op: Mapping[str, Any], *, text_height: float, default_offset: float) -> list[dict]:
    """An aligned linear dimension: extension lines, dimension line, ticks, text.

    Nothing is scaled and nothing is measured from the model's word: the number
    printed is the distance between the two points, unless the operation states
    its own value.
    """
    x1, y1, x2, y2 = op["x1"], op["y1"], op["x2"], op["y2"]
    length = math.dist((x1, y1), (x2, y2))
    if length < 1e-9:
        raise SpecError("dimension has zero length: its two points are the same.")
    angle = math.degrees(math.atan2(y2 - y1, x2 - x1))
    ux, uy = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    nx, ny = -uy, ux
    offset = float(op.get("offset", default_offset))
    height = float(op.get("height", text_height))
    layer = _layer(op)
    gap = height * 0.25
    overshoot = height * 0.6
    q1 = (x1 + nx * offset, y1 + ny * offset)
    q2 = (x2 + nx * offset, y2 + ny * offset)

    def line(a, b) -> dict:
        return {"kind": "line", "x1": round(a[0], 6), "y1": round(a[1], 6),
                "x2": round(b[0], 6), "y2": round(b[1], 6), "layer": layer}

    primitives = [
        line((x1 + nx * gap, y1 + ny * gap), (q1[0] + nx * overshoot, q1[1] + ny * overshoot)),
        line((x2 + nx * gap, y2 + ny * gap), (q2[0] + nx * overshoot, q2[1] + ny * overshoot)),
        line(q1, q2),
    ]
    # Architectural 45 degree ticks at both ends, aligned with the dimension line.
    tx, ty = (ux + nx), (uy + ny)
    norm = math.hypot(tx, ty) or 1.0
    tx, ty = tx / norm, ty / norm
    half = height * 0.5
    for qx, qy in (q1, q2):
        primitives.append(line((qx - tx * half, qy - ty * half), (qx + tx * half, qy + ty * half)))
    # The number sits clear of its own dimension line. A baseline closer than a
    # text height leaves the glyph bodies straddling the line - the "160" read
    # as if it had been struck through - so the baseline is placed 1.15 text
    # heights away and the glyph body still keeps a gap on the side it grows
    # towards.
    text_gap = height * 1.15
    mid = ((q1[0] + q2[0]) / 2.0 + nx * text_gap, (q1[1] + q2[1]) / 2.0 + ny * text_gap)
    # Readable from the bottom or the right, never upside down: a dimension
    # drawn right-to-left or top-to-bottom still prints its number upright.
    rotation = angle
    if rotation > 90.0:
        rotation -= 180.0
    elif rotation <= -90.0:
        rotation += 180.0
    primitives.append({"kind": "text", "x": round(mid[0], 6), "y": round(mid[1], 6),
                       "value": op.get("value") or _format_length(length),
                       "height": round(height, 6), "rotation": round(rotation, 6), "layer": layer})
    return primitives


def _tagged(primitives: list[dict], origin: Mapping[str, Any]) -> list[dict]:
    """Give every primitive the operation it came from, so a viewer can point back."""
    for prim in primitives:
        prim.update(origin)
    return primitives


def compile_spec(spec: Spec, *, library: Mapping[str, Any] | None = None) -> list[dict]:
    """Turn a validated spec into ordered primitives. Raises SpecError when a symbol is unknown."""
    to_mm = UNITS_TO_MM.get(spec.units, 1.0)
    default_text = MM_TEXT_HEIGHT / to_mm
    default_offset = MM_DIMENSION_OFFSET / to_mm
    primitives: list[dict] = []
    for index, op in enumerate(spec.operations):
        kind = op["op"]
        layer = _layer(op)
        origin = {"requirement": op.get("requirement") or "", "operation": index}
        if kind == "line":
            primitives.append({"kind": "line", "x1": op["x1"], "y1": op["y1"], "x2": op["x2"], "y2": op["y2"], "layer": layer, **origin})
        elif kind == "rectangle":
            primitives.extend(_tagged(expand_rectangle(op), origin))
        elif kind == "circle":
            primitives.append({"kind": "circle", "cx": op["cx"], "cy": op["cy"], "radius": op["radius"], "layer": layer, **origin})
        elif kind == "arc":
            primitives.extend(_tagged(expand_arc(op), origin))
        elif kind == "semicircle":
            primitives.extend(_tagged(expand_semicircle(op), origin))
        elif kind == "slot":
            primitives.extend(_tagged(expand_slot(op), origin))
        elif kind == "bolt_circle":
            primitives.extend(_tagged(expand_bolt_circle(op), origin))
        elif kind == "rounded_rectangle":
            primitives.extend(_tagged(expand_rounded_rectangle(op), origin))
        elif kind == "dimension":
            primitives.extend(_tagged(expand_dimension(op, text_height=default_text,
                                                       default_offset=default_offset), origin))
        elif kind == "polyline":
            points = [list(point) for point in op["points"]]
            if op.get("closed") and points[0] != points[-1]:
                points.append(list(points[0]))
            primitives.append({"kind": "polyline", "points": points, "closed": bool(op.get("closed")),
                               "layer": layer, **origin})
        elif kind == "text":
            if "height" not in op:
                raise SpecError("text operations need a height; the rules step sets one from the company minimum.")
            primitives.append({"kind": "text", "x": op["x"], "y": op["y"], "value": op["value"],
                               "height": op["height"], "rotation": op.get("rotation", 0), "layer": layer,
                               **origin})
        elif kind == "symbol":
            from .symbols import expand_symbol  # local import keeps geometry dependency-free
            primitives.extend(_tagged(expand_symbol(op, library or {}), origin))
        else:  # pragma: no cover - guarded by specification.normalize_operation
            raise SpecError(f"unsupported operation {kind!r}.")
    return primitives


def _swept_axes(prim: Mapping[str, Any]) -> list[float]:
    """The 0/90/180/270 degree axes an arc actually passes through."""
    start = float(prim["start_deg"])
    sweep = arc_sweep(prim)
    clockwise = prim.get("direction", "ccw") == "cw"
    axes = []
    for axis in (0.0, 90.0, 180.0, 270.0):
        travelled = (start - axis) % 360.0 if clockwise else (axis - start) % 360.0
        if travelled <= sweep + 1e-9:
            axes.append(axis)
    return axes


def arc_points(prim: Mapping[str, Any]) -> list[tuple[float, float]]:
    """The points that bound an arc's extent: both ends plus every axis it crosses."""
    cx, cy, radius = prim["cx"], prim["cy"], prim["radius"]
    angles = [float(prim["start_deg"]), float(prim["end_deg"]), *_swept_axes(prim)]
    return [_polar(cx, cy, radius, angle) for angle in angles]


def bbox(primitives: Sequence[Mapping[str, Any]]) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for prim in primitives:
        kind = prim["kind"]
        if kind == "line":
            xs += [prim["x1"], prim["x2"]]
            ys += [prim["y1"], prim["y2"]]
        elif kind == "circle":
            xs += [prim["cx"] - prim["radius"], prim["cx"] + prim["radius"]]
            ys += [prim["cy"] - prim["radius"], prim["cy"] + prim["radius"]]
        elif kind == "arc":
            for x, y in arc_points(prim):
                xs.append(x)
                ys.append(y)
        elif kind == "polyline":
            for point in prim["points"]:
                xs.append(point[0])
                ys.append(point[1])
        elif kind == "text":
            xs.append(prim["x"])
            ys.append(prim["y"])
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def bounds_report(primitives: Sequence[Mapping[str, Any]]) -> dict:
    box = bbox(primitives)
    if box is None:
        return {"empty": True}
    min_x, min_y, max_x, max_y = box
    return {"empty": False, "min_x": min_x, "min_y": min_y, "max_x": max_x, "max_y": max_y,
            "width": round(max_x - min_x, 6), "height": round(max_y - min_y, 6)}


def counts(primitives: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    tally: dict[str, int] = {}
    for prim in primitives:
        tally[prim["kind"]] = tally.get(prim["kind"], 0) + 1
    return tally


def canonical(primitives: Sequence[Mapping[str, Any]]) -> str:
    return json.dumps(list(primitives), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(primitives: Sequence[Mapping[str, Any]]) -> str:
    return hashlib.sha256(canonical(primitives).encode("utf-8")).hexdigest()


def segment_length(prim: Mapping[str, Any]) -> float:
    return math.dist((prim["x1"], prim["y1"]), (prim["x2"], prim["y2"]))


def arc_length(prim: Mapping[str, Any]) -> float:
    return float(prim["radius"]) * math.radians(arc_sweep(prim))


def total_length(primitives: Iterable[Mapping[str, Any]]) -> float:
    total = 0.0
    for prim in primitives:
        if prim["kind"] == "line":
            total += segment_length(prim)
        elif prim["kind"] == "polyline":
            points = prim["points"]
            total += sum(math.dist(points[i], points[i + 1]) for i in range(len(points) - 1))
        elif prim["kind"] == "circle":
            total += 2 * math.pi * prim["radius"]
        elif prim["kind"] == "arc":
            total += arc_length(prim)
    return round(total, 6)


def supported_kinds(primitives: Sequence[Mapping[str, Any]]) -> set[str]:
    return {prim["kind"] for prim in primitives}
