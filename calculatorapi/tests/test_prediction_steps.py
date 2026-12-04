"""The date prediction's working (`steps`, notes/data-lab-plan.md PR 2).

Two promises, each held on EVERY fixture the prediction tests already use, by
running those test classes again with the two functions wrapped:

1. Asking for the working changes no date: the maps with `steps` on equal the
   maps with it off.
2. The working ends on the date: a row's raw instant plus the offsets filed
   under it, snapped, is the row's date; and a rule's number is the difference
   of the two instants filed under it.

Then the working's own shape, on one calendar read from the database.
"""

import copy
import datetime
from unittest import mock

from calculatorapi import predictions, schedule_offsets
from calculatorapi.models import BannerTimeline, ChampionsMeeting, LeagueOfHeroes
from calculatorapi.predictions import build_effective_date_maps
from . import test_event_dates, test_predictions
from .base import CalculatorTestCase
from .factories import make_champions_meeting, make_timeline

_compute = predictions.compute_effective_dates
_apply = schedule_offsets.apply_schedule_offsets
ZERO = datetime.timedelta()


def _checked_compute(rows, **kwargs):
    """compute_effective_dates, run with and without the working."""
    rows = list(rows)
    plain = _compute(rows, **kwargs)
    steps = {}
    worked = _compute(rows, **kwargs, steps=steps)
    assert plain == worked, "asking for the steps changed a base date"
    for row_id, entry in plain.items():
        if entry["is_predicted"]:
            row = steps[row_id]
            assert row["raw_start"] == entry["raw_start"]
            # The raw start is the anchor's date plus the JP gap times the factor.
            assert row["anchor_global_start"] + row["jp_gap"] * row["factor"] == entry["raw_start"]
            assert row["base_start"] == entry["start_date"]
        else:
            assert row_id not in steps, "a confirmed or undated row has no working"
    return plain


def _checked_apply(emaps):
    """apply_schedule_offsets, run with and without the working, in place on
    the caller's maps as the real one is."""
    emaps = list(emaps)
    before = copy.deepcopy(emaps)
    twins = copy.deepcopy(emaps)
    _apply(emaps)
    steps = [{} for _ in twins]
    _apply(twins, steps=steps)
    assert emaps == twins, "asking for the steps changed a date"
    for emap, base, rows in zip(emaps, before, steps):
        for row_id, entry in emap.items():
            row = rows.get(row_id, {})
            offsets = row.get("offsets", [])
            total = sum((point["shift"] for point in offsets), ZERO)
            if not (entry["is_predicted"] and base[row_id]["start_date"] is not None):
                assert not offsets, "only a predicted, dated row is moved"
                continue
            if "raw_start" in entry:
                moved = schedule_offsets.snap_to_reset(entry["raw_start"] + total, hour=entry["start_hour"])
            else:
                moved = base[row_id]["start_date"] + total
            assert moved == entry["start_date"], "the offsets filed under a row do not end on its date"
            if entry.get("rule") is not None and "rule" in row:
                rule = row["rule"]
                if entry["rule_offset_days"] is None:
                    assert rule["target"] is None and rule["shift"] is None
                else:
                    assert rule["target"] - rule["own"] == rule["shift"]
                    assert schedule_offsets._in_days(rule["shift"]) == entry["rule_offset_days"]  # pylint: disable=protected-access


def _rerun(module, case):
    """`case` again, with the module's two imported functions wrapped."""
    patches = {}
    if hasattr(module, "compute_effective_dates"):
        patches["compute_effective_dates"] = _checked_compute
    if hasattr(module, "apply_schedule_offsets"):
        patches["apply_schedule_offsets"] = _checked_apply

    class Rerun(case):  # pylint: disable=too-few-public-methods
        def run(self, result=None):
            with mock.patch.multiple(module, **patches):
                return super().run(result)

    Rerun.__name__ = f"{case.__name__}WithSteps"
    Rerun.__qualname__ = Rerun.__name__
    Rerun.__module__ = __name__
    return Rerun


def _rerun_all():
    """Every test class of the two prediction test modules, run again."""
    reruns = {}
    for module in (test_predictions, test_event_dates):
        for name, case in list(vars(module).items()):
            if isinstance(case, type) and issubclass(case, CalculatorTestCase) and case.__module__ == module.__name__:
                reruns[f"{name}WithSteps"] = _rerun(module, case)
    return reruns


# Module-level names, so the test runner finds them.
globals().update(_rerun_all())


