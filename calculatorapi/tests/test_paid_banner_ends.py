"""A paid banner that ends on a day of its own (predictions.paid_banner_dates),
and every reader of its dates. Empty columns must mean the window's end exactly:
that is what lets the columns ship before a single date is entered."""

import datetime
from datetime import timezone as tz

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from calculatorapi import plan_gallery, plans, public_payload_cache, site_news
from calculatorapi.analytics.banners import banner_dates, demand_calendar, live_banner_keys, step_up_popularity
from calculatorapi.models import BannerStepUp, BannerTimeline, Scenario
from calculatorapi.predictions import (
    build_effective_date_maps, compute_effective_dates, paid_banner_dates, planned_effective_start,
)
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import (
    make_paid_scout, make_planned_row, make_stamp_banner, make_step_up_banner, make_timeline, make_uma_banner,
    make_user,
)

DAY = datetime.timedelta(days=1)


def opens(year, month, day):
    return datetime.datetime(year, month, day, 22, 0, 0, tzinfo=tz.utc)


def closes(year, month, day):
    return datetime.datetime(year, month, day, 21, 59, 59, tzinfo=tz.utc)


def november(**window):
    """An unsaved stamp on a window that ran 2025-11-10 to 11-19 in JP, itself until 12-26."""
    timeline = BannerTimeline(id=2, jp_start_date=opens(2025, 11, 10), jp_end_date=closes(2025, 11, 19), **window)
    return BannerStepUp(kind="stamp", banner_timeline=timeline, jp_end_date=closes(2025, 12, 26))


class PaidBannerDatesTests(SimpleTestCase):
    """The function alone, against the November example."""

    # As the site predicts that window: open from Oct 31, over on Nov 9.
    ENTRY = {"start_date": opens(2028, 10, 31), "end_date": closes(2028, 11, 9), "is_predicted": True,
             "applied_offset_days": 0}
    CONFIRMED = {**ENTRY, "is_predicted": False}

    def test_both_empty_is_the_windows_own_entry(self):
        banner = november()
        banner.jp_end_date = None
        self.assertIs(paid_banner_dates(banner, {2: self.ENTRY}), self.ENTRY)

    def test_a_jp_end_moves_the_windows_end_by_the_jp_difference(self):
        given = {2: dict(self.ENTRY)}
        dates = paid_banner_dates(november(), given)
        self.assertEqual((dates["start_date"], dates["end_date"]), (opens(2028, 10, 31), closes(2028, 12, 16)))
        self.assertTrue(dates["is_predicted"] and dates["own_end"])
        # Signed-in requests share one map, so it is never written to.
        self.assertEqual(given, {2: self.ENTRY})

    def test_the_hour_an_editor_types_changes_nothing(self):
        banner = november()
        for hour in (0, 2, 22, 23):
            banner.jp_end_date = datetime.datetime(2025, 12, 26, hour, 59, 59, tzinfo=tz.utc)
            self.assertEqual(paid_banner_dates(banner, {2: self.ENTRY})["end_date"], closes(2028, 12, 16), hour)

    def test_an_estimated_end_beside_a_confirmed_window_is_predicted(self):
        dates = paid_banner_dates(november(), {2: self.CONFIRMED})
        self.assertEqual((dates["start_date"], dates["end_date"]), (opens(2028, 10, 31), closes(2028, 12, 16)))
        self.assertTrue(dates["is_predicted"])

    def test_a_confirmed_end_wins_over_the_jp_one(self):
        banner = november()
        banner.global_end_date = closes(2028, 12, 1)
        dates = paid_banner_dates(banner, {2: self.CONFIRMED})
        self.assertEqual((dates["start_date"], dates["end_date"]), (opens(2028, 10, 31), closes(2028, 12, 1)))
        self.assertFalse(dates["is_predicted"])
        self.assertTrue(dates["own_end"])

    def test_the_windows_own_end_typed_in_is_not_an_end_of_its_own(self):
        # It stays confirmed too: nothing about it is an estimate.
        for column, value in (("jp_end_date", closes(2025, 11, 19)), ("global_end_date", closes(2028, 11, 9))):
            banner = november()
            banner.jp_end_date = None
            setattr(banner, column, value)
            self.assertIs(paid_banner_dates(banner, {2: self.CONFIRMED}), self.CONFIRMED, column)

    def test_nothing_to_measure_from_is_the_windows_end(self):
        banner = november()
        banner.banner_timeline.jp_end_date = None
        self.assertIs(paid_banner_dates(banner, {2: self.ENTRY}), self.ENTRY)
        endless = {**self.ENTRY, "end_date": None}
        self.assertIs(paid_banner_dates(november(), {2: endless}), endless)
        self.assertIsNone(paid_banner_dates(november(), {}))


