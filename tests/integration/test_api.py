import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cadai.api.server import create_server
from tests._support import make_manager, temp_config


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<html><body>cadai</body></html>", encoding="utf-8")
        cls.config = temp_config(root, web=str(web))
        cls.manager = make_manager(root, config=cls.config)
        cls.server = create_server(cls.config, manager=cls.manager, port=0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def get(self, path, raw=False):
        with urlopen(self.base + path, timeout=10) as response:
            body = response.read()
            return response.status, (body if raw else json.loads(body))

    def post(self, path, payload):
        request = Request(self.base + path, data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_health_reports_offline_policy(self):
        status, body = self.get("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["network"]["policy"], "loopback-only")
        self.assertIn("microstation_v8i", {item["name"] for item in body["backends"]})

    def test_index_page_is_served(self):
        status, body = self.get("/", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b"cadai", body)

    def test_job_lifecycle(self):
        status, body = self.post("/api/jobs", {"prompt": "rectangle 100x60 at (0,0)", "units": "mm", "backend": "svg"})
        self.assertEqual(status, 200, body)
        job_id = body["job_id"]
        self.assertEqual(body["state"], "succeeded")
        status, detail = self.get(f"/api/jobs/{job_id}")
        self.assertEqual(detail["artifact"]["name"], "preview.svg")
        status, svg = self.get(f"/api/jobs/{job_id}/preview", raw=True)
        self.assertIn(b"<svg", svg)
        status, artifact = self.get(f"/api/jobs/{job_id}/artifact", raw=True)
        self.assertIn(b"<svg", artifact)
        status, events = self.get(f"/api/jobs/{job_id}/log")
        self.assertTrue(events["events"])
        status, listing = self.get("/api/jobs")
        self.assertTrue(any(item["job_id"] == job_id for item in listing["jobs"]))

    def test_bad_requests(self):
        status, body = self.post("/api/jobs", {"prompt": "rectangle 10x10", "bogus": 1})
        self.assertEqual(status, 400)
        self.assertIn("unknown job fields", body["error"])
        status, body = self.post("/api/jobs", {})
        self.assertEqual(status, 400)
        status, body = self.post("/api/jobs", {"prompt": "nonsense words here", "backend": "svg"})
        self.assertEqual(status, 422)
        self.assertIn("did not understand", body["error"])

    def test_unknown_job_is_404(self):
        with self.assertRaises(HTTPError) as caught:
            self.get("/api/jobs/job-missing")
        self.assertEqual(caught.exception.code, 404)

    def test_knowledge_search_endpoint(self):
        status, body = self.get("/api/knowledge/search?q=rectangle")
        self.assertEqual(status, 200)
        self.assertIn("results", body)


if __name__ == "__main__":
    unittest.main()
