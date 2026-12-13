"""The local page cannot be driven from another origin, and never leaks a key."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cadai.api.server import create_server
from tests._support import temp_config

KEY = "sk-test-0123456789abcdef"


class LocalUiSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<html><body>cadai</body></html>", encoding="utf-8")
        cls.config = temp_config(root, web=str(web))
        cls.server = create_server(cls.config, port=0)
        cls.handler = cls.server.RequestHandlerClass
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def post(self, path, payload, headers=None):
        merged = {"Content-Type": "application/json", "X-Cadai-Csrf": "1"}
        merged.update(headers or {})
        request = Request(self.base + path, data=json.dumps(payload).encode(), headers=merged, method="POST")
        try:
            with urlopen(request, timeout=20) as response:
                return response.status, json.loads(response.read()), dict(response.headers)
        except HTTPError as exc:
            raw = exc.read()
            return exc.code, json.loads(raw or b"{}"), dict(exc.headers)

    def get(self, path):
        with urlopen(self.base + path, timeout=20) as response:
            return response.status, json.loads(response.read()), dict(response.headers)

    def configure(self):
        return self.post("/api/provider", {"provider": "openai", "model": "gpt-4.1-mini", "key": KEY})

    def test_provider_settings_are_stored_without_echoing_the_key(self):
        status, body, _headers = self.configure()
        self.assertEqual(status, 200)
        self.assertTrue(body["provider"]["key_configured"])
        self.assertNotIn(KEY, json.dumps(body))
        status, state, _headers = self.get("/api/provider")
        self.assertEqual(status, 200)
        self.assertNotIn(KEY, json.dumps(state))
        self.assertIn("process memory", state["provider"]["key_source"])

    def test_the_csrf_header_is_required_on_the_sensitive_endpoints(self):
        status, body, _headers = self.post("/api/provider",
                                           {"provider": "openai", "model": "m", "key": KEY},
                                           headers={"X-Cadai-Csrf": "0"})
        self.assertEqual(status, 403)
        self.assertIn("X-Cadai-Csrf", body["error"])

    def test_a_cross_site_request_is_refused(self):
        status, body, _headers = self.post("/api/provider",
                                           {"provider": "openai", "model": "m", "key": KEY},
                                           headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)
        self.assertIn("cross-site", body["error"])

    def test_a_cross_origin_header_is_refused(self):
        status, body, _headers = self.post("/api/provider",
                                           {"provider": "openai", "model": "m", "key": KEY},
                                           headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertIn("cross-origin", body["error"])

    def test_a_same_origin_header_is_accepted(self):
        status, _body, _headers = self.post("/api/provider",
                                            {"provider": "openai", "model": "m", "key": KEY},
                                            headers={"Origin": self.base})
        self.assertEqual(status, 200)

    def test_a_foreign_host_header_is_refused(self):
        status, body, _headers = self.post("/api/provider",
                                           {"provider": "openai", "model": "m", "key": KEY},
                                           headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        self.assertIn("loopback", body["error"])

    def test_a_form_content_type_is_refused(self):
        request = Request(self.base + "/api/provider", data=b"provider=openai",
                          headers={"Content-Type": "application/x-www-form-urlencoded", "X-Cadai-Csrf": "1"},
                          method="POST")
        with self.assertRaises(HTTPError) as caught:
            urlopen(request, timeout=20)
        self.assertEqual(caught.exception.code, 415)

    def test_no_cors_headers_are_ever_sent(self):
        _status, _body, headers = self.get("/api/health")
        lowered = {key.lower(): value for key, value in headers.items()}
        self.assertNotIn("access-control-allow-origin", lowered)
        self.assertEqual(lowered.get("x-frame-options"), "DENY")
        self.assertIn("frame-ancestors 'none'", lowered.get("content-security-policy", ""))

    def test_options_is_refused(self):
        request = Request(self.base + "/api/provider", method="OPTIONS")
        with self.assertRaises(HTTPError) as caught:
            urlopen(request, timeout=20)
        self.assertEqual(caught.exception.code, 405)
        self.assertNotIn("Access-Control-Allow-Origin", dict(caught.exception.headers))

    def test_the_old_review_panel_endpoints_are_gone(self):
        with self.assertRaises(HTTPError) as caught:
            urlopen(self.base + "/api/online/drafts", timeout=20)
        self.assertEqual(caught.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
