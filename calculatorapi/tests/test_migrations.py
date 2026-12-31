"""Migrations that change what is stored, or the shape of a live table, run for real.

Every other test starts on a finished, empty schema, so it can't see what a
migration does to rows that were there before it. These step the test database
back, put rows in it the way the old schema allowed, and migrate forward.

A class here is worth keeping until its release is live. Stepping back also
reverses every migration written since, so once one of those can't be
reversed, delete the class rather than work around it.
"""

from importlib import import_module

from django.db import IntegrityError, connection, transaction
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


class CmRankFinishTests(MigrationTestCase):
    """0205 and 0206: the ticket table reaches a constants row that is already
    there, and the nine finishes learn which Finals result they are."""

    migrate_from = "0204_retire_pvpguide_tools_public"
    NAMES = (
        "Champion", "Second", "Third", "Group B 1st", "Group B 2nd", "Group B 3rd",
        "Open League 1st", "Open League 2nd", "Open League 3rd", "None",
    )

    def _finishes(self, apps):
        return {
            rank.name: (rank.finals_league, rank.finals_group, rank.finals_place, rank.income_amount)
            for rank in apps.get_model(APP, "ChampionsMeetingRank").objects.all()
        }

    def test_the_nine_rows_are_filled_and_nothing_else_changes(self):
        before = MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps
        before.get_model(APP, "CalculationConstants").objects.create(pk=1, daily_base_carats=80)
        for order, name in enumerate(self.NAMES):
            before.get_model(APP, "ChampionsMeetingRank").objects.create(name=name, income_amount=order)

        apps = self.migrate("0206_cm_rank_finishes")

        self.assertEqual(self._finishes(apps), {
            "Champion": ("graded", "A", 1, 0), "Second": ("graded", "A", 2, 1), "Third": ("graded", "A", 3, 2),
            "Group B 1st": ("graded", "B", 1, 3), "Group B 2nd": ("graded", "B", 2, 4),
            "Group B 3rd": ("graded", "B", 3, 5),
            "Open League 1st": ("open", "A", 1, 6), "Open League 2nd": ("open", "A", 2, 7),
            "Open League 3rd": ("open", "A", 3, 8),
            "None": ("", "", None, 9),
        })
        constants = apps.get_model(APP, "CalculationConstants").objects.get()
        self.assertEqual(constants.daily_base_carats, 80)
        self.assertEqual(constants.cm_carats_graded_round2_a, [20, 30, 40, 50, 75, 150])
        self.assertEqual(constants.cm_finals_open_b_support_tickets, [1, 0, 0])

    def test_an_answer_already_there_and_a_shared_name_are_left_alone(self):
        ranks = self.migrate("0205_cm_ticket_carats").get_model(APP, "ChampionsMeetingRank").objects
        # An editor typed these in between; the fill keeps them.
        ranks.create(name="Champion", income_amount=1, finals_league="open", finals_group="B", finals_place=1)
        ranks.create(name="My own winner", income_amount=2, finals_league="graded", finals_group="A", finals_place=2)
        ranks.create(name="Second", income_amount=3)
        ranks.create(name="Third", income_amount=4)
        ranks.create(name="Third", income_amount=5)
        # The version live during the deploy inserts without the new columns.
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO calculatorapi_championsmeetingrank (name, income_amount, uma_ticket_amount,"
                " support_ticket_amount, ssr_shard_amount, sr_shard_amount, day_amounts, sort_order)"
                " VALUES ('Group B 1st', 6, 0, 0, 0, 0, '[]', 0)"
            )

        apps = self.migrate("0206_cm_rank_finishes")

        found = sorted(
            apps.get_model(APP, "ChampionsMeetingRank").objects.values_list(
                "income_amount", "finals_league", "finals_group", "finals_place"
            )
        )
        self.assertEqual(found, [
            (1, "open", "B", 1), (2, "graded", "A", 2), (3, "", "", None), (4, "", "", None), (5, "", "", None),
            (6, "graded", "B", 1),
        ])


