"""Company history: one read-only location, bounded, labelled, and degrading clearly."""
import json
import tempfile
import unittest
from pathlib import Path

from cadai.config import load_config
from cadai.history import CompanyArchive
from cadai.retrieval import open_store


class CompanyArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.archive_dir = self.root / "archive"
        self.archive_dir.mkdir()
        (self.archive_dir / "pump-room.json").write_text(json.dumps({
            "id": "pump-1", "title": "Pump room layout", "prompt": "drainage pump room 120 mm",
            "spec": {}, "tags": ["pumps"]}), encoding="utf-8")
        (self.archive_dir / "notes.md").write_text("# Valve schedule\nGate valve 80 mm\n", encoding="utf-8")
        (self.archive_dir / "scan.pdf").write_bytes(b"%PDF-1.4 not really")
        self.store = open_store("memory://")

    def tearDown(self):
        self.tmp.cleanup()

    def config(self, path=None, **extra):
        overrides = {"paths": {"jobs": str(self.root / "jobs"), "logs": str(self.root / "logs"),
                               "storage": "memory://", "archive_state": str(self.root / "archive-state.json")},
                     "intake": {"roots": [{"label": "company", "path": str(self.archive_dir)}]},
                     "retrieval": {"company": {"path": str(path if path is not None else self.archive_dir), **extra}}}
        return load_config(None, overrides=overrides)

    def test_no_location_is_reported_clearly(self):
        archive = CompanyArchive(self.config(path=""), store=self.store)
        status = archive.status()
        self.assertEqual(status["state"], "not_configured")
        self.assertIn("retrieval.company.path", status["reason"])

    def test_an_unreachable_location_degrades_instead_of_claiming_empty(self):
        archive = CompanyArchive(self.config(path=self.root / "missing"), store=self.store)
        status = archive.status()
        self.assertEqual(status["state"], "unreachable")
        result = archive.search("pump", limit=3)
        self.assertEqual(result["company"], [])
        self.assertIn("not reachable", result["note"])

    def test_a_location_outside_an_approved_root_is_refused(self):
        outside = self.root / "outside"
        outside.mkdir()
        archive = CompanyArchive(self.config(path=outside), store=self.store)
        status = archive.status()
        self.assertEqual(status["state"], "refused")
        self.assertIn("approve-root", status["reason"])

    def test_refresh_indexes_text_and_names_what_it_cannot_read(self):
        archive = CompanyArchive(self.config(), store=self.store)
        result = archive.refresh()
        self.assertEqual(result["status"]["state"], "ready")
        self.assertEqual(result["indexed"], 2)
        self.assertEqual(result["status"]["formats"][".json"], 1)
        self.assertIn(".pdf", result["status"]["unreadable"])
        self.assertTrue(result["status"]["indexed_at"])

    def test_refresh_is_bounded_by_the_file_limit(self):
        for index in range(5):
            (self.archive_dir / f"note-{index}.md").write_text(f"# Note {index}\nvalue {index} mm\n", encoding="utf-8")
        archive = CompanyArchive(self.config(max_files=2), store=self.store)
        result = archive.refresh()
        self.assertLessEqual(result["indexed"], 2)

    def test_refresh_never_modifies_the_archive(self):
        before = {path.name: path.read_bytes() for path in self.archive_dir.iterdir()}
        CompanyArchive(self.config(), store=self.store).refresh()
        after = {path.name: path.read_bytes() for path in self.archive_dir.iterdir()}
        self.assertEqual(before, after)

    def test_search_separates_company_history_from_the_local_index(self):
        self.store.index(__import__("cadai.retrieval", fromlist=["ProjectRecord"]).ProjectRecord(
            id="job-1", title="Local pump job", prompt="pump room", source="job"))
        archive = CompanyArchive(self.config(), store=self.store)
        archive.refresh()
        result = archive.search("pump", limit=5)
        self.assertTrue(any(row["id"].startswith("company:") for row in result["company"]))
        self.assertTrue(all(not row["id"].startswith("company:") for row in result["local"]))
        self.assertEqual(result["note"], "")


if __name__ == "__main__":
    unittest.main()
