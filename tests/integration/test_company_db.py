"""The company database connector: off by default, read-only, local, bounded."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from cadai import db
from cadai.config import load_config
from cadai.netguard import OfflineViolation


def _config(tmp: Path, **database):
    return load_config(None, overrides={"database": database})


class CompanyDbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.file = self.root / "company.db"
        connection = sqlite3.connect(self.file)
        connection.execute("CREATE TABLE parts (code TEXT, name TEXT, revision INTEGER)")
        connection.executemany("INSERT INTO parts VALUES (?,?,?)",
                               [("P-06", "pump station", 3), ("P-07", "flange", 1), ("P-08", "cover", 2)])
        connection.commit()
        connection.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_nothing_is_configured_until_the_engineer_fills_it_in(self):
        report = db.status(load_config(None))
        self.assertFalse(report["configured"])
        self.assertTrue(report["read_only"])
        self.assertIn("database", report["note"])
        result = db.test(load_config(None))
        self.assertFalse(result["ok"])
        self.assertIn("no database is configured", result["message"].lower())

    def test_sqlite_is_configured_tested_and_queried(self):
        config = _config(self.root, driver="sqlite", path=str(self.file))
        report = db.status(config)
        self.assertTrue(report["configured"])
        self.assertTrue(report["driver_available"])
        tested = db.test(config)
        self.assertTrue(tested["ok"], tested["message"])
        rows = db.query(config, "SELECT code, revision FROM parts ORDER BY code")
        self.assertEqual(rows["columns"], ["code", "revision"])
        self.assertEqual([row[0] for row in rows["rows"]], ["P-06", "P-07", "P-08"])
        self.assertFalse(rows["truncated"])

    def test_rows_are_capped(self):
        config = _config(self.root, driver="sqlite", path=str(self.file), max_rows=2)
        rows = db.query(config, "SELECT code FROM parts ORDER BY code")
        self.assertEqual(len(rows["rows"]), 2)
        self.assertTrue(rows["truncated"])

    def test_a_write_is_refused_before_a_connection_is_opened(self):
        config = _config(self.root, driver="sqlite", path=str(self.file))
        for statement in ("DELETE FROM parts", "UPDATE parts SET name='x'",
                          "DROP TABLE parts", "ATTACH DATABASE 'x' AS y",
                          "SELECT 1; DELETE FROM parts"):
            with self.assertRaises(db.DbError):
                db.query(config, statement)
        rows = db.query(config, "SELECT count(*) FROM parts")
        self.assertEqual(rows["rows"][0][0], 3, "nothing was deleted")

    def test_a_server_host_off_the_machine_needs_the_engineers_list(self):
        config = _config(self.root, driver="postgres", host="db.company.example", port=5432, database="cad")
        with self.assertRaises(OfflineViolation):
            db.query(config, "SELECT 1")
        allowed = _config(self.root, driver="postgres", host="db.company.example", port=5432, database="cad",
                          allow_hosts=["db.company.example"])
        report = db.status(allowed)
        self.assertIn("db.company.example", report["target"])
        self.assertTrue(report["configured"])
        # Whether the driver is installed here or not, the report says which it
        # is instead of pretending a connection worked.
        self.assertIn("driver_available", report)

    def test_no_credential_value_ever_appears_in_a_report(self):
        os.environ["CADAI_DB_PASSWORD"] = "sup3r-s3cret-value"
        os.environ["CADAI_DB_USER"] = "drawing-office"
        try:
            config = _config(self.root, driver="sqlite", path=str(self.file))
            for report in (db.status(config), db.test(config)):
                text = str(report).lower()
                self.assertNotIn("sup3r-s3cret-value", text)
                self.assertNotIn("drawing-office", text)
        finally:
            os.environ.pop("CADAI_DB_PASSWORD", None)
            os.environ.pop("CADAI_DB_USER", None)


if __name__ == "__main__":
    unittest.main()
