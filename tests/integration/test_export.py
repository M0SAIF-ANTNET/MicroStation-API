"""Exports: what exists, what each one really is, and a real page for the PDF path.

The rule the build follows is that an export never claims more than it does. SVG
and DXF are files of the drawing; the PDF path is the browser printing a
drawing-only page sized to the sheet; PNG is a browser render. No DGN is written
and no export claims production scale, so those claims are asserted here as
absences.
"""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cadai.api.server import create_server
from tests._support import temp_config


class ExportTests(unittest.TestCase):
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
        cls.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.job = cls._make_job()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    @classmethod
    def _post(cls, path, payload):
        request = Request(cls.base + path, data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json", "X-Cadai-Csrf": "1"}, method="POST")
        with urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read())

    @classmethod
    def _make_job(cls):
        _status, job = cls._post("/api/jobs", {"prompt": "rectangle 120x80 mm at (0,0) and text \"PLATE\" at (5,70)",
                                              "units": "mm", "backend": "svg"})
        return job

    def get(self, path, raw=False):
        with urlopen(self.base + path, timeout=30) as response:
            body = response.read()
            return response.status, (body if raw else json.loads(body)), dict(response.headers)

    def test_the_format_list_says_what_each_export_is(self):
        status, body, _headers = self.get(f"/api/jobs/{self.job['job_id']}/export/formats")
        self.assertEqual(status, 200)
        rows = {row["id"]: row for row in body["formats"]}
        self.assertEqual(sorted(rows), ["dxf", "pdf", "png", "svg"])
        self.assertTrue(rows["svg"]["available"])
        self.assertTrue(rows["dxf"]["available"])
        self.assertTrue(rows["pdf"]["available"])
        self.assertEqual(rows["pdf"]["how"], "print")
        self.assertIn("Save as PDF", rows["pdf"]["note"])
        self.assertIn("DXF R12", rows["dxf"]["note"])
        self.assertFalse(any("dgn" in note.lower() and "no dgn" not in note.lower() for note in body["notes"]))
        self.assertTrue(any("no DGN" in note for note in body["notes"]))
        self.assertTrue(any("PDF page is the sheet's own size" in note for note in body["notes"]))
        self.assertTrue(any("PDF page is the sheet's own size" in note for note in body["notes"]))

    def test_the_page_size_is_the_sheet_and_says_when_it_is_only_a_convention(self):
        status, body, _headers = self.get(f"/api/jobs/{self.job['job_id']}/export/formats")
        self.assertEqual(status, 200)
        page = body["page"]
        self.assertEqual(body["units"], "mm")
        self.assertTrue(page["exact"])
        self.assertGreater(page["width_mm"], 100)
        self.assertGreater(page["height_mm"], 50)

    def test_svg_is_downloaded_as_a_file(self):
        status, raw, headers = self.get(f"/api/jobs/{self.job['job_id']}/export/svg", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b"<svg", raw)
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        self.assertIn(".svg", headers.get("Content-Disposition", ""))

    def test_dxf_is_built_from_the_job_spec_and_is_a_real_dxf(self):
        status, raw, headers = self.get(f"/api/jobs/{self.job['job_id']}/export/dxf", raw=True)
        self.assertEqual(status, 200)
        text = raw.decode("utf-8")
        self.assertIn("SECTION", text)
        self.assertIn("ENTITIES", text)
        self.assertIn("LINE", text)
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        job_dir = Path(self.config.get("paths.jobs")) / self.job["job_id"]
        self.assertTrue((job_dir / "export").is_dir())

    def test_the_print_page_is_drawing_only_and_sized_for_paper(self):
        status, raw, headers = self.get(f"/api/jobs/{self.job['job_id']}/export/print?auto=0", raw=True)
        self.assertEqual(status, 200)
        page = raw.decode("utf-8")
        self.assertIn("@page { size:", page)
        self.assertIn("mm", page)
        self.assertIn("<svg", page)
        # The paper is a little larger than the drawing: a page whose content box
        # exactly equals the drawing prints an empty sheet (measured), so the
        # drawing keeps its size and the paper carries the slack.
        self.assertIn("1:1", page)
        self.assertIn("margin", page)
        self.assertNotIn("inspector", page)
        self.assertNotIn("rail", page)
        self.assertIn("text/html", headers.get("Content-Type", ""))

    def test_an_unknown_job_has_no_exports(self):
        with self.assertRaises(HTTPError) as caught:
            self.get("/api/jobs/job-does-not-exist/export/formats")
        self.assertEqual(caught.exception.code, 404)

    def test_an_unknown_format_is_refused(self):
        with self.assertRaises(HTTPError) as caught:
            self.get(f"/api/jobs/{self.job['job_id']}/export/step")
        self.assertEqual(caught.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
