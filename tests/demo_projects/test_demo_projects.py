"""Every bundled demo folder runs and matches the outcome written next to it."""
import tempfile
import unittest
from pathlib import Path

from cadai.config import load_config
from cadai.demo_projects import DemoError, compare, listing, load, run
from cadai.online.credentials import ProviderSession


class DemoProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = load_config(None, overrides={"paths": {
            "jobs": str(self.root / "jobs"), "logs": str(self.root / "logs"), "storage": "memory://",
            "library": str(self.root / "library"), "archive_state": str(self.root / "archive.json"),
            "rules": str(Path(__file__).resolve().parents[2] / "backend/engineering-knowledge/rules/default_rules.json"),
            "symbols": [], "web": ""}})

    def tearDown(self):
        self.tmp.cleanup()

    def test_every_folder_has_a_manifest_and_expectations(self):
        projects = listing()
        self.assertEqual(len(projects), 6)
        for item in projects:
            self.assertTrue(item["expectations"], item["name"])
            self.assertIn(item["content"], ("public", "synthetic", "company"))

    def test_every_expected_run_matches(self):
        for item in listing():
            manifest = load(item["name"])
            for variant in manifest["runs"]:
                if variant.get("online"):
                    continue
                backend = variant.get("backend", "svg")
                with self.subTest(project=item["name"], backend=backend):
                    status = run(item["name"], self.config, backend=backend)
                    result = compare(manifest, status, backend=backend)
                    self.assertTrue(result["ok"], result["problems"])

    def test_a_company_folder_is_never_offered_online(self):
        manifest = load("04-company-offline")
        status = run("04-company-offline", self.config)
        section = next(item for item in status["sections"] if item["status"] != "planned")
        self.assertEqual(section["routing"]["reason"], "local_planning_failure")
        self.assertEqual(section["routing"]["action"], "stop")
        self.assertEqual(section["routing"]["blockers"][0]["code"], "content_private")
        self.assertTrue(compare(manifest, status, backend="svg")["ok"])

    def test_the_public_demo_folder_offers_review_only_with_a_provider(self):
        config = load_config(None, overrides={
            "paths": {"jobs": str(self.root / "jobs2"), "logs": str(self.root / "logs2"), "storage": "memory://",
                      "library": str(self.root / "library"), "archive_state": str(self.root / "archive.json"),
                      "rules": str(Path(__file__).resolve().parents[2] / "backend/engineering-knowledge/rules/default_rules.json"),
                      "symbols": [], "web": ""},
            "online": {"mode": "public_demo", "provider": {"kind": "openai",
                                                           "base_url": "https://api.openai.com",
                                                           "model": "demo-model"},
                       "allowed_hosts": ["api.openai.com"]},
            "network": {"allow_outbound": True, "allowed_hosts": ["api.openai.com"]}})
        from cadai import netguard
        netguard.install_guard(allow_outbound=True, allowed_hosts=["api.openai.com"])
        try:
            session = ProviderSession()
            session.configure(provider="openai", model="demo-model", key="sk-test-0123456789abcdef")
            status = run("05-public-demo-review", config, session=session)
            actions = {item["id"]: item["routing"]["action"] for item in status["sections"]}
            self.assertEqual(actions["sec-02-flange-detail"], "offer_online")
            self.assertEqual(actions["sec-03-gasket-note"], "offer_online")
            self.assertEqual(actions["sec-01-base-plate"], "none")
        finally:
            netguard.install_guard(allow_outbound=False)

    def test_a_bad_name_is_refused(self):
        for name in ("../etc", "unknown", ""):
            with self.assertRaises(DemoError):
                load(name)

    def test_the_manifest_file_is_not_read_as_project_input(self):
        status = run("01-plate-basic", self.config)
        self.assertEqual([section["id"] for section in status["sections"]], ["sec-01-mounting-plate"])


if __name__ == "__main__":
    unittest.main()
