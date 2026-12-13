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
from ..knowledge import apply_rules
from ..planner.base import Planner, PlannerError
from ..planner.pipeline import PlannerPipeline
from ..specification import Spec, SpecError
from .section import SectionResult, instruction_prompt, op_budget, rules_prompt, section_sources


class ProjectOrchestrator:
    def __init__(self, *, planners: Mapping[str, Planner], rules: Mapping[str, Any],
                 library: Mapping[str, Any] | None = None, store: Any = None, log: Any = None,
                 max_attempts: int = 2, retrieval_results: int = 0,
                 capabilities: Sequence[str] = ("line", "circle", "polyline", "text"),
                 max_ops_per_section: int = 200, job_id: str = "") -> None:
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

    def _event(self, stage: str, message: str, **fields: Any) -> None:
        if self.log is not None:
            self.log.event(stage, message, job_id=self.job_id or None, **fields)

    def _section_rules(self) -> dict:
        rules = dict(self.rules)
        rules["max_operations"] = op_budget(self.rules, per_section=self.max_ops_per_section)
        return rules

    def plan_section(self, brief: ProjectBrief, section: SectionDraft, planner_names: Sequence[str]) -> SectionResult:
        result = SectionResult(id=section.id, title=section.title, requirement_ids=list(section.requirement_ids),
                               sources=section_sources(brief, section))
        last_error = ""
        for name in planner_names:
            planner = self.planners.get(name)
            if planner is None:
                last_error = f"planner {name!r} is not configured"
                result.notes.append(last_error)
                continue
            approved_text = rules_prompt(brief, section)
            if not approved_text.strip():
                last_error = "this section has no approved text to draw from"
                result.notes.append(last_error)
                continue
            prompt = approved_text if name == "rule_based" else instruction_prompt(brief, section)
            pipeline = PlannerPipeline(planner, rules=self._section_rules(), store=self.store,
                                       max_attempts=self.max_attempts, retrieval_results=self.retrieval_results,
                                       log=self.log, library=self.library)
            try:
                plan = pipeline.plan(prompt, units=brief.units, capabilities=self.capabilities, job_id=self.job_id)
            except (PlannerError, SpecError) as exc:
                last_error = str(exc)
                result.attempts += 1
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
            self._event("section", f"{section.id}: drawn by {plan.planner}", section=section.id,
                        operations=plan.spec.kinds())
            return result
        result.status = "unsupported"
        result.error = last_error or "no planner was available for this section"
        self._event("section", f"{section.id}: not drawn ({result.error})", section=section.id, level="warning")
        return result

    def run(self, brief: ProjectBrief, *, planner_names: Sequence[str] | None = None,
            sections: Sequence[SectionDraft] | None = None) -> list[SectionResult]:
        names = list(planner_names or ["rule_based"])
        chosen_sections = list(sections if sections is not None else brief.sections)
        return [self.plan_section(brief, section, names) for section in chosen_sections]
