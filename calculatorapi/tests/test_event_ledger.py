"""Event income from the event rows (notes/carat-data-sheet-plan.md, PR 4): the
day-by-day payouts, the ledger rows, the switch, and the comparison command."""

from datetime import timedelta
from types import SimpleNamespace


from calculatorapi import reward_schedule
from calculatorapi.ledger import build_income_ledger
from calculatorapi.models import EventKind, EventKindSchedule, LegendRaceEntry, Uma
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
        # A 22:00 Day 1 is followed by Day 2 at the next reset (a teammate).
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
        rows = build_income_ledger(race_sources=(), events=[self.event],
                                   event_dates=resolve_event_dates([self.event]))
        (self.row,) = rows

    def test_each_banner_gets_the_days_paid_by_its_end(self):
        wednesday = self.monday + 2 * DAY - timedelta(seconds=1)
        saturday = self.monday + 5 * DAY - timedelta(seconds=1)
        self.assertEqual(_paid_by(self.row, self.monday + 10 * DAY), 2160)     # its own banner
        self.assertEqual(_paid_by(self.row, wednesday), 1080)                  # ends two days in
        self.assertEqual(_paid_by(self.row, saturday), 2160)                   # ends five days in

    def test_the_row_carries_the_whole_event_for_older_clients(self):
        self.assertEqual((self.row["kind"], self.row["carats"]), ("event", 2160))
        self.assertEqual(self.row["day_carats"], [540] * 4)
        self.assertEqual(self.row["payouts"][0], self.monday)
        self.assertEqual((self.row["uma_tickets"], self.row["date"]), (2, self.monday))
        self.assertEqual(self.row["event_kind"], "story")


class EventRowTests(CalculatorTestCase):

    def _rows(self, *events):
        return build_income_ledger(race_sources=(), events=list(events),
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

    def test_hint_books_ride_as_one_list_of_four_and_only_where_an_event_pays_them(self):
        banner = make_timeline()
        books = {"hint_book_amount": 10, "hint_textbook_amount": 6, "rare_hint_book_amount": 2,
                 "rare_hint_textbook_amount": 1}
        both, books_only, neither = self._rows(
            _event(game_id=1, banner=banner, carat_amount=2160, payout_days=4, in_income=True, **books),
            _event(game_id=2, banner=banner, rare_hint_textbook_amount=2, in_income=True),
            _event(game_id=3, banner=banner, carat_amount=100, in_income=True),
        )
        self.assertEqual((both["carats"], both["hint_books"]), (2160, [10, 6, 2, 1]))
        # An event that pays nothing else is still a row, with every amount at 0.
        self.assertEqual((books_only["carats"], books_only["hint_books"]), (0, [0, 0, 0, 2]))
        self.assertEqual((neither["carats"], neither["hint_books"]), (100, None))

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


class PayloadTests(CalculatorTestCase):
    """The payload's ledger reads the events (GameEvent and the switch were
    dropped in release 2, 2026-12-02)."""

    def test_the_payload_ledger_pays_an_event_day_by_day(self):
        event = _event(banner=make_timeline(), carat_amount=2160, payout_days=4, in_income=True)
        invalidate()
        ledger = self.client.get("/calculator-data").json()["income_ledger"]
        (row,) = [row for row in ledger if row["kind"] == "event"]
        self.assertEqual((row["source_id"], row["carats"], row["day_carats"]), (event.pk, 2160, [540] * 4))
        self.assertIsNone(row["hint_books"])

    def test_the_payload_carries_an_events_hint_books(self):
        _event(banner=make_timeline(), hint_book_amount=20, hint_textbook_amount=10, rare_hint_book_amount=10,
               rare_hint_textbook_amount=5, in_income=True)
        invalidate()
        (row,) = self.client.get("/calculator-data").json()["income_ledger"]
        self.assertEqual(row["hint_books"], [20, 10, 10, 5])
