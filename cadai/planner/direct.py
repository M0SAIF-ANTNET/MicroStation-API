"""Draw an enumerated request from its requirements, without a model.

A 7B model asked to turn twelve numbered items into one spec gets the absolute
coordinates right and loses the relative ones: a label on a dimension, three
lines below a text, a vertical from a centre to a header. Asking it more
carefully did not fix that; it made the same mistake every time.

So for a request whose items state their own geometry, the model is not asked at
all. Every requirement is drawn from its type and its numbers by
:func:`cadai.requirements.build`, and the operation carries the requirement id it
satisfies. The result is the same drawing on every run, on any machine, with or
without Ollama.

An unsupported numbered item is returned to the engineer, never redirected
silently to a model.
"""
from __future__ import annotations

from ..requirements import build, extract
from .base import PlanRequest, PlannerError, PlannerResult

NAME = "requirement_executor"


class NumberedRequestError(PlannerError):
    """A numbered request must be fixed rather than passed to another planner."""


def direct_raw(request: PlanRequest) -> tuple[dict | None, str]:
    """The spec the requirements alone produce, or ``(None, why not)``."""
    requirements = extract(request.prompt or "")
    if not requirements:
        return None, "the request has no enumerated items to draw from"
    operations, unresolved = build(requirements)
    hard = [req for req in unresolved if not req.needs_input]
    if hard:
        return None, ("the requirement executor cannot draw: " +
                      "; ".join(f"#{req.index}: {req.text[:180]}"
                                + (f" (unread: {req.params['remaining'][:120]})" if req.params.get("remaining") else "")
                                for req in hard)
                      + '. Give an explicit shape and its parameters: endpoints for a line, size and '
                        'corner for a rectangle, radius and centre for a circle, or quoted text and (x,y). '
                        'No model was called.')
    if not operations:
        return None, "the requirements produced no drawing operations"
    raw: dict = {"spec_version": 1, "units": request.units or "unitless", "operations": operations}
    if request.sheet:
        raw["sheet"] = dict(request.sheet)
    elif request.units == "mm":
        # Infer an explicit metric sheet only when the title names A1 and the
        # request itself supplies the matching origin border.
        import re
        if re.search(r"\bA1\b", request.prompt.split("\n", 1)[0], re.I) and any(
                o["op"] == "rectangle" and (o["x"],o["y"],o["width"],o["height"]) == (0,0,841,594)
                for o in operations):
            raw["sheet"] = {"width": 841, "height": 594, "margin": 0}
    return raw, f"{len(operations)} operation(s) drawn from {len(requirements)} requirement(s)"


class RequirementExecutorPlanner:
    """A planner that needs no model: the requirements are the plan."""

    name = NAME
    model = None

    def plan(self, request: PlanRequest, **_: object) -> PlannerResult:
        raw, note = direct_raw(request)
        if raw is None:
            raise PlannerError(note)
        return PlannerResult(raw=raw, planner=NAME, model=None,
                             notes=[note, "no model was asked: every item states its own geometry"])
