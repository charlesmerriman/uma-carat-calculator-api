"""An event's own dates (notes/carat-data-sheet-plan.md, PR 2): an event with
JP dates of its own is predicted on the BANNER calendar, moved by the
calendar's offsets and never a source of one; a kind may ask for its own
anchor; a Legend Race event's races follow a fixed step. Nothing a player gets
reads any of it yet: the four built-in kinds still take their banner's dates,
which the story event tests pin."""

from datetime import timedelta
from types import SimpleNamespace

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from calculatorapi.models import BannerTimeline, CustomUser, EventKind, EventKindAnchor, EventKindDateSource
from calculatorapi.predictions import (
    apply_schedule_offsets, build_story_event_date_map, compute_effective_dates, event_date_source,
    event_own_dates, find_anchor, jp_day_instant, legend_race_dates, resolve_event_dates,
    story_event_dates,
)

from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import _dt, _predicted, auth_client, make_timeline
from .test_story_events import _event

FACTOR = 0.64
DAY = timedelta(days=1)

# The banner calendar every test here is measured against: one confirmed
# banner (the anchor) and one predicted from its JP dates, 24 JP days later.
ANCHOR = {"id": 1, "jp_start_date": _dt(2023, 2, 24, 22), "jp_end_date": _dt(2023, 3, 20, 21, 59, 59),
          "global_start_date": _dt(2026, 12, 1, 22), "global_end_date": _dt(2026, 12, 25, 21, 59, 59)}
LATER = {"id": 2, "jp_start_date": _dt(2023, 3, 20, 22), "jp_end_date": _dt(2023, 3, 29, 21, 59, 59),
         "global_start_date": None, "global_end_date": None}


def _row(event_id=10, kind="login_gift", **fields):
    """An event as the date code reads one, without the database."""
    defaults = {
        "id": event_id, "kind": kind, "banner_timeline_id": None, "start_hour": 22,
        "jp_start_at": None, "jp_end_at": None,
        "global_start_at": None, "global_end_at": None, "global_claim_end_at": None,
    }
    return SimpleNamespace(**{**defaults, **fields})


class JpDayTests(CalculatorTestCase):
    """The game files give a real JP instant; a banner stores the JP calendar
    day at 22:00 UTC. One convention before any gap is measured."""

    def test_a_real_jp_instant_becomes_its_jp_day_the_banner_way(self):
        # A story event opens at 12:00 JST, which is 03:00 UTC the same day.
        self.assertEqual(jp_day_instant(_dt(2021, 3, 2, 3)), _dt(2021, 3, 2, 22))
        self.assertEqual(jp_day_instant(_dt(2021, 3, 15, 2, 59, 59), end=True), _dt(2021, 3, 15, 21, 59, 59))
        # 16:00 UTC is already the next morning in Japan.
        self.assertEqual(jp_day_instant(_dt(2021, 3, 1, 16)), _dt(2021, 3, 2, 22))

    def test_a_day_already_written_the_banner_way_is_left_alone(self):
        for value in (_dt(2023, 2, 24, 22), _dt(2023, 3, 10, 21, 59, 59)):
            self.assertEqual(jp_day_instant(value), value)
        self.assertIsNone(jp_day_instant(None))


