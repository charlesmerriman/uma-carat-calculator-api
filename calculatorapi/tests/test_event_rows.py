"""The event row's new columns, the kinds table and a Legend Race event's races
(notes/carat-data-sheet-plan.md, PR 1). The schema, both admins, and that
NOTHING a player gets has changed: no code reads the new columns yet."""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from calculatorapi.models import (
    CustomUser, EventKind, EventKindSchedule, LaterDaysAt, LegendRaceEntry, StartHour, StoryEvent,
    StoryEventKind, Uma, event_kind_choices,
)
from calculatorapi.models.story_event import validate_other_rewards

from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import _dt, make_timeline
from .test_site_admin_engine import EngineTestCase
from .test_story_events import EVENT_FORM_UNTOUCHED, _event, _payload


def _kind(slug="login_gift", name="Login gift", **fields):
    return EventKind.objects.create(slug=slug, name=name, **fields)


class EventKindRuleTests(CalculatorTestCase):
    """A kind is a row editors add; three rules keep the events of a kind from
    being stranded (`StoryEvent.kind` is text, so the database protects none)."""

    def test_a_slug_cannot_shadow_a_built_in_kind(self):
        for built_in in StoryEventKind.values:
            with self.assertRaises(ValidationError, msg=built_in):
                EventKind(slug=built_in, name="Shadow").full_clean()
        EventKind(slug="login_gift", name="Login gift").full_clean()

    def test_the_choices_are_the_built_in_kinds_then_the_table(self):
        _kind()
        self.assertEqual(
            event_kind_choices(),
            [*StoryEventKind.choices, ("login_gift", "Login gift")],
        )

    def test_a_slug_in_use_cannot_change(self):
        kind = _kind()
        kind.slug = "login_gifts"
        kind.full_clean()            # nothing uses it yet
        kind.refresh_from_db()
        _event(game_id=None, kind="login_gift", working_name="Countdown to New Year's")
        kind.slug = "login_gifts"
        with self.assertRaises(ValidationError) as caught:
            kind.full_clean()
        self.assertIn("slug", caught.exception.message_dict)

    def test_a_kind_in_use_cannot_be_deleted(self):
        kind = _kind()
        event = _event(game_id=None, kind="login_gift")
        with self.assertRaises(ProtectedError):
            kind.delete()
        event.delete()
        kind.delete()
        self.assertFalse(EventKind.objects.exists())


class EventRowRuleTests(CalculatorTestCase):

    def test_a_new_event_pays_everything_at_its_start_and_decides_nothing(self):
        event = _event()
        self.assertEqual(
            (event.payout_days, event.first_day_carats, event.later_days_at, event.start_hour),
            (1, 0, LaterDaysAt.START_TIME, StartHour.RELEASE),
        )
        self.assertEqual((event.in_income, event.show_on_timeline, event.sheet_key), (False, None, ""))
        self.assertEqual((event.other_rewards, event.extra_links, event.jp_link), ([], [], ""))

    def test_a_kind_is_a_built_in_one_or_a_row_of_the_table(self):
        event = _event(game_id=None, kind="login_gift")
        with self.assertRaises(ValidationError) as caught:
            event.full_clean()
        self.assertIn("kind", caught.exception.message_dict)
        _kind()
        event.full_clean()
        for built_in in StoryEventKind.values:
            StoryEvent(kind=built_in).full_clean()

    def test_the_first_day_part_cannot_exceed_the_total(self):
        event = _event(carat_amount=6000, first_day_carats=3000, payout_days=10)
        event.full_clean()
        event.first_day_carats = 6001
        with self.assertRaises(ValidationError):
            event.full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            event.save()

    def test_a_sheet_row_makes_one_event_and_a_blank_key_any_number(self):
        _event(game_id=None, working_name="By hand")
        _event(game_id=None, working_name="Also by hand")
        _event(game_id=None, sheet_key="Login_Gifts|2024-12-27|Countdown")
        with self.assertRaises(IntegrityError), transaction.atomic():
            _event(game_id=None, sheet_key="Login_Gifts|2024-12-27|Countdown")

    def test_other_rewards_are_labels_and_whole_amounts(self):
        validate_other_rewards([])
        validate_other_rewards([{"label": "Gold", "amount": 100000}, {"label": "Alarm Clock", "amount": 0}])
        for bad in (
            {"label": "Gold"}, [{"label": "Gold"}], [{"label": "", "amount": 1}],
            [{"label": "Gold", "amount": -1}], [{"label": "Gold", "amount": 1.5}],
            [{"label": "Gold", "amount": True}], [{"label": "Gold", "amount": 1, "note": "x"}],
        ):
            with self.assertRaises(ValidationError, msg=bad):
                validate_other_rewards(bad)

    def test_a_legend_race_event_holds_its_races_in_order(self):
        _kind("legend_race", "Legend Race", schedule=EventKindSchedule.LEGEND_RACE)
        event = _event(game_id=None, kind="legend_race", working_name="16th Legend Race: Arima Kinen")
        palmer = Uma.objects.create(name="Mejiro Palmer", game_id=106401, rarity=3)
        scarlet = Uma.objects.create(name="Daiwa Scarlet", game_id=100901, rarity=3)
        LegendRaceEntry.objects.create(event=event, uma=scarlet, order=1, carat_amount=250)
        LegendRaceEntry.objects.create(event=event, uma=palmer, order=0, carat_amount=250)
        self.assertEqual([race.uma.name for race in event.legend_races.all()], ["Mejiro Palmer", "Daiwa Scarlet"])
        # One uma has run in two events: no uniqueness on her.
        other = _event(game_id=None, kind="legend_race", working_name="46th Legend Race")
        LegendRaceEntry.objects.create(event=other, uma=palmer)


