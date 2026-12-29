"""Guaranteed scouts: the `scout` kind of BannerStepUp, and the switch that hides
a paid banner. The step-ups' own tests are in test_step_up.py."""

import datetime

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from calculatorapi import plan_gallery, plan_preview
from calculatorapi.analytics.banners import step_up_popularity
from calculatorapi.models import (
    BannerStepUp, BannerTimeline, SupportCard, UserPlannedBanner, UserStepUpSelection,
)
from calculatorapi.predictions import build_effective_date_maps
from calculatorapi.tests.base import PLAIN_TEST_STORAGES, CalculatorTestCase
from calculatorapi.tests.factories import (
    make_anniversary_event,
    make_paid_scout,
    make_planned_row,
    make_step_up_banner,
    make_timeline,
    make_uma_banner,
    make_user,
)
from calculatorapi.views.plan_public import plan_totals


class PaidScoutModelTests(CalculatorTestCase):
    """What a scout may leave out, and what a step-up still may not."""

    def test_a_scout_is_sold_once_each_and_a_step_up_five_steps_each(self):
        self.assertEqual(make_paid_scout(banner_count=9).max_steps, 9)
        self.assertEqual(make_step_up_banner(banner_count=3).max_steps, 15)

    def test_a_scout_needs_no_campaign(self):
        scout = make_paid_scout()
        scout.full_clean()  # must not raise
        self.assertIsNone(scout.jp_cutoff_date)

    def test_a_step_up_without_a_campaign_is_refused_by_the_form_and_the_database(self):
        timeline = make_timeline(name="Window")
        step_up = BannerStepUp(banner_timeline=timeline, name="No campaign")
        with self.assertRaises(ValidationError) as refused:
            step_up.full_clean()
        self.assertIn("anniversary_event", refused.exception.error_dict)
        with self.assertRaises(IntegrityError), transaction.atomic():
            step_up.save()

    def test_a_scout_with_a_campaign_still_has_to_run_in_one_of_its_parts(self):
        event = make_anniversary_event(name="Campaign", parts=(make_timeline(name="Part 1"),))
        scout = make_paid_scout(anniversary_event=event, timeline=make_timeline(name="Elsewhere"))
        with self.assertRaises(ValidationError) as refused:
            scout.full_clean()
        self.assertIn("banner_timeline", refused.exception.error_dict)

    def test_str_counts_scouts(self):
        row = make_planned_row(make_user(), banner_step_up=make_paid_scout(), number_of_pulls=3)
        self.assertIn("3 scouts", str(row))


