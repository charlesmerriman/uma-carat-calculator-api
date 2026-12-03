"""Legend Race events on /calculator-data (notes/carat-data-sheet-plan.md, PR 7):
an event with its races, each dated by the fixed step, sorted by start, and
never on the Timeline."""

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from calculatorapi.event_art import is_name_logo
from calculatorapi.models import EventKind, EventKindSchedule, LegendRaceEntry, Uma
from calculatorapi.public_payload_cache import invalidate

from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import _dt
from .test_story_events import _event, _payload


def _legend_events():
    invalidate()
    return APIClient().get("/calculator-data").json()["legend_race_event_data"]


class LegendRaceEventPayloadTests(CalculatorTestCase):

    def setUp(self):
        EventKind.objects.create(slug="legend_race", name="Legend Race", schedule=EventKindSchedule.LEGEND_RACE)
        self.palmer = Uma.objects.create(name="Mejiro Palmer", game_id=106401, rarity=3)
        self.scarlet = Uma.objects.create(name="Daiwa Scarlet", game_id=100901, rarity=3)

    def _event(self, name, start, umas):
        event = _event(game_id=None, kind="legend_race", working_name=name, global_start_at=start,
                       carat_amount=250 * len(umas))
        for order, uma in enumerate(umas):
            LegendRaceEntry.objects.create(event=event, uma=uma, order=order, carat_amount=250, sr_shard_amount=1)
        return event

    def test_an_event_with_its_races_dated_by_the_step(self):
        self._event("16th Legend Race: Arima Kinen", _dt(2026, 10, 19, 22), [self.palmer, self.scarlet])
        (event,) = _legend_events()
        self.assertEqual(event["name"], "16th Legend Race: Arima Kinen")
        self.assertEqual((event["start_date"], event["end_date"]), ("2026-10-19T22:00:00Z", "2026-10-25T14:59:59Z"))
        self.assertEqual([race["name"] for race in event["races"]], ["Mejiro Palmer", "Daiwa Scarlet"])
        second = event["races"][1]
        self.assertEqual((second["start_date"], second["end_date"]), ("2026-10-22T15:00:00Z", "2026-10-25T14:59:59Z"))
        self.assertEqual((second["carat_amount"], second["sr_shard_amount"], second["game_id"]), (250, 1, 100901))
        self.assertIn("portrait_layers", second)

    # The picture's URL comes from the storage, and CI has no bucket.
    @override_settings(STORAGES=PLAIN_TEST_STORAGES)
    def test_a_name_logo_is_marked_so_the_site_adds_her_portrait(self):
        event = self._event("16th Legend Race", _dt(2026, 10, 19, 22), [self.palmer, self.scarlet])
        # Names only (no file written): the logo, and the banner with her in it.
        event.legend_races.filter(uma=self.palmer).update(image="legend_races/106401-logo.webp")
        event.legend_races.filter(uma=self.scarlet).update(image="legend_races/100901-banner.webp")
        logo, banner = _legend_events()[0]["races"]
        self.assertEqual((logo["image_is_logo"], banner["image_is_logo"]), (True, False))
        # A hand-picked file of any other name, or none, is not a logo.
        self.assertFalse(is_name_logo("legend_races/my-upload.webp"))
        self.assertFalse(is_name_logo(None))

    def test_it_sits_under_the_banner_running_at_its_start_unless_hidden(self):
        from .factories import make_timeline  # pylint: disable=import-outside-toplevel
        first = make_timeline(name="First", global_start_date=_dt(2026, 10, 15, 22),
                              global_end_date=_dt(2026, 10, 25, 21, 59, 59))
        make_timeline(name="Later", global_start_date=_dt(2026, 10, 26, 22),
                      global_end_date=_dt(2026, 11, 5, 21, 59, 59))
        event = self._event("16th Legend Race", _dt(2026, 10, 19, 22), [self.palmer, self.scarlet])
        (row,) = _legend_events()
        # The whole event under one banner, though its second race starts later.
        self.assertEqual((row["banner_timeline"], row["on_timeline"]), (first.pk, True))
        event.show_on_timeline = False
        event.save()
        self.assertFalse(_legend_events()[0]["on_timeline"])

    def test_sorted_by_start_undated_last_and_never_a_story_event_row(self):
        self._event("Later", _dt(2027, 1, 1, 22), [self.palmer])
        self._event("Undated", None, [self.scarlet])
        self._event("Sooner", _dt(2026, 12, 1, 22), [self.scarlet])
        self.assertEqual([event["name"] for event in _legend_events()], ["Sooner", "Later", "Undated"])
        # Their Timeline row is their own (banner_timeline), never a story event row.
        self.assertEqual(_payload(), [])

    def test_the_cost_does_not_grow_with_the_events(self):
        self._event("One", _dt(2027, 1, 1, 22), [self.palmer])
        _legend_events()   # a fresh database makes its one-off rows on first use
        invalidate()
        with CaptureQueriesContext(connection) as few:
            APIClient().get("/calculator-data")
        for number in range(8):
            self._event(f"More {number}", _dt(2027, 2, 1, 22), [self.palmer, self.scarlet])
        invalidate()
        with CaptureQueriesContext(connection) as many:
            APIClient().get("/calculator-data")
        self.assertEqual(len(few), len(many))
