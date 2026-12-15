#!/usr/bin/env python3
"""Remove repository boilerplate from the generated landing page only."""

from __future__ import annotations

import re
import sys
from pathlib import Path


MARKDOWN_LINK = re.compile(r"\[((?:\\.|[^\]])+)\]\((?:\\.|[^)])*\)")
GITHUB_REPOSITORY_LINK = re.compile(
    r"\[\s*GitHub repository\s*\]\([^)]*\)", re.IGNORECASE
)
BOILERPLATE_START = "this repository holds the source for this specification"
BOILERPLATE_MARKERS = (
    "networked media open specifications",
    "advanced media workflow association",
)


def is_repository_boilerplate(block: str) -> bool:
    plain = MARKDOWN_LINK.sub(r"\1", block)
    plain = re.sub(r"[*_`~]", "", plain)
    plain = re.sub(r"\s+", " ", plain).strip().casefold()
    return plain.startswith(BOILERPLATE_START) and all(
        marker in plain for marker in BOILERPLATE_MARKERS
    )


def clean_front_page(markdown: str) -> tuple[str, int]:
    blocks = re.split(r"\n[ \t]*\n", markdown)
    cleaned_blocks: list[str] = []
    removed = 0

    for block in blocks:
        if is_repository_boilerplate(block):
            removed += 1
            continue

        cleaned, links_removed = GITHUB_REPOSITORY_LINK.subn("", block)
        removed += links_removed
        if links_removed:
            cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
        if cleaned.strip():
            cleaned_blocks.append(cleaned.rstrip())

    if removed == 0:
        return markdown, 0

    cleaned_markdown = "\n\n".join(cleaned_blocks).rstrip()
    if markdown.endswith("\n"):
        cleaned_markdown += "\n"
    return cleaned_markdown, removed


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: clean-front-page.py <markdown-file>")

    path = Path(sys.argv[1])
    source = path.read_text(encoding="utf-8")
    cleaned, removed = clean_front_page(source)
    if removed:
        path.write_text(cleaned, encoding="utf-8")
        print(f"Removed {removed} repository boilerplate item(s) from {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
