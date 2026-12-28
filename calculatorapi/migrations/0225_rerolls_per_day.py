"""Rerolls are counted by the day now, not by the career.

THE FILL. A player who typed 1 reroll per career, with 8 careers a day, was
charged for 8 a day, so 8 is what the new column gets and no figure moves. More
than 1 per career counted as 1 until the game allows 3 (a day still ahead), so
those get the same 8. Nobody else's row is written: a 0 stays the default 0.
One UPDATE a table, no row loaded.

THREE COLUMNS ARE RETIRED, step 1 of 2: out of the models, kept in the database
with a default (the shape of `0184` to `0186`), because the version live before
this one reads and writes them during the deploy and after one that rolled back.

- `rerolls_per_career`, on both stats tables. It has its default since `0218`.
- `CalculationConstants.extra_reroll_carats` (default since `0221`) and
  `career_max_rerolls`: nobody pays carats for a second or third reroll, so
  neither price nor limit is read.

Step 2, once a release with this one is live, drops them with
`_retired_columns.drop_columns`.

THE ORDER MATTERS. The fill comes after the columns, because Postgres can refuse
to alter a table whose rows the same transaction has rewritten, and before the
old column leaves the state, while Django can still name it.
"""

from django.core.validators import MaxValueValidator
from django.db import migrations, models
from django.db.models import F

from ._retired_columns import put_back_columns

STATS_MODELS = ("customuser", "incomeprofile")


def fill(apps, schema_editor):
    for name in STATS_MODELS:
        apps.get_model("calculatorapi", name).objects.using(schema_editor.connection.alias).filter(
            rerolls_per_career__gte=1, careers_per_day__gte=1
        ).update(rerolls_per_day=F("careers_per_day"))


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0224_hint_book_sources"),
    ]

    operations = [
        *(
            migrations.AddField(
                model_name=name,
                name="rerolls_per_day",
                field=models.PositiveSmallIntegerField(
                    db_default=0, default=0, validators=[MaxValueValidator(100)]),
            )
            for name in STATS_MODELS
        ),
        migrations.AlterField(
            model_name="calculationconstants",
            name="reroll_tp",
            field=models.PositiveIntegerField(
                default=30, help_text="TP one spark reroll costs. A half-TP period never changes it."),
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.AlterField(
                    model_name="calculationconstants",
                    name="career_max_rerolls",
                    field=models.PositiveIntegerField(default=1, db_default=1),
                ),
            ],
        ),
        migrations.RunPython(fill, migrations.RunPython.noop),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                *(migrations.RemoveField(model_name=name, name="rerolls_per_career") for name in STATS_MODELS),
                migrations.RemoveField(model_name="calculationconstants", name="extra_reroll_carats"),
                migrations.RemoveField(model_name="calculationconstants", name="career_max_rerolls"),
            ],
        ),
        # Does nothing going forward. Going back, first of all.
        *(
            put_back_columns(f"calculatorapi_{name}", {"rerolls_per_career": "smallint NOT NULL DEFAULT 0"})
            for name in STATS_MODELS
        ),
        put_back_columns("calculatorapi_calculationconstants", {
            "extra_reroll_carats": "integer NOT NULL DEFAULT 30",
            "career_max_rerolls": "integer NOT NULL DEFAULT 1",
        }),
    ]
