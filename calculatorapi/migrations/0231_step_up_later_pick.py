"""A step 5 pick for the later climbs of a step-up sold more than once.

WHAT IT LOCKS ON POSTGRES. One table, `calculatorapi_userstepupselection`, and
no other: nothing here adds or drops a foreign key, so there is no second lock
for a save to hold the other way round, and no deadlock.

- The column is nullable with no default, so no row is rewritten. Its checks (a
  small positive number, then one of the climbs) read the table once each.
- The partial unique index reads it once more and comes out empty, since every
  value is still null.

All of it runs in one transaction under ACCESS EXCLUSIVE, so reads and saves of
the picks wait for those three reads: about 0.13 s in all on 500,000 rows
(Postgres 16, 2026-12-28). It first waits for any save already running.

The version running during the deploy, or after a rollback, inserts rows without
naming the column, which leaves it null: the one pick it knows about.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('calculatorapi', '0230_discord_edit_failed'),
    ]

    operations = [
        migrations.AddField(
            model_name='userstepupselection',
            name='later_pick',
            field=models.PositiveSmallIntegerField(blank=True, choices=[(2, '2nd climb'), (3, '3rd climb')], help_text='The later climb whose step 5 takes this card. Blank means that climb repeats the pick before it.', null=True),
        ),
        migrations.AddConstraint(
            model_name='userstepupselection',
            constraint=models.CheckConstraint(condition=models.Q(('later_pick__isnull', True), ('later_pick__in', [2, 3]), _connector='OR'), name='step_up_later_pick_is_a_climb'),
        ),
        migrations.AddConstraint(
            model_name='userstepupselection',
            constraint=models.UniqueConstraint(condition=models.Q(('later_pick__isnull', False)), fields=('user', 'banner_step_up', 'later_pick'), name='one_step_up_pick_per_later_climb'),
        ),
    ]
