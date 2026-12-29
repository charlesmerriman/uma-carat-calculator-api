"""Retire `UserPlannedBanner.user`, release 2 of 3: out of the model, column kept.

A row belongs to its plan, and the plan to a person. The version live before
this one (v3.2) already finds every row by `plan` and only still WRITES `user`
(`0210`'s release), so it runs the same on either side of this: during the
deploy, and if the deploy is rolled back. It fills an empty owner by itself the
next time it saves the row. Release 3 drops the column with
`_retired_columns.drop_columns`.

THREE THINGS CHANGE ON `user_id`, and the values stay.

- It may be empty, because the new code's INSERT no longer names it.
- Its foreign key goes. Django deletes an account's rows through what the models
  say, and they no longer say this one exists. A leftover row that names a
  deleted account would make Postgres refuse the deletion.
- Its index goes: nothing looks a row up by owner any more.

NOT DJANGO'S OWN ALTER ON POSTGRES, for the reason `0210` gives. Dropping a
foreign key locks BOTH tables, and here the second is the accounts' table, which
every signed-in request reads. A save may already hold one of the two and want
the other. No order of ours is safe, because saves take them both ways round: one
that changes stats writes the account and then its rows, one that adds a row
writes the row and has its owner checked at the end. So this migration is the
side that gives way:

1. It takes the lock vacuum takes, on both tables, and keeps it. No read or save
   waits for that lock. It is here for the automatic vacuum, which can run for
   minutes on a table this busy: it steps aside only for somebody who has waited
   a full second, and step 2 never waits that long.
2. It asks for both tables outright and gives up after LOCK_WAIT. Postgres looks
   for a deadlock only once somebody has waited a second, so by then this has let
   go and no save is ever the one killed. After a pause it asks again, up to
   ATTEMPTS times. With both locks held, the change itself is one statement that
   reads no rows.
3. The index goes with DROP INDEX CONCURRENTLY, which waits for the saves that
   are running instead of making them wait. It can't run in a transaction, which
   is why the migration is not atomic.

If the attempts run out, the migration fails, the deploy stops and the version
before goes on answering. Every step looks first and skips what is already done,
so the next deploy carries on from there.

GOING BACK is by hand, never part of a deploy or a rollback (neither needs it),
and only with the version before this one running: a row the new code adds between
the refill and the NOT NULL would have no owner. It fills in the owners written
as empty since, from their plans, then puts the rest back with Django's own ALTER.
"""

import time

import django.db.models.deletion
from django.conf import settings
from django.db import OperationalError, migrations, models, transaction

from ._retired_columns import put_back_columns

ROWS = "calculatorapi_userplannedbanner"
PLANS = "calculatorapi_plan"

# Two waits of this fit well inside Postgres's one-second deadlock_timeout. It is
# also the longest a request can be held up by an attempt that comes to nothing.
LOCK_WAIT = "200ms"
ATTEMPTS = 40
PAUSE_SECONDS = 0.3
# For the two locks no request ever waits behind, so there is no hurry. It has to
# be over a second, or the automatic vacuum never steps aside.
PATIENT_WAIT = "15s"

# Postgres's codes for "lock_timeout ran out" and "deadlock detected".
LOCK_NOT_AVAILABLE, DEADLOCK_DETECTED = "55P03", "40P01"


def _names_on_owner(schema_editor, kind):
    """The names of the foreign keys, or the indexes, on `user_id` alone."""
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, ROWS)
    return [name for name, found in constraints.items() if found[kind] and found["columns"] == ["user_id"]]


def _drop_link(schema_editor, accounts):
    """Steps 1 and 2 above: let the owner be empty, and drop its foreign key."""
    quote, alias = schema_editor.quote_name, schema_editor.connection.alias
    links = _names_on_owner(schema_editor, "foreign_key")
    if not links:
        # The two changes are one statement, so neither is left to do.
        return
    drops = "".join(f", DROP CONSTRAINT {quote(name)}" for name in links)
    tables = f"{quote(accounts)}, {quote(ROWS)}"
    with transaction.atomic(using=alias):
        schema_editor.execute(f"SET LOCAL lock_timeout = '{PATIENT_WAIT}'")
        schema_editor.execute(f"LOCK TABLE {tables} IN SHARE UPDATE EXCLUSIVE MODE")
        for attempt in range(1, ATTEMPTS + 1):
            try:
                # The inner atomic is a savepoint: failing gives back the locks
                # this attempt got, and keeps the one above.
                with transaction.atomic(using=alias):
                    schema_editor.execute(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'")
                    schema_editor.execute(f"LOCK TABLE {tables} IN ACCESS EXCLUSIVE MODE")
                    schema_editor.execute(
                        f"ALTER TABLE {quote(ROWS)} ALTER COLUMN {quote('user_id')} DROP NOT NULL{drops}"
                    )
                return
            except OperationalError as error:
                code = getattr(error.__cause__, "pgcode", None)
                if code not in (LOCK_NOT_AVAILABLE, DEADLOCK_DETECTED) or attempt == ATTEMPTS:
                    raise
            time.sleep(PAUSE_SECONDS)


def _drop_index(schema_editor):
    """Step 3. A run that was cut short leaves the index marked invalid, still
    under its name, so the next one finds it and finishes the job."""
    quote = schema_editor.quote_name
    names = _names_on_owner(schema_editor, "index")
    if not names:
        return
    # SET LOCAL needs a transaction and this statement refuses one.
    schema_editor.execute(f"SET lock_timeout = '{PATIENT_WAIT}'")
    try:
        for name in names:
            schema_editor.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {quote(name)}")
    finally:
        schema_editor.execute("RESET lock_timeout")


class RetireOwner(migrations.AlterField):
    """An AlterField that on Postgres goes forward as the docstring above says.
    On SQLite, and going back, it is Django's own."""

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == "postgresql":
            accounts = to_state.apps.get_model(settings.AUTH_USER_MODEL)._meta.db_table
            _drop_link(schema_editor, accounts)
            _drop_index(schema_editor)
        else:
            super().database_forwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        # AlterField's own version of this calls self.database_forwards, which is
        # the method above: on Postgres it would find nothing to drop, change
        # nothing, and still be recorded as reversed.
        super().database_forwards(app_label, schema_editor, from_state, to_state)


def refill_owners(_apps, schema_editor):
    """Only the rows saved without one, so a handful and not the whole table.
    SQL because the models on this side of the migration have no `user`."""
    rows, plans = schema_editor.quote_name(ROWS), schema_editor.quote_name(PLANS)
    schema_editor.execute(
        f"UPDATE {rows} SET user_id = (SELECT {plans}.user_id FROM {plans} WHERE {plans}.id = {rows}.plan_id)"
        " WHERE user_id IS NULL"
    )


class Migration(migrations.Migration):

    atomic = False

    dependencies = [
        ("calculatorapi", "0228_retire_plan_spending"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                RetireOwner(
                    model_name="userplannedbanner",
                    name="user",
                    field=models.ForeignKey(
                        db_constraint=False,
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            state_operations=[
                migrations.RemoveField(model_name="userplannedbanner", name="user"),
            ],
        ),
        # Both do nothing going forward. Going back they run first, the column
        # and then its values, before Django makes it required again.
        migrations.RunPython(migrations.RunPython.noop, refill_owners),
        put_back_columns(ROWS, {"user_id": "bigint NULL"}),
    ]
