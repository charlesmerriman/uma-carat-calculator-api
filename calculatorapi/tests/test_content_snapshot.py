"""The content snapshot: what it may carry, where it may load, and the console driver."""

import gzip
import json
import os
import tempfile
from io import StringIO
from unittest import mock

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError

from calculatorapi.content_snapshot import (
    CONTENT_MODELS,
    PRIVATE_MODELS,
    content_labels,
    content_models,
)
from calculatorapi.management.commands import pull_prod_content
from calculatorapi.models import (
    BannerTimeline, ChampionsMeeting, ClubRank, LeagueOfHeroes, Plan, PvpGuide,
)
from .base import CalculatorTestCase
from .factories import make_champions_meeting, make_league_of_heroes


def write_snapshot(folder, rows):
    # Gzipped, because that is the form pull_prod_content hands over.
    path = os.path.join(folder, "snapshot.json.gz")
    with gzip.open(path, "wt", encoding="utf-8") as snapshot:
        json.dump(rows, snapshot)
    return path


def dump(*labels):
    """dumpdata's rows for the given models, as parsed JSON."""
    out = StringIO()
    call_command("dumpdata", *labels, stdout=out)
    return json.loads(out.getvalue())


class ClassificationTests(CalculatorTestCase):
    def test_every_model_is_either_content_or_private(self):
        # The test that makes the include list safe to rely on: a new model
        # fails here until someone decides which side it is on.
        # Proxies are skipped: they have no table, so there is nothing of
        # theirs to snapshot.
        every = {
            model.__name__
            for model in apps.get_app_config("calculatorapi").get_models()
            if not model._meta.proxy  # pylint: disable=protected-access
        }
        self.assertEqual(set(CONTENT_MODELS) | set(PRIVATE_MODELS), every)
        self.assertEqual(set(CONTENT_MODELS) & set(PRIVATE_MODELS), set())

    def test_content_never_points_at_a_private_table(self):
        # A snapshot row with a foreign key to a table that is not in the
        # snapshot could not be loaded, and would say something about a person.
        content = set(content_models())
        for model in content:
            for field in model._meta.get_fields():
                if field.is_relation and field.concrete:
                    self.assertIn(
                        field.related_model, content,
                        f"{model.__name__}.{field.name} points outside the content list",
                    )


