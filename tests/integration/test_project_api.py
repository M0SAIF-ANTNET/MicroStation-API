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
        self.assertIn("prepare the section after the run", body["error"])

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


class InlineOnlineActionApiTests(unittest.TestCase):
    """The standalone review panel is gone; the action lives on the section, and company mode has none."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<html><body>cadai</body></html>", encoding="utf-8")
        cls.config = temp_config(root, web=str(web))
        cls.server = create_server(cls.config, port=0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def post(self, path, payload, headers=None):
        merged = {"Content-Type": "application/json"}
        merged.update(headers or {})
        request = Request(self.base + path, data=json.dumps(payload).encode(), headers=merged, method="POST")
        try:
            with urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_the_standalone_review_endpoints_are_gone(self):
        with self.assertRaises(HTTPError) as caught:
            urlopen(self.base + "/api/online/drafts", timeout=10)
        self.assertEqual(caught.exception.code, 404)

    def test_prepare_is_refused_in_company_mode(self):
        status, body = self.post("/api/online/prepare", {"job_id": "proj-x", "section_id": "sec-01"},
                                 headers={"X-Cadai-Csrf": "1"})
        self.assertEqual(status, 400)
        self.assertIn("Company mode is offline", body["error"])

    def test_approve_is_refused_in_company_mode(self):
        status, body = self.post("/api/online/approve", {"job_id": "proj-x", "section_id": "sec-01",
                                                        "request_id": "req-1", "digest": "abc"},
                                 headers={"X-Cadai-Csrf": "1"})
        self.assertEqual(status, 400)
        self.assertIn("Company mode is offline", body["error"])

    def test_a_traversal_job_id_is_refused(self):
        status, body = self.post("/api/online/prepare",
                                 {"job_id": "../../etc", "section_id": "sec-01"},
                                 headers={"X-Cadai-Csrf": "1"})
        self.assertIn(status, (400, 404))
        self.assertNotIn("root:", body.get("error", ""))

    def test_the_csrf_header_is_required_for_provider_settings(self):
        status, body = self.post("/api/provider", {"provider": "openai", "model": "gpt-4.1-mini", "key": "k" * 20})
        self.assertEqual(status, 403)
        self.assertIn("X-Cadai-Csrf", body["error"])

    def test_a_cross_origin_post_is_refused(self):
        status, body = self.post("/api/provider",
                                 {"provider": "openai", "model": "gpt-4.1-mini", "key": "k" * 20},
                                 headers={"X-Cadai-Csrf": "1", "Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertIn("cross-origin", body["error"])


if __name__ == "__main__":
    unittest.main()
