import json
import os
import tempfile
import unittest
from pathlib import Path

from cadai.intake import ApprovedRoots, IntakeError, build_brief, read_document, run_intake, scan
from cadai.intake.policy import FileEntry


def make_tree(root: Path) -> None:
    (root / "requirements.md").write_text(
        "# Mounting plate\n"
        "Plate 120 x 80 mm, 6 mm thick.\n"
        "Four holes dia 8 at the corners, minimum edge distance 10 mm.\n"
        "# Cover detail\n"
        "Circle r 25 at (40,40) with a label \"COVER\".\n"
        "3 doors on the north wall.\n",
        encoding="utf-8",
    )
    (root / "notes.txt").write_text("layer STRUCTURE must be used for the outline\n", encoding="utf-8")
    detail = root / "sub"
    detail.mkdir()
    (detail / "frame.dxf").write_text("0\nSECTION\n2\nENTITIES\n0\nLINE\n8\n0\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")
    (detail / "big.bin").write_bytes(b"\x00\x01\x02")
    hidden = root / ".git"
    hidden.mkdir()
    (hidden / "config").write_text("no", encoding="utf-8")
    modules = root / "node_modules"
    modules.mkdir()
    (modules / "index.js").write_text("no", encoding="utf-8")


class RootTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "project"
        self.root.mkdir()
        make_tree(self.root)

    def test_relative_and_missing_roots_are_refused(self):
        with self.assertRaises(IntakeError):
            ApprovedRoots(["relative/folder"])
        with self.assertRaises(IntakeError):
            ApprovedRoots([str(self.root / "missing")])
        with self.assertRaises(IntakeError):
            ApprovedRoots([])

    def test_filesystem_root_is_refused(self):
        with self.assertRaises(IntakeError):
            ApprovedRoots(["/"])

    def test_locate_accepts_inside_and_refuses_outside(self):
        roots = ApprovedRoots([{"label": "proj", "path": str(self.root)}])
        root, path = roots.locate(self.root / "requirements.md")
        self.assertEqual(root.label, "proj")
        self.assertEqual(path, (self.root / "requirements.md").resolve())
        outside = Path(self.tmp.name) / "outside.txt"
        outside.write_text("x", encoding="utf-8")
        with self.assertRaises(IntakeError):
            roots.locate(outside)

    def test_symlink_out_of_the_root_is_not_followed(self):
        outside = Path(self.tmp.name) / "secret.txt"
        outside.write_text("company secret", encoding="utf-8")
        os.symlink(outside, self.root / "link.txt")
        roots = ApprovedRoots([str(self.root)])
        result = scan(roots)
        names = {entry.rel for entry in result.files}
        self.assertNotIn("link.txt", names)
        self.assertGreaterEqual(result.skipped["symlink"], 1)

    def test_scan_skips_hidden_and_vendor_folders(self):
        roots = ApprovedRoots([str(self.root)])
        result = scan(roots)
        names = {entry.rel for entry in result.files}
        self.assertIn("requirements.md", names)
        self.assertIn("sub/frame.dxf", names)
        self.assertIn("sub/big.bin", names)  # listed honestly, marked unsupported
        self.assertFalse(any(name.startswith(".git") or "node_modules" in name for name in names))
        unsupported = [entry for entry in result.files if not entry.supported]
        self.assertTrue(unsupported)
        self.assertIn("not read", unsupported[0].note.lower())

    def test_file_budget_is_enforced(self):
        roots = ApprovedRoots([str(self.root)])
        result = scan(roots, limits={"max_files": 2})
        self.assertLessEqual(len(result.files), 2)
        self.assertGreaterEqual(result.skipped["over_file_budget"], 1)

    def test_unknown_limit_is_refused(self):
        roots = ApprovedRoots([str(self.root)])
        with self.assertRaises(IntakeError):
            scan(roots, limits={"max_everything": 1})


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "project"
        self.root.mkdir()
        self.roots = ApprovedRoots([str(self.root)])

    def entry(self, name: str) -> FileEntry:
        path = self.root / name
        return FileEntry(root_label="root1", rel=name, path=path, bytes=path.stat().st_size,
                         suffix=path.suffix.lower(), supported=True)

    def test_arabic_file_is_decoded_from_cp1256(self):
        path = self.root / "req.txt"
        path.write_bytes("مستطيل 100x60 مم".encode("cp1256"))
        document = read_document(self.roots, self.entry("req.txt"))
        self.assertIn("مستطيل", document.text)
        self.assertEqual(document.facts["encoding"], "cp1256")

    def test_binary_file_is_refused(self):
        (self.root / "blob.txt").write_bytes(b"\x00\x01\x02binary")
        with self.assertRaises(IntakeError):
            read_document(self.roots, self.entry("blob.txt"))

    def test_oversized_file_is_refused(self):
        (self.root / "long.txt").write_text("a" * 5000, encoding="utf-8")
        with self.assertRaises(IntakeError):
            read_document(self.roots, self.entry("long.txt"), limits={"max_file_bytes": 1000})

    def test_dxf_facts_are_counted(self):
        (self.root / "frame.dxf").write_text("0\nSECTION\n2\nENTITIES\n0\nLINE\n0\nCIRCLE\n0\nENDSEC\n", encoding="utf-8")
        document = read_document(self.roots, self.entry("frame.dxf"))
        self.assertEqual(document.kind, "cad_reference")
        self.assertEqual(document.facts["dxf_entities"]["LINE"], 1)
        self.assertEqual(document.facts["dxf_entities"]["CIRCLE"], 1)


class BriefTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "project"
        self.root.mkdir()
        make_tree(self.root)

    def test_brief_keeps_provenance_for_every_requirement(self):
        manifest = run_intake([str(self.root)])
        brief = manifest["brief"]
        dimensions = [item for item in brief["requirements"] if item["kind"] == "dimension"]
        self.assertTrue(dimensions)
        first = dimensions[0]
        self.assertEqual(first["text"], "120 x 80 mm")
        self.assertEqual(first["source"], "requirements.md")
        self.assertEqual(first["line"], 2)
        self.assertIn("120 x 80", first["quote"])

    def test_sections_come_from_headings(self):
        manifest = run_intake([str(self.root)])
        titles = [section["title"] for section in manifest["brief"]["sections"]]
        self.assertEqual(titles[0], "Mounting plate")
        self.assertIn("Cover detail", titles)
        self.assertTrue(any(section["requirement_ids"] for section in manifest["brief"]["sections"]))

    def test_units_and_constraints_are_found(self):
        manifest = run_intake([str(self.root)])
        brief = manifest["brief"]
        self.assertEqual(brief["units"], "mm")
        self.assertTrue(any(item["kind"] == "constraint" for item in brief["requirements"]))
        self.assertTrue(any(item["kind"] == "quantity" for item in brief["requirements"]))

    def test_empty_folder_invents_nothing(self):
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        manifest = run_intake([str(empty)])
        self.assertEqual(manifest["brief"]["requirements"], [])
        self.assertEqual(len(manifest["brief"]["sections"]), 1)
        self.assertTrue(manifest["brief"]["notes"])

    def test_manifest_is_written_and_serialisable(self):
        out = Path(self.tmp.name) / "out"
        manifest = run_intake([str(self.root)], out_dir=out)
        self.assertTrue((out / "intake.json").is_file())
        self.assertTrue((out / "brief.json").is_file())
        loaded = json.loads((out / "intake.json").read_text(encoding="utf-8"))
        self.assertEqual(loaded["roots"][0]["label"], "root1")
        self.assertEqual(loaded["brief"]["title"], "Mounting plate")
        json.dumps(manifest)

    def test_requirement_cap_is_reported(self):
        path = self.root / "many.txt"
        path.write_text("\n".join(f"plate {i} x {i + 1} mm" for i in range(1, 200)), encoding="utf-8")
        manifest = run_intake([str(self.root)])
        self.assertLessEqual(len(manifest["brief"]["requirements"]), 120)
        self.assertTrue(manifest["brief"]["notes"])


if __name__ == "__main__":
    unittest.main()
