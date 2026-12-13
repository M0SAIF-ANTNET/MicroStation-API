"""Export a finished drawing to the formats this build can really produce.

Four exports exist, and each one says exactly what it is:

* **SVG** - the exact vector drawing of the composed sheet, written by this
  build. Always available for a job that has geometry.
* **DXF** - an editable CAD file built from the drawing's own spec with the DXF
  R12 writer. Geometry is exact; DXF R12 is an ANSI-era format, so non-Latin
  label text depends on the viewer accepting UTF-8.
* **PDF** - the browser's own print pipeline on a drawing-only page whose
  ``@page`` size is the sheet's size, so "Save as PDF" produces one page of that
  size with no application chrome. It runs entirely on this machine: no PDF
  library, no network, no service. (The drawing once printed blank because the
  SVG's viewBox had a negative origin; see :func:`cadai.backends.svg_backend.render_svg`.)
* **PNG** - the browser rasterising the same SVG at twice its pixel size.

There is no DGN writer in this build, so no export here claims to be a
MicroStation file, and nothing claims production scale. The page is the sheet's
size in the drawing's own units converted to millimetres; a drawing with
``unitless`` units says so on the page and in the formats list instead of
pretending to a real size.
"""
from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Mapping

from ..backends import RenderContext, build_backend
from ..backends.svg_backend import render_svg
from ..geometry import bbox, compile_spec
from ..specification import UNITS_TO_MM, Spec, SpecError

# A unitless drawing has no millimetre meaning. Printing it at 1 unit = 1 mm is
# a page-size convention, and every surface that shows it says so.
UNITLESS_MM_PER_UNIT = 1.0
MAX_PAGE_MM = 5000.0
# The drawing is printed inside a small margin. Without it the sheet's own frame
# lands exactly on the viewBox edge and is clipped in half: on the printed page a
# 0.3 mm line then shows as a fraction of a pixel and the page looks blank. The
# drawing keeps its size; only the paper is slightly larger than the sheet.
PRINT_MARGIN_MM = 2.0
# Chrome's print path needs slack between the content box and the paper: a page
# whose size equals the content size prints an empty sheet (measured at 184x124,
# 184.5x124.5 and 185x125 mm; 186x126 printed the drawing). The paper is therefore
# a little larger than the drawing, which keeps the drawing itself at 1:1.
PAPER_SLACK_MM = 2.0


def _factor(units: str) -> tuple[float, bool]:
    factor = UNITS_TO_MM.get(str(units or "unitless"))
    if factor is None:
        return UNITLESS_MM_PER_UNIT, False
    return float(factor), True


def load_spec(job_dir: Path) -> Spec | None:
    path = Path(job_dir) / "spec.json"
    if not path.is_file():
        return None
    try:
        return Spec.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, SpecError):
        return None


def drawing_bounds(spec: Spec | None, primitives: list[dict]) -> tuple[tuple[float, float, float, float] | None, str]:
    """The extent the page is drawn over: the sheet when there is one, else the geometry."""
    if spec is not None and spec.sheet is not None:
        return (0.0, 0.0, float(spec.sheet.width), float(spec.sheet.height)), "sheet"
    box = bbox(primitives)
    if box is None:
        return None, "none"
    return (float(box[0]), float(box[1]), float(box[2]), float(box[3])), "geometry"


def page_mm(bounds: tuple[float, float, float, float] | None, units: str) -> dict:
    """The printed page size, and whether that size is a real measurement."""
    factor, real = _factor(units)
    if bounds is None:
        return {"width_mm": 0.0, "height_mm": 0.0, "exact": False, "basis": "none"}
    width = (bounds[2] - bounds[0]) * factor
    height = (bounds[3] - bounds[1]) * factor
    width = max(1.0, min(MAX_PAGE_MM, round(width, 2)))
    height = max(1.0, min(MAX_PAGE_MM, round(height, 2)))
    basis = "sheet" if real else "convention"
    return {"width_mm": width, "height_mm": height, "exact": bool(real), "basis": basis}


def _primitives(spec: Spec | None, library: Mapping[str, Any] | None) -> list[dict]:
    if spec is None:
        return []
    try:
        return compile_spec(spec, library=dict(library or {}))
    except Exception:  # an export must never 500 on a symbol it cannot load
        return []


def formats(job_id: str, job_dir: Path, *, units: str, library: Mapping[str, Any] | None = None) -> dict:
    """What can be exported for this job, and what each format really is."""
    spec = load_spec(job_dir)
    primitives = _primitives(spec, library)
    bounds, basis = drawing_bounds(spec, primitives)
    page = page_mm(bounds, units)
    preview = (Path(job_dir) / "preview.svg").is_file()
    has_geometry = bounds is not None
    rows = [
        {"id": "svg", "label": "SVG", "how": "download", "kind": "vector",
         "available": bool(preview and has_geometry),
         "note": "the exact vector drawing of this sheet, as drawn here"},
        {"id": "dxf", "label": "DXF", "how": "download", "kind": "editable CAD",
         "available": bool(spec is not None and has_geometry),
         "note": "editable CAD (DXF R12) built from this drawing's spec; geometry is exact, "
                 "non-Latin label text depends on the viewer accepting UTF-8"},
        {"id": "pdf", "label": "PDF", "how": "print", "kind": "print",
         "available": bool(has_geometry),
         "note": "opens a drawing-only print page sized to the sheet; choose Save as PDF in the browser "
                 "dialog. Runs offline, no PDF library"},
        {"id": "png", "label": "PNG", "how": "browser", "kind": "raster",
         "available": bool(preview and has_geometry),
         "note": "the browser rasterises this sheet at 2x; not a CAD format"},
    ]
    notes = ["no DGN is written by this build: MicroStation output stays the V8i backend's own job",
             "the PDF page is the sheet's own size; a viewer or printer that scales to fit will change that"]
    if not page["exact"]:
        notes.append(f"units are {units or 'unitless'}, so the page is sized at 1 unit = 1 mm as a printing "
                     "convention, not a real-world measurement")
    return {"job_id": job_id, "units": units, "extent": basis, "page": page,
            "formats": rows, "notes": notes}


