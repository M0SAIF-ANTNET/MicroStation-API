"""Edit or new, delete, the folder explorer, routing by content, and the archive path."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from cadai import files as tree_files
from cadai.config import load_config
from cadai.history import CompanyArchive
from cadai.jobs import JobRequest
from cadai.requirements import extract
from cadai.routing import ROUTE_DETERMINISTIC, ROUTE_LOCAL, ROUTE_ONLINE, route_requirements
from tests._support import make_manager

PROMPT = """Three parts, all mm:
1) rectangle 200x120 at (0,0)
2) circle r 8 at (30,30)
3) text "PLATE" height 6 at (20,100)
"""


class TaskControlTest(unittest.TestCase):
    def test_a_new_job_says_new_and_an_edit_names_the_job_it_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = make_manager(Path(tmp))
            first = manager.submit(JobRequest(prompt=PROMPT, units="mm", backend="svg"))
            self.assertEqual(first["intent"], "new")
            self.assertIsNone(first["edits"])
            second = manager.submit(JobRequest(prompt=PROMPT, units="mm", backend="svg",
                                               base_job_id=first["job_id"]))
            self.assertEqual(second["intent"], "edit")
            self.assertEqual(second["edits"], first["job_id"])
            self.assertTrue((manager.jobs_root / first["job_id"]).is_dir(), "the base job is untouched")

    def test_delete_removes_the_folder_and_its_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = make_manager(Path(tmp))
            status = manager.submit(JobRequest(prompt=PROMPT, units="mm", backend="svg"))
            job_dir = manager.jobs_root / status["job_id"]
            self.assertTrue(job_dir.is_dir())
            result = manager.delete(status["job_id"])
            self.assertTrue(result["deleted"])
            self.assertTrue(result["artifact_removed"])
            self.assertFalse(job_dir.exists())
            self.assertIsNone(manager.get(status["job_id"]))

    def test_a_running_job_is_not_deleted_under_the_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            manager = make_manager(Path(tmp))
            job_id, job_dir, status = manager.create(JobRequest(prompt=PROMPT, units="mm", backend="svg"))
            status["state"] = "running"
            result = manager.delete(job_id)
            self.assertFalse(result["deleted"])
            self.assertIn("cancel it first", result["reason"])
            self.assertTrue(job_dir.is_dir())


class ExplorerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "parts").mkdir()
        (self.root / "parts" / "plate.md").write_text("plate", encoding="utf-8")
        (self.root / "notes.md").write_text("notes", encoding="utf-8")
        self.config = load_config(None, overrides={"intake": {"roots": [
            {"label": "site", "path": str(self.root)}]}})

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_tree_lists_folders_before_files(self):
        report = tree_files.tree(self.config, "site")
        self.assertEqual([row["name"] for row in report["entries"]], ["parts", "notes.md"])
        self.assertEqual(report["entries"][1]["type"], "file")

    def test_a_move_stays_inside_the_approved_folder(self):
        result = tree_files.move(self.config, "site", "notes.md", "parts")
        self.assertTrue(result["moved"])
        self.assertTrue((self.root / "parts" / "notes.md").is_file())
        with self.assertRaises(tree_files.FileError):
            tree_files.move(self.config, "site", "../outside.md", "parts")
        with self.assertRaises(tree_files.FileError):
            tree_files.move(self.config, "site", "parts", "parts")


    def test_a_move_never_overwrites(self):
        (self.root / "parts" / "notes.md").write_text("existing", encoding="utf-8")
        with self.assertRaises(tree_files.FileError):
            tree_files.move(self.config, "site", "notes.md", "parts")
        self.assertEqual((self.root / "parts" / "notes.md").read_text(encoding="utf-8"), "existing")

    def test_an_unknown_root_is_refused(self):
        with self.assertRaises(tree_files.FileError):
            tree_files.tree(self.config, "not-a-root")


class RoutingTest(unittest.TestCase):
    def test_numbered_items_route_to_the_executor(self):
        report = route_requirements(extract(PROMPT), content="company", model_configured=True,
                                    provider_configured=True)
        self.assertEqual(report["routes"].get(ROUTE_DETERMINISTIC), len(report["items"]))
        self.assertNotIn(ROUTE_ONLINE, report["routes"])

    def test_company_content_never_routes_online(self):
        prompt = "1) some prose about the client line\n2) another prose item\n3) a third prose item\n"
        report = route_requirements(extract(prompt), content="company", model_configured=True,
                                    provider_configured=True)
        self.assertNotIn(ROUTE_ONLINE, report["routes"])
        self.assertEqual(report["routes"].get(ROUTE_LOCAL), len(report["items"]))
        self.assertTrue(all(row.get("blocked_online") for row in report["items"]))
        self.assertIn("never leaves this machine", report["items"][0]["reason"])

    def test_public_prose_may_use_a_configured_provider(self):
        prompt = "1) some prose about a public sample\n2) another prose item\n3) a third prose item\n"
        report = route_requirements(extract(prompt), content="public", model_configured=True,
                                    provider_configured=True)
        self.assertEqual(report["routes"].get(ROUTE_ONLINE), len(report["items"]))


class ArchivePathTest(unittest.TestCase):
    def test_a_saved_path_is_used_when_the_config_names_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "old-projects"
            old.mkdir()
            config = load_config(None, overrides={"paths": {"archive_state": str(root / "state.json")},
                                                  "intake": {"roots": [{"label": "old", "path": str(old)}]}})
            archive = CompanyArchive(config)
            self.assertFalse(archive.settings()["path"])
            state = archive._state()
            state["path"] = str(old)
            archive._save_state(state)
            self.assertEqual(archive.settings()["path"], str(old))
            self.assertTrue(CompanyArchive(config).status()["configured"])


if __name__ == "__main__":
    unittest.main()
