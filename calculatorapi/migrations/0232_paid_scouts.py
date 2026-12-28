"""Guaranteed scouts join the step-ups in `BannerStepUp`: a kind, the groups a
batch covers, a switch that hides a banner, and a campaign that may be empty.

The new columns have database defaults, so the version still running during the
deploy (and after a rollback) can go on inserting rows without naming them.

NOT DJANGO'S OWN ALTER ON POSTGRES for the campaign, as in 0210: Django would
drop the foreign key and add it back, which locks the campaigns' table too.
Dropping NOT NULL by itself touches this table only, and reads no row.
"""

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class OptionalColumn(migrations.AlterField):
    """An AlterField whose only change to the table is adding `null=True`. On
    Postgres it drops NOT NULL and touches nothing else; on SQLite it is
    Django's own. (0210's RequireColumn, the other way round.)"""

    def _drop_not_null(self, app_label, schema_editor, state, drop):
        model = state.apps.get_model(app_label, self.model_name)
        quote = schema_editor.quote_name
        column = model._meta.get_field(self.name).column
        change = "DROP NOT NULL" if drop else "SET NOT NULL"
        schema_editor.execute(f"ALTER TABLE {quote(model._meta.db_table)} ALTER COLUMN {quote(column)} {change}")

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            self._drop_not_null(app_label, schema_editor, to_state, True)
        else:
            super().database_forwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            self._drop_not_null(app_label, schema_editor, to_state, False)
        else:
            super().database_backwards(app_label, schema_editor, from_state, to_state)


class Migration(migrations.Migration):

    dependencies = [
        ('calculatorapi', '0231_step_up_later_pick'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='bannerstepup',
            options={'ordering': ['order', 'id'], 'verbose_name': 'paid banner', 'verbose_name_plural': 'paid banners'},
        ),
        migrations.AddField(
            model_name='bannerstepup',
            name='groups',
            field=models.CharField(blank=True, db_default='', default='', help_text="Scouts only: what each one gives cards from, as shown on the campaign card, e.g. 'Sprint, Mile, Medium, Long'.", max_length=255),
        ),
        migrations.AddField(
            model_name='bannerstepup',
            name='is_shown',
            field=models.BooleanField(db_default=True, default=True, help_text='Off hides it from players: nobody new can plan it. Someone who already planned it keeps their row.', verbose_name='shown on the site'),
        ),
        migrations.AddField(
            model_name='bannerstepup',
            name='kind',
            field=models.CharField(choices=[('step_up', 'Select Step-Up'), ('scout', 'Guaranteed scout')], db_default='step_up', default='step_up', help_text='A five-step ladder with ten picks, or scouts at one flat price each.', max_length=10),
        ),
        migrations.AddField(
            model_name='calculationconstants',
            name='paid_scout_cost',
            field=models.IntegerField(db_default=1500, default=1500, help_text='Paid carats for one guaranteed scout (a 10-pull with a guaranteed ★3 or SSR).', validators=[django.core.validators.MinValueValidator(0)]),
        ),
        OptionalColumn(
            model_name='bannerstepup',
            name='anniversary_event',
            field=models.ForeignKey(blank=True, help_text='The campaign selling it. A step-up needs one (it supplies the JP cutoff for the ten picks). A scout can go without.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='step_up_banners', to='calculatorapi.anniversaryevent'),
        ),
        migrations.AlterField(
            model_name='bannerstepup',
            name='banner_count',
            field=models.PositiveIntegerField(default=1, help_text='How many of this card type it sells: times a step-up can be climbed, or scouts in the batch. This is the hard ceiling on a plan.', validators=[django.core.validators.MinValueValidator(1)]),
        ),
        migrations.AlterField(
            model_name='bannerstepup',
            name='banner_timeline',
            field=models.ForeignKey(help_text="The banner window it runs alongside. For a campaign's, one of its parts, normally Part 2. Supplies the dates the projection uses.", on_delete=django.db.models.deletion.CASCADE, related_name='step_up_banners', to='calculatorapi.bannertimeline'),
        ),
        migrations.AddConstraint(
            model_name='bannerstepup',
            constraint=models.CheckConstraint(condition=models.Q(('anniversary_event__isnull', False), ('kind', 'scout'), _connector='OR'), name='step_up_needs_a_campaign'),
        ),
    ]
