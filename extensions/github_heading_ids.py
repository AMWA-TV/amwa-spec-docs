"""Give repeated headings GitHub's ids: name, name-1, name-2, and so on."""

from markdown.extensions import Extension, toc


def unique(id, ids, *args, **kwargs):
    base = id
    count = 0
    while id in ids or not id:
        count += 1
        id = f"{base}-{count}"
    ids.add(id)
    return id


class GitHubHeadingIdsExtension(Extension):
    def extendMarkdown(self, md):
        # Python-Markdown's toc extension calls this module-level function to
        # make each id unique, and has no option for the suffix it appends.
        toc.unique = unique


def makeExtension(**kwargs):
    return GitHubHeadingIdsExtension(**kwargs)
