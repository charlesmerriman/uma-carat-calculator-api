"""
The free-written half of a changelog entry: a small, strict slice of Markdown.

An entry in changelog.yaml is either the old `changes:` list (added / fixed /
changed, one line each) or a `notes: |` block. The block holds four things and
nothing else, so it stays easy to write by hand and hard to break:

    A paragraph.                      plain words, any number of lines
    ## A Heading                      a part of the site
    - A line.
      - A line under that line.       two spaces, one level, never deeper

Inside any of them: **bold** and [words](/a-page) or [words](https://...).

WHY A SLICE AND NOT ALL OF MARKDOWN
-----------------------------------
Three things draw this text: the page (react-markdown, which shows raw HTML as
plain letters), Discord (its own Markdown) and an old tab that only knows the
flat `changes` list. Tables, numbered lists, deeper indents and pictures come
out different in each, or not at all. Refusing them here means a bad entry
fails the test suite, not the release.

This module only reads text: no models, no Django.
"""

import re

MAX_NOTES = 8000
# One line of the block. Shorter than the old 500: a long line is what the
# indent is for.
MAX_LINE = 300

HEADING = "heading"
LINE = "line"
SUBLINE = "subline"
PARAGRAPH = "paragraph"

LINK = re.compile(r"\[([^\[\]]+)\]\(([^()\s]+)\)")
# A tag, a comment or an entity: never needed in a patch note.
HTML = re.compile(r"<[a-zA-Z/!]|&[a-zA-Z#][a-zA-Z0-9]*;")
# Marks other than bold. The page or Discord would eat them, and not the same
# ones. An underscore counts where it opens a word, so "user_" is fine.
OTHER_MARKS = re.compile(r"[`*\\]|~~|(?<![a-zA-Z0-9])_+[a-zA-Z0-9]")
# How a line of the block may not start: another kind of Markdown.
OTHER_STARTS = re.compile(r"\s|[-#+=>|]|\*(?!\*)|\d+[.)] |\[[^\]]*\]:")


def clean(text):
    """`text` as it is stored: one kind of line end, no blank ends."""
    return "\n".join(text.splitlines()).strip()


def parse(text):  # pylint: disable=too-many-branches
    """The block as (kind, words) pairs in order, with every problem found.
    Returns (blocks, problems); a problem names its line, counted from 1."""
    blocks, problems = [], []
    if len(text) > MAX_NOTES:
        problems.append(f"notes are over {MAX_NOTES} characters")
    under = None  # what a "  - " line may hang from
    after_blank = True
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip()
        where = f"notes line {number}"
        if not line:
            # A blank line ends a paragraph; it never breaks a list.
            if under == PARAGRAPH:
                under = None
            after_blank = True
            continue
        ran_on, after_blank = not after_blank, False
        if "\t" in line:
            problems.append(f"{where}: a tab; use two spaces")
            continue
        if len(line) > MAX_LINE:
            problems.append(f"{where}: over {MAX_LINE} characters; split it with an indented line")
        problems.extend(f"{where}: {problem}" for problem in _words(line))
        if line.startswith("## "):
            blocks.append((HEADING, line[3:].strip()))
            under = HEADING
        elif line.startswith("- "):
            blocks.append((LINE, line[2:].strip()))
            under = LINE
        elif line.startswith("  - "):
            if under not in (LINE, SUBLINE):
                problems.append(f"{where}: an indented line needs a line above it to belong to")
            blocks.append((SUBLINE, line[4:].strip()))
            under = SUBLINE
        elif OTHER_STARTS.match(line):
            problems.append(
                f'{where}: start it with "## ", "- ", two spaces and "- ", or a plain word'
            )
        elif ran_on and under in (LINE, SUBLINE):
            # Markdown would fold it into the line above.
            problems.append(f"{where}: a paragraph needs an empty line before it")
        elif under == PARAGRAPH:
            # The next line of the same paragraph.
            blocks[-1] = (PARAGRAPH, f"{blocks[-1][1]} {line}")
        else:
            blocks.append((PARAGRAPH, line))
            under = PARAGRAPH
    for index, (kind, words) in enumerate(blocks):
        if kind == HEADING and (index + 1 == len(blocks) or blocks[index + 1][0] == HEADING):
            problems.append(f'the heading "{words}" has nothing under it')
    return blocks, problems


def _words(line):
    """What is wrong inside one line."""
    problems = []
    if HTML.search(line):
        problems.append("HTML is not drawn; write plain words")
    if OTHER_MARKS.search(line.replace("**", "")):
        problems.append("only **bold** marks words")
    if "![" in line:
        problems.append("a picture; notes hold words only")
    if line.count("**") % 2:
        problems.append("a ** without its partner")
    for words, target in LINK.findall(line):
        if not (re.match(r"/(?!/)", target) or target.startswith("https://")):
            problems.append(f'the link "{words}" must start with / or https://')
    if "](" in LINK.sub("", line):
        problems.append("a link that is not closed: [words](/a-page)")
    return problems


def plain(words):
    """`words` without the marks: what a reader of plain text sees."""
    return LINK.sub(r"\1", words).replace("**", "")


def flat_changes(text):
    """The block as the old `changes` list, for a page from before `notes`: a
    tab left open, or the old site in the minutes between the two deploys.
    Every line is there, in order, without its heading."""
    blocks, _ = parse(text)
    return [
        {"id": -(index + 1), "category": "changed", "text": plain(words), "order": index}
        for index, (kind, words) in enumerate(blocks)
        if kind != HEADING
    ]


def _discord_groups(blocks, site_url):
    """The blocks as Discord Markdown, a line together with what is under it:
    (is it a heading, its text, how many lines it holds)."""

    def link(match):
        site = site_url if match[2].startswith("/") else ""
        return f"[{match[1]}]({site}{match[2]})"

    groups = []
    for kind, words in blocks:
        words = LINK.sub(link, words)
        if kind == SUBLINE and groups:
            _, above, count = groups[-1]
            groups[-1] = (False, f"{above}\n  - {words}", count + 1)
        elif kind == HEADING:
            groups.append((True, f"### {words}", 0))
        else:
            groups.append((False, f"- {words}" if kind == LINE else words, 1))
    return groups


def discord_text(text, site_url, limit, more_text):
    """The block as Discord Markdown, links made absolute, cut to `limit`.

    It is cut between whole groups and never ends on a heading: half a feature
    reads as broken. `more_text(n)` says how many lines were left out."""
    groups = _discord_groups(parse(text)[0], site_url)
    whole = "\n".join(group[1] for group in groups)
    if len(whole) <= limit:
        return whole
    for keep in range(len(groups) - 1, -1, -1):
        kept = groups[:keep]
        while kept and kept[-1][0]:
            kept.pop()
        tail = more_text(sum(group[2] for group in groups[len(kept):]))
        cut = "\n".join([*(group[1] for group in kept), tail])
        if len(cut) <= limit:
            return cut
    return more_text(sum(group[2] for group in groups))[:limit]
