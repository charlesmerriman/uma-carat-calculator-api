"""Event pictures (notes/carat-data-sheet-plan.md, PR 9): the list's names, and
the linker that gives rows with no picture the file named for them."""

from io import StringIO
from unittest.mock import patch

from django.core.management import call_command

from calculatorapi import event_art
from calculatorapi.models import EventKind, EventKindSchedule, LegendRaceEntry, Uma

from .base import CalculatorTestCase
from .test_story_events import _event

LISTING = {
    "legend_races": ["106401-banner.webp", "106401-logo.webp", "100901-logo.webp", "notes.txt"],
    "story_events": ["story-1023.webp", "story-1022.webp", "old-logo.png"],
    "event_kinds": ["trainer_skill_test.webp"],
}


def _listdir(folder):
    return [], LISTING.get(folder, [])


@patch.object(event_art.default_storage, "listdir", side_effect=_listdir)
class LinkEventArtTests(CalculatorTestCase):

    def setUp(self):
        EventKind.objects.create(slug="legend_race", name="Legend Race", schedule=EventKindSchedule.LEGEND_RACE)
        self.tst = EventKind.objects.create(slug="trainer_skill_test", name="Trainer Skill Test")
        legend = _event(game_id=None, kind="legend_race", working_name="16th Legend Race")
        self.palmer = LegendRaceEntry.objects.create(
            event=legend, uma=Uma.objects.create(name="Mejiro Palmer", game_id=106401, rarity=3))
        self.scarlet = LegendRaceEntry.objects.create(
            event=legend, order=1, uma=Uma.objects.create(name="Daiwa Scarlet", game_id=100901, rarity=3))
        self.leap = _event(game_id=1023, name="Leap into a New World!")
        self.teatime = _event(game_id=1022, name="Sweet Memories Teatime", image="story_events/hand-picked.webp")

    def test_rows_with_no_picture_get_theirs_and_a_hand_pick_is_kept(self, _listdir_mock):
        call_command("link_event_art", stdout=StringIO())
        for row in (self.palmer, self.scarlet, self.leap, self.teatime, self.tst):
            row.refresh_from_db()
        # The banner with the uma where there is one, else her name logo.
        self.assertEqual(self.palmer.image.name, "legend_races/106401-banner.webp")
        self.assertEqual(self.scarlet.image.name, "legend_races/100901-logo.webp")
        self.assertEqual(self.leap.image.name, "story_events/story-1023.webp")
        self.assertEqual(self.teatime.image.name, "story_events/hand-picked.webp")
        self.assertEqual(self.tst.image.name, "event_kinds/trainer_skill_test.webp")

    def test_a_race_on_its_logo_moves_to_a_banner_that_arrives_later(self, _listdir_mock):
        self.scarlet.image = "legend_races/100901-logo.webp"
        self.scarlet.save()
        LISTING["legend_races"].append("100901-banner.webp")
        try:
            call_command("link_event_art", stdout=StringIO())
        finally:
            LISTING["legend_races"].remove("100901-banner.webp")
        self.scarlet.refresh_from_db()
        self.assertEqual(self.scarlet.image.name, "legend_races/100901-banner.webp")

    def test_a_dry_run_changes_nothing_and_a_second_run_finds_nothing(self, _listdir_mock):
        out = StringIO()
        call_command("link_event_art", "--dry-run", stdout=out)
        self.assertIn("Would link 4 picture(s).", out.getvalue())
        self.leap.refresh_from_db()
        self.assertFalse(self.leap.image)
        call_command("link_event_art", stdout=StringIO())
        self.assertEqual(event_art.plan(), [])


class LinkSkipsTests(CalculatorTestCase):

    def test_a_space_that_cannot_be_listed_skips_the_link_never_the_deploy(self):
        out = StringIO()
        with patch.object(event_art.default_storage, "listdir", side_effect=OSError("down")):
            call_command("link_event_art", stdout=out)
        self.assertIn("skipped", out.getvalue())
