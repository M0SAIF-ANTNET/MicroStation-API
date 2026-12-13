"""A long project is bounded, and the bound is never silent.

Two ways a long project could quietly lose work, both closed here:

* more sections than the run limit: the sections past the limit used to be sliced
  off with nothing recorded anywhere. Now each one is named in status.json,
  project.json and the notes, and the run is reported ``partial`` rather than
  ``succeeded``.
* a section whose approved text is longer than one model call can carry: the
  model used to receive a silent 4000-character cut. The section now records
  that it was shortened, and the page shows it.
"""
import json
import tempfile
import unittest
from pathlib import Path

from cadai.intake import run_intake
from cadai.intake.brief import ProjectBrief
from cadai.project import ProjectRunner
from cadai.project.section import MODEL_TEXT_LIMIT
from tests._support import temp_config


def _requirements(count: int) -> str:
    lines = ["# Long project"]
    for index in range(count):
        lines.append(f"# Panel {index + 1}")
        lines.append(f"rectangle 100x60 mm at ({index * 10},0)")
    return "\n".join(lines) + "\n"


class SectionLimitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.site = self.root / "site"
        self.site.mkdir()

    def _brief(self, count: int) -> ProjectBrief:
        (self.site / "requirements.md").write_text(_requirements(count), encoding="utf-8")
        manifest = run_intake([{"label": "site", "path": str(self.site)}], out_dir=self.root / "intake")
        return ProjectBrief.from_dict(manifest["brief"])

    def test_the_intake_cap_names_the_headings_it_left_out(self):
        brief = self._brief(12)
        self.assertEqual(len(brief.sections), 8)          # the brief's own cap
        self.assertEqual(len(brief.dropped_sections), 5)  # 13 headings, 8 kept
        self.assertEqual(brief.dropped_sections[0]["title"], "Panel 8")
        for item in brief.dropped_sections:
            self.assertIn("intake stopped at 8 sections", item["reason"])
        self.assertTrue(any("stopped at 8 sections" in note for note in brief.notes))

    def test_a_run_limit_names_every_section_it_did_not_run(self):
        brief = self._brief(3)
        config = temp_config(self.root, rules="")
        runner = ProjectRunner(config)
        status = runner.submit(brief, backend="svg", max_sections=2)
        self.assertEqual(len(status["sections"]), 2)
        self.assertGreaterEqual(len(status["sections_skipped"]), 1)
        skipped_ids = [item["id"] for item in status["sections_skipped"] if item["id"]]
        self.assertEqual(skipped_ids, [section.id for section in brief.sections[2:]])
        for item in status["sections_skipped"]:
            if item["id"]:
                self.assertIn("project.max_sections", item["reason"])
        self.assertTrue(any("not run" in note for note in status["notes"]))
        job_dir = Path(config.get("paths.jobs")) / status["job_id"]
        project = json.loads((job_dir / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(len(project["sections_skipped"]), len(status["sections_skipped"]))
        self.assertEqual(project["limits"]["max_sections"], 2)

    def test_a_run_inside_both_limits_reports_nothing_skipped(self):
        brief = self._brief(3)
        self.assertEqual(len(brief.sections), 4)
        self.assertEqual(brief.dropped_sections, [])
        config = temp_config(self.root, rules="")
        status = ProjectRunner(config).submit(brief, backend="svg")
        self.assertIn(status["state"], ("succeeded", "partial"))
        self.assertEqual(status["sections_skipped"], [])

    def test_the_run_limit_is_configurable(self):
        brief = self._brief(3)
        config = temp_config(self.root, rules="")
        config.data["project"]["max_sections"] = 2
        status = ProjectRunner(config).submit(brief, backend="svg")
        self.assertEqual(len(status["sections"]), 2)
        self.assertEqual(len([item for item in status["sections_skipped"] if item["id"]]), 2)
        self.assertEqual(status["limits"]["max_sections"], 2)

    def test_a_section_text_longer_than_one_call_is_marked_shortened(self):
        body = "\n".join(f"rectangle {100 + index}x60 mm at ({index},0)" for index in range(400))
        self.assertGreater(len(body), MODEL_TEXT_LIMIT)
        (self.site / "requirements.md").write_text(f"# Big panel\n{body}\n", encoding="utf-8")
        manifest = run_intake([{"label": "site", "path": str(self.site)}], out_dir=self.root / "intake")
        brief = ProjectBrief.from_dict(manifest["brief"])
        config = temp_config(self.root, rules="")

        class _Stub:
            name = "ollama"
            model = "stub"
            timeout = 5

            def plan(self, request, *, model=None, feedback=""):
                raise RuntimeError("the stub planner is not expected to be called with a spec")

        # Use the model path with a planner that returns a valid spec, so the
        # section is planned and the truncation note survives on the result.
        from cadai.planner.base import PlannerResult

        class _Good:
            name = "ollama"
            model = "stub"
            timeout = 5

            def plan(self, request, *, model=None, feedback=""):
                return PlannerResult(raw={"operations": [{"op": "rectangle", "x": 0, "y": 0,
                                                          "width": 100, "height": 60}]},
                                     planner="ollama", model="stub")

        runner = ProjectRunner(config, planners={"ollama": _Good()})
        status = runner.submit(brief, backend="svg", planner_names=["ollama"])
        self.assertIn(status["state"], ("succeeded", "partial"), status.get("error"))
        section = next(item for item in status["sections"] if item["status"] == "planned")
        self.assertTrue(section["truncated"], section)
        self.assertTrue(any("characters" in note for note in section["notes"]), section["notes"])


if __name__ == "__main__":
    unittest.main()