def print_svg(job_dir: Path, *, units: str, library: Mapping[str, Any] | None = None,
              title: str = "") -> tuple[str, dict]:
    """The drawing as an SVG sized in millimetres, ready for a print page."""
    spec = load_spec(job_dir)
    primitives = _primitives(spec, library)
    bounds, basis = drawing_bounds(spec, primitives)
    if bounds is None:
        raise SpecError("this job has no geometry to print")
    page = page_mm(bounds, units)
    factor, _real = _factor(units)
    # The margin goes inside the drawing's own viewBox, not only around the paper:
    # a frame that sits exactly on the viewBox edge is clipped in half and prints as
    # a fraction of a pixel, which is what made this page look blank.
    margin_units = PRINT_MARGIN_MM / factor
    expanded = (bounds[0] - margin_units, bounds[1] - margin_units,
                bounds[2] + margin_units, bounds[3] + margin_units)
    drawing_width = round(page["width_mm"] + 2 * PRINT_MARGIN_MM, 2)
    drawing_height = round(page["height_mm"] + 2 * PRINT_MARGIN_MM, 2)
    paper_width = round(drawing_width + 2 * PAPER_SLACK_MM, 2)
    paper_height = round(drawing_height + 2 * PAPER_SLACK_MM, 2)
    svg = render_svg(primitives, title=title or Path(job_dir).name, units=units, box=expanded, pad_ratio=0.0,
                     size_mm=(drawing_width, drawing_height))
    return svg, {**page, "basis": basis, "paper_width_mm": paper_width,
                 "paper_height_mm": paper_height, "margin_mm": PRINT_MARGIN_MM,
                 "drawing_width_mm": drawing_width, "drawing_height_mm": drawing_height}


def print_page(svg: str, page: Mapping[str, Any], *, title: str, units: str,
               auto_print: bool = True) -> str:
    """A drawing-only page whose paper size is the sheet's own size."""
    width = page.get("width_mm") or 0.0
    height = page.get("height_mm") or 0.0
    paper_width = page.get("paper_width_mm") or width
    paper_height = page.get("paper_height_mm") or height
    margin = page.get("margin_mm") or 0.0
    slack = PAPER_SLACK_MM
    scale_note = (f"Sheet {width} x {height} mm at 1:1 inside a {margin} mm margin (paper "
                  f"{paper_width} x {paper_height} mm), drawing only."
                  if page.get("exact") else
                  f"Page {width} x {height} mm at 1 unit = 1 mm - the drawing is unitless, so this is a "
                  "printing convention, not a real measurement.")
    # No inline script and no inline handler: the print page keeps the same
    # Content-Security-Policy as the dashboard, and its one script is a file.
    trigger = '<script src="/print.js" defer></script>' 
    return f"""<!doctype html>
<html lang="en" dir="ltr">
<head>
<meta charset="utf-8">
<title>{html.escape(title or 'cadai drawing')}</title>
<style>
  @page {{ size: {paper_width}mm {paper_height}mm; margin: 0; }}
  html, body {{ margin: 0; padding: 0; background: #fff; }}

  body {{ font: 12px/1.5 "Segoe UI", system-ui, sans-serif; color: #111; }}
  .bar {{ display: flex; gap: 12px; align-items: center; padding: 8px 12px; border-bottom: 1px solid #ddd; }}
  .bar button {{ font: inherit; padding: 6px 12px; border: 1px solid #333; border-radius: 6px;
                 background: #fff; cursor: pointer; }}
  .bar span {{ color: #555; }}
  .sheet svg {{ display: block; }}
  @media print {{ .bar {{ display: none; }} body {{ background: #fff; }} .sheet {{ margin: 0; }} }}
</style>
</head>
<body data-auto="{1 if auto_print else 0}">
<div class="bar">
  <button type="button" id="print-now">Print / Save as PDF</button>
  <span>{html.escape(scale_note)} Units: {html.escape(str(units or 'unitless'))}. No app chrome is printed.</span>
</div>
<div class="sheet">
{svg}
</div>
{trigger}
</body>
</html>
"""


def dxf_path(job_dir: Path, *, spec: Spec, primitives: list[dict], log: Any = None) -> Path:
    """Build an editable DXF from this job's own spec, next to the job."""
    out_dir = Path(job_dir) / "export"
    out_dir.mkdir(parents=True, exist_ok=True)
    backend = build_backend("dxf")
    artifact = backend.render(RenderContext(job_dir=out_dir, job_id=Path(job_dir).name, spec=spec,
                                            primitives=primitives, log=log))
    if not artifact.path.is_file():
        raise SpecError("the DXF writer produced no file")
    return artifact.path


def spec_primitives(job_dir: Path, library: Mapping[str, Any] | None) -> tuple[Spec | None, list[dict]]:
    spec = load_spec(job_dir)
    return spec, _primitives(spec, library)
