import json
import tempfile
import unittest
from pathlib import Path

from cadai.config import load_config
from cadai.intake import run_intake
from cadai.intake.brief import ProjectBrief
from cadai.online import OnlinePlanProvider, OnlinePolicy, approve
from cadai.project import ProjectRunner
from tests._support import temp_config

REQUIREMENTS = """# Mounting plate
rectangle 120x80 mm at (0,0)
text "MOUNTING PLATE" at (10,70) h 5
# Cover detail
Circle r 25 mm at (40,40)
"""


def project_config(tmp: Path, *, online: dict | None = None, content: str = "company"):
    overrides = {
        "paths": {"jobs": str(tmp / "jobs"), "logs": str(tmp / "logs"), "storage": "memory://",
                  "rules": "", "symbols": [], "web": "", "seed": ""},
        "intake": {"roots": [{"label": "site", "path": str(tmp / "site"), "content": content}]},
        "logging": {"include_content": False},
    }
    if online:
        overrides["online"] = online
    return load_config(None, overrides=overrides)


class ProjectRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.site = self.root / "site"
        self.site.mkdir()
        (self.site / "requirements.md").write_text(REQUIREMENTS, encoding="utf-8")
        self.manifest = run_intake([{"label": "site", "path": str(self.site)}], out_dir=self.root / "intake")
        self.brief = ProjectBrief.from_dict(self.manifest["brief"])

    def test_two_sections_are_drawn_into_one_project(self):
        config = project_config(self.root)
        runner = ProjectRunner(config)
        status = runner.submit(self.brief, backend="dxf")
        self.assertEqual(status["state"], "succeeded", status.get("error"))
        job = Path(config.get("paths.jobs")) / status["job_id"]
        for name in ("status.json", "project.json", "validation.json", "spec.json", "preview.svg",
                     "result.dxf", "brief.json", "learning.json"):
            self.assertTrue((job / name).is_file(), name)
        project = json.loads((job / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(len(project["sections"]), 2)
        self.assertTrue(all(section["status"] == "planned" for section in project["sections"]))
        self.assertTrue(project["sections"][0]["requirement_ids"])
        self.assertEqual(project["sections"][0]["sources"][0]["root"], "site")
        self.assertTrue(project["validation"]["ok"])
        self.assertEqual(len(project["panels"]), 2)
        self.assertFalse(project["composition"]["scaled"])
        self.assertIn("ENTITIES", (job / "result.dxf").read_text(encoding="utf-8"))
        self.assertTrue((job / "sections" / project["sections"][0]["id"] / "spec.json").is_file())

    def test_an_undrawable_section_makes_the_project_partial_not_invented(self):
        with (self.site / "requirements.md").open("a", encoding="utf-8") as handle:
            handle.write("# Notes\nPlate thickness 6 mm.\n")
        self.manifest = run_intake([{"label": "site", "path": str(self.site)}], out_dir=self.root / "intake2")
        self.brief = ProjectBrief.from_dict(self.manifest["brief"])
        config = project_config(self.root)
        status = ProjectRunner(config).submit(self.brief, backend="svg")
        self.assertEqual(status["state"], "partial", status.get("error"))
        self.assertEqual(status["validation"]["not_drawn"], 1)
        self.assertTrue(status["validation"]["warnings"])
        self.assertTrue(status["artifact"]["name"].endswith(".svg"))

    def test_learning_selection_is_recorded_in_the_job(self):
        config = project_config(self.root)
        status = ProjectRunner(config).submit(self.brief, backend="svg", learning_ids=["ezdxf", "svg2"])
        job = Path(config.get("paths.jobs")) / status["job_id"]
        learning = json.loads((job / "learning.json").read_text(encoding="utf-8"))
        self.assertEqual([source["id"] for source in learning["sources"]], ["ezdxf", "svg2"])
        self.assertTrue(learning["conventions"])

    def test_online_section_waits_for_an_approved_payload(self):
        with (self.site / "requirements.md").open("a", encoding="utf-8") as handle:
            handle.write("# Notes\nPlate thickness 6 mm.\n")
        self.manifest = run_intake([{"label": "site", "path": str(self.site)}], out_dir=self.root / "intake3")
        self.brief = ProjectBrief.from_dict(self.manifest["brief"])
        config = project_config(self.root, content="public",
                                online={"mode": "public_demo", "provider": {"base_url": "https://api.example.com",
                                                                           "model": "demo"},
                                        "allowed_hosts": ["api.example.com"]})
        notes_section = [section for section in self.brief.sections if section.title == "Notes"][0]
        status = ProjectRunner(config).submit(self.brief, backend="svg", online_sections=[notes_section.id])
        self.assertEqual(status["state"], "partial", status.get("error"))
        record = status["online"][0]
        self.assertEqual(record["status"], "approval_pending")
        approval_file = Path(record["approval_file"])
        self.assertTrue(approval_file.is_file())
        self.assertEqual(status["sections"][-1]["status"], "online_pending")

        approve(approval_file, record["digest"])
        approved_dir = self.root / "approved"
        approved_dir.mkdir()
        (approved_dir / approval_file.name).write_text(approval_file.read_text(encoding="utf-8"), encoding="utf-8")

        def transport(url, body, headers):
            return json.dumps({"choices": [{"message": {"content": json.dumps(
                {"operations": [{"op": "rectangle", "x": 0, "y": 0, "width": 40, "height": 6}]})}}]}).encode()

        policy = OnlinePolicy.from_config(config)
        runner = ProjectRunner(config, online_provider=OnlinePlanProvider(policy, transport=transport))
        status = runner.submit(self.brief, backend="svg", online_sections=[notes_section.id],
                               approval_dir=approved_dir)
        self.assertEqual(status["state"], "succeeded", status.get("error"))
        self.assertEqual(status["online"][0]["status"], "sent")
        drawn = [section for section in status["sections"] if section["id"] == notes_section.id][0]
        self.assertEqual(drawn["planner"], "online")

    def test_company_content_is_never_sent_even_when_online_is_on(self):
        with (self.site / "requirements.md").open("a", encoding="utf-8") as handle:
            handle.write("# Notes\nPlate thickness 6 mm.\n")
        self.manifest = run_intake([{"label": "site", "path": str(self.site)}], out_dir=self.root / "intake4")
        self.brief = ProjectBrief.from_dict(self.manifest["brief"])
        config = project_config(self.root, content="company",
                                online={"mode": "public_demo", "provider": {"base_url": "https://api.example.com"},
                                        "allowed_hosts": ["api.example.com"]})
        notes_section = [section for section in self.brief.sections if section.title == "Notes"][0]
        status = ProjectRunner(config).submit(self.brief, backend="svg", online_sections=[notes_section.id])
        self.assertEqual(status["online"][0]["status"], "refused")
        self.assertIn("company content", status["online"][0]["error"])
        self.assertFalse(any(Path(item["approval_file"]).exists() for item in status["online"]
                             if item.get("approval_file")))


if __name__ == "__main__":
    unittest.main()
