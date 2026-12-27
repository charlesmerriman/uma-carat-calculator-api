"""`UserPlannedBanner.plan` becomes required. `0209` left no row without one.

NOT DJANGO'S OWN ALTER ON POSTGRES. For this change Django drops the foreign key
to the plan, sets NOT NULL, and adds the key back. Dropping a foreign key locks
BOTH tables, the rows' first and the plans' second. A save takes them the other
way round (plans.lock_plan, then the rows), so the two deadlock, and Postgres
kills one: a player's save, or this migration and the deploy with it. Tried on
Postgres 17 at production's size (525,000 rows) with four people saving at once:
some saves died in every run, and the migration in every third.

The key doesn't need to go. Setting NOT NULL by itself locks only the rows'
table, for as long as one read of it takes (about a tenth of a second there).
"""

import django.db.models.deletion
from django.db import migrations, models


class RequireColumn(migrations.AlterField):
    """An AlterField whose only change is dropping `null=True`. On Postgres it
    sets NOT NULL and touches nothing else; on SQLite it is Django's own."""

    def _set_not_null(self, app_label, schema_editor, state, not_null):
        model = state.apps.get_model(app_label, self.model_name)
        quote = schema_editor.quote_name
        column = model._meta.get_field(self.name).column
        change = "SET NOT NULL" if not_null else "DROP NOT NULL"
        schema_editor.execute(f"ALTER TABLE {quote(model._meta.db_table)} ALTER COLUMN {quote(column)} {change}")

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            self._set_not_null(app_label, schema_editor, to_state, True)
        else:
            super().database_forwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            self._set_not_null(app_label, schema_editor, to_state, False)
        else:
            super().database_backwards(app_label, schema_editor, from_state, to_state)


class Migration(migrations.Migration):

    dependencies = [
        ("calculatorapi", "0209_move_planless_rows"),
    ]

    operations = [
        RequireColumn(
            model_name="userplannedbanner",
            name="plan",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="banners",
                to="calculatorapi.plan",
            ),
        ),
    ]
