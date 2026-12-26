"""Pull plans: the /plans routes, plan-scoped saving, copying, and the 0067 backfill."""

# A setUp that builds a scenario keeps one attribute per object under test,
# and plans touch enough of the app that one module covering them runs long.
# pylint: disable=too-many-instance-attributes,too-many-lines

import datetime
from importlib import import_module
from unittest import mock

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from calculatorapi import plans
from calculatorapi.models import (
    DEFAULT_PLAN_NAME,
    IncomeProfile,
    PLAN_CAP,
    Plan,
    Uma,
    UserPlannedBanner,
    UserPlannedPurchase,
    AnniversaryEventProduct,
)
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import (
    auth_client,
    make_anniversary_event,
    make_support_banner,
    make_uma_banner,
    make_user,
)


def _row(plan, banner, pulls=10, reserved=0):
    """A planned uma-banner row in `plan`, carrying the transitional `user` too."""
    return UserPlannedBanner.objects.create(
        user=plan.user, plan=plan, banner_uma=banner,
        number_of_pulls=pulls, reserved_copies=reserved,
    )


class ActivePlanTests(CalculatorTestCase):
    """plans.get_active_plan: every account has one plan to open on."""

    def setUp(self):
        self.user = make_user()

    def test_first_call_creates_the_main_plan(self):
        self.assertFalse(Plan.objects.filter(user=self.user).exists())

        plan = plans.get_active_plan(self.user)

        self.assertEqual(plan.name, DEFAULT_PLAN_NAME)
        self.assertTrue(plan.is_active)
        # And a second call finds it rather than making another.
        self.assertEqual(plans.get_active_plan(self.user).id, plan.id)
        self.assertEqual(Plan.objects.filter(user=self.user).count(), 1)

    def test_plans_with_none_active_promotes_the_oldest(self):
        oldest = Plan.objects.create(user=self.user, name="First")
        Plan.objects.create(user=self.user, name="Second")

        plan = plans.get_active_plan(self.user)

        self.assertEqual(plan.id, oldest.id)
        oldest.refresh_from_db()
        self.assertTrue(oldest.is_active)

    def test_a_second_active_plan_is_refused_by_the_database(self):
        Plan.objects.create(user=self.user, name="A", is_active=True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Plan.objects.create(user=self.user, name="B", is_active=True)

    def test_two_users_may_each_have_an_active_plan(self):
        other = make_user(username="other")
        Plan.objects.create(user=self.user, name="A", is_active=True)
        Plan.objects.create(user=other, name="A", is_active=True)  # no raise

    def test_rows_written_without_a_plan_are_adopted(self):
        """The deploy-window case: old code saved a row with a user and no plan."""
        banner = make_uma_banner()
        orphan = UserPlannedBanner.objects.create(
            user=self.user, banner_uma=banner, number_of_pulls=7,
        )

        plan = plans.get_active_plan(self.user)

        orphan.refresh_from_db()
        self.assertEqual(orphan.plan_id, plan.id)

    def test_set_active_moves_the_flag(self):
        first = plans.get_active_plan(self.user)
        second = Plan.objects.create(user=self.user, name="Second")

        plans.set_active_plan(second)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_active)
        self.assertTrue(second.is_active)


class PlansWithActiveTests(CalculatorTestCase):
    """plans.plans_with_active: the list and the active plan from one read,
    with every promise get_active_plan makes."""

    def setUp(self):
        self.user = make_user()

    def test_a_first_visit_creates_the_main_plan_and_lists_it(self):
        user_plans, active = plans.plans_with_active(self.user)

        self.assertEqual([plan.name for plan in user_plans], [DEFAULT_PLAN_NAME])
        self.assertTrue(active.is_active)
        self.assertIs(active, user_plans[0])
        self.assertEqual(Plan.objects.filter(user=self.user).count(), 1)

    def test_the_active_plan_is_picked_out_of_the_list_oldest_first(self):
        main = plans.get_active_plan(self.user)
        second = Plan.objects.create(user=self.user, name="Second")
        plans.set_active_plan(second)
        Plan.objects.create(user=make_user(username="other"), name="Theirs", is_active=True)

        user_plans, active = plans.plans_with_active(self.user)

        self.assertEqual([plan.id for plan in user_plans], [main.id, second.id])
        self.assertEqual(active.id, second.id)
        self.assertEqual(active.id, plans.get_active_plan(self.user).id)

    def test_plans_with_none_active_are_repaired_and_the_list_shows_it(self):
        oldest = Plan.objects.create(user=self.user, name="First")
        Plan.objects.create(user=self.user, name="Second")

        user_plans, active = plans.plans_with_active(self.user)

        self.assertEqual(active.id, oldest.id)
        self.assertEqual([plan.is_active for plan in user_plans], [True, False])

    def test_rows_written_without_a_plan_are_adopted(self):
        active = plans.get_active_plan(self.user)
        orphan = UserPlannedBanner.objects.create(
            user=self.user, banner_uma=make_uma_banner(), number_of_pulls=7,
        )

        plans.plans_with_active(self.user)

        orphan.refresh_from_db()
        self.assertEqual(orphan.plan_id, active.id)

    def test_it_is_three_queries_and_the_profile_and_posts_cost_none_after(self):
        main = plans.get_active_plan(self.user)
        main.income_profile = IncomeProfile.objects.create(user=self.user)
        main.save(update_fields=["income_profile"])
        Plan.objects.create(user=self.user, name="Second")

        # The plans (with their profiles), their gallery posts, and the
        # transitional planless-row UPDATE.
        with self.assertNumQueries(3):
            user_plans, active = plans.plans_with_active(self.user)
        with self.assertNumQueries(0):
            self.assertEqual(active.income_profile.user_id, self.user.id)
            for plan in user_plans:
                list(plan.gallery_posts.all())


