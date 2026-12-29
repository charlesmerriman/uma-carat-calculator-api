"""Drop the five columns `0204` and `0225` retired, step 2 of 2.

Both migrations took their columns out of Django's models and left them in the
database with a default. The version live before this one (v3.2) has none of
them in its models, so it runs the same with or without the columns: during the
deploy, and if the deploy is rolled back.

- `PvpGuide.tools_public`: My team and the Gallery are open on every event.
- `rerolls_per_career`, on both stats tables: `rerolls_per_day` replaced it, and
  `0225` carried every number over at the same price.
- `CalculationConstants.extra_reroll_carats` and `career_max_rerolls`: nobody
  pays carats for a second or third reroll.

Not atomic: four tables, one lock at a time (see `_retired_columns`).
"""

from django.db import migrations

from ._retired_columns import drop_columns


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ("calculatorapi", "0226_misc_earnings_help"),
    ]

    operations = [
        drop_columns("calculatorapi_pvpguide", {"tools_public": "boolean NOT NULL DEFAULT false"}),
        drop_columns("calculatorapi_customuser", {"rerolls_per_career": "smallint NOT NULL DEFAULT 0"}),
        drop_columns("calculatorapi_incomeprofile", {"rerolls_per_career": "smallint NOT NULL DEFAULT 0"}),
        drop_columns("calculatorapi_calculationconstants", {
            "extra_reroll_carats": "integer NOT NULL DEFAULT 30",
            "career_max_rerolls": "integer NOT NULL DEFAULT 1",
        }),
    ]
