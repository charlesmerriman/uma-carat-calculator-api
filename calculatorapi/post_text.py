"""
How much is written in a gallery post: how many different words it uses
(notes/long-posts-boost-plan.md). The number decides a few extra votes
(gallery_ranking.py), so the counting is built so that filler doesn't pay.

    text                                                 characters   words
    "Skip this one, save for later." on 40 banners       1,240        6
    "pull" 2,000 times                                   10,000       1
    10,000 dots                                          10,000       0
    real notes, the first 2,000 characters               2,000        about 180

EACH WORD COUNTS ONCE, however often it appears. A word is two or more letters
in a row, capitals ignored; numbers, punctuation and emoji are nothing.
Japanese and Chinese have no spaces, so there each character is a word.

A MARK IS NEVER A WORD, AND NEVER MAKES ONE. A note may hold **bold**, ==red==,
[[Skill]] and ((Uma)), which the site draws and a reader doesn't see. The marks
are taken out first and whatever stood on either side of them joins up, so
"concen[[tra]]tion" is one word, as it is drawn, and cutting one word up in
fifty places can't earn fifty. That is broader than note_marks.plain_note,
which leaves an unpaired mark alone because it is for showing the text: here a
stray one only has to be worth nothing. A mentioned name counts like the same
words typed out, so naming one skill on every banner counts once.

SOMEBODY ELSE'S NOTE earns nothing: piece_key() makes two notes comparable
whatever their capitals, spacing, punctuation or marks, and count_words() skips
the ones it is told are already on an older post.

No models here, and nothing but the counting: gallery.py says which posts are
compared.
"""

import re

from calculatorapi.text_folding import normalise

# From this many different words a post is a long one: the first step of
# gallery_ranking.EXTRA_VOTE_STEPS, and the least a post must have for its notes
# to be worth comparing against.
LONG_POST_WORDS = 75

# Hiragana, katakana (with the long vowel mark), kanji and the kanji repeat mark.
_CJK = "\u3041-\u3096\u309d-\u309f\u30a1-\u30fa\u30fc-\u30ff\u3005\u3400-\u4dbf\u4e00-\u9fff"
# One such character, or two or more letters of anything else.
_WORD = re.compile(rf"[{_CJK}]|[^\W\d_{_CJK}]{{2,}}")
_MARKS = re.compile(r"\*+|==+|\[\[+|\]\]+|\(\(+|\)\)+")
_NOT_LETTER_OR_DIGIT = re.compile(r"[\W_]+")


def _without_marks(text):
    return _MARKS.sub("", normalise(text))


def word_set(text):
    """The different words in `text`, folded as the blocked-terms filter folds it."""
    return set(_WORD.findall(_without_marks(text)))


def piece_key(text):
    """One note as letters and digits only, so the same note typed with other
    capitals, spacing, punctuation or marks has the same key. "" for a note
    that has none."""
    return _NOT_LETTER_OR_DIGIT.sub("", _without_marks(text))


def pieces_of(strategy, plan_snapshot=None):
    """The texts of a post a reader can see, one per box its author typed in:
    the long text, and for a plan its row and campaign notes. Notes the author
    left out are not in the snapshot, so they can't count. The title and a
    team's caption never do."""
    snapshot = plan_snapshot or {}
    notes = [row.get("note") for key in ("rows", "campaign_notes") for row in snapshot.get(key) or ()]
    return [text for text in (strategy, *notes) if text]


def count_words(pieces, known_keys=frozenset()):
    """How many different words `pieces` use between them, leaving out any
    piece whose key is in `known_keys`."""
    words = set()
    for text in pieces:
        if piece_key(text) not in known_keys:
            words |= word_set(text)
    return len(words)
