import unittest

from cadai.intake.brief import ProjectBrief, SectionDraft
from cadai.knowledge import DEFAULT_RULES
from cadai.planner.base import PlannerError, PlannerResult
from cadai.project.orchestrator import ProjectOrchestrator


def draft(section_id: str = "sec-01", excerpt=None) -> SectionDraft:
    return SectionDraft(id=section_id, title="Plate", source="requirements.md", line=1,
                        excerpt=excerpt if excerpt is not None else ["rectangle 100x60 at (0,0)"])


def brief(*sections: SectionDraft) -> ProjectBrief:
    return ProjectBrief(title="T", units="mm", requirements=[], sections=list(sections),
                        sources=[{"root": "site", "path": "requirements.md", "bytes": 10, "sha256": "x",
                                  "kind": "text", "facts": {}, "truncated": False, "chars": 10}])


class Refusing:
    name = "refusing"

    def plan(self, request, **kwargs):
        raise PlannerError("this planner cannot draw that")


class Fixed:
    def __init__(self, name, operations):
        self.name = name
        self.operations = operations
        self.calls = 0

    def plan(self, request, **kwargs):
        self.calls += 1
        return PlannerResult(raw={"units": "mm", "operations": self.operations}, planner=self.name)


class OrchestratorTests(unittest.TestCase):
    def test_first_planner_that_validates_wins(self):
        good = Fixed("second", [{"op": "rectangle", "x": 0, "y": 0, "width": 100, "height": 60}])
        orchestrator = ProjectOrchestrator(planners={"refusing": Refusing(), "second": good}, rules=DEFAULT_RULES)
        result = orchestrator.plan_section(brief(draft()), draft(), ["refusing", "second"])
        self.assertEqual(result.status, "planned")
        self.assertEqual(result.planner, "second")
        self.assertEqual(good.calls, 1)
        self.assertTrue(any("refusing" in note for note in result.notes))

    def test_all_planners_refusing_reports_unsupported_with_a_reason(self):
        orchestrator = ProjectOrchestrator(planners={"refusing": Refusing()}, rules=DEFAULT_RULES)
        result = orchestrator.plan_section(brief(draft()), draft(), ["refusing"])
        self.assertEqual(result.status, "unsupported")
        self.assertIn("cannot draw", result.error)
        self.assertIsNone(result.spec)

    def test_a_missing_planner_is_reported_not_skipped_silently(self):
        orchestrator = ProjectOrchestrator(planners={}, rules=DEFAULT_RULES)
        result = orchestrator.plan_section(brief(draft()), draft(), ["ollama"])
        self.assertEqual(result.status, "unsupported")
        self.assertIn("not configured", result.error)

    def test_section_budget_is_enforced(self):
        many = [{"op": "line", "x1": 0, "y1": 0, "x2": index + 1, "y2": 1} for index in range(50)]
        planner = Fixed("big", many)
        orchestrator = ProjectOrchestrator(planners={"big": planner}, rules=DEFAULT_RULES, max_ops_per_section=10)
        result = orchestrator.plan_section(brief(draft()), draft(), ["big"])
        self.assertEqual(result.status, "unsupported")
        self.assertIn("10", result.error)

    def test_a_section_with_no_approved_text_is_not_invented(self):
        orchestrator = ProjectOrchestrator(planners={"refusing": Refusing()}, rules=DEFAULT_RULES)
        empty = draft(excerpt=[])
        result = orchestrator.plan_section(brief(empty), empty, ["refusing"])
        self.assertEqual(result.status, "unsupported")
        self.assertIn("no approved text", result.error)

    def test_provenance_is_carried_into_the_result(self):
        planner = Fixed("one", [{"op": "rectangle", "x": 0, "y": 0, "width": 10, "height": 10}])
        orchestrator = ProjectOrchestrator(planners={"one": planner}, rules=DEFAULT_RULES)
        result = orchestrator.plan_section(brief(draft()), draft(), ["one"])
        self.assertEqual(result.sources[0]["root"], "site")
        self.assertEqual(result.sources[0]["path"], "requirements.md")


if __name__ == "__main__":
    unittest.main()
