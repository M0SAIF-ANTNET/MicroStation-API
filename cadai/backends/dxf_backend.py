"""Minimal DXF R12 writer: proof that a second CAD program needs no new pipeline.

Useful for AutoCAD, BricsCAD, ZWCAD and any viewer. Note that DXF R12 is an
ANSI-era format; non-Latin text needs a newer DXF version or a font mapping,
so Arabic labels are written as UTF-8 bytes and may need a viewer that accepts
them. Geometry (lines, circles, arcs, polylines) is unaffected.

An arc is written as a real DXF ARC entity. DXF arcs are always counter-
clockwise from the start angle to the end angle, so a clockwise arc is written
with its two angles swapped. A closed arc's chord arrives as an ordinary LINE
primitive, so nothing here has to know what "closed" means.
"""
from __future__ import annotations

from pathlib import Path

from .base import ALL_KINDS, Artifact, RenderContext

NAME = "dxf"
LAYER_COLOURS = {"0": 7, "STRUCTURE": 7, "BOUNDARY": 5, "SETBACK": 6, "EQUIPMENT": 30,
                 "PIPING": 3, "ROOM": 7, "CENTERLINE": 1, "ANNOTATION": 7}


def build_dxf(primitives: list[dict]) -> str:
    layers = sorted({str(prim.get("layer", "0")) for prim in primitives})
    lines: list[str] = []

    def emit(code: int, value) -> None:
        lines.append(str(code))
        lines.append(str(value))

    emit(0, "SECTION"); emit(2, "HEADER")
    emit(9, "$ACADVER"); emit(1, "AC1009")
    emit(9, "$INSUNITS"); emit(70, 4)  # millimetres by convention; the DGN seed is the real authority
    emit(0, "ENDSEC")

    emit(0, "SECTION"); emit(2, "TABLES")
    emit(0, "TABLE"); emit(2, "LAYER"); emit(70, len(layers))
    for layer in layers:
        emit(0, "LAYER"); emit(2, layer); emit(70, 0)
        emit(62, LAYER_COLOURS.get(layer.upper(), 7)); emit(6, "CONTINUOUS")
    emit(0, "ENDTAB"); emit(0, "ENDSEC")

    emit(0, "SECTION"); emit(2, "ENTITIES")
    for prim in primitives:
        kind = prim["kind"]
        layer = str(prim.get("layer", "0"))
        if kind == "line":
            emit(0, "LINE"); emit(8, layer)
            emit(10, f'{prim["x1"]:.6f}'); emit(20, f'{prim["y1"]:.6f}'); emit(30, "0.0")
            emit(11, f'{prim["x2"]:.6f}'); emit(21, f'{prim["y2"]:.6f}'); emit(31, "0.0")
        elif kind == "circle":
            emit(0, "CIRCLE"); emit(8, layer)
            emit(10, f'{prim["cx"]:.6f}'); emit(20, f'{prim["cy"]:.6f}'); emit(30, "0.0")
            emit(40, f'{prim["radius"]:.6f}')
        elif kind == "arc":
            start, end = float(prim["start_deg"]), float(prim["end_deg"])
            if prim.get("direction", "ccw") == "cw":
                start, end = end, start
            emit(0, "ARC"); emit(8, layer)
            emit(10, f'{prim["cx"]:.6f}'); emit(20, f'{prim["cy"]:.6f}'); emit(30, "0.0")
            emit(40, f'{prim["radius"]:.6f}')
            emit(50, f"{start:.6f}"); emit(51, f"{end:.6f}")
        elif kind == "polyline":
            emit(0, "POLYLINE"); emit(8, layer); emit(66, 1); emit(70, 1 if prim.get("closed") else 0)
            for x, y in prim["points"]:
                emit(0, "VERTEX"); emit(8, layer); emit(10, f"{x:.6f}"); emit(20, f"{y:.6f}"); emit(30, "0.0")
            emit(0, "SEQEND"); emit(8, layer)
        elif kind == "text":
            emit(0, "TEXT"); emit(8, layer)
            emit(10, f'{prim["x"]:.6f}'); emit(20, f'{prim["y"]:.6f}'); emit(30, "0.0")
            emit(40, f'{prim["height"]:.6f}'); emit(1, str(prim["value"]))
            emit(50, f'{prim.get("rotation", 0):.6f}')
    emit(0, "ENDSEC"); emit(0, "EOF")
    return "\n".join(lines) + "\n"


def count_entities(text: str) -> dict[str, int]:
    """Read entity counts back out of a DXF string (used by tests and the API)."""
    lines = text.splitlines()
    tally: dict[str, int] = {}
    for index, line in enumerate(lines[:-1]):
        if line.strip() == "0" and lines[index + 1].strip() in ("LINE", "CIRCLE", "ARC", "POLYLINE", "TEXT", "VERTEX"):
            name = lines[index + 1].strip()
            tally[name] = tally.get(name, 0) + 1
    return tally


class DxfBackend:
    name = NAME
    capabilities = ALL_KINDS
    requires = {"preview_only": False}

    def render(self, context: RenderContext) -> Artifact:
        target: Path = context.job_dir / "result.dxf"
        text = build_dxf(context.primitives)
        target.write_text(text, encoding="utf-8")
        context.event("render", "dxf written", entities=count_entities(text))
        return Artifact(path=target, kind="dxf", mime="application/dxf", details={"entities": count_entities(text)})
