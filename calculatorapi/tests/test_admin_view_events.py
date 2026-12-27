"""Every event in Admin view, with its switch (notes/carat-data-sheet-plan.md,
PR 8): the staff route for the hidden events and its gate, the checks that
know an event, "start from this one", and the switch on many rows."""

from calculatorapi.models import EventKind, EventKindSchedule, LegendRaceEntry, StoryEvent, Uma
from calculatorapi.site_admin import attention

from .factories import _dt, auth_client, make_timeline, make_user
from .test_site_admin_engine import EngineTestCase
from .test_story_events import _event


class HiddenEventsRouteTests(EngineTestCase):

    def setUp(self):
        super().setUp()
        EventKind.objects.create(slug="login_gift", name="Login gift")
        self.banner = make_timeline(global_start_date=_dt(2026, 12, 1, 22),
                                    global_end_date=_dt(2026, 12, 10, 21, 59, 59))
        self.shown = _event(banner=self.banner, name="Sweet Memories Teatime")
        self.gift = _event(game_id=None, kind="login_gift", working_name="Countdown",
                           global_start_at=_dt(2026, 12, 3, 22))
        self.hidden_story = _event(game_id=7, banner=self.banner, name="Hidden story", show_on_timeline=False)

    def test_it_answers_the_hidden_events_placed_and_every_switch(self):
        body = self.api.get("/site-admin/timeline/events").json()
        hidden = {row["id"]: row for row in body["hidden"]}
        self.assertEqual(set(hidden), {self.gift.pk, self.hidden_story.pk})
        self.assertEqual(hidden[self.gift.pk]["banner_timeline"], self.banner.pk)
        self.assertEqual(hidden[self.gift.pk]["kind_label"], "Login gift")
        self.assertEqual(body["switches"], {
            str(self.shown.pk): None, str(self.gift.pk): None, str(self.hidden_story.pk): False,
        })

    def test_nobody_else_gets_an_answer(self):
        player, _ = auth_client(make_user("player"))
        self.assertEqual(player.get("/site-admin/timeline/events").status_code, 404)
        self.assertEqual(self.client.get("/site-admin/timeline/events").status_code, 401)


class EventChecksTests(EngineTestCase):

    def _items(self, key):
        return {item["id"] for item in attention.BY_KEY[key].find(attention._Context())}  # pylint: disable=protected-access

    def test_no_picture_lists_shown_events_only(self):
        EventKind.objects.create(slug="login_gift", name="Login gift")
        story = _event(banner=make_timeline(), name="Story")
        _event(game_id=None, kind="login_gift", working_name="Gift")
        _event(game_id=9, banner=make_timeline(), name="Hidden", show_on_timeline=False)
        self.assertEqual(self._items("free-card-event-no-picture"), {story.pk})

    def test_undated_and_zero_reward_events_in_income(self):
        undated = _event(game_id=None, kind="special", working_name="Undated", in_income=True)
        zero = _event(game_id=None, kind="special", working_name="Zero", in_income=True,
                      global_start_at=_dt(2099, 1, 1, 22))
        _event(game_id=None, kind="special", working_name="Paid", in_income=True,
               global_start_at=_dt(2099, 1, 1, 22), carat_amount=100)
        _event(game_id=None, kind="special", working_name="Pays only hint books", in_income=True,
               global_start_at=_dt(2099, 1, 1, 22), hint_textbook_amount=4)
        self.assertEqual(self._items("event-undated"), {undated.pk})
        self.assertEqual(self._items("event-income-no-rewards"), {zero.pk})

    def test_a_legend_race_event_with_one_race(self):
        EventKind.objects.create(slug="legend_race", name="Legend Race", schedule=EventKindSchedule.LEGEND_RACE)
        lonely = _event(game_id=None, kind="legend_race", working_name="Lonely")
        LegendRaceEntry.objects.create(event=lonely, uma=Uma.objects.create(name="A", game_id=100101, rarity=3))
        self.assertEqual(self._items("legend-race-one-race"), {lonely.pk})


class StartFromThisTests(EngineTestCase):

    def test_a_new_event_starts_from_another_without_its_dates_or_names(self):
        EventKind.objects.create(slug="agnes_tachyon", name="Agnes Tachyon")
        last = _event(game_id=None, kind="agnes_tachyon", working_name="Sparks for Science 12",
                      carat_amount=1200, payout_days=4, ssr_shard_amount=3, in_income=True,
                      global_start_at=_dt(2026, 11, 1, 22), jp_link="https://example.com/jp",
                      other_rewards=[{"label": "Gold", "amount": 5}])
        values = self.api.get(f"/site-admin/storyevent/new?from={last.pk}").json()["values"]
        self.assertEqual((values["kind"], values["carat_amount"], values["payout_days"], values["ssr_shard_amount"]),
                         ("agnes_tachyon", 1200, 4, 3))
        self.assertTrue(values["in_income"])
        self.assertFalse(values["working_name"])
        self.assertFalse(values["jp_link"])
        self.assertIn(values["global_start_at"], (None, ""))
        # Without `from`, the plain empty form.
        self.assertEqual(self.api.get("/site-admin/storyevent/new").json()["values"]["carat_amount"], 0)


class SwitchOnManyRowsTests(EngineTestCase):

    def test_whole_kinds_at_once_including_back_to_automatic(self):
        first, second = _event(game_id=1, banner=make_timeline()), _event(game_id=2, banner=make_timeline())
        schema = self.api.get("/site-admin/schema").json()
        (resource,) = [entry for entry in schema["resources"] if entry.get("name") == "storyevent"]
        bulk = resource["bulk"]
        self.assertEqual(bulk[0]["choices"], [[None, "Automatic"], [True, "Show"], [False, "Hide"]])
        for value in (False, None):
            response = self.api.post("/site-admin/storyevent/actions/set-field",
                                     {"field": "show_on_timeline", "value": value, "ids": [first.pk, second.pk]},
                                     format="json")
            self.assertEqual(response.status_code, 200, response.content[:400])
            self.assertEqual(set(StoryEvent.objects.values_list("show_on_timeline", flat=True)), {value})
