"""`PvpRunRace.winner` takes 9 too: a win whose uma the player didn't name
(models/pvp_run.py, PVP_WINNER_NOT_SAID).

One check is swapped for a wider one and no row changes: every winner the old
check allowed, the new one allows. The table is written on every tap in CM Runs,
so the swap asks for it 200 ms at a time and gives way (GivingWay).

One step, and not a check added `NOT VALID` and validated later, because the
table is small: 161,900 rows on production on 2026-12-31. On a Postgres with
twice that and saves running, the slowest save took 0.12 seconds.

Going back fails while any row holds a 9, since the old check refuses it. Fix
forward.
"""

from django.db import migrations, models

from ._retired_columns import GivingWay


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0245_drop_retired_columns_4"),
    ]

    operations = [
        GivingWay("calculatorapi_pvprunrace", [
            migrations.RemoveConstraint(model_name="pvprunrace", name="pvp_run_winner_in_range"),
            # The validator it had goes: the check says it. No SQL.
            migrations.AlterField(
                model_name="pvprunrace",
                name="winner",
                field=models.PositiveSmallIntegerField(blank=True, null=True),
            ),
            migrations.AddConstraint(
                model_name="pvprunrace",
                constraint=models.CheckConstraint(
                    condition=models.Q(("winner__isnull", True), ("winner__lte", 2), ("winner", 9), _connector="OR"),
                    name="pvp_run_winner_in_range",
                ),
            ),
        ]),
    ]