class CopyPlanTests(CalculatorTestCase):
    """plans.copy_plan: what publishing and taking a plan will both be built on."""

    def setUp(self):
        self.user = make_user()
        self.source = plans.get_active_plan(self.user)
        self.uma_banner = make_uma_banner()
        self.support_banner = make_support_banner()
        _row(self.source, self.uma_banner, pulls=120, reserved=1)
        UserPlannedBanner.objects.create(
            user=self.user, plan=self.source,
            banner_support=self.support_banner, number_of_pulls=60,
        )

    def test_copy_carries_every_row_and_leaves_the_source_alone(self):
        copy = plans.copy_plan(self.source, owner=self.user, name="Copy")

        self.assertNotEqual(copy.id, self.source.id)
        self.assertFalse(copy.is_active)
        self.assertEqual(
            sorted(copy.banners.values_list(
                "banner_uma_id", "banner_support_id",
                "number_of_pulls", "reserved_copies",
            ), key=str),
            sorted(self.source.banners.values_list(
                "banner_uma_id", "banner_support_id",
                "number_of_pulls", "reserved_copies",
            ), key=str),
        )
        # New rows, not the same rows moved.
        self.assertEqual(self.source.banners.count(), 2)
        self.assertFalse(
            set(copy.banners.values_list("id", flat=True))
            & set(self.source.banners.values_list("id", flat=True))
        )

    def test_notes_survive_a_duplicate_but_never_cross_accounts(self):
        """A note is the author's private text; see plans.copy_plan()."""
        self.source.banners.filter(banner_uma=self.uma_banner).update(note="mine")

        duplicate = plans.copy_plan(self.source, owner=self.user, name="Copy")
        self.assertEqual(
            duplicate.banners.get(banner_uma=self.uma_banner).note, "mine",
        )

        taker = make_user(username="note-taker")
        taken = plans.copy_plan(self.source, owner=taker, name="Taken")
        self.assertEqual(taken.banners.count(), 2)
        self.assertFalse(taken.banners.exclude(note="").exists())

    def test_row_options_copy_everywhere_but_pull_history_stays_home(self):
        """The options are choices and cross accounts; pulls_already_made and
        free_pulls_left are the author's own game account and stay home."""
        self.source.banners.filter(banner_uma=self.uma_banner).update(
            tickets_to_use=3, paid_carat_use="discount",
            excluded_from_projection=True, pulls_already_made=120,
            free_pulls_left=50, daily_pulls_to_use=18, count_to="start")

        duplicate = plans.copy_plan(self.source, owner=self.user, name="Copy")
        row = duplicate.banners.get(banner_uma=self.uma_banner)
        self.assertEqual(
            (row.tickets_to_use, row.paid_carat_use, row.excluded_from_projection,
             row.pulls_already_made, row.free_pulls_left, row.daily_pulls_to_use,
             row.count_to),
            (3, "discount", True, 120, 50, 18, "start"),
        )

        taker = make_user(username="options-taker")
        row = plans.copy_plan(self.source, owner=taker, name="Taken").banners.get(
            banner_uma=self.uma_banner)
        self.assertEqual(
            (row.tickets_to_use, row.paid_carat_use, row.excluded_from_projection,
             row.daily_pulls_to_use, row.count_to),
            (3, "discount", True, 18, "start"),
        )
        self.assertEqual(row.pulls_already_made, 0)
        # None, not 0: the copier has every free pull, not none of them.
        self.assertIsNone(row.free_pulls_left)

    def test_odds_cards_copy_everywhere(self):
        """Card ids are catalogue facts, so unlike notes they cross accounts."""
        self.source.banners.filter(banner_uma=self.uma_banner).update(
            primary_card=7, second_card=9, primary_target=5)

        taker = make_user(username="odds-taker")
        for owner in (self.user, taker):
            copy = plans.copy_plan(self.source, owner=owner, name="Copy")
            row = copy.banners.get(banner_uma=self.uma_banner)
            self.assertEqual((row.primary_card, row.second_card), (7, 9))
            self.assertEqual(row.primary_target, 5)

    def test_copy_into_another_account_belongs_to_that_account(self):
        """The shape "take a published plan" will have."""
        taker = make_user(username="taker")

        copy = plans.copy_plan(self.source, owner=taker, name="Taken")

        self.assertEqual(copy.user_id, taker.id)
        self.assertEqual(copy.banners.count(), 2)
        self.assertEqual(
            set(copy.banners.values_list("user_id", flat=True)), {taker.id}
        )

    def test_editing_the_copy_does_not_touch_the_source(self):
        copy = plans.copy_plan(self.source, owner=self.user, name="Copy")
        copy.banners.update(number_of_pulls=1)
        self.assertEqual(
            sorted(self.source.banners.values_list("number_of_pulls", flat=True)),
            [60, 120],
        )


