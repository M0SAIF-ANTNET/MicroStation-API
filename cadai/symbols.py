"""Symbol library: reusable blocks expanded into plain geometry.

A library file is JSON:

    {"name": "basic", "symbols": {"door_900": {"description": "...",
      "geometry": [{"kind": "line", ...}, {"kind": "circle", ...}]}}}

Symbol geometry is authored in the symbol's own coordinate system; an
operation's ``x``/``y``/``scale``/``rotation`` place it on the drawing.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping

from .specification import SpecError

ALLOWED_KINDS = ("line", "circle", "arc", "polyline", "text", "rectangle")


def load_library_file(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("symbols"), dict):
        raise SpecError(f"{path}: symbol library needs a 'symbols' object.")
    name = data.get("name") or Path(path).stem
    return {"name": name, "symbols": data["symbols"]}


def load_library(paths: Iterable[str | Path]) -> dict[str, Any]:
    """Merge several library files into ``{"symbol_name": {"geometry": [...], ...}}``."""
    merged: dict[str, Any] = {}
    for path in paths:
        for name, definition in load_library_file(path)["symbols"].items():
            if name in merged:
                raise SpecError(f"symbol {name!r} is defined twice.")
            geometry = definition.get("geometry") if isinstance(definition, dict) else None
            if not isinstance(geometry, list) or not geometry:
                raise SpecError(f"symbol {name!r} needs a non-empty geometry list.")
            for prim in geometry:
                if not isinstance(prim, dict) or prim.get("kind") not in ALLOWED_KINDS:
                    raise SpecError(f"symbol {name!r} has an unsupported primitive.")
            merged[name] = {"description": definition.get("description", ""), "geometry": geometry}
    return merged


def _rotate(x: float, y: float, degrees: float) -> tuple[float, float]:
    if not degrees:
        return x, y
    angle = math.radians(degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    return x * cos - y * sin, x * sin + y * cos


def expand_symbol(op: Mapping[str, Any], library: Mapping[str, Any]) -> list[dict]:
    name = op["name"]
    if name not in library:
        raise SpecError(f"unknown symbol {name!r}; available: {', '.join(sorted(library)) or 'none'}.")
    scale = float(op.get("scale", 1))
    rotation = float(op.get("rotation", 0))
    origin_x, origin_y = op["x"], op["y"]
    layer = op.get("layer") or "0"
    primitives: list[dict] = []

    def place(x: float, y: float) -> tuple[float, float]:
        rx, ry = _rotate(x * scale, y * scale, rotation)
        return round(origin_x + rx, 6), round(origin_y + ry, 6)

    for prim in library[name]["geometry"]:
        kind = prim["kind"]
        if kind == "line":
            x1, y1 = place(prim["x1"], prim["y1"])
            x2, y2 = place(prim["x2"], prim["y2"])
            primitives.append({"kind": "line", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "layer": prim.get("layer", layer)})
        elif kind == "circle":
            cx, cy = place(prim["cx"], prim["cy"])
            primitives.append({"kind": "circle", "cx": cx, "cy": cy, "radius": round(prim["radius"] * scale, 6),
                               "layer": prim.get("layer", layer)})
        elif kind == "arc":
            # A placed arc keeps its shape: the centre moves, the radius scales
            # and both angles turn with the symbol. Rotation never flips the
            # direction, because a symbol is placed, not mirrored.
            cx, cy = place(prim["cx"], prim["cy"])
            start = round((float(prim["start_deg"]) + rotation) % 360.0, 6)
            end = round((float(prim["end_deg"]) + rotation) % 360.0, 6)
            radius = round(prim["radius"] * scale, 6)
            primitives.append({"kind": "arc", "cx": cx, "cy": cy, "radius": radius,
                               "start_deg": start, "end_deg": end,
                               "direction": prim.get("direction", "ccw"), "layer": prim.get("layer", layer)})
            if prim.get("closed"):
                a0, a1 = math.radians(start), math.radians(end)
                primitives.append({"kind": "line",
                                   "x1": round(cx + radius * math.cos(a0), 6),
                                   "y1": round(cy + radius * math.sin(a0), 6),
                                   "x2": round(cx + radius * math.cos(a1), 6),
                                   "y2": round(cy + radius * math.sin(a1), 6),
                                   "layer": prim.get("layer", layer)})
        elif kind == "polyline":
            points = [list(place(point[0], point[1])) for point in prim["points"]]
            primitives.append({"kind": "polyline", "points": points, "closed": bool(prim.get("closed")),
                               "layer": prim.get("layer", layer)})
        elif kind == "rectangle":
            x, y = place(prim["x"], prim["y"])
            corners = [(x, y), (x + prim["width"] * scale, y),
                       (x + prim["width"] * scale, y + prim["height"] * scale), (x, y + prim["height"] * scale)]
            if rotation:
                corners = [place(prim["x"] + dx / scale, prim["y"] + dy / scale) for dx, dy in
                           [(0, 0), (prim["width"], 0), (prim["width"], prim["height"]), (0, prim["height"])]]
            for a, b in zip(corners, corners[1:] + corners[:1]):
                primitives.append({"kind": "line", "x1": a[0], "y1": a[1], "x2": b[0], "y2": b[1],
                                   "layer": prim.get("layer", layer)})
        elif kind == "text":
            x, y = place(prim["x"], prim["y"])
            primitives.append({"kind": "text", "x": x, "y": y, "value": prim["value"],
                               "height": round(prim.get("height", 2.5) * scale, 6),
                               "rotation": prim.get("rotation", 0) + rotation, "layer": prim.get("layer", layer)})
    return primitives
