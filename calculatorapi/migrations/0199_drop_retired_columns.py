"""Drop twelve columns nothing has read since they left the models, step 2 of 2.

`0184`, `0185` and `0186` took them out of Django's models and gave each a
database default. The version live before this one has none of them in its
models, so it runs the same with or without the columns: during the deploy, and
if the deploy is rolled back.

- `PatreonSupporter.is_public`: the supporter list names a person only by the
  display name they chose on their own account.
- `PvpGuide.is_published`: `visibility` says it.
- The five `*_recommendation` stats on both race events: the PvP guide's stat
  rows replaced them. Every value on production was 0.

Not atomic: four tables, one lock at a time (see `_retired_columns`).
"""

from django.db import migrations

from ._retired_columns import drop_columns

STATS = ("speed", "stamina", "power", "guts", "wit")
STAT_COLUMNS = {f"{stat}_recommendation": "integer NOT NULL DEFAULT 0" for stat in STATS}


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ("calculatorapi", "0198_balances_at"),
    ]

    operations = [
        drop_columns("calculatorapi_patreonsupporter", {"is_public": "boolean NOT NULL DEFAULT false"}),
        drop_columns("calculatorapi_pvpguide", {"is_published": "boolean NOT NULL DEFAULT false"}),
        drop_columns("calculatorapi_championsmeeting", STAT_COLUMNS),
        drop_columns("calculatorapi_leagueofheroes", STAT_COLUMNS),
    ]