class EventOwnDateTests(CalculatorTestCase):
    """event_own_dates: the banner calendar's anchor, an event's own JP dates."""

    def setUp(self):
        self.banners = compute_effective_dates([ANCHOR, LATER], prediction_factor=FACTOR)
        self.anchor = find_anchor([ANCHOR, LATER])

    def _own(self, *events, kinds=None, anchor="banner"):
        anchor = self.anchor if anchor == "banner" else anchor
        return event_own_dates(events, kinds or {}, anchor, prediction_factor=FACTOR)

    def test_an_event_on_a_banners_jp_day_lands_on_that_banners_day(self):
        gift = _row(jp_start_at=LATER["jp_start_date"], jp_end_at=LATER["jp_end_date"])
        entry = self._own(gift)[10]
        self.assertEqual(entry["start_date"], self.banners[2]["start_date"])
        self.assertEqual(entry["end_date"], self.banners[2]["end_date"])
        self.assertTrue(entry["is_predicted"])
        # Measured from the banner anchor, so the offset pass knows which
        # slips that date already contains.
        self.assertEqual(entry["anchor_start"], ANCHOR["global_start_date"])
        self.assertEqual(entry["offset_days"], 0)

    def test_the_games_own_jp_instant_gives_the_same_day(self):
        real = _row(jp_start_at=_dt(2023, 3, 20, 3), jp_end_at=_dt(2023, 3, 29, 2, 59, 59))
        self.assertEqual(self._own(real)[10]["start_date"], self.banners[2]["start_date"])
        self.assertEqual(self._own(real)[10]["end_date"], self.banners[2]["end_date"])

    def test_a_start_hour_moves_the_predicted_start_within_its_day(self):
        gift = _row(jp_start_at=LATER["jp_start_date"], start_hour=15)
        start = self._own(gift)[10]["start_date"]
        self.assertEqual(start.date(), self.banners[2]["start_date"].date())
        self.assertEqual((start.hour, start.minute), (15, 0))

    def test_a_confirmed_event_is_a_fact(self):
        ran = _row(jp_start_at=_dt(2023, 3, 20, 22), global_start_at=_dt(2027, 1, 5, 15),
                   global_end_at=_dt(2027, 1, 12, 14, 59, 59))
        entry = self._own(ran)[10]
        self.assertEqual((entry["start_date"], entry["end_date"]), (_dt(2027, 1, 5, 15), _dt(2027, 1, 12, 14, 59, 59)))
        self.assertFalse(entry["is_predicted"])

    def test_with_no_banner_anchor_nothing_is_predicted(self):
        # Two events must never become each other's anchor.
        ran = _row(1, jp_start_at=_dt(2023, 1, 1, 22), global_start_at=_dt(2026, 10, 1, 22))
        upcoming = _row(2, jp_start_at=_dt(2023, 3, 20, 22))
        own = self._own(ran, upcoming, anchor=None)
        self.assertIsNone(own[2]["start_date"])
        self.assertEqual(own[1]["start_date"], _dt(2026, 10, 1, 22))

    def test_an_event_with_no_date_of_its_own_has_no_entry(self):
        self.assertEqual(self._own(_row()), {})

    def test_a_kind_with_its_own_anchor_is_measured_from_its_last_confirmed_event(self):
        kinds = {"race_missions": SimpleNamespace(prediction_anchor=EventKindAnchor.OWN_KIND)}
        ran = _row(1, "race_missions", jp_start_at=_dt(2023, 2, 13, 22), global_start_at=_dt(2026, 11, 28, 22))
        upcoming = _row(2, "race_missions", jp_start_at=_dt(2023, 3, 20, 22))
        own = self._own(ran, upcoming, kinds=kinds)
        # 35 JP days after the last one that ran: 22.4 days on, then the reset.
        self.assertEqual(own[2]["start_date"], _dt(2026, 12, 21, 22))
        self.assertEqual(own[2]["anchor_start"], _dt(2026, 11, 28, 22))
        # The banner calendar would have put it four days earlier.
        self.assertEqual(self._own(upcoming)[2]["start_date"], _dt(2026, 12, 17, 22))
        # Until one of the kind has run, the banner anchor stands in.
        self.assertEqual(self._own(upcoming, kinds=kinds)[2]["start_date"], _dt(2026, 12, 17, 22))