class LoadContentSnapshotTests(CalculatorTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def load(self, rows):
        """Run the command on these rows; returns what it printed."""
        out = StringIO()
        call_command("load_content_snapshot", write_snapshot(self.folder, rows), stdout=out)
        return out.getvalue()

    def test_refuses_a_database_that_is_not_sqlite(self):
        ClubRank.objects.create(name="Local", income_amount=1)
        path = write_snapshot(self.folder, [])
        with mock.patch("calculatorapi.content_snapshot.connection") as connection:
            connection.vendor = "postgresql"
            with self.assertRaisesMessage(CommandError, "not SQLite"):
                call_command("load_content_snapshot", path)
        self.assertTrue(ClubRank.objects.filter(name="Local").exists())

    def test_refuses_a_file_carrying_a_private_table(self):
        get_user_model().objects.create(username="someone")
        ClubRank.objects.create(name="Local", income_amount=1)
        rows = dump("calculatorapi.CustomUser")
        with self.assertRaisesMessage(CommandError, "calculatorapi.customuser"):
            self.load(rows)
        self.assertTrue(ClubRank.objects.filter(name="Local").exists())

    def test_replaces_content_rather_than_merging(self):
        ClubRank.objects.all().delete()
        ClubRank.objects.create(name="From production", income_amount=1)
        rows = dump("calculatorapi.ClubRank")
        ClubRank.objects.all().delete()
        ClubRank.objects.create(name="Local only", income_amount=2)

        self.load(rows)

        self.assertEqual(
            list(ClubRank.objects.values_list("name", flat=True)), ["From production"]
        )

    def test_a_banner_placed_against_another_reloads(self):
        """A relative offset is a self-reference with on_delete=PROTECT. The
        load clears with plain SQL and checks keys at the end, so a snapshot
        that replaces both banners loads, whichever row comes first."""
        reference = BannerTimeline.objects.create(name="Duramente")
        BannerTimeline.objects.create(name="Transcend", offset_relative_to=reference)
        rows = dump("calculatorapi.BannerTimeline")
        # The banner holding the rule first, so its reference is loaded after it.
        rows.sort(key=lambda row: row["fields"]["offset_relative_to"] is None)

        self.load(rows)

        placed = BannerTimeline.objects.get(name="Transcend")
        self.assertEqual(placed.offset_relative_to.name, "Duramente")

    def test_a_field_retired_from_the_model_still_loads(self):
        """Production runs the release before a field leaves the model, so its
        dump still names the field (PvpGuide.is_published, 0185). The load
        skips it rather than refusing the whole snapshot, and the column that
        stays behind fills from its database default."""
        guide = PvpGuide.objects.create(champions_meeting=make_champions_meeting(), visibility="public")
        rows = dump("calculatorapi.ChampionsMeeting", "calculatorapi.PvpGuide")
        for row in rows:
            if row["model"] == "calculatorapi.pvpguide":
                row["fields"]["is_published"] = True

        self.load(rows)

        self.assertEqual(PvpGuide.objects.get(pk=guide.pk).visibility, "public")

    def test_the_retired_stat_recommendations_load_and_are_named(self):
        """The same for the five *_recommendation columns on both race events
        (0186), with non-zero values so a skip can't pass by matching the
        default. The load says which fields it skipped, so a checkout behind
        production can't drop a value without a word."""
        cm = make_champions_meeting(name="CM Retired")
        loh = make_league_of_heroes(name="LoH Retired")
        rows = dump("calculatorapi.ChampionsMeeting", "calculatorapi.LeagueOfHeroes")
        for row in rows:
            for stat in ("speed", "stamina", "power", "guts", "wit"):
                row["fields"][f"{stat}_recommendation"] = 900

        printed = self.load(rows)

        self.assertEqual(ChampionsMeeting.objects.get(pk=cm.pk).name, "CM Retired")
        self.assertEqual(LeagueOfHeroes.objects.get(pk=loh.pk).name, "LoH Retired")
        self.assertIn("Skipped fields", printed)
        for name in ("calculatorapi.championsmeeting.speed_recommendation",
                     "calculatorapi.leagueofheroes.wit_recommendation"):
            self.assertIn(name, printed)

    def test_a_snapshot_matching_the_models_skips_nothing(self):
        make_champions_meeting()
        printed = self.load(dump("calculatorapi.ChampionsMeeting"))
        self.assertNotIn("Skipped fields", printed)

    def test_local_accounts_and_their_rows_survive(self):
        user = get_user_model().objects.create(username="local")
        plans_before = Plan.objects.filter(user=user).count()
        self.load([])
        self.assertTrue(get_user_model().objects.filter(pk=user.pk).exists())
        self.assertEqual(Plan.objects.filter(user=user).count(), plans_before)

    def test_a_local_row_left_dangling_rolls_the_whole_load_back(self):
        # The account's rank is content; a snapshot without it would leave the
        # account pointing at nothing.
        rank = ClubRank.objects.create(name="Local", income_amount=1)
        get_user_model().objects.create(username="ranked", club_rank=rank)

        with self.assertRaisesMessage(CommandError, "Nothing was loaded"):
            self.load([])

        self.assertTrue(ClubRank.objects.filter(pk=rank.pk).exists())


class ConsoleDriverTests(CalculatorTestCase):
    """`run_in_console` against a local shell standing in for the remote one."""

    def test_reports_the_exit_code_of_the_typed_line(self):
        sentinel = pull_prod_content.SENTINEL
        with mock.patch.object(pull_prod_content, "SHELL_QUIET_SECONDS", 0.5):
            # `echo ready` gives the driver the "printed, then quiet" it waits for.
            argv = ["sh", "-c", "echo ready; exec sh"]
            status, output = pull_prod_content.run_in_console(argv, f"echo hello; echo {sentinel}")
            self.assertEqual(status, 0)
            self.assertIn("hello", output)

            status, _ = pull_prod_content.run_in_console(argv, f"(exit 3); echo {sentinel}")
            self.assertEqual(status, 3)

    def test_the_remote_line_dumps_only_content_and_always_cleans_up(self):
        line = pull_prod_content.remote_command_line("snapshots/x.json.gz")
        dumped = line.split(" -o ", maxsplit=1)[0].split("dumpdata ", maxsplit=1)[1].split()
        self.assertEqual(dumped, content_labels())
        self.assertIn("'ACL': 'private'", line)
        self.assertIn(f"rm -f {pull_prod_content.REMOTE_FILE}", line)
        # A terminal in canonical mode drops input lines past 4096 bytes.
        self.assertLess(len(line), 4000)


class PullProdContentGuardTests(CalculatorTestCase):
    def test_refuses_before_contacting_production(self):
        with mock.patch("calculatorapi.content_snapshot.connection") as connection, \
                mock.patch.object(pull_prod_content, "run_in_console") as console:
            connection.vendor = "postgresql"
            with self.assertRaisesMessage(CommandError, "not SQLite"):
                call_command("pull_prod_content", app_id="x")
        console.assert_not_called()
