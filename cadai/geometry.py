"""Backend-neutral geometry: spec operations -> drawable primitives.

Primitives are plain dicts so a backend written in any language can consume
them. A primitive is one of:

    {"kind": "line", "x1", "y1", "x2", "y2", "layer"}
    {"kind": "circle", "cx", "cy", "radius", "layer"}
    {"kind": "polyline", "points": [[x, y], ...], "closed": bool, "layer"}
    {"kind": "text", "x", "y", "value", "height", "rotation", "layer"}

Rectangles are expanded into four independent lines: every backend that can
draw a line can therefore draw a rectangle, and V8i line creation is the API
surface that is best documented.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Iterable, Mapping, Sequence

from .specification import Spec, SpecError

DEFAULT_LAYER = "0"
KINDS = ("line", "circle", "polyline", "text")


def _layer(op: Mapping[str, Any]) -> str:
    return op.get("layer") or DEFAULT_LAYER


def expand_rectangle(op: Mapping[str, Any]) -> list[dict]:
    x, y, w, h = op["x"], op["y"], op["width"], op["height"]
    layer = _layer(op)
    corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    return [
        {"kind": "line", "x1": a[0], "y1": a[1], "x2": b[0], "y2": b[1], "layer": layer}
        for a, b in zip(corners, corners[1:] + corners[:1])
    ]


def compile_spec(spec: Spec, *, library: Mapping[str, Any] | None = None) -> list[dict]:
    """Turn a validated spec into ordered primitives. Raises SpecError when a symbol is unknown."""
    primitives: list[dict] = []
    for op in spec.operations:
        kind = op["op"]
        layer = _layer(op)
        if kind == "line":
            primitives.append({"kind": "line", "x1": op["x1"], "y1": op["y1"], "x2": op["x2"], "y2": op["y2"], "layer": layer})
        elif kind == "rectangle":
            primitives.extend(expand_rectangle(op))
        elif kind == "circle":
            primitives.append({"kind": "circle", "cx": op["cx"], "cy": op["cy"], "radius": op["radius"], "layer": layer})
        elif kind == "polyline":
            points = [list(point) for point in op["points"]]
            if op.get("closed") and points[0] != points[-1]:
                points.append(list(points[0]))
            primitives.append({"kind": "polyline", "points": points, "closed": bool(op.get("closed")), "layer": layer})
        elif kind == "text":
            if "height" not in op:
                raise SpecError("text operations need a height; the rules step sets one from the company minimum.")
            primitives.append({"kind": "text", "x": op["x"], "y": op["y"], "value": op["value"],
                               "height": op["height"], "rotation": op.get("rotation", 0), "layer": layer})
        elif kind == "symbol":
            from .symbols import expand_symbol  # local import keeps geometry dependency-free
            primitives.extend(expand_symbol(op, library or {}))
        else:  # pragma: no cover - guarded by specification.normalize_operation
            raise SpecError(f"unsupported operation {kind!r}.")
    return primitives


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
    return round(total, 6)


def supported_kinds(primitives: Sequence[Mapping[str, Any]]) -> set[str]:
    return {prim["kind"] for prim in primitives}