class RunEventAnswersTests(MigrationTestCase):
    """0208: a final logged before it has none of the new answers, and the
    version live during the deploy still saves one without naming them."""

    migrate_from = "0207_pvp_team_parent"

    def test_old_rows_and_old_inserts(self):
        old = self.migrate("0207_pvp_team_parent")
        user = old.get_model(APP, "CustomUser").objects.create(username="trainer")
        meetings = old.get_model(APP, "ChampionsMeeting").objects
        meeting, later = (meetings.create(name=f"CM {n}", cm_number=n) for n in (1, 2))
        old.get_model(APP, "PvpRun").objects.create(
            user=user, champions_meeting=meeting, stage="final", finals_league="open", finals_group="A", placement=2,
        )

        runs = self.migrate("0208_pvp_run_event_answers").get_model(APP, "PvpRun").objects
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO calculatorapi_pvprun (user_id, champions_meeting_id, stage, finals_group, note, skipped,"
                " created_at, updated_at) VALUES (%s, %s, 'final', 'B', '', %s, %s, %s)",
                [user.pk, later.pk, False, "2026-12-26 00:00:00+00:00", "2026-12-26 00:00:00+00:00"],
            )

        self.assertEqual(
            sorted(runs.values_list("champions_meeting__cm_number", "finals_league", "finals_group", "placement",
                                    "round_two_group", "missed_finals")),
            [(1, "open", "A", 2, "", False), (2, "", "B", None, "", False)],
        )


class PlanlessRowsTests(MigrationTestCase):
    """0209 and 0210: rows without a plan join one, then a row can't be without."""

    migrate_from = "0208_pvp_run_event_answers"
    migrate_to = "0210_planned_banner_plan_required"

    def setUp(self):
        super().setUp()
        self.old = self.migrate(self.migrate_from)
        timeline = self.old.get_model(APP, "BannerTimeline").objects.create(name="Timeline")
        self.banner = self.old.get_model(APP, "BannerUma").objects.create(banner_timeline=timeline, name="Banner")

    def person(self, username, plans=(), rows=1):
        """An account with `plans` ((name, is_active), oldest first) and `rows` rows in none of them."""
        user = self.old.get_model(APP, "CustomUser").objects.create(username=username, password="!")
        for name, is_active in plans:
            self.old.get_model(APP, "Plan").objects.create(user=user, name=name, is_active=is_active)
        for pulls in range(rows):
            self.old.get_model(APP, "UserPlannedBanner").objects.create(
                user=user, banner_uma=self.banner, number_of_pulls=pulls,
            )
        return user.pk

    def test_rows_join_the_plan_the_site_would_have_picked(self):
        active = self.person("active", plans=(("First", False), ("Second", True)), rows=2)
        dormant = self.person("dormant", plans=(("Oldest", False), ("Newest", False)), rows=2)
        nothing = self.person("nothing", rows=3)
        also_nothing = self.person("also nothing")
        self.person("no rows", rows=0)

        new = self.migrate(self.migrate_to)

        plan, row = new.get_model(APP, "Plan"), new.get_model(APP, "UserPlannedBanner")
        placed = {
            username: (row.objects.filter(plan__user=pk).count(), plan.objects.get(user=pk, is_active=True).name)
            for username, pk in {
                "active": active, "dormant": dormant, "nothing": nothing, "also nothing": also_nothing,
            }.items()
        }
        self.assertEqual(placed, {
            "active": (2, "Second"),
            "dormant": (2, "Oldest"),
            "nothing": (3, "Main plan"),
            "also nothing": (1, "Main plan"),
        })
        # Nobody without rows gets a plan here, and nobody a second one.
        self.assertEqual(plan.objects.count(), 6)
        self.assertEqual(len(set(plan.objects.values_list("public_id", flat=True))), 6)

    def test_a_row_already_in_a_plan_stays_there(self):
        user = self.person("both", plans=(("Active", True), ("Spare", False)), rows=1)
        spare = self.old.get_model(APP, "Plan").objects.get(name="Spare")
        kept = self.old.get_model(APP, "UserPlannedBanner").objects.create(
            user_id=user, plan=spare, banner_uma=self.banner, number_of_pulls=9,
        )

        rows = self.migrate(self.migrate_to).get_model(APP, "UserPlannedBanner").objects

        self.assertEqual(rows.get(pk=kept.pk).plan_id, spare.pk)
        self.assertEqual(rows.filter(plan__name="Active").count(), 1)

    def test_a_row_without_a_plan_is_refused_afterwards_and_its_plan_link_stays(self):
        user = self.person("later", plans=(("Main plan", True),))
        self.migrate(self.migrate_to)

        def insert(plan_id):
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO calculatorapi_userplannedbanner (user_id, plan_id, banner_uma_id, number_of_pulls,"
                    " reserved_copies, note, excluded_from_projection, pulls_already_made)"
                    " VALUES (%s, %s, %s, 1, 0, '', false, 0)", [user, plan_id, self.banner.pk],
                )
        for plan_id in (None, 987654):
            with self.subTest(plan_id=plan_id), self.assertRaises(IntegrityError):
                insert(plan_id)