class NothingAPlayerGetsHasChangedTests(CalculatorTestCase):
    """PR 1 adds columns and reads none. The payload row is what it was, and
    the team's links and notes stay off every public route."""

    ROW_KEYS = {
        "id", "kind", "game_id", "name", "image", "banner_timeline",
        "start_date", "end_date", "claim_end_date", "is_predicted", "applied_offset_days",
        "carat_amount", "uma_ticket_amount", "support_ticket_amount",
        "ssr_shard_amount", "sr_shard_amount", "cards", "umas",
    }

    def setUp(self):
        self.banner = make_timeline(
            global_start_date=_dt(2026, 11, 9, 22), global_end_date=_dt(2026, 11, 23, 21, 59, 59))

    def test_the_payload_row_carries_none_of_the_new_columns(self):
        _event(
            banner=self.banner, name="Sweet Memories Teatime", carat_amount=2160,
            payout_days=4, in_income=True, other_rewards=[{"label": "Gold", "amount": 5}],
            jp_link="https://example.com/jp", editor_notes="Private.",
        )
        (row,) = _payload()
        self.assertEqual(set(row), self.ROW_KEYS)
        self.assertEqual(row["carat_amount"], 2160)
        body = self.client.get("/calculator-data").content.decode()
        self.assertNotIn("Private.", body)
        self.assertNotIn("example.com/jp", body)

    def test_a_hidden_event_still_shows_until_the_switch_is_read(self):
        # The switch is stored in PR 1 and read in a later PR: until then an
        # event set to Hide is sent like any other, so no row vanishes early.
        _event(banner=self.banner, show_on_timeline=False)
        self.assertEqual(len(_payload()), 1)

    def test_an_event_of_a_new_kind_is_not_sent_yet(self):
        # The live Timeline reads a kind it doesn't know as a story event, so
        # a login gift or a Legend Race event would be drawn under the wrong
        # label. Even with a banner, a picture and Show, they wait for the PR
        # that sends their label.
        _kind()
        _kind("legend_race", "Legend Race", schedule=EventKindSchedule.LEGEND_RACE)
        _event(game_id=None, kind="login_gift", working_name="Countdown to New Year's",
               banner=self.banner, carat_amount=750, show_on_timeline=True)
        legend = _event(game_id=None, kind="legend_race", working_name="16th Legend Race",
                        banner=self.banner, show_on_timeline=True)
        LegendRaceEntry.objects.create(
            event=legend, uma=Uma.objects.create(name="Mejiro Palmer", game_id=106401, rarity=3),
            carat_amount=250)
        special = _event(game_id=None, kind="special", working_name="A gift", banner=self.banner)
        self.assertEqual([row["id"] for row in _payload()], [special.pk])
        self.assertEqual(self.client.get("/calculator-data").status_code, 200)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class EventAdminTests(CalculatorTestCase):

    def setUp(self):
        self.client.force_login(CustomUser.objects.create_superuser(username="boss", password="x"))
        self.banner = make_timeline()

    def _form(self, **changes):
        return {
            "kind": "special", "game_id": "", "name": "", "working_name": "Countdown to New Year's",
            "jp_name": "", "banner_timeline": self.banner.pk,
            "global_start_at_0": "", "global_start_at_1": "", "global_end_at_0": "",
            "global_end_at_1": "", "global_claim_end_at_0": "", "global_claim_end_at_1": "",
            "jp_start_at_0": "", "jp_start_at_1": "", "jp_end_at_0": "", "jp_end_at_1": "",
            "carat_amount": 0, "uma_ticket_amount": 0, "support_ticket_amount": 0,
            "ssr_shard_amount": 0, "sr_shard_amount": 0,
            **EVENT_FORM_UNTOUCHED,
            "cards-TOTAL_FORMS": 0, "cards-INITIAL_FORMS": 0,
            "cards-MIN_NUM_FORMS": 0, "cards-MAX_NUM_FORMS": 1000,
            **changes,
        }

    def test_the_form_offers_every_kind_by_its_label(self):
        _kind()
        page = self.client.get(reverse("admin:calculatorapi_storyevent_add")).content.decode()
        for value, label in (("story", "Story event"), ("special", "Special event"), ("login_gift", "Login gift")):
            self.assertIn(f'<option value="{value}"', page)
            self.assertIn(label, page)
        for label in ("Automatic", "Show", "Hide"):
            self.assertIn(f">{label}</option>", page)

    def test_an_event_of_a_new_kind_saves_and_an_unknown_kind_is_refused(self):
        add = reverse("admin:calculatorapi_storyevent_add")
        refused = self.client.post(add, self._form(kind="login_gift"))
        self.assertEqual(refused.status_code, 200)
        self.assertFalse(StoryEvent.objects.exists())
        _kind()
        response = self.client.post(add, self._form(
            kind="login_gift", carat_amount=6000, first_day_carats=3000, payout_days=10,
            later_days_at="reset", in_income="on", show_on_timeline="false",
            jp_link="https://umamusume.jp/news/1",
        ))
        self.assertEqual(response.status_code, 302, response.content[:2000])
        event = StoryEvent.objects.get()
        self.assertEqual((event.kind, event.payout_days, event.first_day_carats), ("login_gift", 10, 3000))
        self.assertEqual((event.later_days_at, event.in_income, event.show_on_timeline), ("reset", True, False))
        self.assertEqual(event.source_count(), 1)

    def test_first_day_carats_above_the_total_is_a_form_error_not_a_crash(self):
        response = self.client.post(
            reverse("admin:calculatorapi_storyevent_add"), self._form(carat_amount=100, first_day_carats=101))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "First-day carats can&#x27;t be more than the event&#x27;s carats.")

    def test_the_list_names_each_kind_and_asks_nothing_per_row(self):
        _kind()
        url = reverse("admin:calculatorapi_storyevent_changelist")

        def events(start, stop):
            for number in range(start, stop):
                _event(game_id=None, kind="login_gift" if number % 2 else "story",
                       working_name=f"Event {number}", banner=self.banner,
                       jp_link="https://example.com/jp" if number % 3 == 0 else "")

        events(0, 4)
        self.client.get(url)  # warm the per-process caches (content types) first
        with CaptureQueriesContext(connection) as four:
            self.assertEqual(self.client.get(url).status_code, 200)
        events(4, 40)
        with CaptureQueriesContext(connection) as forty:
            response = self.client.get(url)
        self.assertContains(response, "Login gift")
        self.assertContains(response, "Story event")
        self.assertContains(response, 'href="https://example.com/jp"')
        self.assertContains(response, "Automatic")
        self.assertEqual(len(four), len(forty))

    def test_an_event_the_import_made_shows_its_kind_by_label_and_keeps_it(self):
        event = _event(banner=self.banner, name="Sweet Memories Teatime")
        url = reverse("admin:calculatorapi_storyevent_change", args=(event.pk,))
        page = self.client.get(url).content.decode()
        self.assertIn("Story event", page)
        self.assertNotIn('name="kind"', page)

    def test_a_legend_race_event_edits_races_where_others_edit_free_rewards(self):
        _kind("legend_race", "Legend Race", schedule=EventKindSchedule.LEGEND_RACE)
        legend = _event(game_id=None, kind="legend_race", working_name="16th Legend Race")
        plain = _event(game_id=None, kind="special", working_name="A gift")
        legend_page = self.client.get(
            reverse("admin:calculatorapi_storyevent_change", args=(legend.pk,))).content.decode()
        plain_page = self.client.get(
            reverse("admin:calculatorapi_storyevent_change", args=(plain.pk,))).content.decode()
        self.assertIn('name="legend_races-TOTAL_FORMS"', legend_page)
        self.assertNotIn('name="cards-TOTAL_FORMS"', legend_page)
        self.assertIn('name="cards-TOTAL_FORMS"', plain_page)
        self.assertNotIn('name="legend_races-TOTAL_FORMS"', plain_page)

    def test_the_kinds_pages(self):
        kind = _kind()
        used = _kind("race_missions", "Race missions")
        _event(game_id=None, kind="race_missions")
        listing = self.client.get(reverse("admin:calculatorapi_eventkind_changelist"))
        self.assertEqual(listing.status_code, 200)
        self.assertNotContains(listing, "delete_selected")
        change = self.client.get(reverse("admin:calculatorapi_eventkind_change", args=(kind.pk,)))
        self.assertEqual(change.status_code, 200)
        # Fixed once saved: the short name is shown, never offered as an input.
        self.assertNotContains(change, 'name="slug"')
        add = self.client.get(reverse("admin:calculatorapi_eventkind_add"))
        self.assertContains(add, 'name="slug"')
        # In use: no delete. Unused: deleted.
        def delete(row):
            url = reverse("admin:calculatorapi_eventkind_delete", args=(row.pk,))
            return self.client.post(url, {"post": "yes"}).status_code

        self.assertEqual(delete(used), 403)
        self.assertEqual(delete(kind), 302)
        self.assertEqual(list(EventKind.objects.values_list("slug", flat=True)), ["race_missions"])