class PlanRouteTests(CalculatorTestCase):
    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.banner = make_uma_banner()

    def test_routes_require_sign_in(self):
        guest = APIClient()
        self.assertEqual(guest.get("/plans").status_code, 401)
        self.assertEqual(guest.post("/plans", {"name": "x"}, format="json").status_code, 401)
        self.assertEqual(guest.get("/plans/1").status_code, 401)

    def test_list_starts_with_the_main_plan(self):
        res = self.client.get("/plans")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.data), 1)
        self.assertEqual(res.data[0]["name"], DEFAULT_PLAN_NAME)
        self.assertTrue(res.data[0]["is_active"])
        # The whitelist: nothing about the owner rides along.
        self.assertEqual(
            set(res.data[0].keys()),
            {"id", "public_id", "name", "is_active", "income_profile_id",
             "is_shared", "share_stats", "share_notes", "copy_count", "post_public_id", "post_visibility",
             "updated_at"},
        )

    def test_create_blank(self):
        res = self.client.post("/plans", {"name": "  Whale   route "}, format="json")
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data["plan"]["name"], "Whale route")
        self.assertFalse(res.data["plan"]["is_active"])
        self.assertEqual(res.data["user_planned_banner_data"], [])
        # The Main plan exists beside it and is still the active one.
        self.assertEqual(Plan.objects.filter(user=self.user).count(), 2)

    def test_create_refuses_a_blank_name(self):
        res = self.client.post("/plans", {"name": "   "}, format="json")
        self.assertEqual(res.status_code, 400)

    def test_create_as_a_copy(self):
        main = plans.get_active_plan(self.user)
        _row(main, self.banner, pulls=200)

        res = self.client.post(
            "/plans", {"name": "Variant", "copy_from": main.id}, format="json"
        )

        self.assertEqual(res.status_code, 201)
        rows = res.data["user_planned_banner_data"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["number_of_pulls"], 200)
        self.assertEqual(rows[0]["plan"], res.data["plan"]["id"])

    def test_cannot_copy_someone_elses_plan(self):
        other = make_user(username="other")
        theirs = plans.get_active_plan(other)
        _row(theirs, self.banner)

        res = self.client.post(
            "/plans", {"name": "Stolen", "copy_from": theirs.id}, format="json"
        )

        self.assertEqual(res.status_code, 404)
        self.assertFalse(Plan.objects.filter(user=self.user, name="Stolen").exists())

    def test_the_cap_refuses_one_more(self):
        plans.get_active_plan(self.user)
        for index in range(PLAN_CAP - 1):
            res = self.client.post("/plans", {"name": f"Plan {index}"}, format="json")
            self.assertEqual(res.status_code, 201)

        res = self.client.post("/plans", {"name": "One too many"}, format="json")

        self.assertEqual(res.status_code, 400)
        self.assertEqual(Plan.objects.filter(user=self.user).count(), PLAN_CAP)

    def test_detail_returns_that_plans_rows_only(self):
        main = plans.get_active_plan(self.user)
        other = Plan.objects.create(user=self.user, name="Other")
        _row(main, self.banner, pulls=11)
        _row(other, self.banner, pulls=22)

        res = self.client.get(f"/plans/{other.id}")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            [row["number_of_pulls"] for row in res.data["user_planned_banner_data"]],
            [22],
        )

    def test_someone_elses_plan_is_a_404_on_every_method(self):
        other = make_user(username="other")
        theirs = plans.get_active_plan(other)
        _row(theirs, self.banner)

        self.assertEqual(self.client.get(f"/plans/{theirs.id}").status_code, 404)
        self.assertEqual(
            self.client.patch(
                f"/plans/{theirs.id}", {"name": "Mine now"}, format="json"
            ).status_code, 404)
        self.assertEqual(self.client.delete(f"/plans/{theirs.id}").status_code, 404)
        theirs.refresh_from_db()
        self.assertEqual(theirs.name, DEFAULT_PLAN_NAME)
        self.assertEqual(theirs.banners.count(), 1)

    def test_rename(self):
        main = plans.get_active_plan(self.user)
        res = self.client.patch(f"/plans/{main.id}", {"name": "F2P"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["name"], "F2P")

    def test_activate_switches_the_open_plan(self):
        main = plans.get_active_plan(self.user)
        other = Plan.objects.create(user=self.user, name="Other")

        res = self.client.patch(f"/plans/{other.id}", {"is_active": True}, format="json")

        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data["is_active"])
        main.refresh_from_db()
        self.assertFalse(main.is_active)
        # And /calculator-data now opens on it.
        self.assertEqual(self.client.get("/calculator-data").json()["active_plan_id"], other.id)

    def test_is_active_false_is_ignored(self):
        main = plans.get_active_plan(self.user)
        self.client.patch(f"/plans/{main.id}", {"is_active": False}, format="json")
        main.refresh_from_db()
        self.assertTrue(main.is_active)

    def test_delete_takes_the_rows_and_lands_on_a_survivor(self):
        main = plans.get_active_plan(self.user)
        other = Plan.objects.create(user=self.user, name="Other")
        _row(other, self.banner)
        plans.set_active_plan(other)

        res = self.client.delete(f"/plans/{other.id}")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["active_plan_id"], main.id)
        self.assertFalse(UserPlannedBanner.objects.filter(user=self.user).exists())

    def test_the_last_plan_cannot_be_deleted(self):
        main = plans.get_active_plan(self.user)
        res = self.client.delete(f"/plans/{main.id}")
        self.assertEqual(res.status_code, 400)
        self.assertTrue(Plan.objects.filter(id=main.id).exists())

    def test_delete_locks_the_plan_before_taking_its_rows(self):
        """The deadlock fix (board, 2026-10-28): plan row first, then the CASCADE."""
        plans.get_active_plan(self.user)
        other = Plan.objects.create(user=self.user, name="Other")
        _row(other, self.banner)
        rows_at_lock = []

        def spy(plan):
            rows_at_lock.append(UserPlannedBanner.objects.filter(plan=plan).count())
            return real_lock(plan)

        real_lock = plans.lock_plan
        with mock.patch.object(plans, "lock_plan", side_effect=spy):
            res = self.client.delete(f"/plans/{other.id}")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(rows_at_lock, [1])

    def test_a_delete_that_waited_on_another_lands_on_a_survivor(self):
        """A double click: the first delete finished while the second waited."""
        main = plans.get_active_plan(self.user)
        other = Plan.objects.create(user=self.user, name="Other")

        with mock.patch.object(plans, "lock_plan", side_effect=Plan.DoesNotExist):
            res = self.client.delete(f"/plans/{other.id}")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["active_plan_id"], main.id)