class RetirePlannedRowOwnerTests(MigrationTestCase):
    """0229: `user` leaves the rows' model while the version still running writes it.

    SQLite, like every test, so this covers what the columns and rows end up as.
    The Postgres half (locks, running against live saves) was measured by hand:
    docs/data-model.md, "Three releases".
    """

    migrate_from = "0228_retire_plan_spending"
    migrate_to = "0229_retire_planned_row_owner"
    TABLE = f"{APP}_userplannedbanner"

    def setUp(self):
        super().setUp()
        self.live = MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps
        self.user = self.live.get_model(APP, "CustomUser").objects.create(username="planner")
        self.plan = self.live.get_model(APP, "Plan").objects.create(user=self.user, name="Main plan", is_active=True)
        timeline = self.live.get_model(APP, "BannerTimeline").objects.create(name="Timeline")
        self.banner = self.live.get_model(APP, "BannerUma").objects.create(banner_timeline=timeline, name="Banner")
        self.old_row(1)

    def old_row(self, pulls):
        """A row saved by the live version, which names its owner."""
        return self.live.get_model(APP, "UserPlannedBanner").objects.create(
            user=self.user, plan=self.plan, banner_uma=self.banner, number_of_pulls=pulls)

    def new_row(self, apps, pulls):
        return apps.get_model(APP, "UserPlannedBanner").objects.create(
            plan_id=self.plan.pk, banner_uma_id=self.banner.pk, number_of_pulls=pulls)

    def owners(self):
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT number_of_pulls, user_id FROM {self.TABLE} ORDER BY number_of_pulls")
            return dict(cursor.fetchall())

    def links_on_owner(self):
        with connection.cursor() as cursor:
            found = connection.introspection.get_constraints(cursor, self.TABLE).values()
        return [link for link in found if link["columns"] == ["user_id"]]

    def test_both_versions_write_rows_and_read_each_others(self):
        apps = self.migrate(self.migrate_to)
        self.assertEqual(self.links_on_owner(), [])
        self.old_row(2)
        self.new_row(apps, 3)

        self.assertEqual(self.owners(), {1: self.user.pk, 2: self.user.pk, 3: None})
        for models in (self.live, apps):
            rows = models.get_model(APP, "UserPlannedBanner").objects.filter(plan__user_id=self.user.pk)
            self.assertEqual(sorted(row.number_of_pulls for row in rows), [1, 2, 3])

    def test_a_leftover_owner_does_not_hold_an_account(self):
        """The new models don't know the column, so nothing clears it when an account goes."""
        apps = self.migrate(self.migrate_to)
        other = apps.get_model(APP, "CustomUser").objects.create(username="gone")
        with connection.cursor() as cursor:
            cursor.execute(f"UPDATE {self.TABLE} SET user_id = %s", [other.pk])
        other.delete()
        connection.check_constraints()
        self.assertEqual(apps.get_model(APP, "UserPlannedBanner").objects.count(), 1)

    def test_going_back_fills_the_owners_in(self):
        self.new_row(self.migrate(self.migrate_to), 2)
        self.migrate(self.migrate_from)
        self.assertEqual(self.owners(), {1: self.user.pk, 2: self.user.pk})
        self.assertTrue(any(link["foreign_key"] for link in self.links_on_owner()))
        self.assertTrue(any(link["index"] for link in self.links_on_owner()))
        with self.assertRaises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"UPDATE {self.TABLE} SET user_id = NULL")

    def test_it_reverses_after_a_later_table_rebuild_lost_the_column(self):
        """What SQLite does the next time this table gains a field."""
        self.migrate(self.migrate_to)
        with connection.cursor() as cursor:
            cursor.execute(f"ALTER TABLE {self.TABLE} DROP COLUMN user_id")
        self.migrate(self.migrate_from)
        self.assertEqual(self.owners(), {1: self.user.pk})