class PaidBannerDatesOnTheCalendarTests(CalculatorTestCase):

    def setUp(self):
        make_timeline(name="Anchor", jp_start_date=opens(2025, 1, 1), jp_end_date=closes(2025, 1, 10),
                      global_start_date=opens(2026, 1, 1), global_end_date=closes(2026, 1, 10))
        self.window = make_timeline(name="Window", jp_start_date=opens(2025, 11, 10), jp_end_date=closes(2025, 11, 19))
        self.stamp = make_stamp_banner(timeline=self.window, jp_end_date=closes(2025, 12, 26))

    def dates(self):
        emap = build_effective_date_maps()[BannerTimeline]
        self.stamp.refresh_from_db()
        return emap[self.window.pk], paid_banner_dates(self.stamp, emap)

    def test_it_ends_where_a_window_with_its_jp_dates_would(self):
        window, stamp = self.dates()
        self.assertEqual(stamp["end_date"], window["end_date"] + 37 * DAY)
        as_a_window = compute_effective_dates([
            {"id": 1, "jp_start_date": opens(2025, 1, 1), "jp_end_date": None,
             "global_start_date": opens(2026, 1, 1), "global_end_date": None},
            {"id": 2, "jp_start_date": opens(2025, 11, 10), "jp_end_date": closes(2025, 12, 26),
             "global_start_date": None, "global_end_date": None},
        ])
        self.assertEqual(stamp["end_date"], as_a_window[2]["end_date"])

    def test_a_delay_moves_both_alike(self):
        window, stamp = self.dates()
        self.window.schedule_offset_days = 7
        self.window.save()
        later_window, later_stamp = self.dates()
        self.assertEqual(later_window["end_date"], window["end_date"] + 7 * DAY)
        self.assertEqual(later_stamp["start_date"], stamp["start_date"] + 7 * DAY)
        self.assertEqual(later_stamp["end_date"], stamp["end_date"] + 7 * DAY)

    def test_a_plan_reads_it_and_keeps_its_order(self):
        user = make_user()
        uma = make_uma_banner(timeline=self.window)
        # Opens after the stamp and ends before it.
        between = make_uma_banner(timeline=make_timeline(
            name="Between", jp_start_date=opens(2025, 11, 20), jp_end_date=closes(2025, 11, 28)))
        rows = [
            make_planned_row(user, banner_uma=between, number_of_pulls=1, reserved_copies=0),
            make_planned_row(user, banner_step_up=self.stamp, number_of_pulls=1, reserved_copies=0),
            make_planned_row(user, banner_uma=uma, number_of_pulls=1, reserved_copies=0),
        ]
        emap = build_effective_date_maps()[BannerTimeline]
        end = emap[self.window.pk]["end_date"] + 37 * DAY
        self.assertEqual(planned_effective_start(rows[1], emap)["end_date"], end)
        # A scenario that starts between the window's end and the stamp's is reached.
        later = make_timeline(name="Later", jp_start_date=opens(2025, 12, 1), jp_end_date=closes(2025, 12, 9))
        scenario = Scenario.objects.create(name="New scenario", banner_timeline=later)
        snapshot, reached = plan_gallery.snapshot_from_plan(
            plans.get_active_plan(user), include_notes=False, include_income=False)
        self.assertEqual([row["banner_step_up"] for row in snapshot["rows"]], [None, self.stamp.pk, None])
        self.assertEqual(snapshot["ends"][1], end.isoformat())
        self.assertEqual(reached, scenario)