class LockPlanTests(CalculatorTestCase):
    """plans.lock_plan: the existence half (SQLite has no row locks to check)."""

    def test_a_live_plan_locks(self):
        plan = plans.get_active_plan(make_user())
        with transaction.atomic():
            plans.lock_plan(plan)

    def test_a_plan_deleted_meanwhile_is_missing(self):
        plan = plans.get_active_plan(make_user())
        Plan.objects.filter(pk=plan.pk).delete()
        with transaction.atomic(), self.assertRaises(Plan.DoesNotExist):
            plans.lock_plan(plan)


class PlanScopedSaveTests(CalculatorTestCase):
    """PATCH /calculator-data writes banner rows into the plan the body names."""

    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.banner = make_uma_banner()
        self.other_banner = make_uma_banner(name="Second Uma Banner")
        self.plan_a = plans.get_active_plan(self.user)
        self.plan_b = Plan.objects.create(user=self.user, name="B")
        self.row_a = _row(self.plan_a, self.banner, pulls=100)
        self.row_b = _row(self.plan_b, self.other_banner, pulls=200)

    def _patch(self, body):
        return self.client.patch("/calculator-data", body, format="json")

    def test_get_serves_the_active_plans_rows_and_the_plan_list(self):
        res = self.client.get("/calculator-data")
        self.assertEqual(res.json()["active_plan_id"], self.plan_a.id)
        self.assertEqual([p["name"] for p in res.json()["user_plans"]],
                         [DEFAULT_PLAN_NAME, "B"])
        self.assertEqual(
            [row["id"] for row in res.json()["user_planned_banner_data"]],
            [self.row_a.id],
        )

    def test_the_save_locks_its_plan_before_writing_anything(self):
        rows_at_lock = []

        def spy(plan):
            self.row_a.refresh_from_db()
            rows_at_lock.append((plan.id, self.row_a.number_of_pulls))
            return real_lock(plan)

        real_lock = plans.lock_plan
        with mock.patch.object(plans, "lock_plan", side_effect=spy):
            res = self._patch({
                "plan_id": self.plan_a.id,
                "user_planned_banner_data": [{"id": self.row_a.id, "number_of_pulls": 150}],
            })

        self.assertEqual(res.status_code, 200)
        self.assertEqual(rows_at_lock, [(self.plan_a.id, 100)])

    def test_a_save_that_waited_on_a_delete_404s_and_writes_nothing(self):
        """The plan was deleted while the save waited for its lock."""
        with mock.patch.object(plans, "lock_plan", side_effect=Plan.DoesNotExist):
            res = self._patch({
                "plan_id": self.plan_a.id,
                "user_planned_banner_data": [{"id": self.row_a.id, "number_of_pulls": 150}],
                "user_stats_data": {"current_carat": 12345},
            })

        self.assertEqual(res.status_code, 404)
        self.row_a.refresh_from_db()
        self.assertEqual(self.row_a.number_of_pulls, 100)
        self.user.refresh_from_db()
        self.assertNotEqual(self.user.current_carat, 12345)

    def test_a_late_save_for_plan_a_cannot_touch_plan_b(self):
        """The auto-save race: edit A, switch to B, THEN the 5 s timer fires.

        The body is A's rows and names A. B is active by the time it arrives.
        It must land in A, and B's rows must survive the delete-what-was-not-
        named step.
        """
        plans.set_active_plan(self.plan_b)

        res = self._patch({
            "plan_id": self.plan_a.id,
            "user_planned_banner_data": [
                {"id": self.row_a.id, "number_of_pulls": 150},
            ],
        })

        self.assertEqual(res.status_code, 200)
        self.row_a.refresh_from_db()
        self.row_b.refresh_from_db()  # still exists
        self.assertEqual(self.row_a.number_of_pulls, 150)
        self.assertEqual(self.row_b.number_of_pulls, 200)

    def test_an_empty_list_clears_only_the_named_plan(self):
        res = self._patch({"plan_id": self.plan_b.id, "user_planned_banner_data": []})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(self.plan_b.banners.exists())
        self.assertTrue(self.plan_a.banners.exists())

    def test_new_rows_land_in_the_named_plan(self):
        res = self._patch({
            "plan_id": self.plan_b.id,
            "user_planned_banner_data": [
                {"id": self.row_b.id},
                {"banner_uma": self.banner.id, "number_of_pulls": 30},
            ],
        })
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.plan_b.banners.count(), 2)
        self.assertEqual(self.plan_a.banners.count(), 1)

    def test_a_row_id_from_another_plan_is_not_found_and_nothing_is_saved(self):
        res = self._patch({
            "plan_id": self.plan_b.id,
            "user_stats_data": {"current_carat": 4242},
            "user_planned_banner_data": [
                {"id": self.row_a.id, "number_of_pulls": 1},
            ],
        })
        self.assertEqual(res.status_code, 404)
        # Rolled back whole: B kept the row the delete step had removed, A's
        # row is unchanged, and the stats written first did not persist.
        self.assertTrue(UserPlannedBanner.objects.filter(id=self.row_b.id).exists())
        self.row_a.refresh_from_db()
        self.assertEqual(self.row_a.number_of_pulls, 100)
        self.user.refresh_from_db()
        self.assertNotEqual(self.user.current_carat, 4242)

    def test_a_row_cannot_name_its_own_plan(self):
        """`plan` inside a row is read-only; only the top-level plan_id counts."""
        res = self._patch({
            "plan_id": self.plan_a.id,
            "user_planned_banner_data": [
                {"id": self.row_a.id},
                {"banner_uma": self.other_banner.id, "number_of_pulls": 5,
                 "plan": self.plan_b.id},
            ],
        })
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.plan_a.banners.count(), 2)
        self.assertEqual(self.plan_b.banners.count(), 1)

    def test_someone_elses_plan_id_is_a_404_and_writes_nothing(self):
        other = make_user(username="other")
        theirs = plans.get_active_plan(other)
        their_row = _row(theirs, self.banner, pulls=77)

        res = self._patch({"plan_id": theirs.id, "user_planned_banner_data": []})

        self.assertEqual(res.status_code, 404)
        self.assertTrue(UserPlannedBanner.objects.filter(id=their_row.id).exists())

    def test_a_non_numeric_plan_id_is_a_404_not_a_500(self):
        res = self._patch({"plan_id": "abc", "user_planned_banner_data": []})
        self.assertEqual(res.status_code, 404)

    def test_no_plan_id_means_the_active_plan(self):
        """A tab left open across the deploy: its bundle has never heard of plans."""
        res = self._patch({"user_planned_banner_data": []})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(self.plan_a.banners.exists())
        self.assertTrue(self.plan_b.banners.exists())

    def test_purchases_belong_to_the_account_not_the_plan(self):
        event = make_anniversary_event()
        product = AnniversaryEventProduct.objects.create(
            anniversary_event=event, name="Pack", product_type="carat_pack",
            usd_cost=10, paid_carat_amount=1500,
        )
        self._patch({
            "plan_id": self.plan_a.id,
            "user_planned_purchase_data": [{"product": product.id, "quantity": 1}],
        })
        plans.set_active_plan(self.plan_b)

        res = self.client.get("/calculator-data")

        self.assertEqual(res.json()["active_plan_id"], self.plan_b.id)
        self.assertEqual(len(res.json()["user_planned_purchase_data"]), 1)
        self.assertEqual(UserPlannedPurchase.objects.filter(user=self.user).count(), 1)

    def test_saving_rows_stamps_the_plan(self):
        before = Plan.objects.get(id=self.plan_b.id).updated_at
        self._patch({"plan_id": self.plan_b.id, "user_planned_banner_data": []})
        self.assertGreater(Plan.objects.get(id=self.plan_b.id).updated_at, before)


