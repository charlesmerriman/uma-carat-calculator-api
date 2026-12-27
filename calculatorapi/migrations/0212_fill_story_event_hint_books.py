"""Hint books out of `other_rewards` and into the four columns `0211` adds.

WHERE THEY ARE. The Carat Data Sheet's import (2026-12-01) kept every reward the
planner didn't count in `StoryEvent.other_rewards`, under the sheet's own
column names. Four of those are hint books: "Green" is the Book of Hints, "Rare
Green" the Textbook, "Gold" the Rare Book and "Rare Gold" the Rare Textbook (on
all 58 story events they equal what the game's own files pay). 132 events held
one on 2026-12-26, 109 of them still ahead.

THE CORRECTIONS. Fifteen events where the sheet and the game's files disagree;
the files win. Named by kind and the game's own id, which is unique within a
kind, and only while the row holds the sheet's figures, so an event someone has
fixed since is left as it is. Not by name: a name follows Global's once it has
one ("Trainer Skill Test" reads "Trainer Aptitude Test" today).

A fill: it writes only rows whose four columns are all 0, never touches
`other_rewards`, creates nothing and deletes nothing. A database whose events
hold none of the labels (a fresh one) is left alone.

A migration of its own, after the columns: Postgres refuses to alter a table
whose rows the same transaction has just rewritten.
"""

from collections import Counter

from django.db import migrations

COLUMN_OF_LABEL = {
    "Green": "hint_book_amount",
    "Rare Green": "hint_textbook_amount",
    "Gold": "rare_hint_book_amount",
    "Rare Gold": "rare_hint_textbook_amount",
}
COLUMNS = tuple(COLUMN_OF_LABEL.values())

# (kind, the game's ids, the sheet's four figures, the files' four figures)
CORRECTIONS = (
    # Trainer Skill Test, JP 2024-10-29 to 2026-06-29: the score shop sells two more.
    ("trainer_skill_test", (9001, 10001, 11001, 12001, 13001, 14001), (20, 10, 10, 4), (20, 10, 10, 6)),
    # Anniversary Shop Part 1. It is two shops, one paid in Monies and one in
    # Friend Points, each selling half of these.
    ("anniversary", (12007, 12009, 12011), (16, 8, 8, 2), (16, 8, 8, 4)),      # 2.5th, 3rd, 3.5th
    ("anniversary", (12013, 12015), (16, 8, 8, 2), (24, 12, 12, 6)),           # 4th, 4.5th
    ("anniversary", (12017, 12019), (16, 8, 8, 2), (48, 24, 24, 12)),          # 5th, 5.5th
    # Agnes Tachyon Ultimate Factor Study, JP 2026-09-11.
    ("agnes_tachyon", (1024,), (20, 10, 12, 6), (30, 15, 18, 9)),
    # "Leap into a New World!" paid more on Global than it had on JP.
    ("story", (1023,), (10, 6, 2, 1), (20, 10, 10, 4)),
)


def books_in(other_rewards):
    """[Book, Textbook, Rare Book, Rare Textbook] among an event's kept rewards."""
    amounts = dict.fromkeys(COLUMNS, 0)
    for reward in other_rewards or ():
        column = COLUMN_OF_LABEL.get(reward.get("label"))
        if column is not None:
            amounts[column] += reward.get("amount") or 0
    return amounts


def fill(apps, _schema_editor):
    StoryEvent = apps.get_model("calculatorapi", "StoryEvent")
    unfilled = {name: 0 for name in COLUMNS}

    filled = Counter()
    rows = StoryEvent.objects.filter(**unfilled).exclude(other_rewards=[])
    for pk, kind, other_rewards in rows.values_list("pk", "kind", "other_rewards"):
        amounts = books_in(other_rewards)
        if any(amounts.values()):
            StoryEvent.objects.filter(pk=pk).update(**amounts)
            filled[kind] += 1

    corrected = 0
    for kind, game_ids, sheet, files in CORRECTIONS:
        corrected += StoryEvent.objects.filter(
            kind=kind, game_id__in=game_ids, **dict(zip(COLUMNS, sheet)),
        ).update(**dict(zip(COLUMNS, files)))

    # In the deploy's log, to read against the 132 and 15 above.
    if filled:
        by_kind = ", ".join(f"{kind} {count}" for kind, count in sorted(filled.items()))
        print(f"\n  hint books: filled {sum(filled.values())} events ({by_kind}), corrected {corrected}")


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0211_story_event_hint_books"),
    ]

    operations = [
        # Nothing to undo: `0211`'s own reverse drops the columns.
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
