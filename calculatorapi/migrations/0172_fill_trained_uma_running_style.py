"""
Fill TrainedUma.running_style (added by 0171) from the game object every
imported veteran already holds.

A FILL-BLANKS DATA MIGRATION, AND NOTHING MORE (CLAUDE.md, "Safety & data"):
it sets the new column only where it is NULL, on rows that already exist,
from data already on that same row (`game_data["running_style"]`, the game's
1..4). It creates and deletes nothing, and on a database with no veterans it
is a no-op. A hand-entered veteran has no game object and stays NULL, as does
any import whose file did not carry a usable value.

Its own migration, apart from 0171's ALTER: PostgreSQL refuses to alter a
table whose rows the same transaction has rewritten.
"""

from django.db import migrations

BATCH = 500


def fill(apps, schema_editor):  # pylint: disable=unused-argument
    veterans = apps.get_model("calculatorapi", "TrainedUma")
    blank = veterans.objects.filter(running_style__isnull=True, game_data__isnull=False)
    changed = []
    # game_data is about 7 KB a veteran, so the rows are read in a stream and
    # written in batches: a long-time account holds hundreds.
    for veteran in blank.only("id", "game_data").iterator(chunk_size=BATCH):
        style = veteran.game_data.get("running_style") if isinstance(veteran.game_data, dict) else None
        # bool is an int in Python; a true/false here is not a strategy.
        if isinstance(style, int) and not isinstance(style, bool) and 1 <= style <= 4:
            veteran.running_style = style
            changed.append(veteran)
        if len(changed) >= BATCH:
            veterans.objects.bulk_update(changed, ["running_style"])
            changed = []
    if changed:
        veterans.objects.bulk_update(changed, ["running_style"])


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0171_trained_uma_running_style"),
    ]

    operations = [
        # Nothing to undo: the column goes with 0171.
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
