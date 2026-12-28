"""Retire `GalleryPost.plan_spending`, step 1 of 2: out of the model, column kept.

F2P, Minnow, Dolphin, Orca and Whale on a pull plan post. The yearly amount an
author types (`0214`) replaced them, and no page has read one since v3.1. No
label is turned into an amount: nobody typed those numbers.

The version live before this one still declares the field, and reads and writes
it on every plan post, during the deploy and again if the deploy is rolled back.
So the column stays, labels and all, and gains a database default of "": an
INSERT from the new code, which no longer names it, satisfies its NOT NULL (the
shape of `0204`).

THE CONSTRAINT IS REWRITTEN NOW, NOT WITH THE COLUMN.
`gallery_post_plan_matches_kind` keeps plan columns off team and guide posts,
and it names this one. Left alone, step 2's DROP COLUMN would take the whole
rule with it on Postgres, without a word, and would fail on SQLite. The new rule
is the old one minus this column, so every stored row already passes it.

THE ORDER MATTERS. The constraint comes before the field leaves the state.
SQLite remakes the table to change a constraint and leaves out any column Django
has forgotten.

Step 2, once a release with this one is live, drops the column with
`_retired_columns.drop_columns`.
"""

from django.db import migrations, models
from django.db.models import Q

from ._retired_columns import put_back_columns


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0227_drop_retired_columns_2"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="gallerypost",
            name="gallery_post_plan_matches_kind",
        ),
        migrations.AddConstraint(
            model_name="gallerypost",
            constraint=models.CheckConstraint(
                condition=Q(kind="plan")
                | Q(
                    plan_sweat="",
                    plan_strategies="",
                    plan_sticker="",
                    plan_yearly_spend__isnull=True,
                    plan_range__isnull=True,
                    source_plan__isnull=True,
                ),
                name="gallery_post_plan_matches_kind",
            ),
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[
                # Postgres: ALTER COLUMN ... SET DEFAULT ''.
                migrations.AlterField(
                    model_name="gallerypost",
                    name="plan_spending",
                    field=models.CharField(blank=True, default="", db_default="", max_length=12),
                ),
            ],
            state_operations=[
                migrations.RemoveField(
                    model_name="gallerypost",
                    name="plan_spending",
                ),
            ],
        ),
        # Does nothing going forward. Going back, first of all.
        put_back_columns("calculatorapi_gallerypost", {"plan_spending": "varchar(12) NOT NULL DEFAULT ''"}),
    ]
