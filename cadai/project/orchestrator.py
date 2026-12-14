"""Decide which section is drawn by which planner, and refuse the rest.

The orchestrator is deterministic on purpose. A section is offered to each
planner in the configured order; the first planner that produces a spec which
validates wins. If none does, the section is reported unsupported with the last
real error. There is no quiet substitution, no invented dimension and no
fallback to a provider that was not configured.

The online provider is not a planner here: it is a separate, approved path the
runner uses after the offline planners have had their turn.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..intake.brief import ProjectBrief, SectionDraft
from ..geometry import compile_spec
from ..knowledge import apply_rules
from ..backends.base import BackendError, CapabilityError
from ..planner.base import Planner, PlannerCancelled, PlannerError, PlannerRefused, PlannerTimeout, PlannerUnavailable
from ..planner.pipeline import PlannerPipeline
from ..specification import Spec, SpecError
from ..planner.direct import NumberedRequestError
from ..requirements import split_items
from .section import MODEL_TEXT_LIMIT, SectionResult, instruction_prompt, op_budget, rules_prompt, section_sources


SHAPE_WORDS = ("rectangle", "rect", "circle", "arc", "polyline", "line", "slot", "boss", "plate",
               "bracket", "flange", "hole", "holes", "مستطيل", "دايرة", "دائرة", "قوس", "نص", "خط", "لوحة")


def _undimensioned(text: str) -> bool:
    """A section that asks for a shape but states no number at all.

    That is a missing input, not a planning failure: neither a local model nor a
    provider is allowed to invent the number, so it is never offered online.
    """
    lowered = (text or "").lower()
    if any(char.isdigit() for char in lowered):
        return False
    return any(word in lowered for word in SHAPE_WORDS)


def _failure_code(exc: BaseException) -> str:
    """One stable word for why a planner could not draw a section."""
    if isinstance(exc, CapabilityError):
        return "engine_unsupported"
    # A timeout is a slow run, not a missing service, so it gets its own word.
    if isinstance(exc, PlannerTimeout):
        return "local_timeout"
    if isinstance(exc, PlannerUnavailable):
        return "local_unavailable"
    if isinstance(exc, PlannerRefused):
        return "local_refused"
    return "local_planning_failure"


class ProjectOrchestrator:
    def __init__(self, *, planners: Mapping[str, Planner], rules: Mapping[str, Any],
                 library: Mapping[str, Any] | None = None, store: Any = None, log: Any = None,
                 max_attempts: int = 2, retrieval_results: int = 0,
                 capabilities: Sequence[str] = ("line", "circle", "polyline", "text"),
                 max_ops_per_section: int = 200, job_id: str = "",
                 precomputed: Mapping[str, dict] | None = None,
                 reference_notes: Sequence[str] = ()) -> None:
        self.planners = dict(planners)
        self.rules = dict(rules)
        self.library = dict(library or {})
        self.store = store
        self.log = log
        self.max_attempts = max(1, int(max_attempts))
        self.retrieval_results = max(0, int(retrieval_results))
        self.capabilities = tuple(capabilities)
        self.max_ops_per_section = int(max_ops_per_section)
        self.job_id = job_id
        self.precomputed = dict(precomputed or {})
        self.reference_notes = tuple(reference_notes)

    def _event(self, stage: str, message: str, **fields: Any) -> None:
        if self.log is not None:
            self.log.event(stage, message, job_id=self.job_id or None, **fields)

    def _section_rules(self) -> dict:
        rules = dict(self.rules)
        rules["max_operations"] = op_budget(self.rules, per_section=self.max_ops_per_section)
        return rules

    def _accept_spec(self, result: SectionResult, spec_dict: Mapping[str, Any], *, planner: str,
                     model: str | None) -> bool:
        """Validate a spec that did not come from a planner (an approved provider reply)."""
        try:
            spec = Spec.from_dict(dict(spec_dict), max_operations=int(self.rules.get("max_operations", 500)))
            adjusted, report = apply_rules(spec, self.rules)
            if not report.ok:
                raise SpecError("; ".join(report.errors))
            primitives = compile_spec(adjusted, library=self.library)
            missing = {prim["kind"] for prim in primitives} - set(self.capabilities)
            if missing:
                raise CapabilityError(f"the chosen backend cannot draw: {', '.join(sorted(missing))}")
        except (SpecError, CapabilityError) as exc:
            result.failure = "engine_unsupported" if isinstance(exc, CapabilityError) else "local_planning_failure"
            result.error = str(exc)
            result.notes.append(f"{planner}: {exc}")
            return False
        result.status = "planned"
        result.planner = planner
        result.model = model
        result.spec = adjusted.to_dict()
        result.primitives = primitives
        result.op_count = adjusted.op_count
        result.failure = "local_ok"
        return True

    def plan_section(self, brief: ProjectBrief, section: SectionDraft, planner_names: Sequence[str]) -> SectionResult:
        result = SectionResult(id=section.id, title=section.title, requirement_ids=list(section.requirement_ids),
                               sources=section_sources(brief, section))
        if section.id in self.precomputed:
            entry = self.precomputed[section.id]
            if self._accept_spec(result, entry.get("spec") or {}, planner=str(entry.get("planner") or "online"),
                                 model=entry.get("model")):
                result.notes.append("drawn from a spec that was already approved for this section")
                return result
            result.status = "unsupported"
            return result
        last_error = ""
        for name in planner_names:
            planner = self.planners.get(name)
            if planner is None:
                last_error = f"planner {name!r} is not configured"
                result.failure = "not_configured"
                result.notes.append(last_error)
                continue
            approved_text = rules_prompt(brief, section)
            if not approved_text.strip():
                last_error = "this section has no approved text to draw from"
                result.failure = "missing_input"
                result.notes.append(last_error)
                continue
            original = approved_text
            numbered = not section.source and bool(split_items(original))
            prompt = original if numbered else (approved_text if name == "rule_based" else instruction_prompt(brief, section))
            if name != "rule_based" and not numbered:
                quoted = brief.section_text(section) or "\n".join(section.excerpt or [])
                if len(quoted) > MODEL_TEXT_LIMIT:
                    result.truncated = True
                    note = (f"the approved text for this section is {len(quoted)} characters; the model saw the "
                            f"first {MODEL_TEXT_LIMIT} only")
                    result.notes.append(note)
                    self._event("section", f"{section.id}: {note}", section=section.id, planner=name,
                                level="warning")
            pipeline = PlannerPipeline(planner, rules=self._section_rules(), store=self.store,
                                       max_attempts=self.max_attempts, retrieval_results=self.retrieval_results,
                                       log=self.log, library=self.library)
            try:
                plan = pipeline.plan(prompt, units=brief.units, capabilities=self.capabilities, job_id=self.job_id,
                                     reference_notes=self.reference_notes, detect_numbered=numbered)
            except (PlannerCancelled, NumberedRequestError):
                raise
            except (PlannerError, SpecError, BackendError) as exc:
                last_error = str(exc)
                result.attempts += 1
                result.failure = _failure_code(exc)
                if result.failure == "local_planning_failure" and _undimensioned(rules_prompt(brief, section)):
                    result.failure = "missing_input"
                result.notes.append(f"{name}: {last_error}")
                self._event("section", f"{section.id}: {name} could not draw this section: {last_error}",
                            section=section.id, planner=name, level="warning")
                continue
            result.status = "planned"
            result.planner = plan.planner
            result.model = plan.model
            result.spec = plan.spec.to_dict()
            result.primitives = plan.primitives
            result.notes.extend(plan.notes)
            result.skipped_lines = [note[len("skipped line: "):] for note in plan.notes
                                    if note.startswith("skipped line: ")]
            result.attempts += plan.attempts
            result.op_count = plan.spec.op_count
            result.failure = "local_ok"
            self._event("section", f"{section.id}: drawn by {plan.planner}", section=section.id,
                        operations=plan.spec.kinds())
            return result
        result.status = "unsupported"
        result.error = last_error or "no planner was available for this section"
        self._event("section", f"{section.id}: not drawn ({result.error})", section=section.id, level="warning")
        return result

    def run(self, brief: ProjectBrief, *, planner_names: Sequence[str] | None = None,
            sections: Sequence[SectionDraft] | None = None,
            on_result: Any = None) -> list[SectionResult]:
        """Plan every section in order, reporting each finished section to the caller.

        ``on_result(index, total, result)`` lets the job write real progress: how
        many sections are done out of how many, with no invented percentage.
        """
        names = list(planner_names or ["rule_based"])
        chosen_sections = list(sections if sections is not None else brief.sections)
        results: list[SectionResult] = []
        for index, section in enumerate(chosen_sections, start=1):
            result = self.plan_section(brief, section, names)
            results.append(result)
            if on_result is not None:
                on_result(index, len(chosen_sections), result)
        return results