class MainPlanBackfillTests(CalculatorTestCase):
    """
    0067's RunPython, exercised against the live registry. The historical
    models it asks for have the same fields it reads, so it runs unchanged.
    """

    @staticmethod
    def _backfill():
        migration = import_module("calculatorapi.migrations.0067_backfill_main_plans")
        migration.backfill_main_plans(apps, None)

    def setUp(self):
        self.banner = make_uma_banner()
        self.other_banner = make_uma_banner(name="Second Uma Banner")

    def _orphan(self, user, banner, pulls=10):
        return UserPlannedBanner.objects.create(
            user=user, banner_uma=banner, number_of_pulls=pulls,
        )

    def test_each_user_with_rows_gets_one_active_main_plan_holding_them(self):
        alice = make_user(username="alice")
        bob = make_user(username="bob")
        self._orphan(alice, self.banner)
        self._orphan(alice, self.other_banner)
        self._orphan(bob, self.banner)

        self._backfill()

        for user, expected_rows in ((alice, 2), (bob, 1)):
            plan = Plan.objects.get(user=user)
            self.assertEqual(plan.name, "Main plan")
            self.assertTrue(plan.is_active)
            self.assertEqual(plan.banners.count(), expected_rows)
        self.assertFalse(UserPlannedBanner.objects.filter(plan__isnull=True).exists())

    def test_a_user_with_no_rows_gets_no_plan(self):
        idle = make_user(username="idle")
        self._backfill()
        self.assertFalse(Plan.objects.filter(user=idle).exists())

    def test_running_twice_changes_nothing(self):
        alice = make_user(username="alice")
        self._orphan(alice, self.banner)

        self._backfill()
        self._backfill()

        self.assertEqual(Plan.objects.filter(user=alice).count(), 1)

    def test_stray_rows_join_an_existing_active_plan(self):
        alice = make_user(username="alice")
        existing = Plan.objects.create(user=alice, name="Already here", is_active=True)
        self._orphan(alice, self.banner)

        self._backfill()

        self.assertEqual(Plan.objects.filter(user=alice).count(), 1)
        self.assertEqual(existing.banners.count(), 1)

    def test_reverse_detaches_rows_before_deleting_plans(self):
        """CASCADE is enforced in Python: delete the plans first and every
        planned banner goes with them."""
        alice = make_user(username="alice")
        row = self._orphan(alice, self.banner)
        self._backfill()

        migration = import_module("calculatorapi.migrations.0067_backfill_main_plans")
        migration.remove_plans(apps, None)

        self.assertFalse(Plan.objects.exists())
        row.refresh_from_db()
        self.assertIsNone(row.plan_id)


