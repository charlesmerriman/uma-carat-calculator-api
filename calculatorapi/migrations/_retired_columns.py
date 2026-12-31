"""Dropping a column that Django has already forgotten.

A column leaves this database in two releases (docs/data-model.md, "Removing a
column takes two releases"). The first takes the field out of the model and
leaves the column, with a database default, for the version still running. The
second drops the column. By then Django's own records no longer hold the field,
so `migrations.RemoveField` cannot name it, and the drop is written here as SQL.

Not a migration itself: Django skips any file here whose name starts with `_`.
"""

import time

from django.db import OperationalError, migrations, transaction

# `0229` measured these on a table this busy. Two waits of LOCK_WAIT fit well
# inside Postgres's one-second deadlock_timeout, and it is the longest a request
# can be held up by an attempt that comes to nothing.
LOCK_WAIT = "200ms"
ATTEMPTS = 40
PAUSE_SECONDS = 0.3
# For the lock no request ever waits behind, so there is no hurry. Over a second,
# or the automatic vacuum never steps aside.
PATIENT_WAIT = "15s"

# Postgres's codes for "lock_timeout ran out" and "deadlock detected".
_GAVE_WAY = ("55P03", "40P01")


def with_table_to_itself(schema_editor, table, change):
    """Run `change()`, an instant ALTER of `table`, without a queue behind it.

    An ALTER needs the table to itself. A plain one waits its turn, and every
    request that arrives meanwhile waits behind it: one slow read of the table is
    enough to stop the site for as long as it lasts. So on Postgres this asks for
    the table for LOCK_WAIT, lets go, and asks again. If a read outlasts all
    ATTEMPTS (about 20 seconds), the migration fails having changed nothing, the
    version before goes on answering, and the next deploy tries again.

    First it takes the lock vacuum takes, which no read or save waits for. The
    automatic vacuum steps aside only for somebody who has waited a full second,
    and no attempt here waits that long.
    """
    if schema_editor.connection.vendor != "postgresql":
        change()
        return
    name, alias = schema_editor.quote_name(table), schema_editor.connection.alias
    with transaction.atomic(using=alias):
        schema_editor.execute(f"SET LOCAL lock_timeout = '{PATIENT_WAIT}'")
        schema_editor.execute(f"LOCK TABLE {name} IN SHARE UPDATE EXCLUSIVE MODE")
        for attempt in range(1, ATTEMPTS + 1):
            try:
                # A savepoint: failing gives back what this attempt got, and
                # keeps the lock above.
                with transaction.atomic(using=alias):
                    schema_editor.execute(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'")
                    schema_editor.execute(f"LOCK TABLE {name} IN ACCESS EXCLUSIVE MODE")
                    change()
                return
            except OperationalError as error:
                if getattr(error.__cause__, "pgcode", None) not in _GAVE_WAY or attempt == ATTEMPTS:
                    raise
            time.sleep(PAUSE_SECONDS)


class AlterGivingWay(migrations.AlterField):
    """An AlterField through with_table_to_itself, for the instant kind on a busy
    table: giving a column its database default, the first step of retiring it.
    Never for a foreign key, which locks a second table (`0229`)."""

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        # Django's database_backwards calls this too, so going back gives way as well.
        table = to_state.apps.get_model(app_label, self.model_name)._meta.db_table
        change = super().database_forwards
        with_table_to_itself(
            schema_editor, table, lambda: change(app_label, schema_editor, from_state, to_state)
        )


class GivingWay(migrations.SeparateDatabaseAndState):
    """Ordinary operations on one busy table, run together through
    with_table_to_itself: a check swapped for a wider one, for example, in one
    go so the table is never without it. Only for what is over in a blink: a
    new check reads every row while nobody else can. `0246` was tried on 328,000
    rows with saves running: none waited over 0.12 seconds."""

    def __init__(self, table, operations):
        super().__init__(database_operations=operations, state_operations=operations)
        self.table = table

    def deconstruct(self):
        return self.__class__.__name__, [self.table, self.database_operations], {}

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        change = super().database_forwards
        with_table_to_itself(
            schema_editor, self.table, lambda: change(app_label, schema_editor, from_state, to_state)
        )

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        change = super().database_backwards
        with_table_to_itself(
            schema_editor, self.table, lambda: change(app_label, schema_editor, from_state, to_state)
        )


def _columns_in(schema_editor, table):
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        return {column.name for column in connection.introspection.get_table_description(cursor, table)}


def _add_missing(schema_editor, table, columns):
    quote = schema_editor.quote_name
    present = _columns_in(schema_editor, table)
    for name, definition in columns.items():
        if name not in present:
            schema_editor.execute(f"ALTER TABLE {quote(table)} ADD COLUMN {quote(name)} {definition}")


def put_back_columns(table, columns):
    """The last operation of a migration that retires `columns` (step 1), for a
    busy table: nothing going forward, and going back it adds the ones missing.

    SQLite again: once the model has forgotten a column, the next field added to
    that table loses it. Reversing the retiring migration then fails, because
    Django expects the column it never dropped. The migration tests step back
    past every newer migration, so they would all fail with it.
    """
    return migrations.RunPython(
        migrations.RunPython.noop,
        lambda _apps, schema_editor: _add_missing(schema_editor, table, columns),
    )


def drop_columns(table, columns):
    """An operation that drops `columns` from `table`.

    `columns` maps each name to the SQL that puts it back when the migration is
    reversed: its type and default, e.g. "boolean NOT NULL DEFAULT false". The
    shape comes back, never the values.

    A column already in the state asked for is skipped, both ways. SQLite needs
    that: Django rebuilds a whole table there for most changes and leaves out
    any column it does not know, so on a developer's machine the column may be
    gone before this runs. (`DROP COLUMN IF EXISTS` would do on Postgres, but is
    a syntax error on SQLite.) It also makes a half-finished run safe to repeat.

    The drop itself reads no rows, and with_table_to_itself keeps it from holding
    up the site while it waits for the table.

    GIVE THE MIGRATION `atomic = False` WHEN IT NAMES MORE THAN ONE TABLE. Each
    ALTER locks out every reader of its table until the transaction ends. In one
    transaction the locks pile up, and a page reading two of the tables in the
    other order deadlocks with the deploy.
    """

    def forwards(_apps, schema_editor):
        quote = schema_editor.quote_name
        present = _columns_in(schema_editor, table)
        going = [name for name in columns if name in present]
        if not going:
            return

        def drop():
            # A column at a time: SQLite takes no more in one statement.
            for name in going:
                schema_editor.execute(f"ALTER TABLE {quote(table)} DROP COLUMN {quote(name)}")

        with_table_to_itself(schema_editor, table, drop)

    def backwards(_apps, schema_editor):
        _add_missing(schema_editor, table, columns)

    return migrations.RunPython(forwards, backwards)
