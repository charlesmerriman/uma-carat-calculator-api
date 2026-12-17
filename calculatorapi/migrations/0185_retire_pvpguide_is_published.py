"""Retire `PvpGuide.is_published`, step 1 of 2: out of the model, column kept.

`visibility` replaced it in `0126` (notes/guide-visibility-plan.md), and since
then the code only kept the old column in step for the release before it.
Dropping the column outright would break the previous release's code, which
still declares the field and so SELECTs it on every guide query:

- a deploy runs `migrate` while the old containers keep serving, and
- a failed deploy rolls the code back but keeps applied migrations.

So this migration only changes Django's STATE (RemoveField). In the DATABASE the
column stays and gains a database default of false, so an INSERT from the new
code, which no longer names the column, still satisfies its NOT NULL, while the
old code goes on reading and writing it unchanged (it reads `visibility` for
every decision, so a new guide's false here misleads nothing). A database
default rather than making it nullable: the old code then never meets a NULL in
a field it believes is a plain bool.

Step 2, a release after this one is live, drops the column. Because the field is
no longer in state, that migration is database-only (not a plain RemoveField):
see notes/guide-visibility-plan.md, PR 3.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0184_retire_patreonsupporter_is_public"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                # Postgres: ALTER COLUMN ... SET DEFAULT false. SQLite has no
                # such statement, so Django remakes the table there (local and
                # CI only; prod is Postgres).
                migrations.AlterField(
                    model_name="pvpguide",
                    name="is_published",
                    field=models.BooleanField(default=False, editable=False, db_default=False),
                ),
            ],
            state_operations=[
                migrations.RemoveField(
                    model_name="pvpguide",
                    name="is_published",
                ),
            ],
        ),
    ]