class IncomeProfileTests(CalculatorTestCase):
    """A plan may read its own stats block (an IncomeProfile) instead of the
    account's. The pointer is the only thing on the plan; the facts stay on
    rows the account owns, and never cross to another account."""

    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.user.current_carat = 5000
        self.user.daily_carat = True
        self.user.save()
        self.plan = plans.get_active_plan(self.user)

    def _patch_plan(self, plan, body):
        return self.client.patch(f"/plans/{plan.id}", body, format="json")

    def test_a_plan_reads_the_account_by_default(self):
        self.assertIsNone(self.plan.income_profile)
        self.assertIs(plans.stats_target(self.plan), self.plan.user)

    def test_attach_seeds_from_the_stats_the_plan_reads_today(self):
        plans.attach_income_profile(self.plan)

        profile = self.plan.income_profile
        self.assertIsNotNone(profile)
        self.assertEqual(profile.user_id, self.user.id)
        self.assertEqual(profile.current_carat, 5000)
        self.assertTrue(profile.daily_carat)
        self.assertIs(plans.stats_target(self.plan), profile)
        # Idempotent: a second attach keeps the same profile.
        plans.attach_income_profile(self.plan)
        self.assertEqual(IncomeProfile.objects.count(), 1)

    def test_attach_copies_skipped_race_events_and_they_diverge_after(self):
        self.user.skipped_race_events = {"champions_meeting": [4]}
        self.user.save()
        plans.attach_income_profile(self.plan)
        profile = self.plan.income_profile
        self.assertEqual(profile.skipped_race_events, {"champions_meeting": [4]})

        # The alt account changes its own skips; the account's are untouched.
        profile.skipped_race_events = {"league_of_heroes": [2]}
        profile.save()
        self.user.refresh_from_db()
        self.assertEqual(self.user.skipped_race_events, {"champions_meeting": [4]})

    def test_attach_keeps_the_balance_date_and_they_diverge_after(self):
        """Turning "separate resources" on changes no number, so the date the
        balances are from comes along; after that each block has its own."""
        moment = timezone.make_aware(datetime.datetime(2026, 12, 7, 12))
        self.user.balances_at = moment
        self.user.save()
        plans.attach_income_profile(self.plan)
        profile = self.plan.income_profile
        self.assertEqual(profile.balances_at, moment)

        profile.balances_at = None
        profile.save()
        self.user.refresh_from_db()
        self.assertEqual(self.user.balances_at, moment)

    def test_attach_from_a_plan_that_shares_a_profile_seeds_from_that_profile(self):
        """Duplicate keeps the pointer; turning it "on" for the copy (a no-op)
        and for a fresh plan whose target is a profile both read the profile."""
        plans.attach_income_profile(self.plan)
        self.plan.income_profile.current_carat = 77
        self.plan.income_profile.save()
        copy = plans.copy_plan(self.plan, owner=self.user, name="Copy")

        self.assertEqual(copy.income_profile_id, self.plan.income_profile_id)
        plans.attach_income_profile(copy)  # already has one: no new row
        self.assertEqual(IncomeProfile.objects.count(), 1)

    def test_detach_deletes_a_profile_nothing_else_uses(self):
        plans.attach_income_profile(self.plan)

        plans.detach_income_profile(self.plan)

        self.assertIsNone(self.plan.income_profile)
        self.assertFalse(IncomeProfile.objects.exists())
        # And the account's own numbers were never touched.
        self.user.refresh_from_db()
        self.assertEqual(self.user.current_carat, 5000)

    def test_detach_keeps_a_profile_another_plan_still_points_at(self):
        plans.attach_income_profile(self.plan)
        copy = plans.copy_plan(self.plan, owner=self.user, name="Copy")

        plans.detach_income_profile(self.plan)

        copy.refresh_from_db()
        self.assertIsNotNone(copy.income_profile)
        self.assertEqual(IncomeProfile.objects.count(), 1)

    def test_deleting_a_plan_drops_its_unshared_profile(self):
        other = Plan.objects.create(user=self.user, name="Other")
        plans.attach_income_profile(other)

        plans.delete_plan(other)

        self.assertFalse(IncomeProfile.objects.exists())

    def test_deleting_a_plan_keeps_a_shared_profile(self):
        plans.attach_income_profile(self.plan)
        copy = plans.copy_plan(self.plan, owner=self.user, name="Copy")

        plans.delete_plan(copy)

        self.assertEqual(IncomeProfile.objects.count(), 1)
        self.plan.refresh_from_db()
        self.assertIsNotNone(self.plan.income_profile)

    def test_a_copy_to_another_account_never_carries_the_pointer(self):
        """The rule that makes publish/take safe: nothing of the author's
        travels. The profile is the author's facts."""
        plans.attach_income_profile(self.plan)
        other = make_user(username="other")

        copy = plans.copy_plan(self.plan, owner=other, name="Taken")

        self.assertIsNone(copy.income_profile)
        self.assertIs(plans.stats_target(copy), other)
        self.assertEqual(IncomeProfile.objects.filter(user=other).count(), 0)

    def test_deleting_a_profile_never_takes_the_plans_rows(self):
        """Plan.income_profile is SET_NULL: an admin delete falls the plan back
        to the account's stats and leaves its banners alone."""
        banner = make_uma_banner()
        _row(self.plan, banner)
        plans.attach_income_profile(self.plan)

        self.plan.income_profile.delete()

        self.plan.refresh_from_db()
        self.assertIsNone(self.plan.income_profile)
        self.assertEqual(self.plan.banners.count(), 1)

    # The route ───────────────────────────────────────────────────────────────

    def test_patch_separate_income_true_then_false(self):
        res = self._patch_plan(self.plan, {"separate_income": True})
        self.assertEqual(res.status_code, 200)
        self.assertIsNotNone(res.data["income_profile_id"])
        self.assertEqual(IncomeProfile.objects.filter(user=self.user).count(), 1)

        res = self._patch_plan(self.plan, {"separate_income": False})
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.data["income_profile_id"])
        self.assertFalse(IncomeProfile.objects.exists())

    def test_patch_separate_income_must_be_a_boolean(self):
        res = self._patch_plan(self.plan, {"separate_income": "yes"})
        self.assertEqual(res.status_code, 400)
        self.assertFalse(IncomeProfile.objects.exists())

    def test_income_profile_id_cannot_be_written(self):
        """A body naming a profile is ignored: attaching by id is not a thing."""
        other = make_user(username="other")
        theirs = IncomeProfile.objects.create(user=other, current_carat=1)

        res = self._patch_plan(self.plan, {"income_profile_id": theirs.id})

        self.assertEqual(res.status_code, 200)
        self.plan.refresh_from_db()
        self.assertIsNone(self.plan.income_profile)

    def test_plan_fetch_carries_the_stats_the_plan_reads(self):
        """GET /plans/<id> delivers the target's stats with the rows, so a
        switch swaps both in one go. Same shape either way."""
        res = self.client.get(f"/plans/{self.plan.id}")
        self.assertEqual(res.data["user_stats_data"]["current_carat"], 5000)

        plans.attach_income_profile(self.plan)
        self.plan.income_profile.current_carat = 123
        self.plan.income_profile.save()
        res = self.client.get(f"/plans/{self.plan.id}")
        self.assertEqual(res.data["user_stats_data"]["current_carat"], 123)
        # The whitelist is identical for both blocks.
        own = self.client.get("/calculator-data").json()["user_stats_data"]
        self.assertEqual(set(own.keys()), set(res.data["user_stats_data"].keys()))

    def test_calculator_data_serves_the_active_plans_target(self):
        plans.attach_income_profile(self.plan)
        self.plan.income_profile.current_carat = 123
        self.plan.income_profile.save()

        res = self.client.get("/calculator-data")

        self.assertEqual(res.json()["user_stats_data"]["current_carat"], 123)
        self.assertEqual(res.json()["user_plans"][0]["income_profile_id"],
                         self.plan.income_profile_id)

    def test_stats_save_lands_on_the_plans_target_and_nowhere_else(self):
        plans.attach_income_profile(self.plan)
        own = Plan.objects.create(user=self.user, name="Own stats")

        res = self.client.patch("/calculator-data", {
            "plan_id": self.plan.id,
            "user_stats_data": {"current_carat": 42, "daily_carat": False},
        }, format="json")
        self.assertEqual(res.status_code, 200)
        self.plan.income_profile.refresh_from_db()
        self.user.refresh_from_db()
        self.assertEqual(self.plan.income_profile.current_carat, 42)
        self.assertFalse(self.plan.income_profile.daily_carat)
        self.assertEqual(self.user.current_carat, 5000)
        self.assertTrue(self.user.daily_carat)

        # The other direction: a plan without a profile writes the account.
        res = self.client.patch("/calculator-data", {
            "plan_id": own.id,
            "user_stats_data": {"current_carat": 9},
        }, format="json")
        self.assertEqual(res.status_code, 200)
        self.user.refresh_from_db()
        self.plan.income_profile.refresh_from_db()
        self.assertEqual(self.user.current_carat, 9)
        self.assertEqual(self.plan.income_profile.current_carat, 42)

    def test_a_bad_stats_value_is_rejected_for_a_profile_too(self):
        plans.attach_income_profile(self.plan)
        res = self.client.patch("/calculator-data", {
            "plan_id": self.plan.id,
            "user_stats_data": {"current_carat": "lots"},
        }, format="json")
        self.assertEqual(res.status_code, 400)


