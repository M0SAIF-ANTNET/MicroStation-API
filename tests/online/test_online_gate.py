import json
import os
import tempfile
import unittest
from pathlib import Path

from cadai import netguard
from cadai.learning import chosen
from cadai.online import (OnlinePlanProvider, OnlinePolicy, OnlineRefused, PublicSourceFetcher, approve,
                          build_fetch_request, build_section_payload, classify, create_request, load,
                          root_contents)
from cadai.online.payload import Payload

SECTION = {"id": "sec-01-plate", "title": "Mounting plate", "text": "- 120 x 80 mm [requirements.md:2]"}


def public_policy(**overrides) -> OnlinePolicy:
    values = dict(mode="public_demo", base_url="https://api.example.com", model="demo-model",
                  allowed_hosts=("api.example.com",), max_payload_bytes=32768, api_key_env="")
    values.update(overrides)
    return OnlinePolicy(**values)


def build(policy: OnlinePolicy, *, sources=None, contents=None, conventions=()):
    return build_section_payload(SECTION, policy=policy, units="mm",
                                 sources=sources if sources is not None else [{"root": "demo", "path": "requirements.md"}],
                                 contents=contents if contents is not None else {"demo": "public"},
                                 conventions=conventions)


class PolicyTests(unittest.TestCase):
    def tearDown(self):
        netguard.install_guard(allow_outbound=False)

    def test_disabled_by_default(self):
        with self.assertRaises(OnlineRefused):
            build(OnlinePolicy())

    def test_http_and_unknown_hosts_are_refused(self):
        with self.assertRaises(OnlineRefused):
            public_policy(base_url="http://api.example.com").require_host("http://api.example.com/v1")
        with self.assertRaises(OnlineRefused):
            public_policy(allowed_hosts=()).require_host("https://api.example.com/v1")

    def test_invalid_mode_is_refused(self):
        class Config:
            def get(self, key, default=None):
                return {"online.mode": "always"}.get(key, default)

        with self.assertRaises(OnlineRefused):
            OnlinePolicy.from_config(Config())

    def test_roots_default_to_company(self):
        class Config:
            def get(self, key, default=None):
                return {"intake.roots": ["/tmp/x", {"label": "demo", "path": "/tmp/demo", "content": "synthetic"}]}.get(key, default)

        contents = root_contents(Config())
        self.assertEqual(contents["root1"], "company")
        self.assertEqual(contents["demo"], "synthetic")

    def test_netguard_requires_an_explicit_allow(self):
        with self.assertRaises(netguard.OfflineViolation):
            netguard.require_allowed("https://api.example.com/v1", purpose="test")
        netguard.install_guard(allow_outbound=True, allowed_hosts=["api.example.com"])
        self.assertEqual(netguard.require_allowed("https://api.example.com/v1"), "api.example.com")