class StoryEventHintBooksTests(MigrationTestCase):
    """0211 and 0212: the hint books an event keeps under the sheet's names reach
    their columns, and the figures the game's files correct are corrected."""

    migrate_from = "0210_planned_banner_plan_required"
    migrate_to = "0212_fill_story_event_hint_books"
    BOOKS = ("hint_book_amount", "hint_textbook_amount", "rare_hint_book_amount", "rare_hint_textbook_amount")

    @staticmethod
    def kept(book, textbook, rare_book, rare_textbook):
        """`other_rewards` as the sheet's import left it: no entry for a zero."""
        amounts = {"Monies": 57000, "Rare Gold": rare_textbook, "Gold": rare_book, "Rare Green": textbook,
                   "Green": book}
        return [{"label": label, "amount": amount} for label, amount in amounts.items() if amount]

    def stored(self, apps):
        return {row[0]: row[1:] for row in apps.get_model(APP, "StoryEvent").objects.values_list("name", *self.BOOKS)}

    def test_the_labels_reach_the_columns_and_the_files_corrections_win(self):
        events = MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps.get_model(
            APP, "StoryEvent").objects
        for name, kind, game_id, kept in (
            ("Story", "story", 1030, self.kept(10, 6, 2, 1)),
            ("Only one kind", "missions", None, self.kept(0, 0, 0, 3)),
            ("No books", "login_gift", None, [{"label": "Monies", "amount": 5}]),
            ("Nothing kept", "story", 1001, []),
            # The same figures, corrected on the row the files disagree with only.
            ("Skill test 8", "trainer_skill_test", 8001, self.kept(20, 10, 10, 4)),
            ("Skill test 9", "trainer_skill_test", 9001, self.kept(20, 10, 10, 4)),
            ("5th shop", "anniversary", 12017, self.kept(16, 8, 8, 2)),
            # The same game id under another kind is another event.
            ("Factor study 24", "agnes_tachyon", 1024, self.kept(20, 10, 12, 6)),
            ("Story 24", "story", 1024, self.kept(20, 10, 12, 6)),
            ("Already right", "anniversary", 12019, self.kept(48, 24, 24, 12)),
        ):
            events.create(name=name, kind=kind, game_id=game_id, other_rewards=kept)

        apps = self.migrate(self.migrate_to)

        expected = {
            "Story": (10, 6, 2, 1), "Only one kind": (0, 0, 0, 3), "No books": (0,) * 4, "Nothing kept": (0,) * 4,
            "Skill test 8": (20, 10, 10, 4), "Skill test 9": (20, 10, 10, 6), "5th shop": (48, 24, 24, 12),
            "Factor study 24": (30, 15, 18, 9), "Story 24": (20, 10, 12, 6), "Already right": (48, 24, 24, 12),
        }
        self.assertEqual(self.stored(apps), expected)
        story = apps.get_model(APP, "StoryEvent").objects.get(name="Story")
        self.assertEqual(story.other_rewards, self.kept(10, 6, 2, 1))

        # Again, with one row set by hand in between: nothing moves.
        apps.get_model(APP, "StoryEvent").objects.filter(name="Story").update(hint_book_amount=99)
        import_module(f"calculatorapi.migrations.{self.migrate_to}").fill(apps, None)
        self.assertEqual(self.stored(apps), {**expected, "Story": (99, 6, 2, 1)})

    def test_the_version_before_can_still_make_an_event(self):
        apps = self.migrate("0211_story_event_hint_books")
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO calculatorapi_storyevent (kind, name, working_name, jp_name, carat_amount,"
                " uma_ticket_amount, support_ticket_amount, ssr_shard_amount, sr_shard_amount, rewards_edited,"
                " payout_days, first_day_carats, later_days_at, start_hour, other_rewards, in_income, sheet_key,"
                " jp_link, global_link, extra_links, editor_notes)"
                " VALUES ('story', 'Old code', '', '', 0, 0, 0, 0, 0, false, 1, 0, 'start_time', 22, '[]', true, '',"
                " '', '', '[]', '')"
            )
        self.assertEqual(self.stored(apps), {"Old code": (0,) * 4})


