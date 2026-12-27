"""How much is written in every team and plan post already up (`written_words`,
the column `0216` adds).

A fill: it sets only empty values, in batches, and creates and deletes nothing.
A second run changes nothing, and an empty database is left alone.

OLDEST FIRST, in one pass, so "a note that is already on an older listed post
counts for nothing" comes out as it would have if each had been counted when it
was posted (gallery.count_written_words has the rule). Teams are compared within
their event and plans within the Library. A guide stays empty: guides are not
counted.

It holds its own copy of the counting (post_text.py, text_folding.py) and of
which posts a list shows, so a later change to either can't alter what this did.

A migration of its own, after the column: Postgres refuses to alter a table
whose rows the same transaction has just rewritten.
"""

import re
import unicodedata

from django.db import migrations

LONG_POST_WORDS = 75
BATCH = 200

_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"))
_CJK = "\u3041-\u3096\u309d-\u309f\u30a1-\u30fa\u30fc-\u30ff\u3005\u3400-\u4dbf\u4e00-\u9fff"
_WORD = re.compile(rf"[{_CJK}]|[^\W\d_{_CJK}]{{2,}}")
_MARKS = re.compile(r"\*+|==+|\[\[+|\]\]+|\(\(+|\)\)+")
_NOT_LETTER_OR_DIGIT = re.compile(r"[\W_]+")


def _plain(text):
    return _MARKS.sub("", unicodedata.normalize("NFKC", text).translate(_INVISIBLE).casefold())


def _pieces(post):
    """[(key, words)] of the texts a reader of this post sees."""
    snapshot = post.plan_snapshot or {}
    notes = [row.get("note") for key in ("rows", "campaign_notes") for row in snapshot.get(key) or ()]
    plain = [_plain(text) for text in (post.strategy, *notes) if text]
    return [(_NOT_LETTER_OR_DIGIT.sub("", text), set(_WORD.findall(text))) for text in plain]


def fill(apps, schema_editor):
    posts = apps.get_model("calculatorapi", "GalleryPost").objects.using(schema_editor.connection.alias)
    if not posts.filter(kind__in=("pvp_team", "plan"), written_words__isnull=True).exists():
        return
    # The note keys of the long listed posts so far, by the list they are in.
    known = {}
    changed = []
    rows = (
        posts.filter(kind__in=("pvp_team", "plan"))
        .select_related("author")
        .only(
            "kind", "strategy", "plan_snapshot", "written_words", "visibility", "is_hidden",
            "champions_meeting_id", "league_of_heroes_id", "author__publishing_blocked",
        )
        .order_by("published_at", "id")
    )
    for post in rows.iterator(chunk_size=BATCH):
        taken = known.setdefault((post.kind, post.champions_meeting_id, post.league_of_heroes_id), set())
        pieces = _pieces(post)
        if post.written_words is None:
            fresh = [words for key, words in pieces if key not in taken]
            post.written_words = len(set().union(*fresh))
            # A bare row, so the plans' snapshots aren't all kept in memory.
            changed.append(posts.model(pk=post.pk, written_words=post.written_words))
        listed = post.visibility == "public" and not post.is_hidden and not post.author.publishing_blocked
        if listed and post.written_words >= LONG_POST_WORDS:
            taken.update(key for key, _ in pieces)
    posts.bulk_update(changed, ["written_words"], batch_size=BATCH)


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0216_gallery_post_written_words"),
    ]

    operations = [
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