class EventSiteAdminTests(EngineTestCase):
    """The same page through Admin mode's engine, which drives the Django
    admin's own form: the new fields cross as they are stored."""

    def test_the_switch_crosses_unset_and_comes_back_unset(self):
        event = _event(game_id=None, kind="special", working_name="A gift", banner=make_timeline())
        record = self.read("storyevent", event.pk)
        self.assertIsNone(record["values"]["show_on_timeline"])
        self.assertIn("Sources and notes", [section["title"] for section in record["layout"]])
        # A save that touches something else leaves the switch not set.
        response = self.patch("storyevent", event.pk, {
            "version": record["version"], "fields": {"editor_notes": "From the December stream."},
        })
        self.assertEqual(response.status_code, 200, response.content[:600])
        event.refresh_from_db()
        self.assertIsNone(event.show_on_timeline)
        self.assertEqual(event.editor_notes, "From the December stream.")

    def test_an_editor_hides_an_event_and_sets_it_back_to_automatic(self):
        event = _event(game_id=None, kind="special", working_name="A gift", banner=make_timeline())
        for value in (False, True, None):
            record = self.read("storyevent", event.pk)
            response = self.patch("storyevent", event.pk, {
                "version": record["version"], "fields": {"show_on_timeline": value},
            })
            self.assertEqual(response.status_code, 200, response.content[:600])
            event.refresh_from_db()
            self.assertIs(event.show_on_timeline, value)

    def test_a_kind_from_the_table_is_a_choice_and_an_unknown_one_is_refused(self):
        _kind()
        event = _event(game_id=None, kind="special", working_name="A gift", banner=make_timeline())
        record = self.read("storyevent", event.pk)
        offered = [value for value, _label in record["fields"]["kind"]["choices"]]
        self.assertEqual(offered, [*StoryEventKind.values, "login_gift"])
        refused = self.patch("storyevent", event.pk, {
            "version": record["version"], "fields": {"kind": "raffle"},
        })
        self.assertEqual(refused.status_code, 400)
        saved = self.patch("storyevent", event.pk, {
            "version": record["version"], "fields": {"kind": "login_gift"},
        })
        self.assertEqual(saved.status_code, 200, saved.content[:600])
        event.refresh_from_db()
        self.assertEqual(event.kind, "login_gift")

    def test_a_kind_in_use_is_refused_on_the_site_too_and_an_unused_one_goes(self):
        used, spare = _kind(), _kind("raffle", "Raffle")
        _event(game_id=None, kind="login_gift")
        # Refused like a record the caller may not delete: never a crash from
        # the model's own guard.
        refused = self.api.delete(f"/site-admin/eventkind/{used.pk}", {"confirm": 1}, format="json")
        self.assertEqual(refused.status_code, 404, refused.content[:300])
        preview = self.api.get(f"/site-admin/eventkind/{spare.pk}/delete").json()
        gone = self.api.delete(
            f"/site-admin/eventkind/{spare.pk}", {"confirm": preview["total"]}, format="json")
        self.assertEqual(gone.status_code, 200, gone.content[:300])
        self.assertEqual(list(EventKind.objects.values_list("slug", flat=True)), ["login_gift"])

    def test_the_kinds_table_is_a_content_resource(self):
        kind = _kind()
        record = self.read("eventkind", kind.pk)
        self.assertEqual(record["values"]["name"], "Login gift")
        # Fixed once saved, so the short name is not among the editable values.
        self.assertNotIn("slug", record["values"])