class PaidBannerEndCleanTests(CalculatorTestCase):

    def refused(self, stamp):
        with self.assertRaises(ValidationError) as caught:
            stamp.full_clean()
        return set(caught.exception.error_dict)

    def test_an_end_needs_a_start_on_the_same_server(self):
        jp_only = make_timeline(jp_start_date=opens(2025, 11, 10), jp_end_date=closes(2025, 11, 19))
        stamp = make_stamp_banner(timeline=jp_only, jp_end_date=closes(2025, 12, 26))
        stamp.full_clean()  # must not raise
        stamp.global_end_date = closes(2028, 12, 1)
        self.assertEqual(self.refused(stamp), {"global_end_date"})
        no_jp = make_stamp_banner(timeline=make_timeline(), jp_end_date=closes(2025, 12, 26))
        self.assertEqual(self.refused(no_jp), {"jp_end_date"})

    def test_it_cannot_end_before_the_window_opens(self):
        window = make_timeline(jp_start_date=opens(2025, 11, 10), jp_end_date=closes(2025, 11, 19),
                               global_start_date=opens(2028, 10, 31), global_end_date=closes(2028, 11, 9))
        stamp = make_stamp_banner(
            timeline=window, jp_end_date=closes(2025, 11, 9), global_end_date=closes(2028, 10, 30))
        self.assertEqual(self.refused(stamp), {"jp_end_date", "global_end_date"})
        stamp.jp_end_date, stamp.global_end_date = closes(2025, 12, 26), closes(2028, 12, 1)
        stamp.full_clean()  # must not raise


class PaidBannerEndPayloadTests(CalculatorTestCase):
    """GET /calculator-data, for a guest and with the banner on a plan."""

    def setUp(self):
        self.window = make_timeline(name="Window", jp_start_date=opens(2025, 11, 10), jp_end_date=closes(2025, 11, 19),
                                    global_start_date=opens(2028, 10, 31), global_end_date=closes(2028, 11, 9))
        self.uma = make_uma_banner(timeline=self.window)
        self.stamp = make_stamp_banner(timeline=self.window)
        self.scout = make_paid_scout(timeline=self.window, is_shown=False)
        user = make_user()
        make_planned_row(user, banner_step_up=self.stamp, number_of_pulls=130, reserved_copies=0)
        make_planned_row(user, banner_uma=self.uma, number_of_pulls=50, reserved_copies=0)
        self.client = APIClient()
        self.client.force_authenticate(user=user)

    def load(self):
        public_payload_cache.invalidate()
        with CaptureQueriesContext(connection) as queries:
            body = self.client.get("/calculator-data").json()
        return body, len(queries)

    def test_empty_columns_are_the_windows_dates_exactly(self):
        body, _ = self.load()
        [window] = [row for row in body["banner_timeline_data"] if row["id"] == self.window.pk]
        planned = next(row["banner_step_up"] for row in body["user_planned_banner_data"] if row["banner_step_up"])
        for banner in (*body["banner_step_up_data"], *body["banner_step_up_hidden_data"], planned):
            self.assertIs(banner["own_end"], False)
            self.assertEqual({key: window[key] for key in banner["banner_timeline"]}, banner["banner_timeline"])

    def test_an_own_end_moves_that_banner_alone_and_costs_no_query(self):
        self.load()  # warm-up
        before, queries = self.load()
        BannerStepUp.objects.filter(pk=self.stamp.pk).update(jp_end_date=closes(2025, 12, 26))
        BannerStepUp.objects.filter(pk=self.scout.pk).update(global_end_date=closes(2028, 11, 20))
        after, queries_after = self.load()
        self.assertEqual(queries_after, queries)

        def served(row):
            return (row["own_end"], row["banner_timeline"]["start_date"], row["banner_timeline"]["end_date"],
                    row["banner_timeline"]["is_predicted"])

        stamp = (True, "2028-10-31T22:00:00Z", "2028-12-16T21:59:59Z", True)
        [shown], [hidden] = after["banner_step_up_data"], after["banner_step_up_hidden_data"]
        self.assertEqual(served(shown), stamp)
        self.assertEqual(served(hidden), (True, "2028-10-31T22:00:00Z", "2028-11-20T21:59:59Z", False))
        planned = next(row["banner_step_up"] for row in after["user_planned_banner_data"] if row["banner_step_up"])
        self.assertEqual(served(planned), stamp)
        for key in ("banner_timeline_data", "banner_uma_data", "anniversary_event_data"):
            self.assertEqual(before[key], after[key], key)
        order = [[row["id"] for row in body["user_planned_banner_data"]] for body in (before, after)]
        self.assertEqual(*order)

    def test_a_row_that_names_neither_column_can_be_added(self):
        # What the version still running during a deploy does.
        table = BannerStepUp._meta.db_table
        columns = ", ".join(
            f'"{field.column}"' for field in BannerStepUp._meta.concrete_fields
            if field.name not in ("id", "jp_end_date", "global_end_date")
        )
        with connection.cursor() as cursor:
            cursor.execute(f'INSERT INTO "{table}" (id, {columns}) '  # nosec
                           f'SELECT 9999, {columns} FROM "{table}" WHERE id = %s', [self.stamp.pk])
        row = BannerStepUp.objects.get(pk=9999)
        self.assertEqual((row.jp_end_date, row.global_end_date), (None, None))


