"""Room for a supporter's longer comment (500 to 1,000 characters) and longer
note on a veteran (1,000 to 2,000). benefits.LIMITS says who may write one.

ON POSTGRES a longer varchar changes the column's definition and nothing else:
no row is read or rewritten and no index is touched, so each change is over in
milliseconds however big the table is. What it does need is the whole table to
itself for that moment, and while it waits for that, every read and save that
comes after waits behind it. So it never waits long:

1. It takes the lock vacuum takes, which no read or save waits for. That is
   here for the automatic vacuum, which can run for minutes and steps aside only
   for somebody who has waited a full second.
2. It asks for the table outright and gives up after LOCK_WAIT. After a pause it
   asks again, up to ATTEMPTS times.

Each table is changed in a transaction of its own (`atomic = False`), so the two
locks are never held together. If the attempts run out the migration fails, the
deploy stops, and the version before goes on answering. Running it again is safe:
a column that is already this long is set to the same length.

GOING BACK leaves the columns long on Postgres. The code before this one writes
shorter texts and reads any length, and cutting the column down would fail on, or
cut, what people have written since.
"""

import time

from django.db import OperationalError, migrations, models, transaction

LOCK_WAIT = "200ms"
ATTEMPTS = 40
PAUSE_SECONDS = 0.3
# Over a second, or the automatic vacuum never steps aside. Nobody waits behind it.
PATIENT_WAIT = "15s"
# Postgres's code for "lock_timeout ran out".
LOCK_NOT_AVAILABLE = "55P03"


class WidenText(migrations.AlterField):
    """An AlterField that only makes a CharField longer. On SQLite it is Django's
    own, both ways."""

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        change = super().database_forwards
        if schema_editor.connection.vendor != "postgresql":
            change(app_label, schema_editor, from_state, to_state)
            return
        alias = schema_editor.connection.alias
        table = schema_editor.quote_name(to_state.apps.get_model(app_label, self.model_name)._meta.db_table)
        with transaction.atomic(using=alias):
            schema_editor.execute(f"SET LOCAL lock_timeout = '{PATIENT_WAIT}'")
            schema_editor.execute(f"LOCK TABLE {table} IN SHARE UPDATE EXCLUSIVE MODE")
            for attempt in range(1, ATTEMPTS + 1):
                try:
                    # A savepoint: failing gives back only this attempt's lock.
                    with transaction.atomic(using=alias):
                        schema_editor.execute(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'")
                        schema_editor.execute(f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE")
                        change(app_label, schema_editor, from_state, to_state)
                    return
                except OperationalError as error:
                    code = getattr(error.__cause__, "pgcode", None)
                    if code != LOCK_NOT_AVAILABLE or attempt == ATTEMPTS:
                        raise
                time.sleep(PAUSE_SECONDS)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        # Not AlterField's own, which calls the method above.
        if schema_editor.connection.vendor != "postgresql":
            super().database_forwards(app_label, schema_editor, from_state, to_state)


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ("calculatorapi", "0233_placeholder_uma"),
    ]

    operations = [
        WidenText(
            model_name="gallerycomment",
            name="body",
            field=models.CharField(blank=True, max_length=1000),
        ),
        WidenText(
            model_name="traineduma",
            name="note",
            field=models.CharField(blank=True, db_default="", default="", max_length=2000),
        ),
    ]
