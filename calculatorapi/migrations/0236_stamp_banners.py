"""Stamp Banners join the paid banners: a third `kind`, and its price and stamp
odds on the calculation constants.

Safe beside the version still running: both new columns have a database default,
so an insert that doesn't name them works, and Postgres adds them without
rewriting the table. The constraint is swapped for one that asks a campaign of
step-ups alone. It reads the paid banners' own few dozen rows, and no row that
version can write breaks it. The other three changes are admin words.
"""

import calculatorapi.models.calculation_constants
import django.core.validators
import django.db.models.deletion
import functools
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('calculatorapi', '0235_user_legend_race_mark'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='bannerstepup',
            name='step_up_needs_a_campaign',
        ),
        migrations.AddField(
            model_name='calculationconstants',
            name='stamp_odds',
            field=models.JSONField(db_default=models.Value([45, 35, 15, 3, 2], models.JSONField()), default=functools.partial(list, [45, 35, 15, 3, 2]), help_text='The chance of 1, 2, 3, 4 and 5 stamps from one 5-pull or guaranteed 10-pull on a Stamp Banner, in percent. They add up to 100.', validators=[calculatorapi.models.calculation_constants.WholeNumbers(5, total=100)]),
        ),
        migrations.AddField(
            model_name='calculationconstants',
            name='stamp_pull_cost',
            field=models.IntegerField(db_default=150, default=150, help_text='Paid carats for one pull on a Stamp Banner. The same on a 5-pull (750) and on the 10-pull a full sheet unlocks (1,500).', validators=[django.core.validators.MinValueValidator(0)]),
        ),
        migrations.AlterField(
            model_name='bannerstepup',
            name='anniversary_event',
            field=models.ForeignKey(blank=True, help_text='The campaign selling it. A step-up needs one (it supplies the JP cutoff for the ten picks). A scout or a Stamp Banner can go without.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='step_up_banners', to='calculatorapi.anniversaryevent'),
        ),
        migrations.AlterField(
            model_name='bannerstepup',
            name='banner_count',
            field=models.PositiveIntegerField(default=1, help_text='How many of this card type it sells: times a step-up can be climbed, or scouts in the batch. This is the hard ceiling on a plan. 1 on a Stamp Banner.', validators=[django.core.validators.MinValueValidator(1)]),
        ),
        migrations.AlterField(
            model_name='bannerstepup',
            name='kind',
            field=models.CharField(choices=[('step_up', 'Select Step-Up'), ('scout', 'Guaranteed scout'), ('stamp', 'Stamp Banner')], db_default='step_up', default='step_up', help_text='A five-step ladder with ten picks, scouts at one flat price each, or pulls that collect stamps.', max_length=10),
        ),
        migrations.AddConstraint(
            model_name='bannerstepup',
            constraint=models.CheckConstraint(condition=models.Q(('anniversary_event__isnull', False), models.Q(('kind', 'step_up'), _negated=True), _connector='OR'), name='step_up_needs_a_campaign'),
        ),
    ]
