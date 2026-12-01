"""The Carat Data Sheet import (calculatorapi/event_sheet.py,
notes/carat-data-sheet-plan.md PR 3): each column layout, re-runs, site edits
kept, story events filled and never added, anniversary pairing, Legend Races,
and the command's fingerprint and SQLite guards. The CSV fixtures are copied
from the sheet's own rows, one line each."""
# pylint: disable=line-too-long

from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError

from calculatorapi import event_sheet
from calculatorapi.models import AdminChange, EventKind, LegendRaceEntry, StoryEvent, Uma

from .base import CalculatorTestCase
from .factories import _dt
from .test_story_events import _event

LOGIN = """Name,Notes,JP Link,Global Link,Predicted Start Date,Day 2,Day 1,Day 2,Predicted End Date,Start Date,End Date,Start Date,End Date,Total Carats,First Day,Throughout,Length,Per Day
Half Anniversary Gift,Pairs with the missions,https://example.com/jp,,2025-11-03 22:00:00,11-03,3300,300,2025-12-10 21:59:59,2021-08-24,2021-08-25,2025-11-03,2025-12-10,6000,3000,3000,10,300
Golshi Week,,,,2026-12-20 15:00:00,12-20,564,564,2027-01-04 21:59:59,2023-04-28,2023-05-18,,,5640,0,5640,10,564
Weekly Gift,,,,2027-01-04 22:00:00,,150,,2027-01-04 21:59:59,2023-05-20,2023-05-20,,,150,150,0,1,0
Weekly Gift,,,,2027-01-04 22:00:00,,150,,2027-01-04 21:59:59,2023-05-20,2023-05-20,,,150,150,0,1,0
"""

STORY = """Name,Banner Timeline,Notes,JP Link,Global Link,Start Date,End Date,Redeption Date,Carats Calced,Start Date,End Date,Redeption Date,Start Date,End Date,Redeption Date,Award Schedule,Length,Carats,Uma Ticket,Support Ticket,SSR Shards,SR Shards,Gold
Leap into a New World!,Mr. C.B. + Twin Turbo,,,https://umapyoi.net/en/news/9,2026-12-08 22:00:00,2026-12-22 21:59:59,,2220,2023-02-24,2023-03-10,2023-03-13,,,,Throughout,4,2220,2,2,3,3,50000
,,,,,2029-08-09 22:00:00,2029-08-20 21:59:59,,2910,2026-11-30,2026-12-11,2026-12-14,,,,Throughout,4,2910,2,2,3,3,0
Not On The Site,,,,,2030-01-01 22:00:00,,,0,2027-01-01,2027-01-14,,,,,Throughout,4,1000,0,0,0,0,0
"""

MISSIONS = """Name,Notes,JP Link,Global Link,Predicted Start Date,Predicted End Date,Carats Calced,Start Date,End Date,Start Date,End Date,Award Schedule,Length,Carats,Uma Ticket,Support Ticket,SSR Shards,SR Shards
4th Anniversary Celebration Missions Part 2,,https://example.com/a,,2028-04-20 22:00:00,2028-05-26 21:59:59,0,2025-02-24,2025-03-31,,,Throughout,5,500,1,1,1,1
G1 Celebration Missions (February Stakes),,,,2026-11-24 22:00:00,2026-12-01 21:59:59,0,2023-02-13,2023-02-20,2026-11-24,2026-12-01,First Day,1,150,0,0,0,0
"""

MASTERS = """Name,Notes,JP Link,Global Link,Predicted Start Date,Predicted End Date,Carats Calced,Start Date,End Date,Start Date,End Date,Award Schedule,Length,Carats,Tickets,SSR Shards,SR Shards
Masters Challenge,,,,2027-06-27 22:00:00,2027-09-19 21:59:59,2700,2023-12-28,2024-03-21,,,Throughout,6,2700,2,3,3
,,,,,,,,,,,Throughout,4,1200,0,0,0
"""

LEGEND = """Name,Character ID,Notes,JP Link,Global Link,Predicted Start Date,Predicted End Date,Carats Calced,Start Date,End Date,Start Date,End Date,Award Schedule,Length,Carats,SSR Shards,SR Shards,Bond Rosette Ribbon
16th Legend Race: Arima Kinen,,,,https://example.com/g,2026-10-19 22:00:00,2026-10-25 14:59:59,,2022-12-20,2022-12-26,2026-10-19,2026-10-25,,,,,,
Mejiro Palmer,106401,,,,2026-10-19 22:00:00,2026-10-22 14:59:59,0,2022-12-20,2022-12-23,2026-10-19,2026-10-22,First Day,1,250,0,1,2
Daiwa Scarlet,100901,,,,2026-10-22 15:00:00,2026-10-25 14:59:59,0,2022-12-23,2022-12-26,2026-10-22,2026-10-25,First Day,1,250,1,1,0
17th Legend Race: Somewhere,,,,,2027-01-01 22:00:00,,,2023-03-01,2023-03-07,,,,,,,,
Nobody Here,999901,,,,2027-01-01 22:00:00,,0,2023-03-01,2023-03-04,,,First Day,1,250,0,0,0
"""