class StepsShapeTests(CalculatorTestCase):
    """What a row's working holds, read through build_effective_date_maps."""

    def setUp(self):
        day = datetime.timedelta(days=1)
        utc = datetime.timezone.utc
        jp = datetime.datetime(2023, 1, 20, 3, tzinfo=utc)
        self.anchor = make_timeline(
            name="Anchor", jp_start_date=jp, jp_end_date=jp + 10 * day,
            global_start_date=datetime.datetime(2026, 11, 4, 22, tzinfo=utc),
            global_end_date=datetime.datetime(2026, 11, 14, 21, 59, 59, tzinfo=utc),
        )
        self.slipped = make_timeline(
            name="Slipped", jp_start_date=jp + 30 * day, jp_end_date=jp + 40 * day, schedule_offset_days=3)
        self.reference = make_timeline(
            name="Reference", jp_start_date=jp + 60 * day, jp_end_date=jp + 75 * day)
        self.ruled = make_timeline(
            name="Ruled", jp_start_date=jp + 65 * day, jp_end_date=jp + 72 * day)
        BannerTimeline.objects.filter(pk=self.ruled.pk).update(
            offset_relative_to=self.reference, offset_reference_point="end", offset_own_point="end",
            offset_relative_days=0,
        )
        self.meeting = make_champions_meeting(
            name="CM", jp_start_date=jp + 90 * day, jp_end_date=jp + 97 * day)

    def test_the_maps_are_the_same_with_the_working_on(self):
        steps = {}
        self.assertEqual(build_effective_date_maps(), build_effective_date_maps(steps=steps))
        self.assertEqual(set(steps), {BannerTimeline, ChampionsMeeting, LeagueOfHeroes})

    def test_a_predicted_row_names_its_anchor_its_gap_and_its_factor(self):
        steps = {}
        maps = build_effective_date_maps(steps=steps)
        row = steps[BannerTimeline][self.slipped.pk]
        self.assertEqual(row["anchor_id"], self.anchor.pk)
        self.assertEqual(row["jp_gap"], datetime.timedelta(days=30))
        self.assertEqual(row["anchor_global_start"] + row["jp_gap"] * row["factor"], row["raw_start"])
        # Its own number is the one point that reaches it, from itself.
        self.assertEqual(
            row["offsets"],
            [{"model": BannerTimeline, "id": self.slipped.pk, "shift": datetime.timedelta(days=3), "rule": False}])
        self.assertEqual(maps[BannerTimeline][self.slipped.pk]["applied_offset_days"], 3)
        # A confirmed row has no working.
        self.assertNotIn(self.anchor.pk, steps[BannerTimeline])

    def test_a_rule_row_names_the_two_instants_its_number_came_from(self):
        steps = {}
        maps = build_effective_date_maps(steps=steps)
        entry = maps[BannerTimeline][self.ruled.pk]
        row = steps[BannerTimeline][self.ruled.pk]
        rule = row["rule"]
        self.assertEqual(rule["target"] - rule["own"], rule["shift"])
        self.assertEqual(round(rule["shift"] / datetime.timedelta(days=1), 2), entry["rule_offset_days"])
        self.assertTrue(entry["rule_met"])
        # Two points reach it: the earlier banner's 3 days, then its own rule.
        self.assertEqual([(point["id"], point["rule"]) for point in row["offsets"]],
                         [(self.slipped.pk, False), (self.ruled.pk, True)])
        # The reference's end as it stood when the rule was walked: its raw
        # end plus the 3 days already walked.
        reference = steps[BannerTimeline][self.reference.pk]
        self.assertEqual(rule["target"], reference["raw_end"] + datetime.timedelta(days=3))

    def test_a_point_on_one_calendar_is_filed_under_a_row_of_another(self):
        steps = {}
        build_effective_date_maps(steps=steps)
        # The meeting has no anchor of its own here, so it has no date and no
        # working; give it one and the banner's points reach it.
        ChampionsMeeting.objects.filter(pk=self.meeting.pk).update(schedule_offset_days=0)
        confirmed = make_champions_meeting(
            name="Confirmed CM", cm_number=2,
            jp_start_date=datetime.datetime(2023, 1, 10, 3, tzinfo=datetime.timezone.utc),
            jp_end_date=datetime.datetime(2023, 1, 17, 3, tzinfo=datetime.timezone.utc),
            global_start_date=datetime.datetime(2026, 10, 28, 22, tzinfo=datetime.timezone.utc),
            global_end_date=datetime.datetime(2026, 11, 3, 21, 59, 59, tzinfo=datetime.timezone.utc),
        )
        steps = {}
        build_effective_date_maps(steps=steps)
        self.assertNotIn(confirmed.pk, steps[ChampionsMeeting])
        sources = {(point["model"], point["id"]) for point in steps[ChampionsMeeting][self.meeting.pk]["offsets"]}
        self.assertEqual(sources, {(BannerTimeline, self.slipped.pk), (BannerTimeline, self.ruled.pk)})

    def test_a_rule_that_cannot_apply_says_so(self):
        # Pointing forwards: the reference starts later, so the rule is void.
        BannerTimeline.objects.filter(pk=self.slipped.pk).update(
            schedule_offset_days=0, offset_relative_to=self.reference, offset_reference_point="end",
            offset_own_point="end", offset_relative_days=0,
        )
        steps = {}
        maps = build_effective_date_maps(steps=steps)
        self.assertIsNone(maps[BannerTimeline][self.slipped.pk]["rule_offset_days"])
        self.assertEqual(
            steps[BannerTimeline][self.slipped.pk]["rule"], {"target": None, "own": None, "shift": None})
