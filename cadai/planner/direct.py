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

A requirement the executor cannot draw - prose, an item with no numbers - is
reported, not guessed: the request falls back to the planner, which is the only
case where a model is involved.
"""
from __future__ import annotations

from ..requirements import build, extract
from .base import PlanRequest, PlannerError, PlannerResult

NAME = "requirement_executor"


def direct_raw(request: PlanRequest) -> tuple[dict | None, str]:
    """The spec the requirements alone produce, or ``(None, why not)``."""
    requirements = extract(request.prompt or "")
    if not requirements:
        return None, "the request has no enumerated items to draw from"
    operations, unresolved = build(requirements)
    hard = [req for req in unresolved if not req.needs_input]
    if hard:
        return None, ("the requirement executor cannot draw: " +
                      "; ".join(f"{req.id} {req.kind}" for req in hard))
    if not operations:
        return None, "the requirements produced no drawing operations"
    raw: dict = {"spec_version": 1, "units": request.units or "unitless", "operations": operations}
    if request.sheet:
        raw["sheet"] = dict(request.sheet)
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
