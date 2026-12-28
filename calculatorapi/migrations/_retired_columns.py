"""Dropping a column that Django has already forgotten.

A column leaves this database in two releases (docs/data-model.md, "Removing a
column takes two releases"). The first takes the field out of the model and
leaves the column, with a database default, for the version still running. The
second drops the column. By then Django's own records no longer hold the field,
so `migrations.RemoveField` cannot name it, and the drop is written here as SQL.

Not a migration itself: Django skips any file here whose name starts with `_`.
"""

from django.db import migrations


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

    GIVE THE MIGRATION `atomic = False` WHEN IT NAMES MORE THAN ONE TABLE. Each
    ALTER locks out every reader of its table until the transaction ends. In one
    transaction the locks pile up, and a page reading two of the tables in the
    other order deadlocks with the deploy.
    """

    def forwards(_apps, schema_editor):
        quote = schema_editor.quote_name
        present = _columns_in(schema_editor, table)
        for name in columns:
            if name in present:
                schema_editor.execute(f"ALTER TABLE {quote(table)} DROP COLUMN {quote(name)}")

    def backwards(_apps, schema_editor):
        _add_missing(schema_editor, table, columns)

    return migrations.RunPython(forwards, backwards)
