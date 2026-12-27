"""The free TP a day is known now (144), and none of the misc earnings are careers.

Runs in the same deploy as 0218, which adds both columns: no released version
ever read them, so the second can go at once and not over two releases.

The fill sets only a 0, the value 0218 leaves on the one row of constants, so a
number an editor typed stays. A database with no row yet gets 144 from the
model. Last in the list, after the columns: Postgres can refuse to alter a table
whose rows the same transaction has rewritten.
"""

from django.core.validators import MinValueValidator
from django.db import migrations, models

FREE_TP_PER_DAY = 144


def fill(apps, schema_editor):
    constants = apps.get_model("calculatorapi", "CalculationConstants")
    constants.objects.using(schema_editor.connection.alias).filter(
        career_free_tp_per_day=0
    ).update(career_free_tp_per_day=FREE_TP_PER_DAY)


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0219_pull_record_draws"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="calculationconstants",
            name="misc_earnings_career_share_monthly",
        ),
        migrations.AlterField(
            model_name="calculationconstants",
            name="career_free_tp_per_day",
            field=models.PositiveIntegerField(default=144, help_text="TP a player gets back by itself each day (1 every 10 minutes), used up before any refill is counted. 0 counts every career as paid for with carats."),
        ),
        migrations.AlterField(
            model_name="calculationconstants",
            name="misc_earnings_monthly",
            field=models.IntegerField(default=1800, help_text="Monthly approximation of gifts and Team Trials extras (no careers), dripped daily as monthly/30. Toggled per user. The live value is 2700 (90 a day), set here in the admin; this field default is only what a fresh database starts from. For reference the source sheet's own figure (Timeline!AW1) is 3000.", validators=[MinValueValidator(0)]),
        ),
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
