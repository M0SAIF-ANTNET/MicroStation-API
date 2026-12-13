"""One composer, two inputs: approved folders and a prompt in the same job.

The prompt is an instruction and the folders are read-only context. They are kept
apart (the prompt is its own section, with no source, so it can never be
classified as public content), and the result is one job, not two.
"""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cadai.api.server import create_server
from cadai.config import load_config


class ComposerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.one = root / "one"
        self.two = root / "two"
        for folder, text in ((self.one, "# Base plate\nrectangle 120x80 mm at (0,0)\n"),
                             (self.two, "# Cover\ncircle r 25 mm at (40,40)\n")):
            folder.mkdir()
            (folder / "requirements.md").write_text(text, encoding="utf-8")
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<html><body>cadai</body></html>", encoding="utf-8")
        self.config = load_config(None, overrides={
            "paths": {"jobs": str(root / "jobs"), "logs": str(root / "logs"), "storage": "memory://",
                      "web": str(web), "seed": ""},
            "intake": {"roots": [{"label": "one", "path": str(self.one), "content": "company"},
                                 {"label": "two", "path": str(self.two), "content": "company"}]},
            "logging": {"include_content": False},
        })
        self.server = create_server(self.config, port=0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def post(self, path, payload):
        request = Request(self.base + path, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                          headers={"Content-Type": "application/json", "X-Cadai-Csrf": "1"}, method="POST")
        try:
            with urlopen(request, timeout=60) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def test_a_prompt_and_two_folders_produce_one_job_that_uses_both(self):
        status, intake = self.post("/api/project/intake", {"paths": [str(self.one), str(self.two)]})
        self.assertEqual(status, 200, intake)
        self.assertEqual(len(intake["folders"]), 2)
        self.assertGreaterEqual(intake["files_read"], 2)
        status, job = self.post("/api/project/run", {"intake": intake["intake"], "backend": "svg",
                                                     "prompt": "Add a title note: base plate revision B",
                                                     "dry_run": True})
        self.assertEqual(status, 200, job)
        self.assertEqual(job["kind"], "project")
        self.assertEqual(job["composer"]["prompt_section"], "sec-00-prompt")
        self.assertEqual(job["composer"]["prompt_chars"], len("Add a title note: base plate revision B"))
        ids = [section["id"] for section in job["sections"]]
        self.assertEqual(ids[0], "sec-00-prompt")
        prompt_section = job["sections"][0]
        # The prompt is its own section and has no source, so it is never public.
        self.assertEqual(prompt_section["sources"], [])
        self.assertNotEqual(prompt_section["routing"]["content_class"], "public")
        # The folders' sections are in the same job.
        self.assertTrue(any(section["id"] != "sec-00-prompt" for section in job["sections"]))
        job_dir = Path(self.config.get("paths.jobs")) / job["job_id"]
        project = json.loads((job_dir / "project.json").read_text(encoding="utf-8"))
        self.assertEqual(len(project["intake"]["sources"]), 2)

    def test_a_prompt_only_run_still_works(self):
        status, intake = self.post("/api/project/intake", {"path": str(self.one)})
        self.assertEqual(status, 200)
        status, job = self.post("/api/project/run", {"intake": intake["intake"], "backend": "svg",
                                                     "prompt": "rectangle 300x200 mm at (0,0)"})
        self.assertEqual(status, 200, job)
        self.assertEqual(job["composer"]["prompt_section"], "sec-00-prompt")
        self.assertEqual(job["composer"]["prompt_chars"], len("rectangle 300x200 mm at (0,0)"))

    def test_a_folder_only_run_is_unchanged(self):
        status, intake = self.post("/api/project/intake", {"path": str(self.one)})
        self.assertEqual(status, 200)
        status, job = self.post("/api/project/run", {"intake": intake["intake"], "backend": "svg"})
        self.assertEqual(status, 200, job)
        self.assertEqual(job["composer"]["prompt_section"], "")
        self.assertFalse(any(section["id"] == "sec-00-prompt" for section in job["sections"]))

    def test_a_folder_outside_an_approved_root_is_refused(self):
        outside = Path(self.tmp.name).parent
        status, body = self.post("/api/project/intake", {"paths": [str(outside)]})
        self.assertIn(status, (400, 403))
        self.assertTrue(body.get("error"))

    def test_the_same_file_with_different_content_is_reported_not_merged(self):
        (self.two / "requirements.md").write_text("# Cover\nrectangle 999x999 mm at (0,0)\n", encoding="utf-8")
        (self.one / "shared.md").write_text("rectangle 10x10 mm at (0,0)\n", encoding="utf-8")
        (self.two / "shared.md").write_text("rectangle 20x20 mm at (0,0)\n", encoding="utf-8")
        status, intake = self.post("/api/project/intake", {"paths": [str(self.one), str(self.two)]})
        self.assertEqual(status, 200)
        conflicts = {item["path"]: item for item in intake["conflicts"]}
        self.assertIn("shared.md", conflicts)
        self.assertEqual(sorted(conflicts["shared.md"]["roots"]), ["one", "two"])
        self.assertIn("nothing was chosen", conflicts["shared.md"]["note"])
        # requirements.md also differs between the two folders, and that is
        # reported the same way rather than one folder winning.
        self.assertIn("requirements.md", conflicts)


if __name__ == "__main__":
    unittest.main()
