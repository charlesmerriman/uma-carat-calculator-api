"""A player's Star Piece counts, goals and order: PUT /star-pieces and
`user_star_piece_data` (UserStarPieces)."""

import datetime
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from calculatorapi import plans
from calculatorapi.models import CalculationConstants, Uma, UserLegendRaceMark, UserStarPieces
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import auth_client, make_user

KEY = "user_star_piece_data"
TYPED = "2026-11-30T18:04:11.120Z"
EMPTY = {"version": 0, "rows": []}


def row(uma, pieces=None, goal_kind="unlock", goal=None, at=TYPED):
    return {
        "uma": getattr(uma, "id", uma), "pieces": pieces, "pieces_at": None if pieces is None else at,
        "goal_kind": goal_kind, "goal": goal,
    }


class StarPieceCase(CalculatorTestCase):
    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.hishi, self.digital, self.scarlet = (
            Uma.objects.create(name=name) for name in ("Hishi Amazon", "Agnes Digital", "Daiwa Scarlet")
        )

    def put(self, version, *rows, client=None):
        return (client or self.client).put("/star-pieces", {"version": version, "rows": list(rows)}, format="json")

    def read(self, client=None):
        return (client or self.client).get("/calculator-data").json()[KEY]


class SaveTests(StarPieceCase):
    def test_a_save_reads_back_the_same_in_the_players_order(self):
        rows = [row(self.digital, 96, "number", 120), row(self.hishi, 112), row(self.scarlet, 0, "star", 5)]
        saved = self.put(0, *rows)

        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertEqual(saved.json(), {"version": 1, "rows": rows})
        self.assertEqual(self.read(), saved.json())

    def test_a_row_left_out_is_kept_after_the_others(self):
        self.put(0, row(self.hishi, 112), row(self.digital, 96), row(self.scarlet))
        saved = self.put(1, row(self.scarlet, 5)).json()
        self.assertEqual([r["uma"] for r in saved["rows"]], [self.scarlet.id, self.hishi.id, self.digital.id])
        self.assertEqual(saved["rows"][1], row(self.hishi, 112))

        self.assertEqual([r["uma"] for r in self.put(2).json()["rows"]], [r["uma"] for r in saved["rows"]])

    def test_unmarking_her_leaves_her_count(self):
        plan = plans.get_active_plan(self.user)
        UserLegendRaceMark.objects.create(user=self.user, uma=self.hishi)
        self.put(0, row(self.hishi, 112))
        self.client.patch(
            "/calculator-data", {"plan_id": plan.id, "user_legend_race_mark_data": []}, format="json"
        )
        self.assertFalse(UserLegendRaceMark.objects.exists())
        self.assertEqual(self.read()["rows"], [row(self.hishi, 112)])

    def test_the_same_list_again_writes_nothing(self):
        rows = [row(self.hishi, 112), row(self.digital, 96)]
        self.put(0, *rows)
        with CaptureQueriesContext(connection) as queries:
            again = self.put(1, *rows)
        self.assertEqual(again.json()["version"], 1)
        writes = [q["sql"] for q in queries if q["sql"].startswith(("INSERT", "UPDATE", "DELETE"))]
        self.assertEqual(writes, [])

    def test_a_count_from_a_fast_clock_is_dated_now(self):
        ahead = (timezone.now() + datetime.timedelta(days=3)).isoformat()
        self.put(0, row(self.hishi, 5, at=ahead))
        self.assertLessEqual(UserStarPieces.objects.get().pieces_at, timezone.now())

    def test_an_uma_that_is_gone_never_costs_the_save(self):
        gone = self.scarlet.id
        self.scarlet.delete()
        saved = self.put(0, row(gone, 9), row(self.hishi, 112))
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["rows"], [row(self.hishi, 112)])


class StaleSaveTests(StarPieceCase):
    def test_an_old_tab_is_refused_and_told_what_is_there(self):
        self.put(0, row(self.hishi, 100))
        newer = self.put(1, row(self.hishi, 112)).json()

        for version in (0, 1, 3):
            with self.subTest(version=version):
                stale = self.put(version, row(self.hishi, 100))
                self.assertEqual(stale.status_code, 409)
                self.assertEqual(stale.json()["current"], newer)
        self.assertEqual(self.read(), newer)

        self.assertEqual(self.put(2, row(self.hishi, 113)).status_code, 200)

    def test_any_change_counts_a_goal_and_the_order_too(self):
        self.put(0, row(self.hishi, 1), row(self.digital, 1))
        self.assertEqual(self.put(1, row(self.hishi, 1, "star", 4), row(self.digital, 1)).json()["version"], 2)
        self.assertEqual(self.put(2, row(self.digital, 1), row(self.hishi, 1, "star", 4)).json()["version"], 3)


class GoalTests(StarPieceCase):
    def _costs(self, **costs):
        constants = CalculationConstants.load()
        for name, value in costs.items():
            setattr(constants, name, value)
        constants.save()

    def test_both_star_goals_are_offered_from_the_start(self):
        constants = self.client.get("/calculator-data").json()["calculation_constants"]
        self.assertEqual((constants["star_pieces_to_star_4"], constants["star_pieces_to_star_5"]), (200, 300))
        self.assertEqual(self.put(0, row(self.hishi, 1, "star", 4), row(self.digital, 1, "star", 5)).status_code, 200)

    def test_a_blank_cost_is_not_offered_but_a_saved_goal_stays(self):
        self.put(0, row(self.hishi, 1, "star", 4))
        self._costs(star_pieces_to_star_4=None)

        self.assertEqual(self.put(1, row(self.hishi, 2, "star", 4)).status_code, 200)
        refused = self.put(2, row(self.hishi, 2, "star", 4), row(self.digital, 1, "star", 4))
        self.assertEqual(refused.status_code, 400)
        self.assertIn("error", refused.json())
        self.assertEqual(self.put(2, row(self.digital, 1, "star", 5)).status_code, 200)

    def test_a_corrected_cost_leaves_the_saved_goal_as_the_star(self):
        self.put(0, row(self.hishi, 1, "star", 4))
        self._costs(star_pieces_to_star_4=220)
        self.assertEqual(self.read()["rows"][0]["goal"], 4)


