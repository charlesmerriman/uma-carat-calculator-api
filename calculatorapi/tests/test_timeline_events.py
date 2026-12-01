"""Any event on the Timeline, by its switch (notes/carat-data-sheet-plan.md,
PR 6): the rule (timeline_visibility), placement under a banner, the kind's
label and picture, and that the 80 kinds of row already shown still are."""

from django.test import override_settings

from calculatorapi import timeline_visibility
from calculatorapi.models import EventKind, StoryEvent

from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import _dt, make_timeline
from .test_story_events import _event, _payload

@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class VisibilityRuleTests(CalculatorTestCase):
    """The owner's rule (2026-12-01): story events show by themselves, and so
    does anything with a picture; the switch always wins."""

    def setUp(self):
        self.gift = EventKind.objects.create(slug="login_gift", name="Login gift")
        self.tst = EventKind.objects.create(slug="trainer_skill_test", name="Trainer Skill Test",
                                            image="event_kinds/tst.png")

    def _shown(self):
        return set(timeline_visibility.shown_events().values_list("working_name", flat=True))

    def test_the_rule_for_each_kind_with_and_without_a_picture_and_each_switch(self):
        for kind in ("story", "main_story", "anniversary", "special"):
            _event(game_id=None, kind=kind, working_name=f"built-in {kind}")
        _event(game_id=None, kind="login_gift", working_name="gift, no picture")
        _event(game_id=None, kind="login_gift", working_name="gift, own picture", image="story_events/gift.png")
        _event(game_id=None, kind="trainer_skill_test", working_name="test, kind picture")
        _event(game_id=None, kind="login_gift", working_name="gift, shown", show_on_timeline=True)
        _event(game_id=None, kind="story", working_name="story, hidden", show_on_timeline=False)
        _event(game_id=None, kind="trainer_skill_test", working_name="test, hidden", show_on_timeline=False)
        self.assertEqual(self._shown(), {
            "built-in story", "built-in main_story", "built-in anniversary", "built-in special",
            "gift, own picture", "test, kind picture", "gift, shown",
        })
        hidden = set(timeline_visibility.hidden_events().values_list("working_name", flat=True))
        self.assertEqual(hidden, {"gift, no picture", "story, hidden", "test, hidden"})


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class TimelinePayloadTests(CalculatorTestCase):

    def setUp(self):
        self.first = make_timeline(name="First", global_start_date=_dt(2026, 12, 1, 22),
                                   global_end_date=_dt(2026, 12, 10, 21, 59, 59))
        self.second = make_timeline(name="Second", global_start_date=_dt(2026, 12, 10, 22),
                                    global_end_date=_dt(2026, 12, 20, 21, 59, 59))
        EventKind.objects.create(slug="trainer_skill_test", name="Trainer Skill Test", order=80,
                                 image="event_kinds/tst.png")

    def test_an_unlinked_event_sits_under_the_banner_running_at_its_start(self):
        event = _event(game_id=None, kind="trainer_skill_test", working_name="Trainer Skill Test",
                       global_start_at=_dt(2026, 12, 14, 22), global_end_at=_dt(2026, 12, 17, 21, 59, 59),
                       carat_amount=2000)
        (row,) = _payload()
        self.assertEqual((row["id"], row["banner_timeline"]), (event.pk, self.second.pk))
        self.assertEqual((row["kind"], row["kind_label"], row["kind_order"]),
                         ("trainer_skill_test", "Trainer Skill Test", 80))
        # No picture of its own: the kind's.
        self.assertIn("tst", row["image"])
        self.assertEqual(row["start_date"], "2026-12-14T22:00:00Z")

    def test_an_event_that_cannot_be_placed_is_not_sent(self):
        _event(game_id=None, kind="trainer_skill_test", working_name="Long ago", global_start_at=_dt(2020, 1, 1, 22))
        _event(game_id=None, kind="trainer_skill_test", working_name="No date")
        self.assertEqual(_payload(), [])

    def test_a_linked_event_keeps_its_banner_and_its_own_picture(self):
        event = _event(banner=self.first, name="Sweet Memories Teatime", image="story_events/logo.png")
        (row,) = _payload()
        self.assertEqual(row["banner_timeline"], self.first.pk)
        self.assertIn("logo", row["image"])
        self.assertIsNone(row["kind_label"])
        self.assertEqual(StoryEvent.objects.get().pk, event.pk)
