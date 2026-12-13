"""Planner contract shared by the rule-based parser and local model adapters."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, Sequence


class PlannerError(RuntimeError):
    """A planner could not produce a usable plan. The message is shown to engineers."""


@dataclass(frozen=True)
class PlanRequest:
    prompt: str
    units: str = "unitless"
    sheet: Mapping[str, Any] | None = None
    capabilities: frozenset[str] = frozenset({"line", "circle", "polyline", "text"})
    context: Sequence[Mapping[str, Any]] = ()
    rules: Mapping[str, Any] = field(default_factory=dict)
    max_operations: int = 500


@dataclass
class PlannerResult:
    raw: dict
    planner: str
    model: str | None = None
    notes: list[str] = field(default_factory=list)
    usage: dict = field(default_factory=dict)


class Planner(Protocol):
    name: str

    def plan(self, request: PlanRequest) -> PlannerResult:  # pragma: no cover - protocol
        ...


def system_prompt(request: PlanRequest) -> str:
    """The instruction handed to a local model, including retrieval context."""
    lines = [
        "You convert an engineer's drawing request into a JSON drawing spec.",
        "Reply with JSON only, matching the supplied schema.",
        f"Supported operations: {', '.join(sorted(request.capabilities))}.",
        "A rectangle's x,y is its lower-left corner; width and height must be positive.",
        "All coordinates and sizes are in the drawing's master units.",
        f"The drawing uses units: {request.units}.",
        "Never invent dimensions. If a dimension, position or unit is missing, or the request needs an "
        "operation that is not supported, return {\"operations\": []} instead of guessing.",
        "Do not output code, file paths, key-ins or commentary.",
    ]
    if request.rules:
        rules = ", ".join(f"{key}={value}" for key, value in sorted(request.rules.items()) if key != "layer_by_kind")
        lines.append(f"Company drafting rules to respect: {rules}.")
    if request.context:
        lines.append("Similar drawings approved in this office (for conventions only, not for dimensions):")
        for index, item in enumerate(request.context, start=1):
            spec = item.get("spec") or {}
            operations = spec.get("operations") or []
            summary = "; ".join(_describe_operation(op) for op in operations[:6])
            lines.append(f"{index}. {item.get('title') or item.get('id')}: {summary}")
    return "\n".join(lines)


def _describe_operation(op: Mapping[str, Any]) -> str:
    kind = op.get("op")
    if kind == "line":
        return f"line ({op.get('x1')},{op.get('y1')})->({op.get('x2')},{op.get('y2')}) layer {op.get('layer', '0')}"
    if kind == "rectangle":
        return f"rectangle {op.get('width')}x{op.get('height')} at ({op.get('x')},{op.get('y')})"
    if kind == "circle":
        return f"circle r={op.get('radius')} at ({op.get('cx')},{op.get('cy')})"
    if kind == "polyline":
        return f"polyline {len(op.get('points') or [])} points"
    if kind == "text":
        return f"text {op.get('height')} high at ({op.get('x')},{op.get('y')})"
    return str(kind)