class RefusedBodyTests(StarPieceCase):
    def test_a_bad_body_is_refused_whole(self):
        self.put(0, row(self.hishi, 112))
        good = row(self.digital, 1)
        bad_rows = [
            {**good, "pieces": -1}, {**good, "pieces": 100_000}, {**good, "pieces": None}, {**good, "pieces_at": None},
            {**good, "pieces_at": "yesterday"}, {**good, "pieces_at": "0001-01-01T00:00:00+14:00"},
            {**good, "uma": 0}, {**good, "uma": 2**70}, {**good, "goal": 5}, {**good, "goal_kind": "number"},
            {**good, "goal_kind": "number", "goal": 0}, {**good, "goal_kind": "star", "goal": 3},
            {**good, "goal_kind": "star"}, {**good, "goal_kind": "other"}, {"uma": self.digital.id}, 7,
        ]
        for bad in bad_rows:
            with self.subTest(row=bad):
                self.assertEqual(self.put(1, row(self.hishi, 1), bad).status_code, 400)
        self.assertEqual(self.put(1, good, good).status_code, 400, "an uma has one place")
        for body in ([], {}, {"rows": []}, {"version": 1}, {"version": None, "rows": []}, {"version": 1, "rows": {}}):
            with self.subTest(body=body):
                self.assertEqual(self.client.put("/star-pieces", body, format="json").status_code, 400)
        self.assertEqual(self.read()["rows"], [row(self.hishi, 112)])


class WhoseTests(StarPieceCase):
    def test_only_their_owner_ever_sees_or_changes_them(self):
        self.put(0, row(self.hishi, 112))
        stranger, _ = auth_client(make_user("stranger"))

        self.assertEqual(self.read(stranger), EMPTY)
        self.assertEqual(self.put(0, row(self.hishi, 3), client=stranger).status_code, 200)
        self.assertEqual(self.read()["rows"], [row(self.hishi, 112)])
        self.assertEqual(self.read(stranger)["rows"], [row(self.hishi, 3)])

    def test_a_guest_reads_none_and_saves_none(self):
        self.put(0, row(self.hishi, 112))
        self.assertEqual(self.read(APIClient()), EMPTY)
        self.assertEqual(self.put(0, row(self.hishi, 1), client=APIClient()).status_code, 401)

    def test_they_are_the_accounts_whichever_plan_is_open(self):
        self.put(0, row(self.hishi, 112))
        other = self.client.post("/plans", {"name": "Second"}, format="json").json()
        self.assertNotIn(KEY, other)
        self.assertEqual(self.read()["rows"], [row(self.hishi, 112)])

    def test_reading_them_is_one_query_however_many(self):
        self.put(0, *(row(Uma.objects.create(name=f"Uma {n}"), n) for n in range(12)))
        self.read()  # the catalogue is cached from here on
        with CaptureQueriesContext(connection) as queries:
            self.read()
        about = [q["sql"] for q in queries if "userstarpieces" in q["sql"]]
        self.assertEqual(len(about), 1, about)

    def test_they_go_with_the_account(self):
        self.put(0, row(self.hishi, 112))
        get_user_model().objects.get(pk=self.user.pk).delete()
        self.assertFalse(UserStarPieces.objects.exists())


class MergedUmaTests(StarPieceCase):
    """merge_duplicate_umas: two rows for one outfit become one count."""

    def setUp(self):
        super().setUp()
        self.kept = Uma.objects.create(name="Seiun Sky", image="umas/102001-Seiun-Sky.png")
        self.copy = Uma.objects.create(name="Seiun Sky (Rerun)", image="umas/102001-Seiun-Sky.png")

    def _merge(self):
        call_command("merge_duplicate_umas", "--no-input", stdout=StringIO())
        return self.read()

    def test_a_lone_count_follows_the_merge(self):
        self.put(0, row(self.copy, 40, "star", 4))
        self.assertEqual(self._merge()["rows"], [row(self.kept, 40, "star", 4)])

    def test_the_later_count_wins_on_either_uma(self):
        early, late = "2026-12-01T00:00:00Z", "2026-12-20T00:00:00Z"
        for kept_at, copy_at, pieces in ((early, late, 60), (late, early, 50)):
            with self.subTest(kept_at=kept_at):
                UserStarPieces.objects.all().delete()
                self.copy = Uma.objects.filter(name="Seiun Sky (Rerun)").first() or Uma.objects.create(
                    name="Seiun Sky (Rerun)", image="umas/102001-Seiun-Sky.png")
                self.put(0, row(self.kept, 50, at=kept_at), row(self.copy, 60, at=copy_at))
                merged = self._merge()
                self.assertEqual([(r["uma"], r["pieces"]) for r in merged["rows"]], [(self.kept.id, pieces)])

    def test_a_count_beats_a_blank_and_the_version_never_goes_back(self):
        self.put(0, row(self.kept), row(self.copy, 7))
        self.put(1, row(self.kept, goal_kind="number", goal=9), row(self.copy, 7))
        merged = self._merge()
        self.assertEqual(merged, {"version": 2, "rows": [row(self.kept, 7)]})
