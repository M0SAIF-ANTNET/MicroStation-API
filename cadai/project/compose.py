"""Compose planned sections onto one sheet as panels.

Nothing here scales geometry. Each section is translated so it starts inside
its own panel, a frame and a title are added, and the sheet is sized from what
the panels actually need. When the drawing does not fit the sheet the engineer
asked for, the report says so and names the sheet that would fit; it does not
shrink the drawing to make it fit.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from ..geometry import bbox
from ..specification import Sheet, Spec, SpecError, UNITS_TO_MM
from .section import frame_ops, grid_shape, label_ops, translate_ops

DEFAULT_MARGIN = 10.0
DEFAULT_GAP = 15.0
DEFAULT_PADDING = 8.0


@dataclass
class Panel:
    section_id: str
    title: str
    x: float
    y: float
    width: float
    height: float

    def to_dict(self) -> dict:
        return {"section_id": self.section_id, "title": self.title, "x": self.x, "y": self.y,
                "width": self.width, "height": self.height}


@dataclass
class Composed:
    spec: Spec
    panels: list[Panel] = field(default_factory=list)
    report: dict = field(default_factory=dict)

    @property
    def primitives(self) -> list[dict]:
        return []


def _section_boxes(sections: Sequence[Mapping[str, Any]]) -> list[tuple[float, float, float, float]]:
    boxes = []
    for section in sections:
        box = bbox(section["primitives"])
        if box is None:
            raise SpecError(f"section {section.get('id')} has no geometry")
        boxes.append(box)
    return boxes


def compose(sections: Sequence[Mapping[str, Any]], *, units: str, sheet: Mapping[str, Any] | None = None,
            margin: float = DEFAULT_MARGIN, gap: float = DEFAULT_GAP, padding: float = DEFAULT_PADDING,
            max_columns: int = 4, text_height: float | None = None) -> Composed:
    """Build one spec out of planned sections. Raises SpecError when it cannot."""
    if not sections:
        raise SpecError("there is nothing to compose: no section was planned")
    if units not in UNITS_TO_MM:
        raise SpecError(f"units must be one of: {', '.join(UNITS_TO_MM)}")
    boxes = _section_boxes(sections)
    widths = [box[2] - box[0] for box in boxes]
    heights = [box[3] - box[1] for box in boxes]
    text_size = float(text_height if text_height is not None else 3.5 / UNITS_TO_MM[units])
    title_strip = round(text_size * 1.8, 6)  # a reserved line under each panel for its title
    cell_width = max(widths) + 2 * padding
    cell_height = max(heights) + 2 * padding + title_strip
    columns, rows = grid_shape(len(sections), max_columns=max_columns)
    required_width = 2 * margin + columns * cell_width + max(0, columns - 1) * gap
    required_height = 2 * margin + rows * cell_height + max(0, rows - 1) * gap

    operations: list[dict] = []
    panels: list[Panel] = []
    for index, (section, box) in enumerate(zip(sections, boxes)):
        column = index % columns
        row = index // columns
        panel_x = margin + column * (cell_width + gap)
        panel_y = margin + (rows - 1 - row) * (cell_height + gap)
        # Centre the section in its content area, above the title strip. Only the
        # offset changes; the geometry keeps its size.
        content_width = cell_width - 2 * padding
        content_height = cell_height - 2 * padding - title_strip
        dx = round(panel_x + padding + max(0.0, (content_width - (box[2] - box[0])) / 2) - box[0], 6)
        dy = round(panel_y + padding + title_strip + max(0.0, (content_height - (box[3] - box[1])) / 2) - box[1], 6)
        operations.extend(translate_ops(section["spec"]["operations"], dx, dy))
        operations.extend(frame_ops(panel_x, panel_y, cell_width, cell_height))
        # The caption baseline sits one text height above the panel's bottom edge.
        # A baseline closer than that leaves the glyph body straddling the frame
        # line, and the panel below covers the lower half of the letters.
        operations.extend(label_ops(panel_x + padding, panel_y + text_size,
                                    section.get("title") or section["id"], height=text_size))
        panels.append(Panel(section_id=str(section.get("id")), title=str(section.get("title") or section.get("id")),
                            x=round(panel_x, 6), y=round(panel_y, 6), width=round(cell_width, 6),
                            height=round(cell_height, 6)))

    requested = Sheet.from_dict(dict(sheet)) if sheet else None
    used = Sheet(width=round(required_width, 6), height=round(required_height, 6),
                 margin=float(requested.margin) if requested else margin)
    resized = False
    if requested is not None:
        fits = (required_width <= requested.width + 1e-9) and (required_height <= requested.height + 1e-9)
        if fits:
            used = requested
        else:
            resized = True
    report = {
        "panels": len(panels), "columns": columns, "rows": rows,
        "cell": {"width": round(cell_width, 6), "height": round(cell_height, 6)},
        "title_strip": title_strip,
        "required_sheet": {"width": round(required_width, 6), "height": round(required_height, 6)},
        "requested_sheet": requested.to_dict() if requested else None,
        "sheet_used": used.to_dict(), "resized": resized, "scaled": False,
    }
    spec = Spec.from_dict({"spec_version": 1, "units": units, "sheet": used.to_dict(), "operations": operations})
    return Composed(spec=spec, panels=panels, report=report)
