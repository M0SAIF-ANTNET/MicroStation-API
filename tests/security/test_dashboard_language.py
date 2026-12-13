"""The dashboard is English and left-to-right; Arabic prompts still work.

Two separate promises, tested separately:

* every user-facing string in the page is English and the document direction is
  left to right, with no Arabic interface text and no language toggle;
* a request written in Arabic is accepted as data, drawn, and its Arabic label
  reaches the spec unchanged. The interface language has nothing to do with the
  language of the work.

The page is also checked against its own script: every element id the script
looks up has to exist, so a renamed control cannot leave a dead button behind.
"""
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from cadai.api.server import create_server
from cadai.config import REPO_ROOT
from tests._support import temp_config

WEB = REPO_ROOT / "apps" / "web-platform"
ARABIC = re.compile(r"[\u0600-\u06FF]")
ARABIC_PROMPT = 'مستطيل 160x90 مم في (0,0) ونص "لوحة القاعدة" عند (25,100) ارتفاع 5'


class DashboardLanguageTests(unittest.TestCase):
    def test_the_page_is_english_and_left_to_right(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertIn('lang="en"', html)
        self.assertIn('dir="ltr"', html)
        self.assertNotIn('dir="rtl"', html)
        for name in ("index.html", "app.js", "styles.css"):
            text = (WEB / name).read_text(encoding="utf-8")
            matches = ARABIC.findall(text)
            self.assertEqual(matches, [], f"{name} still contains Arabic UI text: {''.join(matches[:40])}")

    def test_there_is_no_language_toggle(self):
        html = (WEB / "index.html").read_text(encoding="utf-8").lower()
        for word in ("lang-switch", "language", "عربي", "rtl"):
            self.assertNotIn(word, html)

    def test_every_element_the_script_uses_exists_in_the_page(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        script = (WEB / "app.js").read_text(encoding="utf-8")
        # Controls rendered by the script itself (the inline review buttons) are
        # created with the markup that uses them, so they are allowed here.
        rendered_at_runtime = {"online-actions", "online-note", "online-prepare", "online-approve",
                               "online-send", "online-apply", "online-prepare-again"}
        ids = set(re.findall(r'\$\("([A-Za-z0-9_-]+)"\)', script)) - rendered_at_runtime
        declared = set(re.findall(r'id="([A-Za-z0-9_-]+)"', html))
        missing = sorted(ids - declared)
        self.assertEqual(missing, [], f"the script uses ids the page does not define: {missing}")

    def test_the_bundled_demo_fold_is_gone_from_the_page(self):
        # He asked for the fold to go: the page offers his own folders and the
        # requirement executor, not a list of bundled examples. The folders still
        # ship and `cadai.cli demo` still runs them, for the tests that use them.
        html = (WEB / "index.html").read_text(encoding="utf-8")
        script = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("demo-list", html)
        self.assertNotIn("demo-select", html)
        self.assertNotIn("Bundled demo projects", html)
        self.assertNotIn("loadDemos", script)

    def test_the_export_control_offers_only_real_formats(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for control in ("exp-svg", "exp-dxf", "exp-pdf", "exp-png"):
            self.assertIn(f'id="{control}"', html)
        # No DGN writer exists, so no DGN control.
        self.assertNotIn("exp-dgn", html)


class ArabicPromptTests(unittest.TestCase):
    """A prompt in Arabic is data. The English interface must not touch it."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<html><body>cadai</body></html>", encoding="utf-8")
        cls.config = temp_config(root, web=str(web))
        cls.server = create_server(cls.config, port=0)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def post(self, path, payload):
        request = Request(self.base + path, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                          headers={"Content-Type": "application/json", "X-Cadai-Csrf": "1"}, method="POST")
        with urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read())

    def test_an_arabic_request_is_drawn_and_keeps_its_text(self):
        status, job = self.post("/api/jobs", {"prompt": ARABIC_PROMPT, "units": "mm", "backend": "svg"})
        self.assertIn(status, (200, 202))
        self.assertEqual(job["state"], "succeeded", job.get("error"))
        spec = json.loads((Path(self.config.get("paths.jobs")) / job["job_id"] / "spec.json")
                          .read_text(encoding="utf-8"))
        labels = [op["value"] for op in spec["operations"] if op.get("op") == "text"]
        self.assertTrue(labels, spec["operations"])
        self.assertIn("لوحة القاعدة", labels)
        self.assertEqual(len([op for op in spec["operations"] if op.get("op") == "rectangle"]), 1)

    def test_the_arabic_prompt_is_not_logged_by_default(self):
        _status, job = self.post("/api/jobs", {"prompt": ARABIC_PROMPT, "units": "mm"})
        log = (Path(self.config.get("paths.logs")) / "jobs.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("لوحة القاعدة", log)
        self.assertIn(job["job_id"], log)


if __name__ == "__main__":
    unittest.main()