class PaidScoutPayloadTests(CalculatorTestCase):
    """GET and PATCH /calculator-data."""

    def setUp(self):
        self.user = make_user()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _get(self):
        response = self.client.get("/calculator-data")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def _plan(self, *banners, scouts=2):
        return self.client.patch("/calculator-data", {
            "user_planned_banner_data": [
                {"number_of_pulls": scouts, "reserved_copies": 0, "banner_uma": None,
                 "banner_support": None, "banner_step_up": banner.id}
                for banner in banners
            ],
            "user_planned_purchase_data": [],
        }, format="json")

    def test_a_scout_with_no_campaign_keeps_every_key(self):
        make_paid_scout(name="Distance Scouts", groups="Sprint, Mile, Medium, Long")
        row = self._get()["banner_step_up_data"][0]
        self.assertEqual(row["kind"], "scout")
        self.assertEqual(row["groups"], "Sprint, Mile, Medium, Long")
        self.assertEqual(row["max_steps"], 4)
        # Present and null: a dotted source would have dropped the key.
        self.assertIn("jp_cutoff_date", row)
        self.assertIsNone(row["jp_cutoff_date"])
        self.assertIsNone(row["anniversary_event"])

    def test_a_step_up_is_served_as_it_was(self):
        event = make_anniversary_event(
            name="Anniversary", jp_cutoff_date=datetime.date(2026, 1, 30), parts=(make_timeline(name="Part 2"),),
        )
        make_step_up_banner(event=event, timeline=event.banner_timelines.first())
        row = self._get()["banner_step_up_data"][0]
        self.assertEqual((row["kind"], row["groups"]), ("step_up", ""))
        self.assertEqual((row["jp_cutoff_date"], row["max_steps"]), ("2026-01-30", 15))

    def test_the_price_of_a_scout_is_served(self):
        self.assertEqual(self._get()["calculation_constants"]["paid_scout_cost"], 1500)

    def test_a_hidden_banner_is_no_choice_but_can_still_be_looked_up(self):
        timeline = make_timeline(name="Shared Window")
        shown = make_paid_scout(name="Shown", timeline=timeline)
        hidden = make_paid_scout(name="Hidden", timeline=timeline, is_shown=False)
        body = self._get()
        self.assertEqual([row["id"] for row in body["banner_step_up_data"]], [shown.id])
        self.assertEqual([row["id"] for row in body["banner_step_up_hidden_data"]], [hidden.id])
        # Same shape, so one lookup serves both.
        self.assertEqual(
            set(body["banner_step_up_hidden_data"][0]), set(body["banner_step_up_data"][0]),
        )
        served = next(row for row in body["banner_timeline_data"] if row["id"] == timeline.id)
        self.assertEqual([(row["id"], row["kind"]) for row in served["banner_step_ups"]], [(shown.id, "scout")])

    def test_a_row_on_a_hidden_banner_still_loads_and_saves(self):
        scout = make_paid_scout()
        self.assertEqual(self._plan(scout).status_code, 200)
        BannerStepUp.objects.filter(pk=scout.pk).update(is_shown=False)
        row = self._get()["user_planned_banner_data"][0]
        self.assertEqual((row["banner_step_up"]["id"], row["number_of_pulls"]), (scout.id, 2))
        self.assertEqual(self._plan(scout, scouts=3).status_code, 200)
        self.assertEqual(UserPlannedBanner.objects.get(plan__user=self.user).number_of_pulls, 3)

    def test_scouts_follow_the_step_ups_inside_one_window(self):
        event = make_anniversary_event(name="Campaign", parts=(make_timeline(name="Part"),))
        timeline = event.banner_timelines.first()
        banners = [
            make_paid_scout(name="Support Scout", timeline=timeline),
            make_paid_scout(name="Uma Scout", card_type="uma", timeline=timeline),
            make_step_up_banner(event=event, timeline=timeline, name="Support Step-Up"),
        ]
        self.assertEqual(self._plan(*banners).status_code, 200)
        self.assertEqual(
            [row["banner_step_up"]["name"] for row in self._get()["user_planned_banner_data"]],
            ["Support Step-Up", "Uma Scout", "Support Scout"],
        )


class PaidScoutPicksTests(CalculatorTestCase):
    """A scout has no ten cards to pick."""

    def setUp(self):
        self.user = make_user()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.card = SupportCard.objects.create(name="SSR", rarity=3)
        self.scout = make_paid_scout()

    def _pick(self, slot=1):
        return self.client.patch("/calculator-data", {"user_step_up_selection_data": [
            {"banner_step_up": self.scout.id, "uma": None, "support": self.card.id, "slot": slot, "is_target": False},
        ]}, format="json")

    def test_a_pick_on_a_scout_is_refused(self):
        self.assertEqual(self._pick().status_code, 400)
        with self.assertRaises(ValidationError):
            UserStepUpSelection(user=self.user, banner_step_up=self.scout, support=self.card, slot=1).clean()

    def test_a_pick_saved_before_the_kind_changed_still_saves(self):
        # Every autosave resends the stored picks: a 400 here would stop the
        # person's whole plan from saving over an editor's correction.
        UserStepUpSelection.objects.create(user=self.user, banner_step_up=self.scout, support=self.card, slot=1)
        self.assertEqual(self._pick(slot=2).status_code, 200)


