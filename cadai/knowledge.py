"""Company engineering rules applied to every spec before it is drawn.

Rules live in JSON (see ``backend/engineering-knowledge/rules/``) so a lead
engineer can tighten standards without touching Python. Rules either block a
job (errors) or adjust and warn (layers, minimum text height).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .geometry import bbox
from .specification import Spec, SpecError, UNITS_TO_MM

DEFAULT_RULES: dict[str, Any] = {
    "version": 1,
    "units_allowed": ["mm", "cm", "m", "in", "ft", "unitless"],
    "default_layer": "0",
    "layer_by_kind": {"text": "ANNOTATION"},
    "min_text_height_mm": 2.0,
    "min_line_length_mm": 0.01,
    "max_operations": 500,
    "require_sheet": False,
    "require_units": False,
}
RULE_KEYS = tuple(DEFAULT_RULES)


@dataclass
class RuleReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    applied: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        return {"ok": self.ok, "errors": list(self.errors), "warnings": list(self.warnings), "applied": list(self.applied)}


def load_rules(path: str | Path | None) -> dict[str, Any]:
    rules = dict(DEFAULT_RULES)
    if path is None:
        return rules
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SpecError(f"{path}: rules must be a JSON object.")
    unknown = sorted(set(raw) - set(RULE_KEYS))
    if unknown:
        raise SpecError(f"{path}: unknown rule keys: {', '.join(unknown)}.")
    for key, value in raw.items():
        if key == "layer_by_kind":
            if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
                raise SpecError(f"{path}: layer_by_kind must map operation kinds to layer names.")
        elif key == "units_allowed":
            if not isinstance(value, list) or not value or any(unit not in UNITS_TO_MM for unit in value):
                raise SpecError(f"{path}: units_allowed must list supported units.")
        rules[key] = value
    return rules


def apply_rules(spec: Spec, rules: Mapping[str, Any] | None = None) -> tuple[Spec, RuleReport]:
    """Return the adjusted spec plus what was blocked, warned about or changed."""
    active = dict(DEFAULT_RULES)
    if rules:
        active.update(rules)
    report = RuleReport()

    if spec.units not in active["units_allowed"]:
        report.errors.append(f"units {spec.units!r} are not allowed by the company rules ({', '.join(active['units_allowed'])}).")
    if active.get("require_units") and spec.units == "unitless":
        report.errors.append("the rules require a declared unit; set units to mm, cm, m, in or ft.")
    if active.get("require_sheet") and spec.sheet is None:
        report.errors.append("the rules require a sheet size on the spec.")
    if spec.op_count > int(active["max_operations"]):
        report.errors.append(f"{spec.op_count} operations exceed the {active['max_operations']} allowed by the rules.")

    to_mm = UNITS_TO_MM[spec.units]
    min_text = float(active["min_text_height_mm"]) / to_mm
    min_line = float(active["min_line_length_mm"]) / to_mm
    default_layer = active["default_layer"]
    layer_by_kind = active.get("layer_by_kind") or {}

    operations: list[dict] = []
    for index, op in enumerate(spec.operations):
        item = dict(op)
        wanted = item.get("layer") or layer_by_kind.get(item["op"]) or default_layer
        if item.get("layer") != wanted:
            item["layer"] = wanted
            report.applied.append(f"operation {index} ({item['op']}): layer set to {wanted}.")
        if item["op"] == "text":
            height = item.get("height")
            if height is None:
                item["height"] = round(max(min_text, 2.5 / to_mm), 6)
                report.applied.append(f"operation {index} (text): height defaulted to {item['height']:g} {spec.units}.")
            elif height < min_text:
                report.warnings.append(
                    f"operation {index} (text): height {height:g} {spec.units} is below the {active['min_text_height_mm']} mm minimum; raised to {min_text:.6g}."
                )
                item["height"] = round(min_text, 6)
        if item["op"] == "line":
            from math import dist
            if dist((item["x1"], item["y1"]), (item["x2"], item["y2"])) < min_line:
                report.errors.append(f"operation {index} (line): shorter than the {active['min_line_length_mm']} mm minimum.")
        operations.append(item)

    adjusted = Spec(operations=tuple(operations), units=spec.units, sheet=spec.sheet, meta=dict(spec.meta))
    if adjusted.sheet is not None:
        box = bbox_from_spec(adjusted)
        if box is not None:
            width, height = box[2] - box[0], box[3] - box[1]
            sheet = adjusted.sheet
            if width > sheet.width - 2 * sheet.margin or height > sheet.height - 2 * sheet.margin:
                report.warnings.append(
                    f"drawing is {width:g} x {height:g} {adjusted.units} and does not fit the "
                    f"{sheet.width:g} x {sheet.height:g} sheet with a {sheet.margin:g} margin."
                )
    return adjusted, report


def bbox_from_spec(spec: Spec):
    from .geometry import compile_spec
    try:
        return bbox(compile_spec(spec))
    except SpecError:
        return None
