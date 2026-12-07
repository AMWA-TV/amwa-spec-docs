import importlib.util
from pathlib import Path
import unittest

import markdown
from markdown.extensions import toc


EXTENSION = Path(__file__).parents[1] / "extensions" / "github_heading_ids.py"
SPEC = importlib.util.spec_from_file_location("github_heading_ids", EXTENSION)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class GitHubHeadingIdsTests(unittest.TestCase):
    def test_repeated_headings_get_github_ids(self):
        self.addCleanup(setattr, toc, "unique", toc.unique)
        html = markdown.markdown(
            "# Same\n\n## Same\n\n## Same\n\n## Same 1\n\n## Same-1\n",
            extensions=["toc", MODULE.makeExtension()],
        )

        self.assertEqual(
            [
                '<h1 id="same">Same</h1>',
                '<h2 id="same-1">Same</h2>',
                '<h2 id="same-2">Same</h2>',
                '<h2 id="same-1-1">Same 1</h2>',
                '<h2 id="same-1-2">Same-1</h2>',
            ],
            html.splitlines(),
        )


if __name__ == "__main__":
    unittest.main()
