"""SVG renderer: a dependency-free preview of exactly what the CAD backend draws.

Every job writes one of these, whatever backend drew it, so an engineer can see
the drawing in the web UI and in a browser before opening MicroStation.
"""
from __future__ import annotations

import math
from pathlib import Path
from xml.sax.saxutils import escape

from ..geometry import arc_sweep, bbox
from .base import ALL_KINDS, Artifact, BackendError, RenderContext

NAME = "svg"
PALETTE = {
    "0": "#1f2933", "STRUCTURE": "#1f2933", "BOUNDARY": "#0b5fff", "SETBACK": "#7b61ff",
    "EQUIPMENT": "#c2410c", "PIPING": "#0f766e", "ROOM": "#1f2933", "CENTERLINE": "#b91c1c",
    "ANNOTATION": "#111827",
}


def _colour(layer: str) -> str:
    return PALETTE.get(str(layer).upper(), "#1f2933")


def _polar(cx: float, cy: float, radius: float, degrees: float) -> tuple[float, float]:
    angle = math.radians(degrees)
    return cx + radius * math.cos(angle), cy + radius * math.sin(angle)


def render_svg(primitives: list[dict], *, title: str = "drawing", units: str = "unitless",
               box: tuple[float, float, float, float] | None = None, pad_ratio: float = 0.06,
               size_mm: tuple[float, float] | None = None) -> str:
    """Render primitives to SVG.

    ``box`` overrides the fitted extent (a print page passes the sheet bounds so
    the page is the sheet), ``pad_ratio`` the margin around it, and ``size_mm``
    sets a physical width and height, which is what makes a printed page exactly
    the sheet's size instead of a fit-to-window guess.
    """
    bounds = tuple(box) if box is not None else bbox(primitives)
    if bounds is None:
        raise BackendError("there is no geometry to preview")
    min_x, min_y, max_x, max_y = bounds
    span = max(max_x - min_x, max_y - min_y, 1e-6)
    pad = span * pad_ratio
    stroke = max(span / 600.0, 1e-6)
    width = (max_x - min_x) + 2 * pad
    height = (max_y - min_y) + 2 * pad
    size_attr = (f'width="{size_mm[0]:.3f}mm" height="{size_mm[1]:.3f}mm"' if size_mm else
                 f'width="900" height="{max(120, int(900 * height / max(width, 1e-6)))}"')
    # The drawing's y axis points up, so geometry is emitted with y negated. The
    # viewBox therefore has to start above the drawing, at a negative y. Chrome
    # paints nothing at all for an inline SVG with a negative viewBox origin when
    # it is printed (measured: 0 dark pixels on the page and in the PDF, while the
    # same drawing with a 0,0 origin prints fine). So the content is translated
    # into a 0,0 box instead: same pixels on screen, and it prints.
    shift_x = -(min_x - pad)
    shift_y = (max_y + pad)
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        # direction="ltr" is not cosmetic. This preview is inlined into a
        # right-to-left page, and an inherited rtl direction anchors SVG text at its
        # right edge: every label shifts left and is cut at the sheet edge.
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.6f} {height:.6f}" '
        f'{size_attr} direction="ltr" role="img">',
        f"<title>{escape(title)}</title>",
        f'<g transform="translate({shift_x:.6f} {shift_y:.6f})">',
        '<rect x="{:.6f}" y="{:.6f}" width="{:.6f}" height="{:.6f}" fill="#ffffff"/>'.format(
            min_x - pad, -max_y - pad, width, height),
    ]
    for prim in primitives:
        kind = prim["kind"]
        colour = _colour(prim.get("layer", "0"))
        origin = (f' data-kind="{kind}" data-layer="{escape(str(prim.get("layer") or ""))}"'
                  f' data-req="{escape(str(prim.get("requirement") or ""))}"'
                  f' data-op="{escape(str(prim.get("operation") if prim.get("operation") is not None else ""))}"')
        if kind == "line":
            parts.append(
                f'<line x1="{prim["x1"]:.6f}" y1="{-prim["y1"]:.6f}" x2="{prim["x2"]:.6f}" y2="{-prim["y2"]:.6f}"{origin} '
                f'stroke="{colour}" stroke-width="{stroke:.6f}" stroke-linecap="round"/>'
            )
        elif kind == "circle":
            parts.append(
                f'<circle cx="{prim["cx"]:.6f}" cy="{-prim["cy"]:.6f}" r="{prim["radius"]:.6f}"{origin} fill="none" '
                f'stroke="{colour}" stroke-width="{stroke:.6f}"/>'
            )
        elif kind == "arc":
            # SVG's y axis points down, so a counter-clockwise arc in drawing
            # space is sweep-flag 0 and a clockwise one is 1; a sweep past 180
            # degrees sets the large-arc flag. The arc is one path, not a chain
            # of short lines, so the preview shows exactly the curve a DXF
            # viewer shows.
            sweep = arc_sweep(prim)
            x0, y0 = _polar(prim["cx"], prim["cy"], prim["radius"], prim["start_deg"])
            x1, y1 = _polar(prim["cx"], prim["cy"], prim["radius"], prim["end_deg"])
            flag = 1 if prim.get("direction", "ccw") == "cw" else 0
            large = 1 if sweep > 180.0 else 0
            parts.append(
                f'<path d="M {x0:.6f} {-y0:.6f} A {prim["radius"]:.6f} {prim["radius"]:.6f} '
                f'0 {large} {flag} {x1:.6f} {-y1:.6f}" fill="none" stroke="{colour}" '
                f'stroke-width="{stroke:.6f}" stroke-linecap="round"/>'
            )
        elif kind == "polyline":
            points = " ".join(f"{x:.6f},{-y:.6f}" for x, y in prim["points"])
            tag = "polygon" if prim.get("closed") else "polyline"
            parts.append(f'<{tag} points="{points}" fill="none" stroke="{colour}" stroke-width="{stroke:.6f}"/>')
        elif kind == "text":
            rotation = prim.get("rotation", 0) or 0
            transform = f' transform="rotate({-rotation:.6f} {prim["x"]:.6f} {-prim["y"]:.6f})"' if rotation else ""
            parts.append(
                f'<text x="{prim["x"]:.6f}" y="{-prim["y"]:.6f}" font-size="{prim["height"]:.6f}"{origin} '
                f'font-family="monospace" text-anchor="start" fill="{colour}"{transform}>'
                f'{escape(str(prim["value"]))}</text>'
            )
    parts.append("</g>")
    parts.append("</svg>")
    parts.append(f"<!-- units: {escape(units)}; primitives: {len(primitives)} -->")
    return "\n".join(parts) + "\n"


class SvgBackend:
    name = NAME
    capabilities = ALL_KINDS
    requires = {"preview_only": True}

    def __init__(self) -> None:
        pass

    def render(self, context: RenderContext) -> Artifact:
        target: Path = context.job_dir / "preview.svg"
        svg = render_svg(context.primitives, title=context.job_id, units=getattr(context.spec, "units", "unitless"))
        target.write_text(svg, encoding="utf-8")
        context.event("render", "svg preview written", bytes=len(svg.encode("utf-8")))
        return Artifact(path=target, kind="svg", mime="image/svg+xml", details={"primitives": len(context.primitives)})
