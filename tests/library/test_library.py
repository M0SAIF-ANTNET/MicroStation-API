"""The reference library is bounded, local, and never fetches a link."""
import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cadai import library as library_module
from cadai.config import load_config
from cadai.library import LibraryError, ReferenceLibrary


def build(root: Path, **roots):
    overrides = {"paths": {"library": str(root / "library"), "jobs": str(root / "jobs"),
                           "logs": str(root / "logs"), "storage": "memory://"}}
    if roots:
        overrides["intake"] = {"roots": roots["roots"]}
    return load_config(None, overrides=overrides)


class ReferenceLibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.approved = self.root / "approved"
        self.approved.mkdir()
        (self.approved / "notes.md").write_text("# Layers\nUse STRUCTURE for outlines.\n", encoding="utf-8")
        self.config = build(self.root, roots=[{"label": "company", "path": str(self.approved)}])
        self.lib = ReferenceLibrary(self.config)

    def tearDown(self):
        self.tmp.cleanup()

    def test_upload_stores_text_and_provenance(self):
        payload = [{"name": "spec.md", "data": base64.b64encode(b"# Spec\nPlate 100 mm\n").decode()}]
        result = self.lib.add_uploads(payload, content_class="company")
        self.assertEqual(result["count"], 1)
        stored = self.lib.listing()["references"][0]
        self.assertEqual(stored["kind"], "file")
        self.assertEqual(stored["content_class"], "company")
        self.assertIn("uploaded", stored["provenance"])
        self.assertTrue((self.root / "library" / "references.json").is_file())

    def test_upload_refuses_binary_content(self):
        payload = [{"name": "blob.txt", "data": base64.b64encode(b"\x00\x01\x02binary").decode()}]
        with self.assertRaises(LibraryError):
            self.lib.add_uploads(payload)

    def test_upload_refuses_an_unsupported_extension(self):
        payload = [{"name": "tool.exe", "data": base64.b64encode(b"MZ....").decode()}]
        with self.assertRaises(LibraryError) as caught:
            self.lib.add_uploads(payload)
        self.assertIn("not a text format", str(caught.exception))

    def test_upload_refuses_oversize_and_too_many_files(self):
        big = base64.b64encode(b"x" * (library_module.MAX_FILE_BYTES + 1)).decode()
        with self.assertRaises(LibraryError):
            self.lib.add_uploads([{"name": "big.md", "data": big}])
        many = [{"name": f"f{i}.md", "data": base64.b64encode(b"x").decode()} for i in range(21)]
        with self.assertRaises(LibraryError):
            self.lib.add_uploads(many)

    def test_upload_refuses_invalid_base64(self):
        with self.assertRaises(LibraryError):
            self.lib.add_uploads([{"name": "a.md", "data": "not base64!!"}])

    def test_a_path_outside_the_approved_root_is_refused(self):
        outside = self.root / "outside.md"
        outside.write_text("secret", encoding="utf-8")
        with self.assertRaises(LibraryError):
            self.lib.add_paths([str(outside)])

    def test_an_approved_path_is_read_in_place_and_untouched(self):
        target = self.approved / "notes.md"
        before = target.read_bytes()
        result = self.lib.add_paths([str(target)])
        self.assertEqual(result["count"], 1)
        self.assertEqual(target.read_bytes(), before)
        stored = self.lib.listing()["references"][0]
        self.assertIn("company:", stored["provenance"])
        self.assertEqual(stored["content_class"], "company")

    def test_a_link_must_be_https_public_and_credential_free(self):
        for bad in ("http://example.org/a", "https://user:pw@example.org/a", "https://127.0.0.1/a",
                    "https://localhost/a", "https://nas.local/a"):
            with self.assertRaises(LibraryError, msg=bad):
                self.lib.add_link(bad)

    def test_a_link_is_stored_as_metadata_and_never_fetched(self):
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("a link must never be fetched")):
            added = self.lib.add_link("https://example.org/spec", title="Spec page")
        self.assertEqual(added["kind"], "link")
        self.assertIn("never fetched", added["note"])

    def test_company_notes_never_reach_the_online_conventions(self):
        self.lib.add_uploads([{"name": "company.md", "data": base64.b64encode(b"internal 100 mm").decode()}],
                             content_class="company")
        public = self.lib.add_uploads([{"name": "public.md", "data": base64.b64encode(b"public 50 mm").decode()}],
                                      content_class="public")["added"][0]["id"]
        company = self.lib.listing()["references"][0]["id"]
        self.assertTrue(self.lib.notes([company]))
        self.assertEqual(self.lib.public_notes([company]), [])
        self.assertTrue(self.lib.public_notes([public]))

    def test_remove_and_the_reference_cap(self):
        added = self.lib.add_uploads([{"name": "a.md", "data": base64.b64encode(b"text").decode()}])["added"][0]
        self.lib.remove(added["id"])
        self.assertEqual(self.lib.listing()["count"], 0)
        with mock.patch.object(library_module, "MAX_REFS", 1):
            self.lib.add_uploads([{"name": "b.md", "data": base64.b64encode(b"text").decode()}])
            with self.assertRaises(LibraryError):
                self.lib.add_uploads([{"name": "c.md", "data": base64.b64encode(b"text").decode()}])

    def test_the_index_is_owner_readable_only(self):
        self.lib.add_uploads([{"name": "a.md", "data": base64.b64encode(b"text").decode()}])
        mode = (self.root / "library" / "references.json").stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)


if __name__ == "__main__":
    unittest.main()