class CareerAnswersTests(MigrationTestCase):
    """0220: the free TP a day reaches the row of constants that is already there."""

    migrate_from = "0217_fill_written_words"
    migrate_to = "0220_career_answers"

    def free_tp(self, apps):
        return apps.get_model(APP, "CalculationConstants").objects.get(pk=1).career_free_tp_per_day

    def test_the_first_deploy_ends_on_144(self):
        """The live site's row is older than 0218, so both run on it in one go."""
        MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps.get_model(
            APP, "CalculationConstants").objects.create(pk=1, misc_earnings_monthly=2700)

        apps = self.migrate(self.migrate_to)

        self.assertEqual(self.free_tp(apps), 144)
        self.assertEqual(apps.get_model(APP, "CalculationConstants").objects.get().misc_earnings_monthly, 2700)
        self.assertNotIn("misc_earnings_career_share_monthly", columns_of("calculatorapi_calculationconstants"))

    def test_a_number_an_editor_typed_stays(self):
        apps = self.migrate("0219_pull_record_draws")
        apps.get_model(APP, "CalculationConstants").objects.create(pk=1, career_free_tp_per_day=100)

        self.assertEqual(self.free_tp(self.migrate(self.migrate_to)), 100)

    def test_a_new_database_starts_on_144(self):
        apps = self.migrate(self.migrate_to)
        apps.get_model(APP, "CalculationConstants").objects.create(pk=1)
        self.assertEqual(self.free_tp(apps), 144)


class CareerPackTests(MigrationTestCase):
    """0221: the Reroll Pack's switch is on the user table, so the version still
    running while it is added has to keep making accounts."""

    migrate_from = "0220_career_answers"

    def test_an_account_made_without_the_column_does_not_buy_the_pack(self):
        old = MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps
        apps = self.migrate("0221_career_packs")
        # Its model doesn't know the column, so its INSERT leaves it out.
        old.get_model(APP, "CustomUser").objects.create(username="old-code")
        self.assertIs(apps.get_model(APP, "CustomUser").objects.get(username="old-code").reroll_pack, False)


class RerollsPerDayTests(MigrationTestCase):
    """0225: rerolls per career become rerolls a day, and three columns leave
    the models while the version still running uses them."""

    migrate_from = "0224_hint_book_sources"
    migrate_to = "0225_rerolls_per_day"
    USERS, PROFILES, CONSTANTS = (
        f"{APP}_{name}" for name in ("customuser", "incomeprofile", "calculationconstants"))

    def _old_models(self):
        return MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps

    def test_everyone_is_charged_for_as_many_rerolls_as_before(self):
        # (careers a day, rerolls per career): what the day was charged for.
        cases = {(8, 1): 8, (12, 3): 12, (12, 0): 0, (0, 1): 0, (0, 0): 0, (100, 1): 100}
        old = self._old_models()
        owner = old.get_model(APP, "CustomUser").objects.create(username="owner")
        for (careers, rerolls) in cases:
            stats = {"careers_per_day": careers, "rerolls_per_career": rerolls}
            old.get_model(APP, "CustomUser").objects.create(username=f"{careers}-{rerolls}", **stats)
            old.get_model(APP, "IncomeProfile").objects.create(user=owner, **stats)

        apps = self.migrate(self.migrate_to)

        want = sorted((careers, per_day) for (careers, _), per_day in cases.items())
        for name, rows in (("CustomUser", {"username__contains": "-"}), ("IncomeProfile", {})):
            with self.subTest(model=name):
                got = apps.get_model(APP, name).objects.filter(**rows).values_list("careers_per_day", "rerolls_per_day")
                self.assertEqual(sorted(got), want)

    def test_both_versions_write_every_table_afterwards(self):
        old, apps = self._old_models(), self.migrate(self.migrate_to)
        for models, username in ((old, "old-code"), (apps, "new-code")):
            with self.subTest(username=username):
                user = models.get_model(APP, "CustomUser").objects.create(username=username)
                models.get_model(APP, "IncomeProfile").objects.create(user=user)
                constants = models.get_model(APP, "CalculationConstants").objects
                constants.create(pk=1)
                constants.all().delete()
        # Each reads the other's row, at that version's own default.
        self.assertEqual(apps.get_model(APP, "CustomUser").objects.get(username="old-code").rerolls_per_day, 0)
        self.assertEqual(old.get_model(APP, "CustomUser").objects.get(username="new-code").rerolls_per_career, 0)
        apps.get_model(APP, "CalculationConstants").objects.create(pk=1)
        row = old.get_model(APP, "CalculationConstants").objects.get()
        self.assertEqual((row.career_max_rerolls, row.extra_reroll_carats), (1, 30))

    def test_it_reverses_after_a_later_table_rebuild_lost_the_columns(self):
        """What SQLite does the next time one of these tables gains a field."""
        self.migrate(self.migrate_to)
        retired = {self.USERS: {"rerolls_per_career"}, self.PROFILES: {"rerolls_per_career"},
                   self.CONSTANTS: {"extra_reroll_carats", "career_max_rerolls"}}
        with connection.cursor() as cursor:
            for table, names in retired.items():
                for name in names:
                    cursor.execute(f'ALTER TABLE "{table}" DROP COLUMN "{name}"')
        self.migrate(self.migrate_from)
        for table, names in retired.items():
            self.assertLessEqual(names, columns_of(table))
        self.assertNotIn("rerolls_per_day", columns_of(self.USERS))


