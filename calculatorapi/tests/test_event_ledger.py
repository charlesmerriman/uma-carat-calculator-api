"""Event income from the event rows (notes/carat-data-sheet-plan.md, PR 4): the
day-by-day payouts, the ledger rows, the switch, and the comparison command."""

from datetime import timedelta
from io import StringIO
from types import SimpleNamespace

from django.core.management import call_command

from calculatorapi import reward_schedule
from calculatorapi.ledger import build_income_ledger
from calculatorapi.models import CalculationConstants, EventKind, EventKindSchedule, GameEvent, LegendRaceEntry, Uma
from calculatorapi.predictions import resolve_event_dates
from calculatorapi.public_payload_cache import invalidate

from .base import CalculatorTestCase
from .factories import _dt, make_timeline
from .test_story_events import _event

DAY = timedelta(days=1)
# The ledger is a list built at run time; pylint reads one empty literal in it.
# pylint: disable=unbalanced-tuple-unpacking


def _paid_by(row, end, now=_dt(2020, 1, 1)):
    """What the client counts of one ledger row for a banner ending at `end`."""
    if row["day_carats"]:
        return sum(c for at, c in zip(row["payouts"], row["day_carats"]) if now < at <= end)
    return row["carats"] if now < row["date"] <= end else 0


class ShareTests(CalculatorTestCase):

    def test_shares_are_whole_and_add_up_exactly(self):
        self.assertEqual(reward_schedule.shares(2160, 4), [540, 540, 540, 540])
        self.assertEqual(reward_schedule.shares(1000, 3), [333, 334, 333])
        self.assertEqual(reward_schedule.shares(7, 1), [7])
        for total, days in ((5640, 10), (1, 4), (0, 6), (4501, 6)):
            self.assertEqual(sum(reward_schedule.shares(total, days)), total)

    def test_later_days_at_the_start_time_or_at_the_reset(self):
        start = _dt(2026, 11, 3, 22)
        self.assertEqual(reward_schedule.payout_instants(start, 3, "start_time"),
                         [start, _dt(2026, 11, 4, 22), _dt(2026, 11, 5, 22)])
        # Daptrius: Day 2 is the next reset after a 22:00 Day 1.
        self.assertEqual(reward_schedule.payout_instants(start, 3, "reset"),
                         [start, _dt(2026, 11, 4, 15), _dt(2026, 11, 5, 15)])
        # A gift that opens AT the reset pays its next days at the next ones.
        early = _dt(2026, 11, 3, 15)
        self.assertEqual(reward_schedule.payout_instants(early, 2, "reset"), [early, _dt(2026, 11, 4, 15)])

    def test_a_first_day_lump_rides_on_the_first_share(self):
        gift = SimpleNamespace(carat_amount=6000, first_day_carats=3000, payout_days=10, later_days_at="reset")
        payouts = reward_schedule.event_payouts(gift, _dt(2025, 11, 3, 22))
        self.assertEqual([carats for _at, carats in payouts], [3300] + [300] * 9)


class WorkedTableTests(CalculatorTestCase):
    """The plan's worked table: one story event, 2,160 carats over 4 days from
    Monday 22:00, read by four planned banners."""

    def setUp(self):
        self.monday = _dt(2026, 11, 9, 22)
        banner = make_timeline(global_start_date=self.monday,
                               global_end_date=self.monday + 10 * DAY - timedelta(seconds=1))
        self.event = _event(banner=banner, carat_amount=2160, payout_days=4, in_income=True,
                            uma_ticket_amount=2, support_ticket_amount=2)
        rows = build_income_ledger(game_events=[], game_event_emap={}, race_sources=(), events=[self.event],
                                   event_dates=resolve_event_dates([self.event]))
        (self.row,) = rows

    def test_each_banner_gets_the_days_paid_by_its_end(self):
        wednesday = self.monday + 2 * DAY - timedelta(seconds=1)
        saturday = self.monday + 5 * DAY - timedelta(seconds=1)
        self.assertEqual(_paid_by(self.row, self.monday + 10 * DAY), 2160)     # its own banner
        self.assertEqual(_paid_by(self.row, wednesday), 1080)                  # ends two days in
        self.assertEqual(_paid_by(self.row, saturday), 2160)                   # ends five days in

    def test_the_row_carries_the_whole_event_for_older_clients(self):
        self.assertEqual((self.row["kind"], self.row["carats"], self.row["carats_throughout"]), ("event", 2160, 0))
        self.assertEqual(self.row["day_carats"], [540] * 4)
        self.assertEqual(self.row["payouts"][0], self.monday)
        self.assertEqual((self.row["uma_tickets"], self.row["date"]), (2, self.monday))
        self.assertEqual(self.row["event_kind"], "story")


