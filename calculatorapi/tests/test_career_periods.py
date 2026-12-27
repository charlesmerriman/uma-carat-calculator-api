"""career_periods.py: when a career costs half the TP or its races pay more, and
which of the game's campaigns count (scripts/extract_master_snapshot.py)."""

import datetime
import json
import sqlite3
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from calculatorapi import career_periods
from calculatorapi.career_periods import JP_SNAPSHOT_DIR, REWARDS, TP
from calculatorapi.game_data_sources import SNAPSHOT_DIR
from calculatorapi.models import BannerTimeline, StoryEvent
from calculatorapi.predictions import build_effective_date_maps
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import _dt, make_timeline
from calculatorapi.tests.test_snapshot_scripts import load_script

DAY = 86_400
NEW_YEAR_WINDOW = 259_200


def _row(start, end, kind=TP, value=15, window=None):
    """One region's row, as _campaign_file reads it."""
    return {"start": start, "end": end, "effects": [(kind, value)],
            "window": datetime.timedelta(seconds=window) if window else None}


@contextmanager
def campaign_files(japan, in_global=None, corrections=()):
    """Stands in for the two committed files."""
    files = {JP_SNAPSHOT_DIR: japan, SNAPSHOT_DIR: in_global or {}}
    with mock.patch.object(career_periods, "_campaign_file", files.__getitem__), \
            mock.patch.object(career_periods, "JP_ONLY_CORRECTIONS", corrections):
        yield


def _resets(period):
    """How many daily resets (15:00 UTC) fall inside a period."""
    at = period["start"].replace(hour=15, minute=0, second=0)
    if at < period["start"]:
        at += datetime.timedelta(days=1)
    count = 0
    while at <= period["end"]:
        count, at = count + 1, at + datetime.timedelta(days=1)
    return count