def _run(tab, text):
    plan = event_sheet.plan_tab(event_sheet.TABS[tab], text)
    event_sheet.apply_plan(plan)
    return plan


class LoginGiftTests(CalculatorTestCase):

    def test_a_login_gift_is_a_first_day_lump_and_equal_daily_shares(self):
        plan = _run("Login Gifts", LOGIN)
        self.assertEqual(len(plan.created), 4)
        gift = StoryEvent.objects.get(working_name="Half Anniversary Gift")
        self.assertEqual((gift.kind, gift.carat_amount, gift.first_day_carats, gift.payout_days),
                         ("login_gift", 6000, 3000, 10))
        self.assertEqual(gift.later_days_at, "reset")
        self.assertEqual((gift.global_start_at, gift.global_end_at),
                         (_dt(2025, 11, 3, 22), _dt(2025, 12, 10, 21, 59, 59)))
        # JP dates are stored as the banner calendar stores a day.
        self.assertEqual((gift.jp_start_at, gift.jp_end_at), (_dt(2021, 8, 24, 22), _dt(2021, 8, 25, 21, 59, 59)))
        self.assertEqual((gift.jp_link, gift.editor_notes, gift.in_income), ("https://example.com/jp", "Pairs with the missions", True))
        self.assertTrue(gift.rewards_edited)
        kind = EventKind.objects.get(slug="login_gift")
        self.assertEqual((kind.name, kind.date_source), ("Login gift", "own"))

    def test_a_predicted_start_at_the_reset_keeps_that_hour(self):
        _run("Login Gifts", LOGIN)
        self.assertEqual(StoryEvent.objects.get(working_name="Golshi Week").start_hour, 15)

    def test_a_true_repeat_stays_two_rows(self):
        _run("Login Gifts", LOGIN)
        keys = sorted(StoryEvent.objects.filter(working_name="Weekly Gift").values_list("sheet_key", flat=True))
        self.assertEqual(keys, ["Login Gifts|2023-05-20|Weekly Gift", "Login Gifts|2023-05-20|Weekly Gift|2"])

    def test_a_second_run_changes_nothing_and_a_site_edit_is_kept(self):
        _run("Login Gifts", LOGIN)
        gift = StoryEvent.objects.get(working_name="Half Anniversary Gift")
        gift.carat_amount, gift.editor_notes = 6300, "Checked in game"
        gift.save()
        plan = _run("Login Gifts", LOGIN)
        self.assertEqual((len(plan.created), len(plan.filled), plan.unchanged), (0, 0, 4))
        self.assertTrue(any("6300 here, 6000 in the sheet" in line for line in plan.differences))
        gift.refresh_from_db()
        self.assertEqual((gift.carat_amount, gift.editor_notes), (6300, "Checked in game"))

    def test_every_write_leaves_a_trail_row(self):
        _run("Login Gifts", LOGIN)
        rows = AdminChange.objects.filter(source="import")
        self.assertEqual(rows.count(), 4)
        self.assertEqual(set(rows.values_list("action", flat=True)), {"add"})


class StoryEventSheetTests(CalculatorTestCase):

    def setUp(self):
        # As the game files have them: the real JP instant, 12:00 JST.
        self.leap = _event(game_id=1023, name="Leap into a New World!", jp_start_at=_dt(2023, 2, 24, 3),
                           carat_amount=0)
        self.unnamed = _event(game_id=1058, jp_start_at=_dt(2026, 11, 30, 3), carat_amount=2460,
                              rewards_edited=True)

    def test_story_events_are_filled_by_jp_day_and_never_added(self):
        plan = _run("Story Events", STORY)
        self.assertEqual(len(plan.created), 0)
        self.assertEqual(StoryEvent.objects.count(), 2)
        self.assertTrue(any("Not On The Site" in line for line in plan.problems))
        self.leap.refresh_from_db()
        # All-zero rewards not set by hand: filled. Paid over four days.
        self.assertEqual((self.leap.carat_amount, self.leap.ssr_shard_amount, self.leap.payout_days),
                         (2220, 3, 4))
        self.assertEqual(self.leap.global_link, "https://umapyoi.net/en/news/9")
        self.assertEqual(self.leap.other_rewards, [{"label": "Gold", "amount": 50000}])
        self.assertTrue(self.leap.in_income)

    def test_rewards_set_by_hand_are_kept_and_listed(self):
        plan = _run("Story Events", STORY)
        self.unnamed.refresh_from_db()
        self.assertEqual(self.unnamed.carat_amount, 2460)
        self.assertTrue(any("2460 here, 2910 in the sheet" in line for line in plan.differences))

    def test_the_trail_row_of_a_filled_event_can_be_undone(self):
        _run("Story Events", STORY)
        change = AdminChange.objects.get(object_id=str(self.leap.pk))
        self.assertEqual((change.action, change.undo_blocked), ("change", ""))
        self.assertEqual(change.before["carat_amount"], 0)
        self.assertEqual(change.after["carat_amount"], 2220)


