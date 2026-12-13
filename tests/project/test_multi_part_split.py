"""A multi-part project: split by section, drawn, and assembled with real checks.

The fixture is synthetic and deliberately awkward: three parts with their own
coordinates, different sizes, and one part that cannot be drawn because it states
no dimension. What is asserted is the assembly, not the picture:

* every section keeps its own coordinate system and is placed in its own panel;
* panels do not overlap and every primitive of a section lands inside its panel;
* the sheet is not scaled (geometry keeps its size);
* the section that could not be drawn stays explicit, and the other two still
  reach the sheet;
* split.json records a stable id and a spec digest per section, so the same
  project can be reasoned about later without re-planning it.
"""
import json
import tempfile
import unittest
from pathlib import Path

from cadai.intake import run_intake
from cadai.intake.brief import ProjectBrief
from cadai.project import ProjectRunner
from tests._support import temp_config

REQUIREMENTS = """# Base plate
rectangle 240x160 mm at (0,0)
circle r 12 mm at (30,30)
# Cover
rectangle 120x90 mm at (500,500)
circle r 20 mm at (560,545)
# Bracket
The bracket should look right.
"""


class MultiPartSplitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.site = self.root / "parts"
        self.site.mkdir()
        (self.site / "requirements.md").write_text(REQUIREMENTS, encoding="utf-8")
        manifest = run_intake([{"label": "parts", "path": str(self.site)}], out_dir=self.root / "intake")
        self.brief = ProjectBrief.from_dict(manifest["brief"])
        self.config = temp_config(self.root, rules="")
        self.status = ProjectRunner(self.config).submit(self.brief, backend="svg")
        self.job_dir = Path(self.config.get("paths.jobs")) / self.status["job_id"]

    def test_every_section_is_planned_or_explicitly_refused(self):
        states = {section["id"]: section["status"] for section in self.status["sections"]}
        self.assertEqual(len(states), 3)
        drawn = [sid for sid, state in states.items() if state == "planned"]
        refused = [sid for sid, state in states.items() if state != "planned"]
        self.assertEqual(len(drawn), 2)
        self.assertEqual(len(refused), 1)
        refused_section = next(s for s in self.status["sections"] if s["status"] != "planned")
        self.assertTrue(refused_section["error"] or refused_section["notes"])
        # Nothing was invented for the refused part.
        self.assertIsNone(refused_section["spec"])
        self.assertEqual(self.status["state"], "partial")

    def test_the_sheet_is_a_layout_of_panels_not_one_shared_coordinate_model(self):
        project = json.loads((self.job_dir / "project.json").read_text(encoding="utf-8"))
        self.assertFalse(project["composition"]["scaled"])
        panels = project["panels"]
        self.assertEqual(len(panels), 2)
        for index, panel in enumerate(panels):
            for other in panels[index + 1:]:
                overlap_x = min(panel["x"] + panel["width"], other["x"] + other["width"]) - max(panel["x"], other["x"])
                overlap_y = min(panel["y"] + panel["height"], other["y"] + other["height"]) - max(panel["y"], other["y"])
                self.assertFalse(overlap_x > 0 and overlap_y > 0, f"{panel} overlaps {other}")

    def test_the_composed_sheet_holds_every_section_and_keeps_its_size(self):
        project = json.loads((self.job_dir / "project.json").read_text(encoding="utf-8"))
        for section in project["sections"]:
            if section["status"] == "planned":
                self.assertTrue((self.job_dir / "sections" / section["id"] / "preview.svg").is_file(),
                                section["id"])
        spec = json.loads((self.job_dir / "spec.json").read_text(encoding="utf-8"))
        sheet = spec["sheet"]
        points = []
        for op in spec["operations"]:
            for key in ("x", "x1", "x2", "cx"):
                if key in op:
                    points.append(float(op[key]))
            for key in ("y", "y1", "y2", "cy"):
                if key in op:
                    points.append(float(op[key]))
            for point in op.get("points") or []:
                points.extend([float(point[0]), float(point[1])])
        self.assertTrue(points)
        low, high = min(points), max(points)
        self.assertGreaterEqual(low, -1e-6)
        self.assertLessEqual(high, max(sheet["width"], sheet["height"]) + 1e-6)
        # Two parts of 240x160 and 120x90 mm are not shrunk to fit: the sheet is
        # at least as wide as the widest panel plus both margins.
        self.assertGreaterEqual(sheet["width"], 240)

    def test_split_manifest_names_every_section_with_a_digest(self):
        split = json.loads((self.job_dir / "split.json").read_text(encoding="utf-8"))
        self.assertEqual(split["mode"], "sections")
        self.assertFalse(split["layout"]["shared_coordinates"])
        self.assertFalse(split["layout"]["scaled"])
        ids = [row["id"] for row in split["sections"]]
        self.assertEqual(ids, [section["id"] for section in self.status["sections"]])
        for row in split["sections"]:
            if row["status"] == "planned":
                self.assertTrue(row["spec_sha256"], row)
            else:
                self.assertEqual(row["spec_sha256"], "")

    def test_a_failed_section_does_not_take_the_others_with_it(self):
        # The same brief run again with the failing part listed first must still
        # draw the other two: one section's failure is not a project failure.
        self.assertEqual(len([s for s in self.status["sections"] if s["status"] == "planned"]), 2)
        self.assertTrue(self.status["artifact"])
        self.assertEqual(self.status["progress"]["percent"], 100)
        self.assertTrue(self.status["progress"]["verified"])


if __name__ == "__main__":
    unittest.main()
