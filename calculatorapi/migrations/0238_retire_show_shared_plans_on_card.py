"""Retire `CustomUser.show_shared_plans_on_card`, step 1 of 2: out of the model, column kept.

A player's switch for listing their shared plans on their profile card. The list
and the switch went with the old share links on 2026-12-01, and nothing has read
the answer since.

The version live before this one still declares the field, so it reads and writes
it with every account, during the deploy and again if the deploy is rolled back.
So the column stays, answers and all, and gains a database default of false: a
sign-up through the new code, which no longer names it, satisfies its NOT NULL
(the shape of `0204` and `0228`).

Every signed-in request reads this table, so the ALTER gives way instead of
queuing (`_retired_columns.with_table_to_itself`).

Step 2, once a release with this one is live, drops the column with
`_retired_columns.drop_columns`.
"""

from django.db import migrations, models

from ._retired_columns import AlterGivingWay, put_back_columns


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0237_drop_retired_columns_3"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                # Postgres: ALTER COLUMN ... SET DEFAULT false.
                AlterGivingWay(
                    model_name="customuser",
                    name="show_shared_plans_on_card",
                    field=models.BooleanField(default=False, db_default=False),
                ),
            ],
            state_operations=[
                migrations.RemoveField(model_name="customuser", name="show_shared_plans_on_card"),
            ],
        ),
        # Does nothing going forward. Going back, first of all.
        put_back_columns("calculatorapi_customuser", {"show_shared_plans_on_card": "boolean NOT NULL DEFAULT false"}),
    ]
