"""The web page can read an approved folder and run it, and nothing else.

These tests hold the boundaries that make the new buttons safe: a folder outside
the approved roots is refused, a brief the server did not write is refused, the
online path is not reachable from the page, and only the local planners run.
"""
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cadai.api.server import create_server
from tests._support import temp_config

DEMO_PROJECT = Path(__file__).resolve().parents[2] / "demo" / "synthetic-project"


def _free_port() -> int:
    import socket
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ProjectApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.project = root / "project"
        shutil.copytree(DEMO_PROJECT, cls.project)
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<html><body>cadai</body></html>", encoding="utf-8")
        cls.config = temp_config(root, web=str(web))
        cls.config.data["intake"]["roots"] = [{"label": "demo", "path": str(cls.project)}]
        cls.config.data["network"]["local_model"]["port"] = _free_port()
        cls.server = create_server(cls.config, port=0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def get(self, path, raw=False):
        with urlopen(self.base + path, timeout=30) as response:
            body = response.read()
            return response.status, (body if raw else json.loads(body))

    def post(self, path, payload):
        request = Request(self.base + path, data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(request, timeout=60) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    # -- roots ---------------------------------------------------------
    def test_roots_are_listed_with_existence(self):
        status, body = self.get("/api/project/roots")
        self.assertEqual(status, 200)
        self.assertEqual(body["roots"][0]["path"], str(self.project))
        self.assertTrue(body["roots"][0]["exists"])
        self.assertEqual(body["roots"][0]["content"], "company")
        self.assertIn("max_files", body["limits"])

    # -- intake --------------------------------------------------------
    def test_reading_an_approved_folder_produces_a_brief(self):
        status, body = self.post("/api/project/intake", {"path": str(self.project)})
        self.assertEqual(status, 200, body)
        self.assertGreaterEqual(body["files_read"], 1)
        self.assertGreaterEqual(len(body["sections"]), 1)
        intake = Path(body["intake"])
        self.assertTrue((intake / "brief.json").is_file())
        self.assertTrue((intake / "intake.json").is_file())

    def test_a_folder_outside_the_approved_roots_is_refused(self):
        status, body = self.post("/api/project/intake", {"path": "/etc"})
        self.assertEqual(status, 403)
        self.assertIn("outside the approved roots", body["error"])

    def test_an_empty_path_is_refused(self):
        status, body = self.post("/api/project/intake", {})
        self.assertEqual(status, 400)

    # -- project run ---------------------------------------------------
    def test_a_dry_run_draws_every_section_and_keeps_previews(self):
        _status, intake = self.post("/api/project/intake", {"path": str(self.project)})
        status, job = self.post("/api/project/run", {"intake": intake["intake"], "dry_run": True,
                                                     "planners": ["rule_based"]})
        self.assertEqual(status, 200, job)
        self.assertEqual(job["state"], "planned", job.get("error"))
        drawn = [item for item in job["sections"] if item["status"] == "planned"]
        self.assertGreaterEqual(len(drawn), 1)
        status, svg = self.get(f"/api/jobs/{job['job_id']}/preview", raw=True)
        self.assertIn(b"<svg", svg)
        status, part = self.get(f"/api/jobs/{job['job_id']}/sections/{drawn[0]['id']}/preview", raw=True)
        self.assertIn(b"<svg", part)

    def test_the_online_path_is_not_reachable_from_the_page(self):
        _status, intake = self.post("/api/project/intake", {"path": str(self.project)})
        status, body = self.post("/api/project/run", {"intake": intake["intake"],
                                                      "online_sections": ["s1"]})
        self.assertEqual(status, 403)
        self.assertIn("command line", body["error"])

    def test_an_online_planner_is_refused(self):
        _status, intake = self.post("/api/project/intake", {"path": str(self.project)})
        status, body = self.post("/api/project/run", {"intake": intake["intake"],
                                                      "planners": ["openai_compatible"]})
        self.assertEqual(status, 403)

    def test_a_brief_outside_the_jobs_folder_is_refused(self):
        status, body = self.post("/api/project/run", {"intake": str(self.project)})
        self.assertEqual(status, 403)
        self.assertIn("jobs folder", body["error"])

    # -- model check and learning --------------------------------------
    def test_the_model_check_reports_an_unreachable_server_without_failing(self):
        status, body = self.get("/api/model/probe?model=qwen2.5-coder:7b&timeout=5")
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertIn("did not answer", body["error"])
        self.assertIn("profiles", body["schema"])

    def test_the_learning_catalog_is_readable_offline(self):
        status, body = self.get("/api/learning?q=dxf&limit=3")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(body["sources"]), 1)
        self.assertIn("dxf", body["tags"])
        status, tags = self.get("/api/learning?tags=1")
        self.assertIn("dxf", tags["tags"])


class OnlineReviewApiTests(unittest.TestCase):
    """The page may show a prepared payload. It may never approve or send one."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.config = temp_config(root)
        cls.server = create_server(cls.config, port=0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.jobs = Path(cls.config.get("paths.jobs"))

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def get(self, path):
        try:
            with urlopen(self.base + path, timeout=30) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw)
            except json.JSONDecodeError:
                return exc.code, {"error": raw.decode("utf-8", "replace")[:200]}

    def post(self, path, payload):
        request = Request(self.base + path, data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def write_record(self, job="proj-test-1", section="sec-01"):
        folder = self.jobs / job / "online"
        folder.mkdir(parents=True, exist_ok=True)
        record = {"kind": "online_section", "created_at": "2026-12-13T10:00:00Z", "status": "pending",
                  "digest": "abc123", "url": "https://example.invalid/v1", "host": "example.invalid",
                  "bytes": 42, "content_class": "synthetic", "body": "{\"prompt\": \"rectangle 10x10\"}"}
        (folder / f"{section}.approval.json").write_text(json.dumps(record), encoding="utf-8")
        return record

    def test_the_list_starts_empty(self):
        for folder in self.jobs.glob("*/online"):
            for record in folder.glob("*.approval.json"):
                record.unlink()
        status, body = self.get("/api/online/drafts")
        self.assertEqual(status, 200)
        self.assertEqual(body["drafts"], [])
        self.assertIn("command-line only", body["note"])

    def test_a_prepared_payload_is_visible_with_its_exact_body(self):
        self.write_record(job="proj-test-2", section="sec-09")
        status, body = self.get("/api/online/drafts")
        self.assertEqual(status, 200)
        found = [item for item in body["drafts"] if item["section"] == "sec-09"]
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["status"], "pending")
        self.assertEqual(found[0]["content_class"], "synthetic")
        status, detail = self.get("/api/online/drafts/proj-test-2/sec-09")
        self.assertEqual(status, 200)
        self.assertIn("rectangle 10x10", detail["record"]["body"])
        self.assertIn("cadai.cli online", detail["approve_command"])
        self.assertIn("cannot approve", detail["note"])

    def test_approving_from_the_page_is_refused(self):
        status, body = self.post("/api/online/approve", {"digest": "abc123"})
        self.assertEqual(status, 403)
        self.assertIn("command-line only", body["error"])

    def test_a_traversal_attempt_is_refused(self):
        status, _body = self.get("/api/online/drafts/%2e%2e%2f%2e%2e%2fetc/passwd")
        self.assertIn(status, (400, 404))


if __name__ == "__main__":
    unittest.main()