class EventOffsetTests(CalculatorTestCase):
    """Events are targets of the calendar's offsets and never a source."""

    def _maps(self, offset_banner, *events):
        banners = compute_effective_dates([ANCHOR, offset_banner], prediction_factor=FACTOR)
        own = event_own_dates(events, {}, find_anchor([ANCHOR, offset_banner]), prediction_factor=FACTOR)
        base = {key: dict(entry) for key, entry in own.items()}
        apply_schedule_offsets([banners, own])
        return banners, own, base

    def test_a_slip_moves_a_predicted_event_after_it_and_never_a_confirmed_one(self):
        slipped = {**LATER, "id": 3, "jp_start_date": _dt(2023, 3, 10, 22), "jp_end_date": None,
                   "schedule_offset_days": 7}
        before = _row(1, jp_start_at=_dt(2023, 3, 1, 22))
        after = _row(2, jp_start_at=_dt(2023, 3, 20, 22), jp_end_at=_dt(2023, 3, 29, 21, 59, 59))
        ran = _row(3, jp_start_at=_dt(2023, 3, 25, 22), global_start_at=_dt(2027, 1, 20, 22))
        _banners, own, base = self._maps(slipped, before, after, ran)
        self.assertEqual(own[1]["start_date"], base[1]["start_date"])
        self.assertEqual(own[2]["start_date"], base[2]["start_date"] + 7 * DAY)
        self.assertEqual(own[2]["end_date"], base[2]["end_date"] + 7 * DAY)
        self.assertEqual(own[2]["applied_offset_days"], 7)
        self.assertEqual(own[3]["start_date"], _dt(2027, 1, 20, 22))
        self.assertEqual(own[3]["applied_offset_days"], 0)

    def test_a_slip_before_the_banner_anchor_is_already_in_the_events_date(self):
        # A predicted row BEFORE the anchor carrying an offset: the anchor's
        # confirmed date came after that slip, so an event measured from the
        # anchor must not take it again.
        early = {"id": 3, "jp_start_date": _dt(2023, 2, 1, 22), "jp_end_date": None,
                 "global_start_date": None, "global_end_date": None, "schedule_offset_days": 7}
        gift = _row(jp_start_at=_dt(2023, 3, 20, 22))
        _banners, own, base = self._maps(early, gift)
        self.assertEqual(own[10]["start_date"], base[10]["start_date"])
        self.assertEqual(own[10]["applied_offset_days"], 0)

    def test_an_event_opening_at_the_reset_on_the_slip_day_is_delayed_with_it(self):
        # 15:00 is seven hours before the banner that slips the same day. The
        # sheet counts offsets "up to that date", so the event moves too.
        slipped = {**LATER, "schedule_offset_days": 3}
        gift = _row(jp_start_at=LATER["jp_start_date"], start_hour=15)
        banners, own, base = self._maps(slipped, gift)
        self.assertEqual(base[10]["start_date"].date(), (banners[2]["start_date"] - 3 * DAY).date())
        self.assertEqual(own[10]["start_date"], base[10]["start_date"] + 3 * DAY)
        self.assertEqual(own[10]["start_date"].date(), banners[2]["start_date"].date())

    def test_an_event_never_pushes_the_calendar(self):
        gift = _row(jp_start_at=_dt(2023, 3, 1, 22))
        alone = compute_effective_dates([ANCHOR, LATER], prediction_factor=FACTOR)
        banners, _own, _base = self._maps(LATER, gift)
        self.assertEqual(banners, alone)


