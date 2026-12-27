"""
A planner note's marks, taken out: the words a reader sees.

A note on a planned banner or a campaign may hold **bold**, *italic*, ==red==,
[[Skill]] and ((Uma)). The site draws them (frontend utils/playerNote.ts, which
owns the grammar); this app stores and serves the note exactly as it was typed.
Two places here need the plain words: a shared plan's link preview, which is a
line of text on Discord (views/plan_share.py), and the word filter, which a
mark in the middle of a word would otherwise get past (plan_gallery.py).

Only pairs of marks go, by the site's own rules for old notes: "3*SSR and
2*SR", "2 * 3" and a row of "====" stay as they are.
"""

import re

# (pattern, what replaces it). A star pair hugs its words and doesn't start right
# after a digit or a Latin letter; nothing crosses a line. An uma's name may
# hold one pair of brackets, for her outfit: ((Oguri Cap (Christmas))).
_LATIN_OR_DIGIT = r"0-9A-Za-z\u00C0-\u024F"
_MARKS = (
    # The site trims a name, so "[[ wo ]]rd" is drawn as one word too.
    (re.compile(r"\[\[([^\[\]\n]+)\]\]"), lambda match: match[1].strip()),
    (re.compile(r"\(\(((?:[^()\n]|\([^()\n]*\))+)\)\)"), lambda match: match[1].strip()),
    (re.compile(r"(?<!=)==(?=\S)([^=\n]+)(?<=\S)==(?!=)"), r"\1"),
    (re.compile(rf"(?<![*{_LATIN_OR_DIGIT}])(\*{{1,3}})(?=[^\s*])([^*\n]+)(?<=\S)\1(?!\*)"), r"\2"),
)


def plain_note(text):
    """`text` without its marks. Repeated until nothing changes, so marks
    inside marks ("**Take *one* copy**") all go; each pass only shortens it."""
    while True:
        plainer = text
        for pattern, words in _MARKS:
            plainer = pattern.sub(words, plainer)
        if plainer == text:
            return text
        text = plainer
