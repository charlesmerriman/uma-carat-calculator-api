"""Retire `PvpGuide.tools_public`, step 1 of 2: out of the model, column kept.

The switch opened My team and the Gallery to everyone on a Public guide. Both
have been open on every event since 2026-12-03, and no page has read it since.

The version live before this one still declares the field and SELECTs it on
every guide query, during the deploy and again if the deploy is rolled back. So
the column stays and gains a database default of false: an INSERT from the new
code, which no longer names it, satisfies its NOT NULL, and the old code goes on
reading and writing it unchanged (the shape of `0184` to `0186`).

THE CONSTRAINT GOES NOW, NOT WITH THE COLUMN. `tools_public_only_when_public`
refuses a guide that has the switch on and isn't Public. The old code cleared
the switch when a guide left Public; the new code doesn't know it is there. With
the rule still in the database, making a ticked guide Supporters or Private
would fail.

Step 2, once a release with this one is live, drops the column with
`_retired_columns.drop_columns`.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0203_custom_user_channel_url"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="pvpguide",
            name="tools_public_only_when_public",
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[
                # Postgres: ALTER COLUMN ... SET DEFAULT false. SQLite has no
                # such statement, so Django remakes the table there (local and
                # CI only; prod is Postgres).
                migrations.AlterField(
                    model_name="pvpguide",
                    name="tools_public",
                    field=models.BooleanField(
                        default=False,
                        db_default=False,
                        help_text="Public guides only. Supporters always have them.",
                        verbose_name="My team and Gallery open to everyone",
                    ),
                ),
            ],
            state_operations=[
                migrations.RemoveField(
                    model_name="pvpguide",
                    name="tools_public",
                ),
            ],
        ),
    ]