class DropRetiredColumns2Tests(MigrationTestCase):
    """0227: the columns 0204 and 0225 retired go, and the live version's rows stay."""

    migrate_from = "0226_misc_earnings_help"
    migrate_to = "0227_drop_retired_columns_2"
    RETIRED = {
        f"{APP}_pvpguide": {"tools_public"},
        f"{APP}_customuser": {"rerolls_per_career"},
        f"{APP}_incomeprofile": {"rerolls_per_career"},
        f"{APP}_calculationconstants": {"extra_reroll_carats", "career_max_rerolls"},
    }

    def test_the_columns_go_and_the_version_before_still_writes(self):
        for table, retired in self.RETIRED.items():
            self.assertLessEqual(retired, columns_of(table))
        # The live version's models: they left the columns behind at 0204 and 0225.
        live = MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps
        before = live.get_model(APP, "CustomUser").objects.create(username="before", rerolls_per_day=8)

        self.migrate(self.migrate_to)

        for table, retired in self.RETIRED.items():
            self.assertFalse(retired & columns_of(table))
        self.assertEqual(live.get_model(APP, "CustomUser").objects.get(pk=before.pk).rerolls_per_day, 8)
        live.get_model(APP, "IncomeProfile").objects.create(user=before)
        live.get_model(APP, "CalculationConstants").objects.create(pk=1)

    def test_it_reverses(self):
        self.migrate(self.migrate_to)
        self.migrate(self.migrate_from)
        for table, retired in self.RETIRED.items():
            self.assertLessEqual(retired, columns_of(table))


