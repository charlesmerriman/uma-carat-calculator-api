"""Retire the five `*_recommendation` stat columns on `ChampionsMeeting` and
`LeagueOfHeroes`, step 1 of 2: out of the model, columns kept.

Nothing has read them since the PvP guide's stat rows (`PvpStatConfig`)
replaced them: they were off the admin form, the API and the client, and no
row used them at v2.0. Dropping the columns outright would break the previous
release's code, which still declares the fields and so SELECTs them on every
event query, `/calculator-data` included:

- a deploy runs `migrate` while the old containers keep serving, and
- a failed deploy rolls the code back but keeps applied migrations.

So this migration only changes Django's STATE (RemoveField). In the DATABASE
each column stays and gains a database default of 0, so an INSERT from the new
code, which no longer names the columns, still satisfies their NOT NULL, while
the old code goes on reading and writing them unchanged. A database default
rather than making them nullable: the old code then never meets a NULL in a
field it believes is a plain integer.

Step 2, a release after this one is live, drops the columns. Because the fields
are no longer in state, that migration is database-only (not a plain
RemoveField): see notes/release-queue.md, "Code owed".
"""

from django.db import migrations, models

MODELS = ("championsmeeting", "leagueofheroes")
STATS = ("speed", "stamina", "power", "guts", "wit")
FIELDS = [(model, f"{stat}_recommendation") for model in MODELS for stat in STATS]


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0185_retire_pvpguide_is_published"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            # Postgres: ALTER COLUMN ... SET DEFAULT 0, one per column. SQLite
            # has no such statement, so Django remakes the table there (local
            # and CI only; prod is Postgres).
            database_operations=[
                migrations.AlterField(
                    model_name=model,
                    name=name,
                    field=models.IntegerField(default=0, db_default=0),
                )
                for model, name in FIELDS
            ],
            state_operations=[
                migrations.RemoveField(model_name=model, name=name)
                for model, name in FIELDS
            ],
        ),
    ]