class ProfilePurchaseTests(CalculatorTestCase):
    """Planned purchases follow the plan's stats block: the account's own
    purchases for a plan without a profile, the profile's for a plan with one.
    plans.purchase_scope() is the one place that decides, and every route
    that reads or reconciles purchases goes through it."""

    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.plan = plans.get_active_plan(self.user)
        event = make_anniversary_event()
        self.pack = AnniversaryEventProduct.objects.create(
            anniversary_event=event, name="Pack", product_type="carat_pack",
            usd_cost=10, paid_carat_amount=1500,
        )
        self.selector = AnniversaryEventProduct.objects.create(
            anniversary_event=event, name="Uma selector",
            product_type="uma_selector", usd_cost=21, max_quantity=1,
        )
        self.uma = Uma.objects.create(name="Picked Uma")
        # Two account-level purchases: a pack, and a selector with a pick.
        self.account_pack = UserPlannedPurchase.objects.create(
            user=self.user, product=self.pack, quantity=2,
        )
        self.account_selector = UserPlannedPurchase.objects.create(
            user=self.user, product=self.selector, quantity=1, target_uma=self.uma,
        )

    def _patch(self, body):
        return self.client.patch("/calculator-data", body, format="json")

    @staticmethod
    def _product_ids(rows):
        return sorted(row["product"] for row in rows)

    def test_a_plan_without_a_profile_scopes_to_the_accounts_purchases(self):
        self.assertEqual(
            plans.purchase_scope(self.plan),
            {"user": self.user, "income_profile": None},
        )

    def test_attach_copies_the_purchases_the_plan_sees_today(self):
        plans.attach_income_profile(self.plan)

        profile = self.plan.income_profile
        copied = UserPlannedPurchase.objects.filter(income_profile=profile)
        self.assertEqual(copied.count(), 2)
        pack = copied.get(product=self.pack)
        self.assertEqual(pack.quantity, 2)
        self.assertEqual(pack.user_id, self.user.id)
        # The selector pick travels with the row.
        self.assertEqual(copied.get(product=self.selector).target_uma_id, self.uma.id)
        # The account's own rows are untouched and still the account's.
        self.assertEqual(
            UserPlannedPurchase.objects.filter(
                user=self.user, income_profile=None
            ).count(),
            2,
        )

    def test_a_duplicate_shares_the_profiles_purchases(self):
        """Duplicate keeps the pointer, so both plans see one set of purchases
        and turning the toggle "on" for the copy (a no-op) copies nothing."""
        plans.attach_income_profile(self.plan)
        profile = self.plan.income_profile
        copy = plans.copy_plan(self.plan, owner=self.user, name="Copy")

        self.assertEqual(plans.purchase_scope(copy)["income_profile"], profile)
        plans.attach_income_profile(copy)
        self.assertEqual(
            UserPlannedPurchase.objects.filter(income_profile=profile).count(), 2
        )
        self.assertEqual(UserPlannedPurchase.objects.count(), 4)

    def test_get_serves_the_active_plans_block(self):
        plans.attach_income_profile(self.plan)
        profile = self.plan.income_profile
        UserPlannedPurchase.objects.filter(income_profile=profile).delete()
        UserPlannedPurchase.objects.create(
            user=self.user, income_profile=profile, product=self.pack, quantity=7,
        )

        res = self.client.get("/calculator-data")
        self.assertEqual(res.status_code, 200)
        rows = res.json()["user_planned_purchase_data"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["quantity"], 7)

        # A plan without a profile is served the account's two.
        other = plans.create_plan(self.user, "Other")
        plans.set_active_plan(other)
        res = self.client.get("/calculator-data")
        self.assertEqual(
            self._product_ids(res.json()["user_planned_purchase_data"]),
            sorted([self.pack.id, self.selector.id]),
        )

    def test_plan_fetch_carries_the_purchases_the_plan_reads(self):
        plans.attach_income_profile(self.plan)
        profile = self.plan.income_profile
        UserPlannedPurchase.objects.filter(income_profile=profile).delete()
        UserPlannedPurchase.objects.create(
            user=self.user, income_profile=profile, product=self.selector, quantity=1,
        )
        other = plans.create_plan(self.user, "Other")

        res = self.client.get(f"/plans/{self.plan.id}")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            self._product_ids(res.data["user_planned_purchase_data"]), [self.selector.id]
        )
        res = self.client.get(f"/plans/{other.id}")
        self.assertEqual(
            self._product_ids(res.data["user_planned_purchase_data"]),
            sorted([self.pack.id, self.selector.id]),
        )

    def test_a_save_lands_on_the_plans_block_and_nowhere_else(self):
        plans.attach_income_profile(self.plan)
        profile = self.plan.income_profile

        # Replace the profile's copies with one new pack row.
        res = self._patch({
            "plan_id": self.plan.id,
            "user_planned_purchase_data": [{"product": self.pack.id, "quantity": 9}],
        })
        self.assertEqual(res.status_code, 200)
        profile_rows = UserPlannedPurchase.objects.filter(income_profile=profile)
        self.assertEqual(profile_rows.count(), 1)
        self.assertEqual(profile_rows.get().quantity, 9)
        self.assertEqual(profile_rows.get().user_id, self.user.id)
        # The account's own two rows survived untouched.
        self.assertEqual(
            UserPlannedPurchase.objects.filter(user=self.user, income_profile=None).count(),
            2,
        )
        self.account_pack.refresh_from_db()
        self.assertEqual(self.account_pack.quantity, 2)

    def test_an_empty_list_clears_only_the_named_plans_block(self):
        plans.attach_income_profile(self.plan)
        profile = self.plan.income_profile
        other = plans.create_plan(self.user, "Other")

        res = self._patch({"plan_id": other.id, "user_planned_purchase_data": []})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(
            UserPlannedPurchase.objects.filter(user=self.user, income_profile=None).exists()
        )
        self.assertEqual(
            UserPlannedPurchase.objects.filter(income_profile=profile).count(), 2
        )

    def test_a_row_id_from_the_other_block_is_not_found_and_nothing_is_saved(self):
        plans.attach_income_profile(self.plan)
        profile = self.plan.income_profile
        profile_row = UserPlannedPurchase.objects.filter(income_profile=profile).first()

        # The account's row id, sent in a body reconciled against the profile.
        res = self._patch({
            "plan_id": self.plan.id,
            "user_planned_purchase_data": [
                {"id": self.account_pack.id, "product": self.pack.id, "quantity": 1},
            ],
        })
        self.assertEqual(res.status_code, 404)
        # The transaction rolled the delete-then-lookup back: the profile's
        # rows are still there and the account's row was not edited.
        self.assertTrue(
            UserPlannedPurchase.objects.filter(id=profile_row.id).exists()
        )
        self.account_pack.refresh_from_db()
        self.assertEqual(self.account_pack.quantity, 2)

    def test_detach_takes_an_unshared_profiles_purchases_and_leaves_the_accounts(self):
        plans.attach_income_profile(self.plan)

        plans.detach_income_profile(self.plan)

        self.assertFalse(UserPlannedPurchase.objects.exclude(income_profile=None).exists())
        self.assertEqual(
            UserPlannedPurchase.objects.filter(user=self.user, income_profile=None).count(),
            2,
        )

    def test_detach_keeps_a_shared_profiles_purchases(self):
        plans.attach_income_profile(self.plan)
        profile = self.plan.income_profile
        plans.copy_plan(self.plan, owner=self.user, name="Copy")

        plans.detach_income_profile(self.plan)

        self.assertEqual(
            UserPlannedPurchase.objects.filter(income_profile=profile).count(), 2
        )

    def test_deleting_a_plan_drops_its_unshared_profiles_purchases(self):
        other = plans.create_plan(self.user, "Other")
        plans.attach_income_profile(other)

        plans.delete_plan(other)

        self.assertFalse(IncomeProfile.objects.exists())
        self.assertEqual(UserPlannedPurchase.objects.filter(user=self.user).count(), 2)

    def test_a_copy_to_another_account_reads_that_accounts_purchases(self):
        plans.attach_income_profile(self.plan)
        bob = make_user(username="bob")

        taken = plans.copy_plan(self.plan, owner=bob, name="Taken")

        self.assertEqual(plans.purchase_scope(taken), {"user": bob, "income_profile": None})
        self.assertFalse(UserPlannedPurchase.objects.filter(user=bob).exists())

    def test_a_profile_of_another_user_is_rejected_by_clean(self):
        bob = make_user(username="bob")
        bobs_profile = IncomeProfile.objects.create(user=bob)
        row = UserPlannedPurchase(
            user=self.user, income_profile=bobs_profile, product=self.pack, quantity=1,
        )
        with self.assertRaises(ValidationError):
            row.clean()

    def test_deleting_the_account_takes_every_block(self):
        plans.attach_income_profile(self.plan)
        self.assertEqual(UserPlannedPurchase.objects.count(), 4)

        self.user.delete()

        self.assertFalse(UserPlannedPurchase.objects.exists())
        self.assertFalse(IncomeProfile.objects.exists())