class RetirePlanSpendingTests(MigrationTestCase):
    """0228: the old spending label leaves the model, its column stays for the
    version still running, and the rule that named it is rewritten without it."""

    migrate_from = "0227_drop_retired_columns_2"
    migrate_to = "0228_retire_plan_spending"
    TABLE = f"{APP}_gallerypost"
    RULE = "gallery_post_plan_matches_kind"

    def setUp(self):
        super().setUp()
        self.old = MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps
        self.author = self.old.get_model(APP, "CustomUser").objects.create(username="author").pk
        self.event = self.old.get_model(APP, "ChampionsMeeting").objects.create(name="Cup", cm_number=1).pk

    def _post(self, models, public_id, **fields):
        return models.get_model(APP, "GalleryPost").objects.create(
            public_id=public_id, author_id=self.author, **{"kind": "plan", **fields}
        )

    def _drop_column(self):
        with connection.cursor() as cursor:
            cursor.execute(f'ALTER TABLE "{self.TABLE}" DROP COLUMN "plan_spending"')

    def test_both_versions_read_and_write_posts_afterwards(self):
        self._post(self.old, "labelled", plan_spending="dolphin", plan_yearly_spend=120)

        new = self.migrate(self.migrate_to)

        old_posts, new_posts = (models.get_model(APP, "GalleryPost").objects for models in (self.old, new))
        self.assertEqual(old_posts.get(public_id="labelled").plan_spending, "dolphin")
        self.assertEqual(new_posts.get(public_id="labelled").plan_yearly_spend, 120)
        # The version before: a new post, an update, and a filter by label.
        self._post(self.old, "old-code", plan_spending="f2p")
        post = old_posts.get(public_id="labelled")
        post.plan_spending = "whale"
        post.save()
        self.assertEqual(old_posts.get(plan_spending="whale").pk, post.pk)
        # This version saves the same post and leaves its label alone.
        post = new_posts.get(public_id="labelled")
        post.caption = "Edited"
        post.save()
        self.assertEqual(old_posts.get(public_id="labelled").plan_spending, "whale")
        # Its new posts read as "not said" to the version before.
        self._post(new, "new-code")
        self.assertEqual(old_posts.get(public_id="new-code").plan_spending, "")

    def test_the_rule_still_keeps_plan_columns_off_a_team_post(self):
        new = self.migrate(self.migrate_to)
        for models in (self.old, new):
            for field, value in (("plan_sweat", "comp"), ("plan_strategies", "front"), ("plan_sticker", "advice"),
                                 ("plan_yearly_spend", 0)):
                with self.subTest(field=field):
                    with self.assertRaisesMessage(IntegrityError, self.RULE), transaction.atomic():
                        self._post(models, "team", kind="pvp_team", champions_meeting_id=self.event, **{field: value})
        self._post(self.old, "old-team", kind="pvp_team", champions_meeting_id=self.event)

    def test_dropping_the_column_next_leaves_the_rule(self):
        """Step 2 on this database: Postgres drops a rule that names the column with it."""
        new = self.migrate(self.migrate_to)
        self._drop_column()
        with self.assertRaisesMessage(IntegrityError, self.RULE), transaction.atomic():
            self._post(new, "team", kind="pvp_team", champions_meeting_id=self.event, plan_sweat="comp")
        # What a later table rebuild does on SQLite. Going back still works.
        self.migrate(self.migrate_from)
        self.assertIn("plan_spending", columns_of(self.TABLE))
        with self.assertRaisesMessage(IntegrityError, self.RULE), transaction.atomic():
            self._post(self.old, "team", kind="pvp_team", champions_meeting_id=self.event, plan_spending="f2p")


class DropRetiredColumns3Tests(MigrationTestCase):
    """0237: the columns 0228 and 0229 retired go, and the live version's rows stay.

    SQLite, like every test. That it never holds up a save on Postgres was
    measured by hand (docs/data-model.md, "Removing a column takes two releases").
    """

    migrate_from = "0236_stamp_banners"
    migrate_to = "0237_drop_retired_columns_3"
    RETIRED = {f"{APP}_gallerypost": "plan_spending", f"{APP}_userplannedbanner": "user_id"}

    def _written_by(self, models, name):
        """A plan row and a plan post, saved the way that version saves them."""
        user = models.get_model(APP, "CustomUser").objects.create(username=name)
        plan = models.get_model(APP, "Plan").objects.create(user=user, name="Main plan", is_active=True)
        timeline = models.get_model(APP, "BannerTimeline").objects.create(name=name)
        banner = models.get_model(APP, "BannerUma").objects.create(banner_timeline=timeline, name=name)
        models.get_model(APP, "UserPlannedBanner").objects.create(plan=plan, banner_uma=banner, number_of_pulls=7)
        models.get_model(APP, "GalleryPost").objects.create(public_id=name, author=user, kind="plan", caption=name)

    def test_the_columns_go_and_the_version_before_still_writes(self):
        for table, column in self.RETIRED.items():
            self.assertIn(column, columns_of(table))
        # The live version's models: they left both columns behind already.
        live = MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps
        self._written_by(live, "before")

        self.migrate(self.migrate_to)

        for table, column in self.RETIRED.items():
            self.assertNotIn(column, columns_of(table))
        self._written_by(live, "after")
        rows = live.get_model(APP, "UserPlannedBanner").objects.filter(number_of_pulls=7)
        self.assertEqual(sorted(row.plan.user.username for row in rows), ["after", "before"])
        self.assertEqual(live.get_model(APP, "GalleryPost").objects.get(public_id="before").caption, "before")

    def test_going_back_past_the_retiring_ones_finds_every_owner_again(self):
        live = MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps
        self._written_by(live, "kept")
        self.migrate(self.migrate_to)
        old = self.migrate("0228_retire_plan_spending")
        row = old.get_model(APP, "UserPlannedBanner").objects.get()
        self.assertEqual((row.user.username, row.user_id), ("kept", row.plan.user_id))
        self.assertIn("plan_spending", columns_of(f"{APP}_gallerypost"))