class PayloadTests(unittest.TestCase):
    def test_company_content_never_builds(self):
        with self.assertRaises(OnlineRefused) as caught:
            build(public_policy(), sources=[{"root": "company", "path": "drawing.md"}],
                  contents={"company": "company"})
        self.assertIn("company content", str(caught.exception))

    def test_one_company_source_among_public_ones_is_enough_to_refuse(self):
        with self.assertRaises(OnlineRefused):
            build(public_policy(), sources=[{"root": "demo", "path": "a.md"}, {"root": "company", "path": "b.md"}],
                  contents={"demo": "public", "company": "company"})

    def test_classify_marks_unlabelled_sources_private(self):
        content_class, private = classify([{"path": "mystery.md"}], {})
        self.assertEqual(content_class, "company")
        self.assertTrue(private)

    def test_payload_is_stable_and_carries_the_section_text(self):
        first = build(public_policy(), conventions=["ezdxf (MIT): layer semantics"])
        second = build(public_policy(), conventions=["ezdxf (MIT): layer semantics"])
        self.assertEqual(first.digest, second.digest)
        body = first.body.decode("utf-8")
        self.assertIn("Mounting plate", body)
        self.assertIn("120 x 80 mm", body)
        self.assertIn("reference material", body)
        self.assertEqual(first.content_class, "public")

    def test_payload_limit_is_enforced(self):
        with self.assertRaises(OnlineRefused):
            build(public_policy(max_payload_bytes=200))

    def test_api_key_never_appears_in_the_payload(self):
        os.environ["CADAI_TEST_KEY"] = "sk-do-not-leak"
        self.addCleanup(os.environ.pop, "CADAI_TEST_KEY", None)
        policy = public_policy(api_key_env="CADAI_TEST_KEY")
        payload = build(policy)
        self.assertNotIn(b"sk-do-not-leak", payload.body)
        self.assertNotIn("sk-do-not-leak", json.dumps(payload.to_dict()))


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "approval.json"
        self.policy = public_policy()
        self.payload = build(self.policy)

    def test_approval_starts_pending_and_names_the_payload(self):
        record = create_request(self.payload, self.path)
        self.assertEqual(record["status"], "pending")
        self.assertEqual(record["digest"], self.payload.digest)
        self.assertEqual(load(self.path)["digest"], self.payload.digest)
        self.assertIn("Mounting plate", json.dumps(record))

    def test_wrong_digest_approves_nothing(self):
        create_request(self.payload, self.path)
        with self.assertRaises(OnlineRefused):
            approve(self.path, "0" * 64)
        self.assertEqual(load(self.path)["status"], "pending")

    def test_no_approval_means_no_send(self):
        sent = []
        provider = OnlinePlanProvider(self.policy, transport=lambda url, body, headers: sent.append(url) or b"{}")
        with self.assertRaises(OnlineRefused):
            provider.plan(self.payload, None)
        self.assertEqual(sent, [])

    def test_approved_payload_is_sent_once(self):
        create_request(self.payload, self.path)
        record = approve(self.path, self.payload.digest)
        seen = {}

        def transport(url, body, headers):
            seen["url"] = url
            seen["body"] = body
            seen["headers"] = headers
            return json.dumps({"choices": [{"message": {"content": json.dumps(
                {"operations": [{"op": "rectangle", "x": 0, "y": 0, "width": 120, "height": 80}]})}}]}).encode()

        provider = OnlinePlanProvider(self.policy, transport=transport)
        spec = provider.plan(self.payload, record)
        self.assertEqual(spec["operations"][0]["width"], 120)
        self.assertEqual(seen["url"], "https://api.example.com/v1/chat/completions")
        self.assertEqual(provider.sent, 1)

    def test_approval_for_one_payload_does_not_authorise_another(self):
        create_request(self.payload, self.path)
        record = approve(self.path, self.payload.digest)
        other = build(self.policy, conventions=["different conventions"])
        provider = OnlinePlanProvider(self.policy, transport=lambda *args: b"{}")
        with self.assertRaises(OnlineRefused):
            provider.plan(other, record)

    def test_missing_key_refuses_before_sending(self):
        policy = public_policy(api_key_env="CADAI_MISSING_KEY")
        payload = build(policy)
        create_request(payload, self.path)
        record = approve(self.path, payload.digest)
        sent = []
        provider = OnlinePlanProvider(policy, transport=lambda *args: sent.append(1) or b"{}")
        with self.assertRaises(OnlineRefused):
            provider.plan(payload, record)
        self.assertEqual(sent, [])


class PublicFetchTests(unittest.TestCase):
    def setUp(self):
        self.policy = public_policy(allowed_hosts=("github.com",))
        self.source = chosen(["ezdxf"])[0]

    def test_fetch_needs_the_demo_mode_and_an_allowed_host(self):
        with self.assertRaises(OnlineRefused):
            build_fetch_request(self.source, OnlinePolicy())
        with self.assertRaises(OnlineRefused):
            build_fetch_request(self.source, public_policy(allowed_hosts=("example.org",)))

    def test_fetch_needs_an_approval(self):
        request = build_fetch_request(self.source, self.policy)
        fetcher = PublicSourceFetcher(self.policy, transport=lambda url, headers: b"never")
        with self.assertRaises(OnlineRefused):
            fetcher.fetch(request, None)

    def test_approved_fetch_records_provenance(self):
        request = build_fetch_request(self.source, self.policy)
        self.assertTrue(request.url.startswith("https://github.com/"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "fetch-approval.json"
        create_request(request, path, kind="public_fetch")
        record = approve(path, request.digest)
        fetcher = PublicSourceFetcher(self.policy, transport=lambda url, headers: b"<html>dxf notes</html>")
        result = fetcher.fetch(request, record)
        self.assertEqual(result["url"], self.source.url)
        self.assertEqual(len(result["sha256"]), 64)
        self.assertIn("dxf notes", result["text"])
        self.assertTrue(result["fetched_at"])


if __name__ == "__main__":
    unittest.main()