class PaidBannerEndNewsTests(CalculatorTestCase):
    """The bell's "ends within a day"."""

    def setUp(self):
        self.now = timezone.now()
        self.user = make_user()
        self.window = make_timeline(name="Window", jp_start_date=opens(2025, 11, 10), jp_end_date=closes(2025, 11, 19),
                                    global_start_date=self.now - 9 * DAY, global_end_date=self.now + DAY / 2)
        self.stamp = make_stamp_banner(timeline=self.window, name="November Stamp Banner")
        make_planned_row(self.user, banner_step_up=self.stamp, number_of_pulls=130, reserved_copies=0)

    def ending(self, **columns):
        BannerStepUp.objects.filter(pk=self.stamp.pk).update(**columns)
        return [(item["key"], item["banner"]["title"], item["banner"]["ends_at"])
                for item in site_news.ending_soon(self.user, now=self.now)]

    def test_with_no_end_of_its_own_it_is_its_window(self):
        self.assertEqual(self.ending(), [(f"banner-{self.window.pk}-ending", "Window", self.window.global_end_date)])

    def test_its_window_ending_announces_nothing(self):
        self.assertEqual(self.ending(jp_end_date=closes(2025, 12, 26)), [])
        self.assertEqual(self.ending(global_end_date=self.now + 30 * DAY), [])

    def test_someone_who_planned_the_ordinary_banner_still_hears_of_the_window(self):
        make_planned_row(self.user, banner_uma=make_uma_banner(timeline=self.window), number_of_pulls=1,
                         reserved_copies=0)
        self.assertEqual([key for key, *_ in self.ending(global_end_date=self.now + 30 * DAY)],
                         [f"banner-{self.window.pk}-ending"])

    def test_its_own_confirmed_end_is_news_once_the_window_is_over(self):
        BannerTimeline.objects.filter(pk=self.window.pk).update(global_end_date=self.now - DAY)
        end = self.now + DAY / 4
        self.assertEqual(self.ending(global_end_date=end),
                         [(f"paid-banner-{self.stamp.pk}-ending", "November Stamp Banner", end)])

    def test_an_end_worked_out_from_jp_is_never_news(self):
        # One day after its window in JP, so the estimate is half a day from now.
        BannerTimeline.objects.filter(pk=self.window.pk).update(global_end_date=self.now - DAY / 2)
        self.assertEqual(self.ending(jp_end_date=closes(2025, 11, 20)), [])


class PaidBannerEndFiguresTests(CalculatorTestCase):
    """Analytics and Rankings: running after its window, in the month it ends itself."""

    def setUp(self):
        now = timezone.now()
        self.end = now + 40 * DAY
        window = make_timeline(name="Over", global_start_date=now - 20 * DAY, global_end_date=now - 5 * DAY)
        self.stamp = make_stamp_banner(timeline=window, global_end_date=self.end)
        self.step_up = make_step_up_banner(timeline=window)
        for name, banner in (("one", self.stamp), ("two", self.step_up)):
            make_planned_row(make_user(name), banner_step_up=banner, number_of_pulls=5, reserved_copies=0)
        self.emap = build_effective_date_maps()[BannerTimeline]

    def test_analytics(self):
        rows = {row["id"]: row for row in step_up_popularity(self.emap)}
        self.assertEqual((rows[self.stamp.pk]["status"], rows[self.stamp.pk]["end_date"]), ("running", self.end))
        self.assertEqual(rows[self.step_up.pk]["status"], "ended")
        self.assertEqual(live_banner_keys(banner_dates(self.emap)), {("step_up", self.stamp.pk)})
        self.assertEqual([(row["month"], row["step_up_planners"]) for row in demand_calendar(self.emap)],
                         [(f"{self.end:%Y-%m}", 1)])

    def test_rankings(self):
        body = APIClient().get("/rankings/pull-plans").json()
        # A free reader's list leaves out the ended ones, which the step-up is.
        self.assertEqual({row["id"]: row["status"] for row in body["banners"]}, {self.stamp.pk: "running"})
        self.assertEqual([row["month"] for row in body["demand"]], [f"{self.end:%Y-%m}"])
