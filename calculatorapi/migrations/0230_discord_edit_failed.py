"""Mark a Discord message whose last edit never landed, so it can be sent again.

The column has a database default because the version still running during the
deploy inserts rows without naming it, and so does that version after a rollback.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('calculatorapi', '0229_retire_planned_row_owner'),
    ]

    operations = [
        migrations.AddField(
            model_name='discordmessage',
            name='edit_failed',
            field=models.BooleanField(db_default=False, default=False),
        ),
    ]
