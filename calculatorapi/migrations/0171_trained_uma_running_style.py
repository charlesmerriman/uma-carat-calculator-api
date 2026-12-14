# The strategy a veteran was trained on, promoted out of game_data for the Team
# Trials planner (models/trained_uma.py). The column only: 0172 fills it.

import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('calculatorapi', '0170_team_trials_lineups'),
    ]

    operations = [
        migrations.AddField(
            model_name='traineduma',
            name='running_style',
            field=models.PositiveSmallIntegerField(blank=True, null=True, validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(4)]),
        ),
        migrations.AddConstraint(
            model_name='traineduma',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('running_style__gte', 1), ('running_style__lte', 4)), ('running_style__isnull', True), _connector='OR'), name='trained_uma_running_style_in_range'),
        ),
    ]