class EventDatePrecedenceTests(CalculatorTestCase):
    """story_event_dates: Global's own dates, then the kind's source, then the
    other one, then nothing."""

    BANNER = {"start_date": _dt(2026, 12, 17, 22), "end_date": _dt(2026, 12, 26, 21, 59, 59),
              "is_predicted": True, "applied_offset_days": 7}
    OWN = {"start_date": _dt(2027, 1, 4, 15), "end_date": _dt(2027, 1, 14, 21, 59, 59),
           "is_predicted": True, "applied_offset_days": 0}
    EMAP = {5: BANNER}

    def _dates(self, event, own=None, source=EventKindDateSource.BANNER):
        return story_event_dates(event, self.EMAP, own, source)

    def test_globals_own_dates_win_over_both(self):
        ran = _row(banner_timeline_id=5, global_start_at=_dt(2026, 12, 1, 22),
                   global_end_at=_dt(2026, 12, 8, 21, 59, 59))
        for source in EventKindDateSource.values:
            entry = self._dates(ran, self.OWN, source)
            self.assertEqual(entry["start_date"], _dt(2026, 12, 1, 22))
            self.assertFalse(entry["is_predicted"])

    def test_the_kinds_source_comes_first_and_the_other_stands_in(self):
        both = _row(banner_timeline_id=5)
        self.assertEqual(self._dates(both, self.OWN)["start_date"], self.BANNER["start_date"])
        self.assertEqual(self._dates(both, self.OWN, EventKindDateSource.OWN)["start_date"], self.OWN["start_date"])
        # No own dates: a kind dated by itself borrows its banner's.
        borrowed = self._dates(both, None, EventKindDateSource.OWN)
        self.assertEqual((borrowed["start_date"], borrowed["applied_offset_days"]), (self.BANNER["start_date"], 7))
        # No banner: a kind dated by its banner uses its own.
        unlinked = _row()
        self.assertEqual(self._dates(unlinked, self.OWN)["start_date"], self.OWN["start_date"])
        # An own entry that could not be predicted counts as missing.
        blank = {**self.OWN, "start_date": None, "end_date": None}
        self.assertEqual(self._dates(both, blank, EventKindDateSource.OWN)["start_date"], self.BANNER["start_date"])

    def test_no_source_is_no_date(self):
        entry = self._dates(_row())
        self.assertEqual((entry["start_date"], entry["end_date"], entry["claim_end_date"]), (None, None, None))
        self.assertFalse(entry["is_predicted"])

    def test_what_each_kind_keeps_on_its_own_dates(self):
        own = self._dates(_row(kind="login_gift"), self.OWN, EventKindDateSource.OWN)
        self.assertEqual((own["end_date"], own["claim_end_date"]), (self.OWN["end_date"], None))
        chapter = self._dates(_row(kind="main_story"), self.OWN)
        self.assertIsNone(chapter["end_date"])
        story = self._dates(_row(kind="story"), self.OWN)
        self.assertEqual(story["claim_end_date"], self.OWN["end_date"] + 3 * DAY)

    def test_a_new_kind_under_a_banner_keeps_its_own_length(self):
        # A character story opens with its banner and has its own JP length.
        story = _row(kind="uma_story", banner_timeline_id=5,
                     jp_start_at=_dt(2023, 3, 20, 22), jp_end_at=_dt(2023, 4, 3, 21, 59, 59))
        entry = self._dates(story)
        self.assertEqual(entry["start_date"], self.BANNER["start_date"])
        self.assertEqual(entry["end_date"], self.BANNER["start_date"] + (story.jp_end_at - story.jp_start_at))

    def test_the_date_source_of_a_kind(self):
        kinds = {"login_gift": SimpleNamespace(date_source=EventKindDateSource.OWN),
                 "uma_story": SimpleNamespace(date_source=EventKindDateSource.BANNER)}
        self.assertEqual(event_date_source("login_gift", kinds), EventKindDateSource.OWN)
        self.assertEqual(event_date_source("uma_story", kinds), EventKindDateSource.BANNER)
        # The four built-in kinds run with their banner; so does a kind whose
        # row is gone.
        for kind in ("story", "main_story", "anniversary", "special", "raffle"):
            self.assertEqual(event_date_source(kind, kinds), EventKindDateSource.BANNER)

    def test_the_map_without_own_dates_is_the_map_as_it_was(self):
        events = [_row(1, "story", banner_timeline_id=5), _row(2, "special", banner_timeline_id=5), _row(3, "story")]
        self.assertEqual(
            build_story_event_date_map(events, self.EMAP),
            {event.id: story_event_dates(event, self.EMAP) for event in events},
        )


