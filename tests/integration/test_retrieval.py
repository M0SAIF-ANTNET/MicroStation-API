import tempfile
import unittest
from pathlib import Path

from cadai.jobs import JobRequest
from cadai.netguard import OfflineViolation
from cadai.retrieval import ProjectRecord, index_fixtures, index_job, open_store
from tests._support import make_manager, temp_config

FIXTURES = Path("backend/retrieval/fixtures/historical_projects")


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_sqlite_store_indexes_and_searches(self):
        store = open_store(str(self.root / "projects.sqlite3"))
        self.assertEqual(index_fixtures(FIXTURES, store), 3)
        results = store.search("pump room layout")
        self.assertTrue(results)
        self.assertEqual(results[0]["id"], "hist-2024-pump-room-layout")
        self.assertEqual(store.stats()["adapter"], "sqlite")
        self.assertIsNotNone(store.get(results[0]["id"]))
        store.close()

    def test_jsonl_store_for_shared_folders(self):
        store = open_store(f"dir://{self.root / 'shared'}")
        index_fixtures(FIXTURES, store)
        self.assertEqual(store.stats()["projects"], 3)
        self.assertTrue(store.search("plot boundary"))
        store.index(ProjectRecord(id="extra", title="extra", prompt="crane base"))
        self.assertEqual(store.get("extra")["title"], "extra")

    def test_remote_storage_is_refused(self):
        for url in ("https://example.com/store", "s3://bucket/prefix", "http://127.0.0.1/store"):
            with self.subTest(url=url), self.assertRaises(OfflineViolation):
                open_store(url)

    def test_finished_jobs_become_searchable(self):
        config = temp_config(self.root)
        store = open_store("memory://")
        manager = make_manager(self.root, config=config, store=store)
        status = manager.submit(JobRequest(prompt="rectangle 1x1 m at (0,0)", units="m", backend="svg", title="pump base"))
        self.assertEqual(status["state"], "succeeded", status.get("error"))
        record = index_job(Path(config.get("paths.jobs")) / status["job_id"], store)
        self.assertIsNotNone(record)
        self.assertEqual(store.search("pump base")[0]["id"], status["job_id"])


if __name__ == "__main__":
    unittest.main()
