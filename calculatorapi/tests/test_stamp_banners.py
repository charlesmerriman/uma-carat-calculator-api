"""Stamp Banners: the `stamp` kind of BannerStepUp. What it shares with the other
paid banner without a ladder is in test_paid_scouts.py."""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from calculatorapi import plan_gallery, plan_preview
from calculatorapi.analytics.banners import step_up_popularity
from calculatorapi.models import (
    BannerTimeline, CalculationConstants, SupportCard, UserPlannedBanner, UserStepUpSelection,
)
from calculatorapi.predictions import build_effective_date_maps
from calculatorapi.rankings_figures import STAMP_EDGES
from calculatorapi.tests.base import PLAIN_TEST_STORAGES, CalculatorTestCase
from calculatorapi.tests.factories import (
    make_anniversary_event,
    make_paid_scout,
    make_planned_row,
    make_stamp_banner,
    make_step_up_banner,
    make_timeline,
    make_uma_banner,
    make_user,
)
from calculatorapi.views.plan_public import plan_totals


class StampBannerModelTests(CalculatorTestCase):

    def test_it_holds_170_pulls_and_needs_no_campaign(self):
        stamp = make_stamp_banner()
        stamp.full_clean()  # must not raise
        self.assertEqual((stamp.max_steps, stamp.unit, stamp.jp_cutoff_date), (170, "pulls", None))

    def test_two_of_them_are_two_rows(self):
        stamp = make_stamp_banner()
        stamp.banner_count = 2
        with self.assertRaises(ValidationError) as refused:
            stamp.full_clean()
        self.assertIn("banner_count", refused.exception.error_dict)

    def test_a_campaign_it_names_still_has_to_run_it(self):
        event = make_anniversary_event(name="Campaign", parts=(make_timeline(name="Part 1"),))
        with self.assertRaises(ValidationError):
            make_stamp_banner(anniversary_event=event, timeline=make_timeline(name="Elsewhere")).full_clean()

    def test_str_counts_pulls(self):
        row = make_planned_row(make_user(), banner_step_up=make_stamp_banner(), number_of_pulls=130)
        self.assertIn("130 pulls", str(row))


class StampConstantsTests(CalculatorTestCase):

    def test_both_are_served(self):
        constants = APIClient().get("/calculator-data").json()["calculation_constants"]
        self.assertEqual((constants["stamp_pull_cost"], constants["stamp_odds"]), (150, [45, 35, 15, 3, 2]))

    def test_the_odds_have_to_add_up(self):
        constants = CalculationConstants.load()
        for odds in ([45, 35, 15, 3, 1], [50, 50], [45, 35, 15, 3, "2"]):
            constants.stamp_odds = odds
            with self.assertRaises(ValidationError, msg=odds) as refused:
                constants.full_clean()
            self.assertIn("stamp_odds", refused.exception.error_dict)
        constants.stamp_odds = [0, 100, 0, 0, 0]
        constants.full_clean()  # must not raise

    def test_a_row_that_names_neither_gets_both(self):
        # What the version still running during a deploy does.
        columns = ", ".join(
            f'"{field.column}"' for field in CalculationConstants._meta.concrete_fields
            if field.name not in ("id", "stamp_odds", "stamp_pull_cost")
        )
        table = CalculationConstants._meta.db_table
        CalculationConstants.load()
        with connection.cursor() as cursor:
            cursor.execute(f'INSERT INTO "{table}" (id, {columns}) SELECT 99, {columns} FROM "{table}"')  # nosec
        row = CalculationConstants.objects.get(pk=99)
        self.assertEqual((row.stamp_pull_cost, row.stamp_odds), (150, [45, 35, 15, 3, 2]))


