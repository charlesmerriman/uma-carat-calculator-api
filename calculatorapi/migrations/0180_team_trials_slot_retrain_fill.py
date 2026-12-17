"""
Set TeamTrialsSlot.retrain (added by 0179) on every slot that draws as "the
same uma, stronger" today: a GOAL lineup's slot with a veteran and a target
evaluation. Until 0179 that pairing was the only way the page said "stronger"
(the web's slotSubject: a veteran and `target_score` set); from here the flag
says it, and the target letters can go in a later release
(notes/team-trials-plan-2.md, PR 5.1).

A FILL-BLANKS DATA MIGRATION, AND NOTHING MORE (CLAUDE.md, "Safety & data"):
it touches only the column this release adds, on rows that already exist,
from data on the same row and its lineup. A new boolean has no NULL to fill,
so `false`, its default, is the blank, and only false becomes true. It creates
and deletes nothing, and on a database with no such slot it is a no-op.

ONE UPDATE, never a loop over rows: the deploy's readiness window is about
95 s, and a slow migration fails it. Django writes the lineup join as
`WHERE id IN (SELECT ... INNER JOIN lineup ...)`, one statement that SQLite
and PostgreSQL both run.

Its own migration, apart from 0179's ALTER: PostgreSQL refuses to alter a
table whose rows the same transaction has rewritten.
"""

from django.db import migrations


def fill(apps, schema_editor):  # pylint: disable=unused-argument
    slots = apps.get_model("calculatorapi", "TeamTrialsSlot")
    slots.objects.filter(
        lineup__kind="goal",
        trained_uma__isnull=False,
        target_score__isnull=False,
        retrain=False,
    ).update(retrain=True)


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0179_team_trials_slot_retrain"),
    ]

    operations = [
        # Nothing to undo: the column goes with 0179.
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
