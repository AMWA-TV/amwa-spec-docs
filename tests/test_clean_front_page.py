import importlib.util
from pathlib import Path
import unittest


SCRIPT = Path(__file__).parents[1] / "scripts" / "clean-front-page.py"
SPEC = importlib.util.spec_from_file_location("clean_front_page", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class CleanFrontPageTests(unittest.TestCase):
    def test_removes_repository_paragraph_and_github_link(self):
        source = (
            "# Specification\n\n"
            "[GitHub repository](https://github.com/AMWA-TV/example)\n\n"
            "This repository holds the source for this Specification, part of the "
            "family of [Networked Media Open Specifications](https://specs.amwa.tv/nmos) "
            "from the [Advanced Media Workflow Association](https://amwa.tv)\n\n"
            "## What does it do?\n\nUseful content.\n"
        )

        cleaned, removed = MODULE.clean_front_page(source)

        self.assertEqual(removed, 2)
        self.assertNotIn("GitHub repository", cleaned)
        self.assertNotIn("This repository holds the source", cleaned)
        self.assertIn("# Specification", cleaned)
        self.assertIn("## What does it do?", cleaned)
        self.assertIn("Useful content.", cleaned)

    def test_removes_github_link_without_dropping_surrounding_content(self):
        source = "Visit the [GitHub repository](https://github.com/AMWA-TV/example) for code.\n"

        cleaned, removed = MODULE.clean_front_page(source)

        self.assertEqual(removed, 1)
        self.assertEqual(cleaned, "Visit the for code.\n")

    def test_keeps_other_repository_introductions_and_is_idempotent(self):
        source = (
            "This repository contains implementation examples for the specification.\n\n"
            "[Specification source](https://example.test/source)\n"
        )

        cleaned, removed = MODULE.clean_front_page(source)

        self.assertEqual(removed, 0)
        self.assertEqual(cleaned, source)

    def test_does_not_change_source_when_no_boilerplate_is_found(self):
        source = "# A Specification\n\n## Overview\n"
        cleaned, removed = MODULE.clean_front_page(source)

        self.assertEqual(removed, 0)
        self.assertEqual(cleaned, source)


if __name__ == "__main__":
    unittest.main()