class EventRowTests(CalculatorTestCase):

    def _rows(self, *events):
        return build_income_ledger(game_events=[], game_event_emap={}, race_sources=(), events=list(events),
                                   event_dates=resolve_event_dates(events),
                                   legend_kinds=list(EventKind.objects.filter(
                                       schedule=EventKindSchedule.LEGEND_RACE).values_list("slug", flat=True)))

    def test_only_events_in_income_with_a_date_and_a_reward_count(self):
        banner = make_timeline()
        counted = _event(game_id=1, banner=banner, carat_amount=100, in_income=True)
        _event(game_id=2, banner=banner, carat_amount=100, in_income=False)
        _event(game_id=3, banner=None, carat_amount=100, in_income=True)
        _event(game_id=4, banner=banner, carat_amount=0, in_income=True)
        events = list(type(counted).objects.all())
        self.assertEqual([row["source_id"] for row in self._rows(*events)], [counted.pk])

    def test_a_one_day_event_has_no_payout_list(self):
        (row,) = self._rows(_event(banner=make_timeline(), carat_amount=150, in_income=True))
        self.assertEqual((row["payouts"], row["day_carats"]), ([], []))

    def test_a_legend_race_event_pays_each_race_at_its_own_start(self):
        EventKind.objects.create(slug="legend_race", name="Legend Race", schedule=EventKindSchedule.LEGEND_RACE)
        start = _dt(2026, 10, 19, 22)
        event = _event(game_id=None, kind="legend_race", working_name="16th Legend Race", in_income=True,
                       global_start_at=start, carat_amount=500)
        for order, (name, game_id) in enumerate((("Mejiro Palmer", 106401), ("Daiwa Scarlet", 100901))):
            LegendRaceEntry.objects.create(event=event, order=order, carat_amount=250, sr_shard_amount=1,
                                           uma=Uma.objects.create(name=name, game_id=game_id, rarity=3))
        rows = self._rows(event)
        self.assertEqual([row["date"] for row in rows], [start, _dt(2026, 10, 22, 15)])
        self.assertEqual([row["carats"] for row in rows], [250, 250])
        self.assertEqual(rows[1]["name"], "16th Legend Race: Daiwa Scarlet")


class SwitchTests(CalculatorTestCase):
    """The payload's ledger reads ONE source, and the switch decides which."""

    def setUp(self):
        banner = make_timeline()
        GameEvent.objects.create(name="Bucket", banner_timeline=banner, carat_amount=900)
        self.event = _event(banner=banner, carat_amount=2160, payout_days=4, in_income=True)

    def _event_rows(self):
        invalidate()
        ledger = self.client.get("/calculator-data").json()["income_ledger"]
        return [row for row in ledger if row["kind"] == "event"]

    def test_game_events_until_the_owner_flips_it(self):
        (row,) = self._event_rows()
        self.assertEqual((row["name"], row["carats"], row["event_kind"], row["day_carats"]), ("Bucket", 900, None, []))

    def test_events_once_flipped_and_back_again(self):
        constants = CalculationConstants.load()
        constants.event_income_source = "events"
        constants.save()
        (row,) = self._event_rows()
        self.assertEqual((row["source_id"], row["carats"], row["day_carats"]), (self.event.pk, 2160, [540] * 4))
        constants.event_income_source = "game_events"
        constants.save()
        self.assertEqual(self._event_rows()[0]["name"], "Bucket")


class CompareCommandTests(CalculatorTestCase):

    def test_a_pool_whose_banner_already_started_still_counts_what_is_left(self):
        # Daptrius, 2026-12-01: a pool that began hours before the run was
        # dropped whole, and the old column read 6,020 short.
        from django.utils import timezone  # pylint: disable=import-outside-toplevel
        start = timezone.now() - DAY
        banner = make_timeline(name="Started banner", global_start_date=start,
                               global_end_date=start + 21 * DAY)
        GameEvent.objects.create(name="Pool", banner_timeline=banner, carats_throughout=6000)
        out = StringIO()
        call_command("compare_event_income", "--dry-run", stdout=out)
        (line,) = [line for line in out.getvalue().splitlines() if "Started banner" in line]
        left = int(line.split()[1])
        # A day into a three-week banner most of the pool is still to come.
        self.assertGreater(left, 4000)
        self.assertLess(left, 6000)


    def test_it_lists_banners_and_what_is_left_out(self):
        future = _dt(2030, 1, 1, 22)
        banner = make_timeline(name="Far banner", global_start_date=future,
                               global_end_date=future + 10 * DAY)
        GameEvent.objects.create(name="Bucket", banner_timeline=banner, carat_amount=900)
        _event(banner=banner, carat_amount=2160, payout_days=4, in_income=True)
        _event(game_id=9, banner=banner, carat_amount=50, in_income=False, working_name="Forgotten")
        out = StringIO()
        call_command("compare_event_income", "--dry-run", stdout=out)
        text = out.getvalue()
        self.assertIn("Far banner", text)
        self.assertIn("900", text)
        self.assertIn("2160", text)
        self.assertIn("not in income: 1", text)
        self.assertIn("Forgotten", text)
