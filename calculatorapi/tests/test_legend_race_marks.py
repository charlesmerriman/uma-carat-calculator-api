"""The umas a player marks on the Legend Races page (UserLegendRaceMark)."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from calculatorapi import plans, public_payload_cache
from calculatorapi.models import Uma, UserLegendRaceMark
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import auth_client, make_user

KEY = "user_legend_race_mark_data"


class LegendRaceMarkTests(CalculatorTestCase):
    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.plan = plans.get_active_plan(self.user)
        self.umas = [Uma.objects.create(name=name) for name in ("Hishi Amazon", "King Halo", "Daiwa Scarlet")]

    def _save(self, ids, **body):
        return self.client.patch("/calculator-data", {"plan_id": self.plan.id, KEY: ids, **body}, format="json")

    def _stored(self):
        return set(UserLegendRaceMark.objects.filter(user=self.user).values_list("uma_id", flat=True))

    def test_marks_are_saved_and_read_back_as_a_list_of_ids(self):
        first, second, _ = [uma.id for uma in self.umas]
        self.assertEqual(self._save([second, first, second]).status_code, 200)
        self.assertEqual(self.client.get("/calculator-data").json()[KEY], [first, second])

        self.assertEqual(self._save([second]).status_code, 200)
        self.assertEqual(self._stored(), {second})
        self._save([])
        self.assertEqual(self._stored(), set())

    def test_a_save_without_the_key_leaves_them_alone(self):
        self._save([self.umas[0].id])
        self.client.patch("/calculator-data", {"plan_id": self.plan.id, "user_planned_banner_data": []}, format="json")
        self._save(None)
        self.assertEqual(self._stored(), {self.umas[0].id})

    def test_an_uma_that_is_gone_never_costs_the_rest_of_the_save(self):
        gone = self.umas[2].id
        self.umas[2].delete()
        res = self._save([gone, self.umas[0].id], user_stats_data={"current_carat": 777})

        self.assertEqual(res.status_code, 200)
        self.assertEqual(self._stored(), {self.umas[0].id})
        self.user.refresh_from_db()
        self.assertEqual(self.user.current_carat, 777)

    def test_a_body_that_is_not_a_list_of_ids_is_refused_whole(self):
        self._save([self.umas[0].id])
        for bad in ("12", {"uma": 1}, ["x"], [0], [None], [[1]], [2**70], list(range(1, 2002))):
            with self.subTest(bad=str(bad)[:20]):
                res = self._save(bad, user_stats_data={"current_carat": 999})
                self.assertEqual(res.status_code, 400)
        self.assertEqual(self._stored(), {self.umas[0].id})
        self.user.refresh_from_db()
        self.assertNotEqual(self.user.current_carat, 999)

    def test_they_are_the_accounts_whichever_plan_is_open(self):
        self._save([self.umas[0].id])
        other = self.client.post("/plans", {"name": "Second"}, format="json").json()
        self.assertNotIn(KEY, other)
        self.assertEqual(
            self.client.patch(
                "/calculator-data", {"plan_id": other["plan"]["id"], KEY: [self.umas[1].id]}, format="json"
            ).status_code,
            200,
        )
        self.assertEqual(self.client.get("/calculator-data").json()[KEY], [self.umas[1].id])

    def test_nobody_else_sees_or_changes_them(self):
        self._save([self.umas[0].id])
        stranger, _ = auth_client(make_user("stranger"))
        self.assertEqual(stranger.get("/calculator-data").json()[KEY], [])
        self.assertEqual(APIClient().get("/calculator-data").json()[KEY], [])
        stranger.patch("/calculator-data", {KEY: []}, format="json")
        self.assertEqual(self._stored(), {self.umas[0].id})

    def test_a_save_that_changes_no_mark_costs_one_query_and_a_mark_keeps_the_catalogue(self):
        ids = [uma.id for uma in self.umas]
        self._save(ids)
        with CaptureQueriesContext(connection) as queries:
            self._save(ids)
        about_marks = [q["sql"] for q in queries if "userlegendracemark" in q["sql"]]
        self.assertEqual(len(about_marks), 1, about_marks)

        with patch.object(public_payload_cache, "invalidate") as invalidate:
            self._save(ids[:1])
            self._save(ids)
        invalidate.assert_not_called()

    def test_they_go_with_the_account(self):
        self._save([self.umas[0].id])
        get_user_model().objects.get(pk=self.user.pk).delete()
        self.assertFalse(UserLegendRaceMark.objects.exists())
