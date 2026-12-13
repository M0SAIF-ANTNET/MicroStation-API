"""The page's provider flow over HTTP, with a stub transport and no real call."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cadai import netguard
from cadai.api.server import create_server
from cadai.config import load_config

KEY = "sk-test-0123456789abcdef"
SPEC = {"units": "mm", "operations": [{"op": "rectangle", "x": 0, "y": 0, "width": 100, "height": 60}]}


class Stub:
    def __init__(self):
        self.calls = []

    def __call__(self, url, body, headers):
        self.calls.append({"url": url, "body": body.decode("utf-8")})
        return json.dumps({"choices": [{"message": {"content": json.dumps(SPEC)}}]}).encode()


def build(root: Path, *, mode="public_demo", hosts=("api.openai.com",)):
    return load_config(None, overrides={
        "paths": {"jobs": str(root / "jobs"), "logs": str(root / "logs"), "storage": "memory://",
                  "library": str(root / "library"), "archive_state": str(root / "archive.json"),
                  "rules": str(Path(__file__).resolve().parents[2] / "backend/engineering-knowledge/rules/default_rules.json"),
                  "symbols": [], "web": ""},
        "online": {"mode": mode, "provider": {"kind": "openai", "base_url": "https://api.openai.com",
                                              "model": "demo-model"}, "allowed_hosts": list(hosts)},
        "network": {"allow_outbound": True, "allowed_hosts": list(hosts)},
    })


class ProviderApiTests(unittest.TestCase):
    mode = "public_demo"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = build(self.root, mode=self.mode)
        netguard.install_guard(allow_outbound=True, allowed_hosts=["api.openai.com"])
        self.stub = Stub()
        self.server = create_server(self.config, port=0, online_transport=self.stub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        netguard.install_guard(allow_outbound=False)
        self.tmp.cleanup()

    def get(self, path):
        with urlopen(self.base + path, timeout=30) as response:
            return response.status, json.loads(response.read())

    def post(self, path, payload):
        request = Request(self.base + path, data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json", "X-Cadai-Csrf": "1"}, method="POST")
        try:
            with urlopen(request, timeout=60) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def configure(self):
        return self.post("/api/provider", {"provider": "openai", "model": "demo-model", "key": KEY})

    def test_the_whole_review_flow_over_http(self):
        status, body = self.configure()
        self.assertEqual(status, 200)
        self.assertNotIn(KEY, json.dumps(body))
        status, provider = self.get("/api/provider")
        self.assertEqual(status, 200)
        self.assertTrue(provider["send_path"]["available"])
        self.assertNotIn(KEY, json.dumps(provider))

        status, job = self.post("/api/demo/run", {"project": "05-public-demo-review", "backend": "svg"})
        self.assertEqual(status, 200)
        target = next(section for section in job["sections"]
                      if (section.get("routing") or {}).get("action") == "offer_online")

        status, prepared = self.post("/api/online/prepare", {"job_id": job["job_id"], "section_id": target["id"]})
        self.assertEqual(status, 200)
        self.assertNotIn(KEY, json.dumps(prepared))
        self.assertEqual(prepared["body_sha256"], prepared["digest"])

        status, refused = self.post("/api/online/approve", {"job_id": job["job_id"], "section_id": target["id"],
                                                           "request_id": prepared["request_id"],
                                                           "digest": "0" * 64})
        self.assertEqual(status, 400)
        self.assertIn("digest", refused["error"])

        status, approved = self.post("/api/online/approve", {"job_id": job["job_id"], "section_id": target["id"],
                                                            "request_id": prepared["request_id"],
                                                            "digest": prepared["digest"]})
        self.assertEqual(status, 200)
        self.assertEqual(approved["status"], "approved")

        status, sent = self.post("/api/online/send", {"job_id": job["job_id"], "section_id": target["id"],
                                                     "request_id": prepared["request_id"],
                                                     "digest": prepared["digest"]})
        self.assertEqual(status, 200)
        self.assertEqual(sent["status"], "sent")
        self.assertEqual(len(self.stub.calls), 1)
        self.assertEqual(self.stub.calls[0]["url"], "https://api.openai.com/v1/chat/completions")
        self.assertNotIn(KEY, self.stub.calls[0]["body"])

        status, second = self.post("/api/online/send", {"job_id": job["job_id"], "section_id": target["id"],
                                                       "request_id": prepared["request_id"],
                                                       "digest": prepared["digest"]})
        self.assertEqual(status, 400)
        self.assertEqual(len(self.stub.calls), 1)

        status, applied = self.post("/api/online/apply", {"job_id": job["job_id"], "section_id": target["id"]})
        self.assertEqual(status, 200)
        self.assertEqual(applied["state"], "partial")
        self.assertNotEqual(applied["job_id"], job["job_id"])

    def test_job_status_carries_the_routing_decision(self):
        self.configure()
        _status, job = self.post("/api/demo/run", {"project": "05-public-demo-review", "backend": "svg"})
        status, detail = self.get(f"/api/jobs/{job['job_id']}")
        self.assertEqual(status, 200)
        self.assertIn("routing", detail)
        self.assertEqual(detail["online_state"]["mode"], "public_demo")
        section = next(item for item in detail["sections"] if item["id"] == "sec-02-flange-detail")
        self.assertEqual(section["routing"]["action"], "offer_online")

    def test_an_async_job_reports_queued_then_finishes(self):
        status, queued = self.post("/api/jobs?async=1", {"prompt": "rectangle 10x10 at (0,0)", "units": "mm"})
        self.assertEqual(status, 202)
        self.assertEqual(queued["state"], "queued")
        for _ in range(60):
            _status, detail = self.get(f"/api/jobs/{queued['job_id']}")
            if detail["state"] in ("succeeded", "failed", "planned"):
                break
            import time
            time.sleep(0.1)
        self.assertEqual(detail["state"], "succeeded")


class CompanyModeProviderApiTests(ProviderApiTests):
    mode = "disabled"

    def test_the_whole_review_flow_over_http(self):
        status, _body = self.configure()
        self.assertEqual(status, 200)
        status, provider = self.get("/api/provider")
        self.assertFalse(provider["send_path"]["available"])
        codes = [item["code"] for item in provider["send_path"]["blockers"]]
        self.assertIn("company_mode", codes)
        _status, job = self.post("/api/demo/run", {"project": "05-public-demo-review", "backend": "svg"})
        status, body = self.post("/api/online/prepare", {"job_id": job["job_id"],
                                                        "section_id": "sec-02-flange-detail"})
        self.assertEqual(status, 400)
        self.assertIn("Company mode is offline", body["error"])
        self.assertEqual(self.stub.calls, [])

    def test_job_status_carries_the_routing_decision(self):
        _status, job = self.post("/api/demo/run", {"project": "05-public-demo-review", "backend": "svg"})
        _status, detail = self.get(f"/api/jobs/{job['job_id']}")
        section = next(item for item in detail["sections"] if item["id"] == "sec-02-flange-detail")
        self.assertEqual(section["routing"]["action"], "stop")
        self.assertIn("company_mode", [item["code"] for item in section["routing"]["blockers"]])

    def test_an_async_job_reports_queued_then_finishes(self):
        status, queued = self.post("/api/jobs?async=1", {"prompt": "rectangle 10x10 at (0,0)", "units": "mm"})
        self.assertEqual(status, 202)
        import time
        for _ in range(60):
            _status, detail = self.get(f"/api/jobs/{queued['job_id']}")
            if detail["state"] in ("succeeded", "failed", "planned"):
                break
            time.sleep(0.1)
        self.assertEqual(detail["state"], "succeeded")


if __name__ == "__main__":
    unittest.main()
