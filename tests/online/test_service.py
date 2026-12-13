"""The dashboard's outbound path: prepare, one approval, one send, then apply."""
import json
import tempfile
import unittest
from pathlib import Path

from cadai import netguard
from cadai.config import load_config
from cadai.demo_projects import run as demo_run
from cadai.online.credentials import ProviderSession
from cadai.online.policy import OnlineRefused
from cadai.online.service import OnlineService

SPEC = {"units": "mm", "operations": [
    {"op": "rectangle", "x": 0, "y": 0, "width": 200, "height": 120},
    {"op": "circle", "cx": 100, "cy": 60, "radius": 40},
]}


class Stub:
    def __init__(self):
        self.calls = []

    def __call__(self, url, body, headers):
        self.calls.append({"url": url, "body": body, "headers": dict(headers)})
        return json.dumps({"choices": [{"message": {"content": json.dumps(SPEC)}}]}).encode()


def demo_config(root: Path, *, mode="public_demo", hosts=("api.openai.com",)):
    return load_config(None, overrides={
        "paths": {"jobs": str(root / "jobs"), "logs": str(root / "logs"), "storage": "memory://",
                  "library": str(root / "library"), "archive_state": str(root / "archive.json"),
                  "rules": str(Path(__file__).resolve().parents[2] / "backend/engineering-knowledge/rules/default_rules.json"),
                  "symbols": [], "web": ""},
        "online": {"mode": mode, "provider": {"kind": "openai", "base_url": "https://api.openai.com",
                                              "model": "demo-model"},
                   "allowed_hosts": list(hosts)},
        "network": {"allow_outbound": True, "allowed_hosts": list(hosts)},
    })


class OnlineServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = demo_config(self.root)
        netguard.install_guard(allow_outbound=True, allowed_hosts=["api.openai.com"])
        self.session = ProviderSession()
        self.session.configure(provider="openai", model="demo-model", key="sk-test-0123456789abcdef")
        self.stub = Stub()
        self.service = OnlineService(self.config, session=self.session, transport=self.stub)
        self.job = demo_run("05-public-demo-review", self.config, session=self.session)
        self.target = next(section for section in self.job["sections"]
                           if (section.get("routing") or {}).get("action") == "offer_online")

    def tearDown(self):
        netguard.install_guard(allow_outbound=False)
        self.tmp.cleanup()

    def prepare(self):
        return self.service.prepare(self.job["job_id"], self.target["id"])

    def test_prepare_writes_the_exact_bytes_and_a_pending_record(self):
        record = self.prepare()
        self.assertEqual(record["status"], "pending")
        self.assertEqual(record["content_class"], "public")
        self.assertEqual(record["host"], "api.openai.com")
        self.assertEqual(len(record["digest"]), 64)
        self.assertEqual(record["body_sha256"], record["digest"])
        self.assertIn("Flange detail", record["body"])
        self.assertGreater(record["bytes"], 100)

    def test_prepare_refuses_a_section_that_was_drawn_locally(self):
        drawn = next(section for section in self.job["sections"] if section["status"] == "planned")
        with self.assertRaises(OnlineRefused):
            self.service.prepare(self.job["job_id"], drawn["id"])

    def test_prepare_refuses_an_engine_limit(self):
        job = demo_run("02-arcs-and-semicircles", self.config, backend="microstation_v8i", session=self.session)
        section = job["sections"][0]
        with self.assertRaises(OnlineRefused) as caught:
            self.service.prepare(job["job_id"], section["id"])
        self.assertIn("not eligible", str(caught.exception))

    def test_prepare_refuses_company_content(self):
        job = demo_run("04-company-offline", self.config, session=self.session)
        section = job["sections"][-1]
        with self.assertRaises(OnlineRefused):
            self.service.prepare(job["job_id"], section["id"])

    def test_company_mode_refuses_prepare_even_with_a_key(self):
        company = demo_config(self.root, mode="disabled")
        service = OnlineService(company, session=self.session, transport=self.stub)
        job = demo_run("05-public-demo-review", company, session=self.session)
        with self.assertRaises(OnlineRefused) as caught:
            service.prepare(job["job_id"], job["sections"][1]["id"])
        self.assertIn("Company mode is offline", str(caught.exception))

    def test_approve_requires_the_exact_digest(self):
        record = self.prepare()
        with self.assertRaises(OnlineRefused):
            self.service.approve(self.job["job_id"], self.target["id"], request_id=record["request_id"],
                                 digest="0" * 64)
        approved = self.service.approve(self.job["job_id"], self.target["id"],
                                        request_id=record["request_id"], digest=record["digest"])
        self.assertEqual(approved["status"], "approved")

    def test_approve_requires_the_request_id(self):
        record = self.prepare()
        with self.assertRaises(OnlineRefused):
            self.service.approve(self.job["job_id"], self.target["id"], request_id="req-other",
                                 digest=record["digest"])

    def test_send_needs_an_approval_first(self):
        record = self.prepare()
        with self.assertRaises(OnlineRefused) as caught:
            self.service.send(self.job["job_id"], self.target["id"], request_id=record["request_id"],
                              digest=record["digest"])
        self.assertIn("no approval", str(caught.exception))
        self.assertEqual(self.stub.calls, [])

    def test_one_approval_one_send(self):
        record = self.prepare()
        self.service.approve(self.job["job_id"], self.target["id"], request_id=record["request_id"],
                             digest=record["digest"])
        sent = self.service.send(self.job["job_id"], self.target["id"], request_id=record["request_id"],
                                 digest=record["digest"])
        self.assertEqual(sent["status"], "sent")
        self.assertEqual(len(self.stub.calls), 1)
        self.assertEqual(self.stub.calls[0]["body"].decode("utf-8"), record["body"])
        self.assertEqual(self.stub.calls[0]["url"], "https://api.openai.com/v1/chat/completions")
        with self.assertRaises(OnlineRefused):
            self.service.send(self.job["job_id"], self.target["id"], request_id=record["request_id"],
                              digest=record["digest"])
        self.assertEqual(len(self.stub.calls), 1)

    def test_the_key_never_appears_in_a_record_or_a_log(self):
        record = self.prepare()
        blob = json.dumps(record)
        self.assertNotIn("sk-test-0123456789abcdef", blob)
        record_file = Path(self.config.get("paths.jobs")) / self.job["job_id"] / "online" / f"{self.target['id']}.approval.json"
        self.assertNotIn("sk-test-0123456789abcdef", record_file.read_text(encoding="utf-8"))
        self.service.approve(self.job["job_id"], self.target["id"], request_id=record["request_id"],
                             digest=record["digest"])
        self.service.send(self.job["job_id"], self.target["id"], request_id=record["request_id"],
                          digest=record["digest"])
        log_text = (Path(self.config.get("paths.logs")) / "jobs.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("sk-test-0123456789abcdef", log_text)

    def test_a_sent_reply_can_be_applied_to_a_new_sheet(self):
        record = self.prepare()
        self.service.approve(self.job["job_id"], self.target["id"], request_id=record["request_id"],
                             digest=record["digest"])
        self.service.send(self.job["job_id"], self.target["id"], request_id=record["request_id"],
                          digest=record["digest"])
        applied = self.service.apply(self.job["job_id"], self.target["id"])
        self.assertEqual(applied["state"], "partial")
        planned = [section for section in applied["sections"] if section["status"] == "planned"]
        self.assertGreaterEqual(len(planned), 2)
        self.assertIn(self.target["id"], [section["id"] for section in planned])
        self.assertNotEqual(applied["job_id"], self.job["job_id"])

    def test_a_tampered_record_is_refused_at_approval(self):
        record = self.prepare()
        path = Path(self.config.get("paths.jobs")) / self.job["job_id"] / "online" / f"{self.target['id']}.approval.json"
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["body"] = raw["body"].replace("Flange", "Company secret")
        path.write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(OnlineRefused) as caught:
            self.service.approve(self.job["job_id"], self.target["id"], request_id=record["request_id"],
                                 digest=record["digest"])
        self.assertIn("changed after it was written", str(caught.exception))

    def test_a_bad_job_id_is_refused(self):
        with self.assertRaises(OnlineRefused):
            self.service.prepare("../../etc", "sec-01")

    def test_state_reports_the_send_path_without_the_key(self):
        state = self.service.state()
        self.assertTrue(state["send_path"]["available"])
        self.assertNotIn("sk-test-0123456789abcdef", json.dumps(state))

    def test_a_host_outside_the_allow_list_closes_the_send_path(self):
        config = demo_config(self.root, hosts=())
        service = OnlineService(config, session=self.session, transport=self.stub)
        self.assertFalse(service.state()["send_path"]["available"])
        codes = [item["code"] for item in service.state()["send_path"]["blockers"]]
        self.assertIn("host_not_allowed", codes)


if __name__ == "__main__":
    unittest.main()