class MissionsSheetTests(CalculatorTestCase):

    def test_an_anniversary_row_is_paired_not_doubled(self):
        anniversary = _event(game_id=809, kind="anniversary", name="4th Anniversary Celebration Missions, Part 2",
                             jp_start_at=_dt(2025, 2, 24, 3))
        plan = _run("Missions", MISSIONS)
        self.assertEqual(len(plan.created), 1)
        anniversary.refresh_from_db()
        self.assertEqual((anniversary.kind, anniversary.carat_amount, anniversary.payout_days), ("anniversary", 500, 5))
        self.assertEqual(anniversary.jp_link, "https://example.com/a")
        g1 = StoryEvent.objects.get(kind="missions")
        self.assertEqual((g1.payout_days, g1.carat_amount), (1, 150))


class MastersSheetTests(CalculatorTestCase):

    def test_tickets_mean_both_kinds_and_a_template_row_is_skipped(self):
        plan = _run("Masters Challenge", MASTERS)
        challenge = StoryEvent.objects.get(kind="masters_challenge")
        self.assertEqual((challenge.uma_ticket_amount, challenge.support_ticket_amount), (2, 2))
        self.assertEqual(challenge.payout_days, 6)
        self.assertIsNone(challenge.global_start_at)
        self.assertEqual(len(plan.problems), 1)


class LegendRaceSheetTests(CalculatorTestCase):

    def test_an_event_holds_its_races_and_an_unknown_uma_is_reported(self):
        palmer = Uma.objects.create(name="Mejiro Palmer", game_id=106401, rarity=3)
        scarlet = Uma.objects.create(name="Daiwa Scarlet", game_id=100901, rarity=3)
        plan = _run("Legend Races", LEGEND)
        event = StoryEvent.objects.get(kind="legend_race")
        self.assertEqual(event.working_name, "16th Legend Race: Arima Kinen")
        self.assertEqual((event.carat_amount, event.ssr_shard_amount, event.sr_shard_amount), (500, 1, 2))
        races = list(event.legend_races.all())
        self.assertEqual([race.uma_id for race in races], [palmer.pk, scarlet.pk])
        self.assertEqual(races[0].other_rewards, [{"label": "Bond Rosette Ribbon", "amount": 2}])
        self.assertEqual(LegendRaceEntry.objects.count(), 2)
        self.assertTrue(any("999901" in line for line in plan.problems))
        self.assertEqual(EventKind.objects.get(slug="legend_race").schedule, "legend_race")


class CommandTests(CalculatorTestCase):

    def _csv_dir(self):
        folder = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        Path(folder.name, "Login_Gifts.csv").write_text(LOGIN, encoding="utf-8")
        return folder.name

    def test_the_dry_run_writes_nothing_and_the_apply_needs_its_fingerprint(self):
        out = StringIO()
        with patch.object(event_sheet, "fetch_tab", return_value=LOGIN):
            call_command("import_event_sheet", "--tab", "Login Gifts", "--dry-run", stdout=out)
            self.assertFalse(StoryEvent.objects.exists())
            print_ = out.getvalue()
            self.assertIn(event_sheet.fingerprint(LOGIN), print_)
            with self.assertRaises(CommandError):
                call_command("import_event_sheet", "--tab", "Login Gifts", "--apply", stdout=StringIO())
            with self.assertRaises(CommandError):
                call_command("import_event_sheet", "--tab", "Login Gifts", "--apply", "--expect", "000000000000",
                             stdout=StringIO())
            self.assertFalse(StoryEvent.objects.exists())
            call_command("import_event_sheet", "--tab", "Login Gifts", "--apply", "--expect",
                         event_sheet.fingerprint(LOGIN), stdout=StringIO())
        self.assertEqual(StoryEvent.objects.count(), 4)

    def test_all_refuses_a_database_that_is_not_sqlite(self):
        with patch("calculatorapi.management.commands.import_event_sheet.connection") as connection:
            connection.vendor = "postgresql"
            with self.assertRaises(CommandError):
                call_command("import_event_sheet", "--all", "--csv-dir", self._csv_dir(), "--dry-run",
                             stdout=StringIO())

    def test_a_tab_without_dates_is_refused(self):
        with self.assertRaises(event_sheet.SheetError):
            event_sheet.read_tab(event_sheet.TABS["Login Gifts"], "Name,Carats\nA,1\n")
