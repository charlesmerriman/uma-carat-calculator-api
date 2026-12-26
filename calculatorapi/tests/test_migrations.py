"""Migrations that change what is stored, or the shape of a live table, run for real.

Every other test starts on a finished, empty schema, so it can't see what a
migration does to rows that were there before it. These step the test database
back, put rows in it the way the old schema allowed, and migrate forward.

A class here is worth keeping until its release is live. Stepping back also
reverses every migration written since, so once one of those can't be
reversed, delete the class rather than work around it.
"""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

APP = "calculatorapi"


def columns_of(table):
    with connection.cursor() as cursor:
        return {column.name for column in connection.introspection.get_table_description(cursor, table)}


class MigrationTestCase(TransactionTestCase):
    """Starts on `migrate_from`; `migrate(name)` moves on. Always ends on the newest schema.

    A TransactionTestCase because a schema change can't run inside the
    transaction TestCase wraps a test in. Django runs these after every
    TestCase, so the tables they empty are not missed by anyone.
    """

    migrate_from = None

    def setUp(self):
        self.addCleanup(self._migrate_to_newest)
        self.migrate(self.migrate_from)

    def migrate(self, name):
        """Move the database to migration `name`. Returns the models as they were there."""
        executor = MigrationExecutor(connection)
        executor.migrate([(APP, name)])
        # A fresh executor: the one above still holds the graph as it was applied before.
        return MigrationExecutor(connection).loader.project_state([(APP, name)]).apps

    @staticmethod
    def _migrate_to_newest():
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())


class DropRetiredColumnsTests(MigrationTestCase):
    """0202 and the helper every column drop uses (migrations/_retired_columns.py)."""

    migrate_from = "0201_pull_record"
    STATS = {f"{stat}_recommendation" for stat in ("speed", "stamina", "power", "guts", "wit")}
    RETIRED = {
        "calculatorapi_patreonsupporter": {"is_public"},
        "calculatorapi_pvpguide": {"is_published"},
        "calculatorapi_championsmeeting": STATS,
        "calculatorapi_leagueofheroes": STATS,
    }

    def test_the_columns_come_back_and_go_and_the_rows_stay(self):
        for table, retired in self.RETIRED.items():
            self.assertLessEqual(retired, columns_of(table))
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO calculatorapi_patreonsupporter"
                " (display_name, is_active, email, patreon_user_id) VALUES ('Kept', true, '', '')"
            )
            # Written without the column, as the live version writes: its default fills in.
            cursor.execute("SELECT is_public FROM calculatorapi_patreonsupporter")
            self.assertFalse(cursor.fetchone()[0])

        apps = self.migrate("0202_drop_retired_columns")

        for table, retired in self.RETIRED.items():
            self.assertFalse(retired & columns_of(table))
        self.assertEqual(apps.get_model(APP, "PatreonSupporter").objects.get().display_name, "Kept")

    def test_a_column_already_gone_is_skipped(self):
        """SQLite loses an unknown column whenever Django rebuilds its table."""
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE calculatorapi_pvpguide DROP COLUMN is_published")

        self.migrate("0202_drop_retired_columns")

        self.assertNotIn("is_published", columns_of("calculatorapi_pvpguide"))


class RetireToolsPublicTests(MigrationTestCase):
    """0204: the switch leaves the model, its column stays, and its rule goes."""

    migrate_from = "0202_drop_retired_columns"

    def test_a_guide_ticked_before_it_can_leave_public(self):
        old = self.migrate("0202_drop_retired_columns")
        meeting = old.get_model(APP, "ChampionsMeeting").objects.create(name="CM", cm_number=1)
        guide = old.get_model(APP, "PvpGuide").objects.create(
            champions_meeting=meeting, visibility="public", tools_public=True,
        )

        guides = self.migrate("0204_retire_pvpguide_tools_public").get_model(APP, "PvpGuide").objects

        # What pvp_guide_editing.set_visibility writes. The rule would refuse it.
        guides.filter(pk=guide.pk).update(visibility="supporters")
        self.assertEqual(guides.get().visibility, "supporters")

    def test_a_guide_made_without_the_column_gets_its_default(self):
        """The new code never names the column; the version before it reads it."""
        new = self.migrate("0204_retire_pvpguide_tools_public")
        meeting = new.get_model(APP, "ChampionsMeeting").objects.create(name="CM", cm_number=1)
        new.get_model(APP, "PvpGuide").objects.create(champions_meeting=meeting)

        with connection.cursor() as cursor:
            cursor.execute("SELECT tools_public FROM calculatorapi_pvpguide")
            self.assertIs(bool(cursor.fetchone()[0]), False)
