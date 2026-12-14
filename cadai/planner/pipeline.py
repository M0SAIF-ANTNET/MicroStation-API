"""Planning pipeline: retrieve context, plan, validate, apply rules, retry once.

A rejected plan is fed back to the planner with the validation error, so a
local model gets one chance to fix itself. Nothing is ever drawn from a plan
that failed validation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from ..backends.base import ALL_KINDS, CapabilityError
from ..geometry import compile_spec
from ..layout_check import problems as layout_problems
from ..knowledge import RuleReport, apply_rules
from ..specification import Spec, SpecError
from ..requirements import extract as extract_requirements, split_items
from ..requirements import resolve_raw
from . import intent
from .direct import NAME as DIRECT_NAME, NumberedRequestError, direct_raw
from .base import PlanRequest, Planner, PlannerError, PlannerResult


@dataclass
class JobPlan:
    spec: Spec
    planner: str
    model: str | None = None
    attempts: int = 1
    notes: list[str] = field(default_factory=list)
    rules: RuleReport = field(default_factory=RuleReport)
    steps: list[dict] = field(default_factory=list)
    context: list[dict] = field(default_factory=list)
    primitives: list[dict] = field(default_factory=list)

    def summary(self) -> dict:
        return {
            "planner": self.planner,
            "model": self.model,
            "attempts": self.attempts,
            "units": self.spec.units,
            "operations": self.spec.kinds(),
            "op_count": self.spec.op_count,
            "notes": list(self.notes),
            "rules": self.rules.to_dict(),
            "context_used": [item.get("id") for item in self.context],
        }


class PlannerPipeline:
    def __init__(self, planner: Planner, *, rules: Mapping[str, Any] | None = None, store=None,
                 max_attempts: int = 2, retrieval_results: int = 2, log=None, library: Mapping[str, Any] | None = None) -> None:
        self.planner = planner
        self.rules = dict(rules or {})
        self.store = store
        self.max_attempts = max(1, int(max_attempts))
        self.retrieval_results = max(0, int(retrieval_results))
        self.log = log
        self.library = library or {}

    def _log(self, stage: str, message: str, **fields: Any) -> None:
        if self.log is not None:
            self.log.event(stage, message, **fields)

    def _context(self, prompt: str) -> list[dict]:
        if not self.store or not self.retrieval_results:
            return []
        try:
            return list(self.store.search(prompt, limit=self.retrieval_results))
        except Exception as exc:  # retrieval must never block drawing
            self._log("retrieval", f"historical search failed: {exc}", level="warning")
            return []

    def plan(self, prompt: str, *, units: str = "unitless", sheet: Mapping[str, Any] | None = None,
             capabilities: Sequence[str] | None = None, job_id: str | None = None,
             reference_notes: Sequence[str] = (), detect_numbered: bool = True, **planner_kwargs: Any) -> JobPlan:
        # The auto planner routes item by item, so it reads the whole request
        # itself: the requirement executor must not take the request from it.
        numbered = (detect_numbered and bool(split_items(prompt))
                    and getattr(self.planner, "name", "") != "auto")
        context = [] if numbered else self._context(prompt)
        request = PlanRequest(
            prompt=prompt,
            units=units,
            sheet=sheet,
            capabilities=frozenset(capabilities or ALL_KINDS),
            context=tuple(context),
            rules=self.rules,
            max_operations=int(self.rules.get("max_operations", 500)),
            reference_notes=tuple(reference_notes),
        )
        self._log("plan", f"planning with {self.planner.name}", job_id=job_id, context=len(context))
        notes: list[str] = []
        # Before any planner is built: an enumerated request whose items state
        # their own geometry is drawn by the requirement executor. No model, so
        # no repeated mistake, and the same sheet on every run.
        direct, direct_note = direct_raw(request) if numbered else (None, "")
        if numbered and direct is None:
            raise NumberedRequestError(direct_note)
        if direct is not None:
            try:
                spec = Spec.from_dict(direct, max_operations=int(self.rules.get("max_operations", 500)))
                if spec.units == "unitless" and units != "unitless":
                    spec = spec.with_units(units)
                adjusted, report = apply_rules(spec, self.rules)
                if not report.ok:
                    raise SpecError("; ".join(report.errors))
                ignored = intent.check(request.prompt, adjusted)
                if ignored:
                    raise SpecError(ignored)
                primitives = compile_spec(adjusted, library=self.library)
                missing = {prim["kind"] for prim in primitives} - set(request.capabilities)
                if missing:
                    raise CapabilityError(
                        f"the chosen backend cannot draw: {', '.join(sorted(missing))}. "
                        f"Supported: {', '.join(sorted(request.capabilities))}.")
                self._log("plan", f"drawn by the requirement executor: {direct_note}", job_id=job_id)
                return JobPlan(spec=adjusted, planner=DIRECT_NAME, model=None, attempts=1,
                               notes=notes + [direct_note, "no model was asked"],
                               rules=report, context=context, primitives=primitives)
            except SpecError as exc:
                raise NumberedRequestError(f"Numbered request failed validation: {exc}. No model was called.") from exc
        feedback = ""
        last_error = ""
        # Auto routes each item from the request itself: a retry would re-read
        # the same lines and, for the model items, pay for the same reply again.
        # One attempt, then the per-item reasons are the answer.
        attempts = 1 if getattr(self.planner, "name", "") == "auto" else self.max_attempts
        for attempt in range(1, attempts + 1):
            try:
                result: PlannerResult = self.planner.plan(request, feedback=feedback, **planner_kwargs) if feedback else self.planner.plan(request, **planner_kwargs)
            except PlannerError as exc:
                self._log("plan", f"planner failed: {exc}", job_id=job_id, level="error", attempt=attempt)
                raise
            notes.extend(result.notes)
            try:
                raw = result.raw
                # A planner that references an earlier element instead of
                # computing a derived coordinate has its offsets applied here,
                # before validation, so the arithmetic happens once.
                try:
                    requirements = extract_requirements(request.prompt)
                    if requirements:
                        raw = resolve_raw(raw, requirements)
                except (ValueError, TypeError):
                    raw = result.raw
                spec = Spec.from_dict(raw, max_operations=int(self.rules.get("max_operations", 500)))
                if spec.units == "unitless" and units != "unitless":
                    spec = spec.with_units(units)
                    notes.append(f"units defaulted to the job setting: {units}")
                adjusted, report = apply_rules(spec, self.rules)
                if not report.ok:
                    raise SpecError("; ".join(report.errors))
                # A valid plan can still answer a different question: a circle
                # for a request that asked for a half circle. That rejection is
                # fed back to the planner like any other validation error.
                ignored = intent.check(request.prompt, adjusted)
                if ignored:
                    raise SpecError(ignored)
                # A spec can be valid and still not be a drawing: every element on
                # one line, every label on top of another. That is what a model
                # returns when it was asked to lay out a sheet by itself, so it is
                # fed back like any other rejected plan instead of being shown.
                primitives = compile_spec(adjusted, library=self.library)
                # Read the compiled geometry, not the operation list: an arc, a
                # slot and a dimension are all one element on the page.
                unreadable = layout_problems(
                    primitives, prompt=request.prompt, sheet=request.sheet,
                    declared=adjusted.sheet,
                    # Auto composes the sheet from items that were each checked
                    # against their own numbers or their own reserved area.
                    check_sheet=getattr(self.planner, "name", "") != "auto")
                if unreadable:
                    raise SpecError("the plan is not a usable drawing: " + "; ".join(unreadable))
                missing = {prim["kind"] for prim in primitives} - set(request.capabilities)
                if missing:
                    raise CapabilityError(
                        f"the chosen backend cannot draw: {', '.join(sorted(missing))}. "
                        f"Supported: {', '.join(sorted(request.capabilities))}."
                    )
            except SpecError as exc:
                last_error = str(exc)
                self._log("validate", f"attempt {attempt} rejected: {last_error}", job_id=job_id, level="warning")
                feedback = last_error
                continue
            self._log("validate", f"plan accepted on attempt {attempt}", job_id=job_id,
                      operations=adjusted.kinds(), primitives=len(primitives))
            return JobPlan(spec=adjusted, planner=result.planner, model=result.model, attempts=attempt,
                           notes=notes, rules=report, context=context, primitives=primitives,
                           steps=list(getattr(result, "steps", []) or []))
        raise PlannerError(f"the plan was rejected {attempts} time(s). Last problem: {last_error}")