class CareerCampaignExtractTests(SimpleTestCase):
    """Which rows of the game's campaign table say they change a career."""

    def _extract(self, rows):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute(
            "CREATE TABLE campaign_data (campaign_id INTEGER, target_type INTEGER, target_id INTEGER,"
            " effect_type_1 INTEGER, effect_value_1 INTEGER, open_flag_id INTEGER,"
            " start_time INTEGER, end_time INTEGER)")
        conn.executemany("INSERT INTO campaign_data VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
        module = load_script("extract_master_snapshot")
        return {row.pop("id"): row for row in module.extract_campaigns(conn)}

    def test_only_campaigns_everybody_gets_carry_an_effect(self):
        start = 1_700_000_000
        rows = self._extract([
            (10, 1, 0, 4, 15, 0, start, start + 43 * DAY),       # half TP
            (11, 1, 0, 1, 200, 0, start, start + 47 * DAY),      # doubled, the longest real one
            (12, 1, 2, 4, 15, 0, start, start + 10 * DAY),       # one scenario only
            (13, 1, 0, 1, 200, 97, start, start + 9_000 * DAY),  # returning players: its flag is no window
            (14, 1, 0, 1, 200, 0, start, start + 217 * DAY),     # the launch campaign
            (15, 1, 0, 2, 30, 0, start, start + 5 * DAY),        # another effect
            (16, 3, 0, 1, 200, 0, start, start + 5 * DAY),       # not a career
            (17, 1, 0, 1, 300, 18, start, start + 9_000 * DAY),  # New Year's triple
            (18, 11, 0, 0, NEW_YEAR_WINDOW, 0, start, start + 3 * DAY),
            (19, 1, 0, 4, 10, 0, start, start + 14 * DAY),       # a third of the TP
        ])
        effects = {key: {k: v for k, v in row.items() if k not in ("start", "end")} for key, row in rows.items()}
        self.assertEqual(effects, {
            10: {"effect": 4, "value": 15},
            11: {"effect": 1, "value": 200},
            12: {}, 13: {}, 14: {}, 15: {}, 16: {},
            17: {"effect": 1, "value": 300, "window_seconds": NEW_YEAR_WINDOW},
            18: {},
            19: {"effect": 4, "value": 10},
        })


class CareerPeriodDatingTests(SimpleTestCase):
    """The three ways a campaign gets its Global dates."""

    def test_globals_own_dates_win_over_japans(self):
        # 43 days in Japan, 46 on Global: Global's file is the answer.
        with campaign_files(
            japan={273: _row(_dt(2023, 2, 14, 3), _dt(2023, 3, 29, 2, 59, 59), REWARDS, 200)},
            in_global={273: _row(_dt(2026, 11, 21, 22), _dt(2027, 1, 6, 21, 59, 59), REWARDS, 200)},
        ):
            # Nothing of Japan's is left to predict but the changes that never end.
            self.assertEqual([row.id for row in career_periods.awaiting_global()],
                             [kind for kind, _, _ in career_periods.LASTING_CHANGES])
            periods = career_periods.dated_campaigns([], {}, {})
        self.assertEqual([(p["start"], p["end"], p["source"]) for p in periods],
                         [(_dt(2026, 11, 21, 22), _dt(2027, 1, 6, 21, 59, 59), "global")])
        self.assertEqual(_resets(periods[0]), 46)

    def test_a_period_starts_with_the_banner_of_its_japan_day(self):
        # Opened 12:00 on April 28 in Japan, closed 04:59:59 on May 18: 20 days.
        banners = [SimpleNamespace(id=1, jp_start_date=_dt(2023, 4, 28, 22)),
                   SimpleNamespace(id=2, jp_start_date=_dt(2023, 4, 28, 22)),
                   SimpleNamespace(id=3, jp_start_date=None)]
        dates = {1: {"start_date": _dt(2027, 1, 19, 22)}, 2: {"start_date": _dt(2027, 1, 18, 22)},
                 3: {"start_date": _dt(2027, 1, 1, 22)}}
        with campaign_files(japan={340: _row(_dt(2023, 4, 28, 3), _dt(2023, 5, 17, 19, 59, 59))}):
            # Predicted too, and the banner still wins.
            period, = career_periods.dated_campaigns(banners, dates, {340: {"start_date": _dt(2027, 1, 25, 22)}})
        self.assertEqual((period["start"], period["end"], period["source"]),
                         (_dt(2027, 1, 18, 22), _dt(2027, 2, 7, 21, 59, 59), "banner"))
        self.assertEqual(_resets(period), 20)

    def test_new_year_is_three_resets(self):
        # Dated to 2050 in both files. Global's own row starts on the reset itself.
        japan = {253: _row(_dt(2022, 12, 31, 20), _dt(2050, 12, 30, 19, 59, 59), REWARDS, 300, NEW_YEAR_WINDOW),
                 517: _row(_dt(2023, 12, 31, 20), _dt(2050, 12, 30, 19, 59, 59), REWARDS, 300, NEW_YEAR_WINDOW)}
        in_global = {253: _row(_dt(2026, 10, 26, 15), _dt(2050, 12, 31, 4, 59, 59), REWARDS, 300, NEW_YEAR_WINDOW)}
        with campaign_files(japan, in_global):
            now, later = career_periods.dated_campaigns([], {}, {517: {"start_date": _dt(2027, 7, 4, 22)}})
        self.assertEqual((now["start"], now["end"], _resets(now)),
                         (_dt(2026, 10, 26, 15), _dt(2026, 10, 29, 14, 59, 59), 3))
        self.assertEqual((later["start"], later["end"], _resets(later), later["source"]),
                         (_dt(2027, 7, 4, 22), _dt(2027, 7, 7, 21, 59, 59), 3, "predicted"))

    def test_a_correction_shares_its_campaigns_days(self):
        japan = {340: _row(_dt(2023, 4, 28, 3), _dt(2023, 5, 17, 19, 59, 59))}
        predicted = {340: {"start_date": _dt(2027, 1, 18, 22)}}
        with campaign_files(japan, corrections=((340, REWARDS, 200), (999, TP, 15))):
            periods = career_periods.career_periods([], {}, predicted)
        self.assertEqual([(p["kind"], p["value"]) for p in periods], [(TP, 15), (REWARDS, 200)])
        self.assertEqual(periods[0]["start"], periods[1]["start"])
        # And it follows Global's file once that has the campaign.
        in_global = {340: _row(_dt(2027, 1, 20, 22), _dt(2027, 2, 9, 21, 59, 59))}
        with campaign_files(japan, in_global, corrections=((340, REWARDS, 200),)):
            periods = career_periods.career_periods([], {}, predicted)
        self.assertEqual([(p["kind"], p["start"]) for p in periods],
                         [(TP, _dt(2027, 1, 20, 22)), (REWARDS, _dt(2027, 1, 20, 22))])

    def test_a_third_of_the_tp_is_a_tp_period_like_any_other(self):
        """New in Japan on 2026-12-28; its file sets a career's TP to 10 there, not 15."""
        japan = {1170: _row(_dt(2026, 12, 28, 3), _dt(2027, 1, 11, 2, 59, 59), TP, 10)}
        with campaign_files(japan):
            period, = career_periods.career_periods([], {}, {1170: {"start_date": _dt(2029, 9, 1, 22)}})
        self.assertEqual(period, {
            "kind": TP, "value": 10, "start": _dt(2029, 9, 1, 22), "end": _dt(2029, 9, 15, 21, 59, 59),
        })

    def test_a_campaign_with_no_date_is_left_out(self):
        with campaign_files(japan={340: _row(_dt(2023, 4, 28, 3), _dt(2023, 5, 17, 19, 59, 59))}):
            self.assertEqual(career_periods.career_periods([], {}, {}), [])


class LastingChangeTests(SimpleTestCase):
    """The three changes that start on a day and never end."""

    ANNIVERSARY, STEP = _dt(2024, 8, 24, 22), _dt(2024, 12, 19, 22)

    def _changes(self, banners, dates, predicted):
        return {change["kind"]: (change["value"], change["start"], change["source"])
                for change in career_periods.dated_changes(banners, dates, predicted)}

    def test_each_starts_with_the_banner_of_its_japan_day(self):
        banners = [SimpleNamespace(id=number, jp_start_date=start)
                   for number, start in ((1, self.ANNIVERSARY), (2, self.STEP))]
        dates = {1: {"start_date": _dt(2027, 12, 17, 22)}, 2: {"start_date": _dt(2028, 3, 11, 22)}}
        predicted = {kind: {"start_date": _dt(2030, 1, 1, 22)} for kind, _, _ in career_periods.LASTING_CHANGES}
        self.assertEqual(self._changes(banners, dates, predicted), {
            career_periods.MAX_REROLLS: (3, _dt(2027, 12, 17, 22), "banner"),
            career_periods.REROLL_PACK: (0, _dt(2027, 12, 17, 22), "banner"),
            career_periods.DAILY_PACK_REWARDS: (100, _dt(2028, 3, 11, 22), "banner"),
        })

    def test_with_no_banner_that_day_it_is_predicted_and_with_no_date_left_out(self):
        predicted = {career_periods.MAX_REROLLS: {"start_date": _dt(2027, 12, 18, 22)}}
        self.assertEqual(self._changes([], {}, predicted),
                         {career_periods.MAX_REROLLS: (3, _dt(2027, 12, 18, 22), "predicted")})

    def test_they_are_served_without_an_end_among_the_periods(self):
        japan = {340: _row(_dt(2023, 4, 28, 3), _dt(2023, 5, 17, 19, 59, 59))}
        predicted = {340: {"start_date": _dt(2027, 1, 18, 22)},
                     career_periods.REROLL_PACK: {"start_date": _dt(2027, 12, 17, 22)}}
        with campaign_files(japan):
            periods = career_periods.career_periods([], {}, predicted)
        self.assertEqual([(p["kind"], p["start"], p["end"]) for p in periods], [
            (TP, _dt(2027, 1, 18, 22), _dt(2027, 2, 7, 21, 59, 59)),
            (career_periods.REROLL_PACK, _dt(2027, 12, 17, 22), None),
        ])

    def test_the_reroll_day_is_the_games_own_for_that_anniversary(self):
        """Campaign 676: the 3.5th Anniversary's celebration missions, part 2."""
        rows = json.loads((JP_SNAPSHOT_DIR / career_periods.CAMPAIGNS_FILE).read_text(encoding="utf-8"))
        start, = (datetime.datetime.fromisoformat(row["start"]) for row in rows if row["id"] == 676)
        starts = {kind: jp_start for kind, _, jp_start in career_periods.LASTING_CHANGES}
        self.assertEqual({starts[career_periods.MAX_REROLLS], starts[career_periods.REROLL_PACK]}, {start})


class CommittedCampaignFileTests(SimpleTestCase):
    """The two files as they are committed, so a refresh that breaks one fails."""

    def test_every_career_campaign_is_a_known_kind_and_a_plausible_length(self):
        for folder in (SNAPSHOT_DIR, JP_SNAPSHOT_DIR):
            campaigns = career_periods._campaign_file(folder)  # pylint: disable=protected-access
            self.assertGreaterEqual(len(campaigns), 9)
            for campaign_id, row in campaigns.items():
                (kind, value), = row["effects"]
                with self.subTest(folder=folder.name, campaign=campaign_id):
                    self.assertIn((kind, value), {(TP, 15), (TP, 10), (REWARDS, 200), (REWARDS, 300)})
                    length = row["window"] or row["end"] - row["start"]
                    self.assertLessEqual(length, datetime.timedelta(days=60))


class CareerPeriodCalendarTests(CalculatorTestCase):
    """On the shared calendar, with the site's own prediction."""

    JAPAN = {
        1: _row(_dt(2025, 1, 31, 3), _dt(2025, 2, 10, 2, 59, 59)),
        2: _row(_dt(2025, 3, 1, 3), _dt(2025, 3, 11, 2, 59, 59), REWARDS, 200),
    }

    def setUp(self):
        make_timeline(name="Anchor", jp_start_date=_dt(2025, 1, 1, 22), jp_end_date=_dt(2025, 1, 8, 21, 59, 59),
                      global_start_date=_dt(2025, 6, 1, 22), global_end_date=_dt(2025, 6, 8, 21, 59, 59))
        # Campaign 1's day; campaign 2 has no banner.
        self.slipped = make_timeline(
            name="Slipped", jp_start_date=_dt(2025, 1, 31, 22), jp_end_date=_dt(2025, 2, 7, 21, 59, 59))
        self.later = make_timeline(
            name="Later", jp_start_date=_dt(2025, 3, 20, 22), jp_end_date=_dt(2025, 3, 27, 21, 59, 59))

    def _starts(self):
        maps = build_effective_date_maps(events=career_periods.awaiting_global())
        periods = career_periods.dated_campaigns(
            BannerTimeline.objects.all(), maps[BannerTimeline], maps[StoryEvent])
        return {period["id"]: period["start"] for period in periods}, maps[BannerTimeline]

    def test_an_offset_moves_a_period_and_a_period_moves_nothing(self):
        with campaign_files(self.JAPAN):
            before, with_periods = self._starts()
            self.slipped.schedule_offset_days = 7
            self.slipped.save()
            after, _ = self._starts()
        with campaign_files({}):
            self.slipped.schedule_offset_days = 0
            self.slipped.save()
            _, without_periods = self._starts()
        week = datetime.timedelta(days=7)
        self.assertEqual(after, {campaign_id: start + week for campaign_id, start in before.items()})
        self.assertEqual(set(before), {1, 2})
        self.assertEqual(with_periods, without_periods)

    def test_the_payload_carries_them_oldest_first_with_no_amounts(self):
        with campaign_files(self.JAPAN):
            rows = self.client.get("/calculator-data").json()["career_periods"]
        # The changes that never end are predicted off the same calendar, months later.
        self.assertEqual([(row["kind"], row["value"], row["end"] is None) for row in rows], [
            (career_periods.MAX_REROLLS, 3, True), (career_periods.REROLL_PACK, 0, True),
            (career_periods.DAILY_PACK_REWARDS, 100, True), (TP, 15, False), (REWARDS, 200, False),
        ])
        self.assertEqual(set(rows[0]), {"kind", "value", "start", "end"})
        self.assertTrue(rows[0]["start"].endswith("T22:00:00Z"))