class LegendRaceStepTests(CalculatorTestCase):

    def test_race_one_opens_with_the_event_and_each_later_one_three_days_on_at_the_reset(self):
        # A teammate's example: Marvelous Sunday, then Air Groove (Wedding).
        four = legend_race_dates(_dt(2028, 4, 10, 22), 4)
        self.assertEqual(four, [
            (_dt(2028, 4, 10, 22), _dt(2028, 4, 13, 14, 59, 59)),
            (_dt(2028, 4, 13, 15), _dt(2028, 4, 16, 14, 59, 59)),
            (_dt(2028, 4, 16, 15), _dt(2028, 4, 19, 14, 59, 59)),
            (_dt(2028, 4, 19, 15), _dt(2028, 4, 22, 14, 59, 59)),
        ])
        self.assertEqual(legend_race_dates(_dt(2028, 4, 10, 22), 2), four[:2])
        self.assertEqual(legend_race_dates(_dt(2028, 4, 10, 22), 3), four[:3])

    def test_an_undated_event_has_undated_races(self):
        self.assertEqual(legend_race_dates(None, 2), [(None, None), (None, None)])


class ResolveEventDatesTests(CalculatorTestCase):
    """The one call, on real rows: the kinds, the three calendars, the offsets."""

    def setUp(self):
        self.anchor = make_timeline(
            name="Mr. C.B. + Twin Turbo", jp_start_date=ANCHOR["jp_start_date"], jp_end_date=ANCHOR["jp_end_date"],
            global_start_date=ANCHOR["global_start_date"], global_end_date=ANCHOR["global_end_date"])
        self.later = make_timeline(
            name="Daiichi Ruby", jp_start_date=LATER["jp_start_date"], jp_end_date=LATER["jp_end_date"],
            schedule_offset_days=3)
        EventKind.objects.create(slug="login_gift", name="Login gift")
        EventKind.objects.create(slug="uma_story", name="Uma story", date_source=EventKindDateSource.BANNER)
        EventKind.objects.create(slug="race_missions", name="Race missions",
                                 prediction_anchor=EventKindAnchor.OWN_KIND)

    def test_each_kind_gets_its_dates_from_where_its_rules_say(self):
        gift = _event(game_id=None, kind="login_gift", jp_start_at=_dt(2023, 3, 20, 22),
                      jp_end_at=_dt(2023, 3, 29, 21, 59, 59), start_hour=15)
        story = _event(game_id=None, kind="uma_story", banner=self.later)
        ran = _event(game_id=None, kind="race_missions", jp_start_at=_dt(2023, 2, 13, 22),
                     global_start_at=_dt(2026, 11, 28, 22), global_end_at=_dt(2026, 12, 5, 21, 59, 59))
        upcoming = _event(game_id=None, kind="race_missions", jp_start_at=_dt(2023, 3, 20, 22))
        undated = _event(game_id=None, kind="login_gift")
        dates = resolve_event_dates([gift, story, ran, upcoming, undated])
        banner = dates[story.id]
        # 24 JP days after the anchor banner, at the database's own factor,
        # plus the banner's slip of 3 days. The events that share its JP day
        # share its date.
        on_the_calendar = _predicted(ANCHOR["global_start_date"], 24, 3)
        self.assertEqual(banner["start_date"], on_the_calendar)
        self.assertEqual(banner["applied_offset_days"], 3)
        self.assertEqual(dates[gift.id]["start_date"], on_the_calendar.replace(hour=15))
        self.assertEqual(dates[gift.id]["end_date"], banner["end_date"])
        self.assertEqual(dates[gift.id]["applied_offset_days"], 3)
        self.assertEqual(dates[ran.id]["start_date"], _dt(2026, 11, 28, 22))
        # 35 JP days after the race mission that ran, then the same slip.
        self.assertEqual(dates[upcoming.id]["start_date"], _predicted(_dt(2026, 11, 28, 22), 35, 3))
        self.assertNotEqual(dates[upcoming.id]["start_date"], on_the_calendar)
        self.assertIsNone(dates[undated.id]["start_date"])

    def test_the_cost_does_not_grow_with_the_events(self):
        def events(start, stop):
            return [_event(game_id=None, kind="login_gift", working_name=f"Gift {number}",
                           jp_start_at=_dt(2023, 3, 1, 22) + number * DAY) for number in range(start, stop)]

        few = events(0, 2)
        resolve_event_dates(few)   # a fresh database makes its constants row on first use
        with CaptureQueriesContext(connection) as two:
            resolve_event_dates(few)
        many = few + events(2, 30)
        with CaptureQueriesContext(connection) as thirty:
            resolve_event_dates(many)
        self.assertEqual(len(two), len(thirty))
        # The kinds, the constants, three calendars, and the race missions'
        # confirmed events (one kind here has its own anchor).
        self.assertLessEqual(len(thirty), 6)

    def test_a_race_missions_date_does_not_depend_on_which_events_are_asked_for(self):
        # The admin list dates one page, the planner the events in income, the
        # Timeline the ones shown. All three must give this event one date.
        _event(game_id=None, kind="race_missions", jp_start_at=_dt(2023, 2, 13, 22),
               global_start_at=_dt(2026, 11, 28, 22), global_end_at=_dt(2026, 12, 5, 21, 59, 59))
        ran_earlier = _event(game_id=None, kind="race_missions", jp_start_at=_dt(2023, 1, 9, 22),
                             global_start_at=_dt(2026, 10, 30, 22))
        upcoming = _event(game_id=None, kind="race_missions", jp_start_at=_dt(2023, 3, 20, 22))
        expected = _predicted(_dt(2026, 11, 28, 22), 35, 3)
        self.assertEqual(resolve_event_dates([upcoming])[upcoming.id]["start_date"], expected)
        self.assertEqual(resolve_event_dates([upcoming, ran_earlier])[upcoming.id]["start_date"], expected)

    def test_the_calendar_itself_is_untouched_by_asking_for_events(self):
        from calculatorapi.predictions import build_effective_date_maps  # pylint: disable=import-outside-toplevel
        gift = _event(game_id=None, kind="login_gift", jp_start_at=_dt(2023, 3, 1, 22))
        plain = build_effective_date_maps()
        with_events = build_effective_date_maps(events=[gift], event_kinds={})
        self.assertEqual(with_events[BannerTimeline], plain[BannerTimeline])
        self.assertEqual(set(with_events) - set(plain), {type(gift)})


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class EventListStartsColumnTests(CalculatorTestCase):
    """The admin's event list shows each event's resolved start, worked out
    once for the page."""

    def setUp(self):
        self.client.force_login(CustomUser.objects.create_superuser(username="boss", password="x"))
        make_timeline(
            name="Mr. C.B. + Twin Turbo", jp_start_date=ANCHOR["jp_start_date"], jp_end_date=ANCHOR["jp_end_date"],
            global_start_date=ANCHOR["global_start_date"], global_end_date=ANCHOR["global_end_date"])
        EventKind.objects.create(slug="login_gift", name="Login gift")

    def test_a_predicted_start_and_a_missing_one(self):
        _event(game_id=None, kind="login_gift", working_name="Spring gift", jp_start_at=_dt(2023, 3, 20, 22))
        _event(game_id=None, kind="login_gift", working_name="No dates yet")
        page = self.client.get(reverse("admin:calculatorapi_storyevent_changelist")).content.decode()
        expected = _predicted(ANCHOR["global_start_date"], 24).date().isoformat()
        self.assertIn(f"{expected}, predicted", page)
        self.assertIn("No date", page)

    def test_the_sites_library_list_shows_the_same_starts(self):
        # Admin mode's Library builds its rows through the same changelist.
        _event(game_id=None, kind="login_gift", working_name="Spring gift", jp_start_at=_dt(2023, 3, 20, 22))
        api, _token = auth_client(CustomUser.objects.get(username="boss"))
        body = api.get("/site-admin/storyevent").content.decode()
        expected = _predicted(ANCHOR["global_start_date"], 24).date().isoformat()
        self.assertIn(f"{expected}, predicted", body)
