"""Mission logos (notes/carat-data-sheet-plan.md, PR 10): the campaign id a
Missions or Race Missions row gets from the game's campaign table, its logo,
and the kind switch that keeps the missions off the Timeline for now."""

from datetime import datetime, timezone
from io import StringIO
from unittest.mock import patch

from django.contrib import admin as django_admin
from django.core.management import call_command

from calculatorapi import event_art
from calculatorapi.campaign_import import plan_campaign_ids, write_campaign_ids
from calculatorapi.models import EventKind, StoryEvent
from calculatorapi.timeline_visibility import hidden_events, shown_events

from .base import CalculatorTestCase


def _utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def _campaign(campaign_id, start):
    return {"id": campaign_id, "start": start.isoformat(), "end": None}


class MissionKindsTestCase(CalculatorTestCase):

    def setUp(self):
        EventKind.objects.create(slug="missions", name="Missions", pictures_show=False)
        EventKind.objects.create(slug="race_missions", name="Race missions", pictures_show=False)

    @staticmethod
    def _row(kind="race_missions", **fields):
        return StoryEvent.objects.create(kind=kind, game_id=fields.pop("game_id", None), **fields)


class PlanCampaignIdsTests(MissionKindsTestCase):

    def _plan(self, global_campaigns=(), jp_campaigns=(), logos=frozenset({101, 102, 103, 104, 105})):
        return plan_campaign_ids(list(global_campaigns), list(jp_campaigns), logos=set(logos))

    def test_global_day_first_else_the_jp_day(self):
        ran = self._row(global_start_at=_utc(2026, 1, 6, 22), jp_start_at=_utc(2023, 1, 5, 22))
        # Not run on Global: the sheet import stores JP's day at 22:00 UTC, so
        # 2024-05-10 22:00 UTC is JP's 10 May, not the 11th a JST clock reads.
        ahead = self._row(jp_start_at=_utc(2024, 5, 10, 22))
        plan = self._plan(
            global_campaigns=[_campaign(101, _utc(2026, 1, 6, 22))],
            jp_campaigns=[_campaign(102, _utc(2024, 5, 10, 3))],   # 12:00 JST on the 10th
        )
        self.assertEqual({row.pk: diff["game_id"] for row, diff in plan["changed"]}, {ran.pk: 101, ahead.pk: 102})

    def test_one_to_one_per_kind(self):
        day = _utc(2026, 2, 1, 22)
        # Two rows of one kind on one day: neither gets the campaign.
        self._row(working_name="Part 1", global_start_at=day)
        self._row(working_name="Part 2", global_start_at=day)
        # A row whose campaign another row of its kind already holds.
        self._row(game_id=103, global_start_at=_utc(2026, 3, 1, 22))
        self._row(global_start_at=_utc(2026, 3, 1, 22))
        # The other kind may hold the same id.
        other = self._row(kind="missions", global_start_at=_utc(2026, 3, 1, 22))
        plan = self._plan(global_campaigns=[_campaign(101, day), _campaign(103, _utc(2026, 3, 1, 22))])
        self.assertEqual([(row.pk, diff["game_id"]) for row, diff in plan["changed"]], [(other.pk, 103)])
        self.assertEqual(plan["left"], {"two rows on one campaign": 2, "its campaign is another row's": 1})
        write_campaign_ids(plan)   # no clash on (kind, game_id)
        other.refresh_from_db()
        self.assertEqual(other.game_id, 103)

    def test_several_campaigns_none_and_no_logo_are_left(self):
        self._row(global_start_at=_utc(2026, 4, 1, 22))
        self._row(global_start_at=_utc(2026, 4, 2, 22))
        self._row(global_start_at=_utc(2026, 4, 3, 22))
        self._row()   # no date at all
        plan = self._plan(global_campaigns=[
            _campaign(104, _utc(2026, 4, 1, 22)), _campaign(105, _utc(2026, 4, 1, 22)),   # several
            _campaign(999, _utc(2026, 4, 3, 22)),                                         # no logo
        ])
        self.assertEqual(plan["changed"], [])
        self.assertEqual(plan["left"], {"several campaigns that day": 1, "no campaign that day": 2, "no date": 1})

    def test_a_row_with_an_id_keeps_it_and_other_kinds_are_never_touched(self):
        kept = self._row(game_id=999, global_start_at=_utc(2026, 5, 1, 22))
        story = StoryEvent.objects.create(kind="story", game_id=None, global_start_at=_utc(2026, 5, 1, 22))
        plan = self._plan(global_campaigns=[_campaign(101, _utc(2026, 5, 1, 22))])
        self.assertEqual(plan["changed"], [])
        self.assertEqual(plan["unchanged"], 1)
        kept.refresh_from_db()
        story.refresh_from_db()
        self.assertEqual((kept.game_id, story.game_id), (999, None))


def _listdir(folder):
    return [], {"story_events": ["campaign-101.webp", "story-1023.webp"]}.get(folder, [])


@patch.object(event_art.default_storage, "listdir", side_effect=_listdir)
class MissionLogoTests(MissionKindsTestCase):

    def test_the_logo_links_and_the_row_stays_off_the_timeline(self, _listdir_mock):
        row = self._row(game_id=101, global_start_at=_utc(2026, 6, 1, 22))
        call_command("link_event_art", stdout=StringIO())
        row.refresh_from_db()
        self.assertEqual(row.image.name, "story_events/campaign-101.webp")
        # Its kind keeps pictures off the Timeline: hidden, so Admin view shows it.
        self.assertFalse(shown_events().filter(pk=row.pk).exists())
        self.assertTrue(hidden_events().filter(pk=row.pk).exists())
        # The kind's switch turns the whole kind on; a row's own switch always wins.
        EventKind.objects.filter(slug="race_missions").update(pictures_show=True)
        self.assertTrue(shown_events().filter(pk=row.pk).exists())
        EventKind.objects.filter(slug="race_missions").update(pictures_show=False)
        row.show_on_timeline = True
        row.save()
        self.assertTrue(shown_events().filter(pk=row.pk).exists())

    def test_a_kind_with_pictures_on_still_shows_by_its_picture(self, _listdir_mock):
        EventKind.objects.create(slug="trainer_skill_test", name="Trainer Skill Test", image="event_kinds/tst.webp")
        row = self._row(kind="trainer_skill_test", global_start_at=_utc(2026, 6, 1, 22))
        self.assertTrue(shown_events().filter(pk=row.pk).exists())


class MissionKindsMatchTheSheetTests(CalculatorTestCase):

    def test_the_constant_is_the_sheet_tabs_kinds_and_they_start_hidden(self):
        from calculatorapi.event_sheet import TABS  # pylint: disable=import-outside-toplevel
        from calculatorapi.models.event_kind import MISSION_KINDS  # pylint: disable=import-outside-toplevel
        tabs = (TABS["Missions"], TABS["Race Missions"])
        self.assertEqual(tuple(tab.kind for tab in tabs), MISSION_KINDS)
        self.assertEqual([tab.pictures_show for tab in tabs], [False, False])


class MissionRowAdminTests(MissionKindsTestCase):

    def test_a_campaign_id_leaves_a_mission_row_editable(self):
        model_admin = django_admin.site._registry[StoryEvent]   # pylint: disable=protected-access
        mission = self._row(game_id=101)
        story = StoryEvent.objects.create(kind="story", game_id=1023)
        self.assertNotIn("global_start_at", model_admin.get_readonly_fields(None, mission))
        self.assertIn("global_start_at", model_admin.get_readonly_fields(None, story))
