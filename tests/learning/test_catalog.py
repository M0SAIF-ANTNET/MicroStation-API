import re
import unittest

from cadai.learning import LearningError, available_tags, chosen, conventions, load_catalog, select, selection_document


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = load_catalog()

    def test_every_entry_has_a_url_and_a_licence(self):
        self.assertGreaterEqual(len(self.catalog), 5)
        for entry in self.catalog:
            self.assertTrue(entry.url.startswith("https://"), entry.id)
            self.assertTrue(entry.license.strip(), entry.id)
            self.assertTrue(entry.learn, entry.id)

    def test_ids_are_unique(self):
        ids = [entry.id for entry in self.catalog]
        self.assertEqual(len(ids), len(set(ids)))

    def test_selection_prefers_matching_tags(self):
        picked = select("dxf text", tags=["dxf"], limit=2)
        self.assertIn("ezdxf", [entry.id for entry in picked])

    def test_unknown_id_is_refused(self):
        with self.assertRaises(LearningError):
            chosen(["not-a-project"])

    def test_conventions_carry_no_dimensions(self):
        lines = conventions(chosen(["ezdxf", "librecad", "svg2"]))
        self.assertTrue(lines)
        for line in lines:
            self.assertIsNone(re.search(r"\d+\s*[x×]\s*\d+", line), line)

    def test_selection_document_keeps_provenance(self):
        from cadai.learning import Selection

        document = selection_document(Selection(ids=["freecad"], reason="parametric layout"))
        self.assertEqual(document["reason"], "parametric layout")
        self.assertEqual(document["sources"][0]["url"], "https://github.com/FreeCAD/FreeCAD")
        self.assertEqual(document["sources"][0]["license"], "LGPL-2.1")

    def test_tags_are_listed(self):
        tags = available_tags()
        self.assertIn("dxf", tags)


if __name__ == "__main__":
    unittest.main()
