"""Project-level checks that a single section cannot make.

A section can be valid and the project still wrong: two sections in different
units, a panel outside the sheet, a section with no provenance, or a section
that was never drawn. These checks run after composition and are written into
the job folder so the engineer can see exactly what was and was not drawn.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..geometry import bbox
from .section import SectionResult


def validate_project(*, sections: Sequence[SectionResult], composed: Any, brief: Any,
                     max_project_ops: int = 2000) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    planned = [section for section in sections if section.planned]
    unsupported = [section for section in sections if section.status != "planned"]
    check("sections planned", bool(planned), f"{len(planned)} of {len(sections)} planned")
    if not planned:
        errors.append("no section could be drawn; nothing was composed")
    if unsupported:
        warnings.append(
            "not drawn: " + "; ".join(f"{section.id} ({section.status}: {section.error or 'no reason given'})"
                                      for section in unsupported)
        )

    ids = [section.id for section in sections]
    duplicate = sorted({section_id for section_id in ids if ids.count(section_id) > 1})
    check("unique section ids", not duplicate, ", ".join(duplicate) or "all unique")
    if duplicate:
        errors.append(f"duplicate section ids: {', '.join(duplicate)}")

    units = {str((section.spec or {}).get("units") or "") for section in planned}
    check("one unit system", len(units) <= 1, ", ".join(sorted(units)) or "none")
    if len(units) > 1:
        errors.append(f"sections disagree on units: {', '.join(sorted(units))}")

    missing_provenance = [section.id for section in planned
                          if not section.requirement_ids and not section.sources and not section.notes]
    check("every planned section has provenance", not missing_provenance,
          ", ".join(missing_provenance) or "all traced")
    if missing_provenance:
        warnings.append("sections with no traceable source: " + ", ".join(missing_provenance))

    for section in planned:
        if section.skipped_lines:
            warnings.append(
                f"{section.id}: {len(section.skipped_lines)} approved line(s) were not drawn: " +
                "; ".join(section.skipped_lines[:4])
            )
    check("every approved line drawn", not any(section.skipped_lines for section in planned),
          f"{sum(len(section.skipped_lines) for section in planned)} line(s) skipped")

    total_ops = sum(len((section.spec or {}).get("operations") or []) for section in planned)
    check("project operation budget", total_ops <= max_project_ops, f"{total_ops} of {max_project_ops}")
    if total_ops > max_project_ops:
        errors.append(f"{total_ops} operations exceed the {max_project_ops} project budget")

    if composed is not None:
        box = bbox(composed.spec.operations and _primitives(composed))
        sheet = composed.spec.sheet
        inside = True
        if box is not None and sheet is not None:
            inside = (box[0] >= -1e-6 and box[1] >= -1e-6
                      and box[2] <= sheet.width + 1e-6 and box[3] <= sheet.height + 1e-6)
        check("drawing inside the sheet", inside, f"sheet {sheet.to_dict() if sheet else 'none'}")
        if not inside:
            errors.append("the composed drawing does not fit the sheet it declares")
        if composed.report.get("resized"):
            warnings.append(
                f"the requested sheet {composed.report.get('requested_sheet')} is too small; "
                f"used {composed.report.get('sheet_used')} instead (nothing was scaled)"
            )
        check("geometry not scaled", not composed.report.get("scaled", False), "dimensions preserved")

    return {"ok": not errors, "errors": errors, "warnings": warnings, "checks": checks,
            "planned": len(planned), "not_drawn": len(unsupported),
            "unsupported": [{"id": section.id, "status": section.status, "reason": section.error}
                            for section in unsupported]}


def _primitives(composed: Any) -> list[dict]:
    from ..geometry import compile_spec
    return compile_spec(composed.spec)
