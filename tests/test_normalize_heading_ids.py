import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


SCRIPT = Path(__file__).parents[1] / "scripts" / "normalize-heading-ids.py"
SPEC = importlib.util.spec_from_file_location("normalize_heading_ids", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class HeadingIdNormalizationTests(unittest.TestCase):
    def test_normalizes_duplicate_ids_and_keeps_legacy_alias(self):
        source = (
            '<a href="#client-interaction-procedure_1">Contents</a>\n'
            '<h3 id="client-interaction-procedure">First</h3>\n'
            '<h3 id="client-interaction-procedure_1">Second</h3>\n'
        )

        rewritten, count = MODULE.normalize_html(source)

        self.assertEqual(count, 1)
        self.assertIn('<h3 id="client-interaction-procedure-1">Second</h3>', rewritten)
        self.assertIn(
            '<span id="client-interaction-procedure_1"></span>'
            '<h3 id="client-interaction-procedure-1">',
            rewritten,
        )
        self.assertIn('href="#client-interaction-procedure_1"', rewritten)

    def test_normalizes_multiple_duplicate_suffixes(self):
        source = (
            '<h2 id="same">First</h2>'
            '<h2 id="same_1">Second</h2>'
            '<h2 id="same_2">Third</h2>'
        )

        rewritten, count = MODULE.normalize_html(source)

        self.assertEqual(count, 2)
        self.assertIn('<h2 id="same-1">Second</h2>', rewritten)
        self.assertIn('<h2 id="same-2">Third</h2>', rewritten)
        self.assertIn('<span id="same_1"></span>', rewritten)
        self.assertIn('<span id="same_2"></span>', rewritten)

    def test_leaves_nonduplicate_and_nonheading_ids_unchanged(self):
        source = (
            '<h2 id="only_1">Heading</h2>'
            '<div id="section_1">Content</div>'
        )

        rewritten, count = MODULE.normalize_html(source)

        self.assertEqual(count, 0)
        self.assertEqual(rewritten, source)

    def test_does_not_create_a_duplicate_github_id(self):
        source = (
            '<h2 id="same">First</h2>'
            '<h2 id="same_1">Second</h2>'
            '<span id="same-1"></span>'
        )

        rewritten, count = MODULE.normalize_html(source)

        self.assertEqual(count, 0)
        self.assertEqual(rewritten, source)

    def test_normalize_site_is_idempotent(self):
        with TemporaryDirectory() as temporary_directory:
            site = Path(temporary_directory)
            page = site / "index.html"
            page.write_text(
                '<h2 id="same">First</h2><h2 id="same_1">Second</h2>',
                encoding="utf-8",
            )

            self.assertEqual(MODULE.normalize_site(site), 1)
            normalized = page.read_text(encoding="utf-8")
            self.assertEqual(MODULE.normalize_site(site), 0)
            self.assertEqual(page.read_text(encoding="utf-8"), normalized)


if __name__ == "__main__":
    unittest.main()