class RetireSharedPlansSwitchTests(MigrationTestCase):
    """0238: the switch leaves the accounts' model, its column stays for the version still running."""

    migrate_from = "0237_drop_retired_columns_3"
    migrate_to = "0238_retire_show_shared_plans_on_card"
    TABLE, COLUMN = f"{APP}_customuser", "show_shared_plans_on_card"

    def test_both_versions_make_and_save_accounts_afterwards(self):
        old = MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps
        old.get_model(APP, "CustomUser").objects.create(username="on", show_shared_plans_on_card=True)

        new = self.migrate(self.migrate_to)

        old_users, new_users = (models.get_model(APP, "CustomUser").objects for models in (old, new))
        # This version saves an account and leaves its answer alone, and signs one up without it.
        user = new_users.get(username="on")
        user.display_name = "Edited"
        user.save()
        new_users.create(username="new-code")
        old_users.create(username="old-code", show_shared_plans_on_card=True)
        self.assertEqual(
            dict(old_users.values_list("username", self.COLUMN)), {"on": True, "new-code": False, "old-code": True}
        )

    def test_it_reverses_after_a_later_table_rebuild_lost_the_column(self):
        """What SQLite does the next time this table gains a field."""
        self.migrate(self.migrate_to)
        with connection.cursor() as cursor:
            cursor.execute(f"ALTER TABLE {self.TABLE} DROP COLUMN {self.COLUMN}")
        self.migrate(self.migrate_from)
        self.assertIn(self.COLUMN, columns_of(self.TABLE))


class DropSharedPlansSwitchTests(MigrationTestCase):
    """0245: the column 0238 retired goes, and the live version's accounts stay."""

    migrate_from = "0244_changelog_notes"
    migrate_to = "0245_drop_retired_columns_4"
    TABLE, COLUMN = f"{APP}_customuser", "show_shared_plans_on_card"

    def test_the_column_goes_and_the_version_before_still_writes(self):
        live = MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps
        users = live.get_model(APP, "CustomUser").objects
        users.create(username="before", display_name="Kept")

        self.migrate(self.migrate_to)

        self.assertNotIn(self.COLUMN, columns_of(self.TABLE))
        self.assertEqual(users.get(username="before").display_name, "Kept")
        users.create(username="after")

    def test_it_reverses(self):
        self.migrate(self.migrate_to)
        self.migrate(self.migrate_from)
        self.assertIn(self.COLUMN, columns_of(self.TABLE))


class WinnerNotSaidTests(MigrationTestCase):
    """0246: a race can be won with nobody named, and the results from before stay."""

    migrate_from = "0245_drop_retired_columns_4"
    migrate_to = "0246_pvp_run_winner_not_said"

    def test_old_results_stay_and_the_new_value_is_taken(self):
        old = MigrationExecutor(connection).loader.project_state([(APP, self.migrate_from)]).apps
        user = old.get_model(APP, "CustomUser").objects.create(username="player")
        meeting = old.get_model(APP, "ChampionsMeeting").objects.create(name="Libra Cup", cm_number=21)
        run = old.get_model(APP, "PvpRun").objects.create(
            user=user, champions_meeting=meeting, stage="day", day=1, ticket=1,
        )
        races = old.get_model(APP, "PvpRunRace").objects
        races.create(run=run, race=1, winner=2)
        races.create(run=run, race=2, winner=None)
        with self.assertRaises(IntegrityError), transaction.atomic():
            races.create(run=run, race=3, winner=9)

        races = self.migrate(self.migrate_to).get_model(APP, "PvpRunRace").objects

        races.create(run_id=run.pk, race=3, winner=9)
        self.assertEqual(list(races.order_by("race").values_list("winner", flat=True)), [2, None, 9])
        with self.assertRaises(IntegrityError), transaction.atomic():
            races.create(run_id=run.pk, race=4, winner=3)
        # Going back is only possible with none of them left.
        races.filter(winner=9).delete()