class PaidScoutTotalsTests(CalculatorTestCase):
    """Scouts are counted apart from pulls and from steps, wherever a plan is summed."""

    def setUp(self):
        self.user = make_user()
        self.scout = make_paid_scout()
        self.rows = [
            make_planned_row(self.user, banner_uma=make_uma_banner(), number_of_pulls=30),
            make_planned_row(self.user, banner_step_up=make_step_up_banner(), number_of_pulls=5),
            make_planned_row(self.user, banner_step_up=self.scout, number_of_pulls=3),
        ]

    def test_a_shared_plan(self):
        self.assertEqual(plan_totals(self.rows), (30, 5, 3))

    def test_a_posted_plan(self):
        rows = [
            {"banner_uma": row.banner_uma_id, "banner_step_up": row.banner_step_up_id,
             "number_of_pulls": row.number_of_pulls}
            for row in self.rows
        ]
        known = plan_gallery.known_banners([{"rows": rows}])
        self.assertEqual(known["paid_units"], {self.rows[1].banner_step_up_id: "steps", self.scout.id: "scouts"})
        self.assertEqual(plan_gallery.summary(rows, known), (3, 30, 5, 3))

    def test_the_words(self):
        counts = plan_preview.plan_counts
        self.assertEqual(counts(self.rows, 30, 5, 3), "30 pulls, 5 step-up steps and 3 paid scouts on 3 banners")
        self.assertEqual(counts(self.rows[1:], 0, 5, 1), "5 step-up steps and 1 paid scout on 2 banners")
        self.assertEqual(counts(self.rows[2:], 0, 0, 3), "3 paid scouts on 1 banner")
        self.assertEqual(counts(self.rows[:1], 0, 0, 0), "0 pulls on 1 banner")


class PaidScoutFiguresTests(CalculatorTestCase):
    """Analytics and the public Rankings."""

    def setUp(self):
        self.uma_banner = make_uma_banner()
        self.scout = make_paid_scout(name="New Year Scouts")
        user = make_user("planner")
        make_planned_row(user, banner_uma=self.uma_banner, number_of_pulls=100)
        make_planned_row(user, banner_step_up=self.scout, number_of_pulls=2)

    def _pull_plans(self):
        response = APIClient().get("/rankings/pull-plans")
        self.assertEqual(response.status_code, 200)
        return {(row["type"], row["id"]): row for row in response.json()["banners"]}

    def test_analytics_reads_a_scout_with_no_campaign(self):
        row = step_up_popularity(build_effective_date_maps()[BannerTimeline])[0]
        self.assertEqual((row["campaign"], row["kind"], row["total_steps"]), ("", "Guaranteed scout", 2))

    def test_rankings_count_scouts(self):
        self.assertEqual(self._pull_plans()[("step_up", self.scout.id)]["unit"], "scouts")

    def test_a_hidden_banner_is_in_no_list(self):
        BannerStepUp.objects.update(is_shown=False)
        rows = self._pull_plans()
        self.assertNotIn(("step_up", self.scout.id), rows)
        self.assertEqual(rows[("uma", self.uma_banner.id)]["also"], [])


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class PaidScoutAdminTests(CalculatorTestCase):
    """The admin forms with no campaign to read."""

    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser("editor", password="x"))
        self.scout = make_paid_scout()

    def test_the_list_and_the_form_open(self):
        for url in (
            reverse("admin:calculatorapi_bannerstepup_changelist"),
            reverse("admin:calculatorapi_bannerstepup_add"),
            reverse("admin:calculatorapi_bannerstepup_change", args=[self.scout.pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_any_window_is_offered_when_there_is_no_campaign(self):
        response = self.client.get(reverse("admin:calculatorapi_bannerstepup_change", args=[self.scout.pk]))
        field = response.context["adminform"].form.fields["banner_timeline"]
        self.assertIn(self.scout.banner_timeline, field.queryset)
