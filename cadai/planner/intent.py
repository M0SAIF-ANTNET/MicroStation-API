"""The last check between a plan and the words that asked for it.

A model can return a perfectly valid circle for a request that asked for a half
circle: every field is legal, the schema is satisfied, and the drawing is still
the wrong shape. The rule parser cannot make that mistake because it reads the
words itself; this check covers the model planners.

It is deliberately narrow. It looks only for arc intent (half circle, quarter
circle, semicircle, arc) and refuses a plan that draws no arc at all. It never
invents a dimension and it never rewrites a plan: the rejection goes back to the
planner as feedback, exactly like a validation error.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

ARC_INTENT = re.compile(
    r"نص\s*دائرة|نصف\s*دائرة|نص\s*دايرة|نصف\s*دايرة|نص\s*دائره|نصف\s*دائره"
    r"|ربع\s*دائرة|ربع\s*دايرة|semi-?\s*circle|half\s*circle|quarter\s*circle|\barc\b|قوس",
    re.I,
)
ARC_OPERATIONS = frozenset({"arc", "semicircle"})


def arc_requested(prompt: str) -> bool:
    return bool(ARC_INTENT.search(prompt or ""))


def check(prompt: str, spec: Any) -> str | None:
    """Return a rejection message when the plan ignores an arc in the request."""
    if not arc_requested(prompt):
        return None
    operations = getattr(spec, "operations", ()) or ()
    kinds = {str(op.get("op")) for op in operations if isinstance(op, Mapping)}
    if kinds & ARC_OPERATIONS:
        return None
    return (
        "the request asks for an arc or a half circle but the plan draws none; use the arc or semicircle "
        "operation (arc needs cx, cy, radius, start_deg, end_deg, direction and closed) instead of a circle"
    )