class StampBannerPlanTests(CalculatorTestCase):
    """GET and PATCH /calculator-data, and the totals of a plan."""

    def setUp(self):
        self.user = make_user()
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.stamp = make_stamp_banner()

    def test_a_plan_on_it_saves_and_loads(self):
        response = self.client.patch("/calculator-data", {"user_planned_banner_data": [
            {"number_of_pulls": 130, "reserved_copies": 0, "banner_uma": None, "banner_support": None,
             "banner_step_up": self.stamp.id, "count_to": "start", "note": "All in"},
        ]}, format="json")
        self.assertEqual(response.status_code, 200)
        body = self.client.get("/calculator-data").json()
        row = body["user_planned_banner_data"][0]
        self.assertEqual((row["number_of_pulls"], row["count_to"], row["note"]), (130, "start", "All in"))
        self.assertEqual((row["banner_step_up"]["kind"], row["banner_step_up"]["max_steps"]), ("stamp", 170))
        self.assertIsNone(row["banner_step_up"]["anniversary_event"])
        self.assertEqual(UserPlannedBanner.objects.get(plan__user=self.user).number_of_pulls, 130)

    def test_it_has_no_ten_picks(self):
        card = SupportCard.objects.create(name="SSR", rarity=3)
        response = self.client.patch("/calculator-data", {"user_step_up_selection_data": [
            {"banner_step_up": self.stamp.id, "uma": None, "support": card.id, "slot": 1, "is_target": True},
        ]}, format="json")
        self.assertEqual(response.status_code, 400)
        with self.assertRaises(ValidationError):
            UserStepUpSelection(user=self.user, banner_step_up=self.stamp, support=card, slot=1).clean()

    def test_it_follows_the_other_paid_banners_of_its_window(self):
        event = make_anniversary_event(name="Campaign", parts=(make_timeline(name="Part"),))
        timeline = event.banner_timelines.first()
        banners = [
            make_stamp_banner(name="Stamp", timeline=timeline),
            make_paid_scout(name="Scout", timeline=timeline),
            make_step_up_banner(event=event, timeline=timeline, name="Step-Up"),
        ]
        response = self.client.patch("/calculator-data", {"user_planned_banner_data": [
            {"number_of_pulls": 1, "reserved_copies": 0, "banner_uma": None, "banner_support": None,
             "banner_step_up": banner.id} for banner in banners
        ]}, format="json")
        self.assertEqual(response.status_code, 200)
        served = self.client.get("/calculator-data").json()["user_planned_banner_data"]
        self.assertEqual([row["banner_step_up"]["name"] for row in served], ["Step-Up", "Scout", "Stamp"])

    def test_its_pulls_join_the_plans_pulls(self):
        rows = [
            make_planned_row(self.user, banner_uma=make_uma_banner(), number_of_pulls=30),
            make_planned_row(self.user, banner_step_up=make_step_up_banner(), number_of_pulls=5),
            make_planned_row(self.user, banner_step_up=self.stamp, number_of_pulls=130),
        ]
        self.assertEqual(plan_totals(rows), (160, 5, 0))
        posted = [
            {"banner_uma": row.banner_uma_id, "banner_step_up": row.banner_step_up_id,
             "number_of_pulls": row.number_of_pulls} for row in rows
        ]
        known = plan_gallery.known_banners([{"rows": posted}])
        self.assertEqual(plan_gallery.summary(posted, known), (3, 160, 5, 0))
        self.assertEqual(plan_preview.plan_counts(rows, 160, 5, 0), "160 pulls and 5 step-up steps on 3 banners")


class StampBannerFiguresTests(CalculatorTestCase):
    """Analytics and the public Rankings: 130 pulls are past what a step-up row may hold."""

    def setUp(self):
        self.stamp = make_stamp_banner()
        self.step_up = make_step_up_banner()
        for name, pulls in (("one", 130), ("two", 170), ("typo", 999_999_999)):
            make_planned_row(make_user(name), banner_step_up=self.stamp, number_of_pulls=pulls)
        make_planned_row(make_user("three"), banner_step_up=self.step_up, number_of_pulls=130)

    def test_analytics(self):
        rows = {row["id"]: row for row in step_up_popularity(build_effective_date_maps()[BannerTimeline])}
        stamp, step_up = rows[self.stamp.id], rows[self.step_up.id]
        self.assertEqual((stamp["kind"], stamp["unit"], stamp["total_steps"], stamp["excluded"]),
                         ("Stamp Banner", "pulls", 300, 1))
        # 130 steps are still a typo on a step-up.
        self.assertEqual((step_up["total_steps"], step_up["excluded"]), (0, 1))

    def test_rankings(self):
        response = APIClient().get("/rankings/pull-plans")
        self.assertEqual(response.status_code, 200)
        rows = {row["id"]: row for row in response.json()["banners"] if row["type"] == "step_up"}
        row = rows[self.stamp.id]
        self.assertEqual((row["unit"], row["median"]), ("pulls", 150))
        self.assertEqual(row["spread"], {"edges": list(STAMP_EDGES), "shares": [0, 0, 0, 0.5, 0, 0.5]})
        self.assertEqual(rows[self.step_up.id]["unit"], "steps")


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class StampBannerAdminTests(CalculatorTestCase):

    def test_the_pages_open(self):
        self.client.force_login(get_user_model().objects.create_superuser("editor", password="x"))
        stamp = make_stamp_banner()
        response = self.client.get(reverse("admin:calculatorapi_bannerstepup_changelist"))
        self.assertContains(response, "170 pulls")
        for url in (
            reverse("admin:calculatorapi_bannerstepup_change", args=[stamp.pk]),
            reverse("admin:calculatorapi_calculationconstants_change", args=[CalculationConstants.load().pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 200, url)
