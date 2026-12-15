"""
The Rankings page for everyone (calculatorapi/rankings_public.py,
notes/rankings-public-plan.md): a reader without early access gets each list
cut where the page's "Show all" sits, after the rows the page can't draw, and
nothing past the cut.
"""

import json
from pathlib import Path
from unittest import mock

from rest_framework.test import APIClient

from calculatorapi import rankings_public
from calculatorapi.rankings_public import FAVOURITES_TOP, PULL_PLANS_TOP, TOP, sparse
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import auth_client, make_champions_meeting, make_user
from calculatorapi.views import team_trials as team_trials_views

FIXTURE = Path(__file__).parent / "fixtures" / "pull_plan_rows_parity.json"
GENERATED = "2026-12-02T00:00:00+00:00"

# Ids the page can draw in these tests; 99 and 98 are outside the catalogue.
KNOWN = (frozenset(range(1, 40)), frozenset(range(100, 140)))


def known():
    return mock.patch.object(rankings_public, "known_ids", return_value=KNOWN)


def uma_rows(ids):
    return [{"uma": uma, "share": 0.5, "styles": {"front": 0.5}} for uma in ids]


def run(uma, style, ranked):
    return {"uma": uma, "style": style, "rate": 0.5, "marks": 2 if ranked else 1, "ranked": ranked}


class SparseTests(CalculatorTestCase):
    def test_keeps_shown_ids_at_their_old_index(self):
        self.assertEqual(sparse([5, 6, 7, 8, 9], [7, 5]), [5, None, 7])
        self.assertEqual(sparse(None, [1]), [])
        self.assertEqual(sparse([1, 2], []), [])


class PvpCutTests(CalculatorTestCase):
    def payload(self):
        # Fifteen built umas, the first two outside the catalogue.
        umas = uma_rows([99, 98, *range(1, 14)])
        runs = [run(uma, "front", True) for uma in (99, 20, 21, 22, 23, 24, 25)] + [
            run(uma, "end", False) for uma in (26, 27, 28, 29, 30, 1)
        ] + [run(2, "pace", False)]
        return {
            "generated_at": GENERATED,
            "built": {
                "umas": umas + uma_rows([20, 21]),
                "cards": [{"card": card, "share": 0.1, "borrowed": 0} for card in (98, *range(100, 115))],
                "trios": [{"umas": [1, 2, 99], "share": 0.1}]
                + [{"umas": [1, 2, n], "share": 0.1} for n in range(3, 10)],
            },
            "runs": runs,
            "beaten_by": [{"uma": uma, "share": 0.1} for uma in (99, *range(1, 15))],
            "previous": {
                "generated_at": GENERATED,
                "umas": [12, 99, 1, 40, 2],
                "cards": [100],
                "runs": ["20-front", "21-front"],
            },
        }

    def test_each_list_cut_after_the_rows_the_page_cant_draw(self):
        with known():
            body = rankings_public.pvp(self.payload())
        self.assertTrue(body["limited"])
        self.assertEqual([row["uma"] for row in body["built"]["umas"]], list(range(1, 11)))
        self.assertEqual([row["card"] for row in body["built"]["cards"]], list(range(100, 110)))
        # Five trios, the one with an unknown uma left off.
        self.assertEqual([trio["umas"][2] for trio in body["built"]["trios"]], [3, 4, 5, 6, 7])
        self.assertEqual([row["uma"] for row in body["beaten_by"]], list(range(1, 11)))

    def test_what_wins_shares_its_ten_ranked_first(self):
        with known():
            runs = rankings_public.pvp(self.payload())["runs"]
        # Six ranked (99 dropped), then four of the thin rows.
        self.assertEqual([(row["uma"], row["ranked"]) for row in runs], [
            (20, True), (21, True), (22, True), (23, True), (24, True), (25, True),
            (26, False), (27, False), (28, False), (29, False),
        ])

    def test_lookups_carry_only_what_a_shown_row_opens(self):
        with known():
            lookup = rankings_public.pvp(self.payload())["lookup"]
        # Built umas 1 and 2 opened: their runs rows not already in What wins.
        self.assertEqual([(row["uma"], row["style"]) for row in lookup["runs"]], [(1, "end"), (2, "pace")])
        # What wins' umas 20 and 21 opened: their build shares (22 to 29 built none).
        self.assertEqual([row["uma"] for row in lookup["umas"]], [20, 21])

    def test_previous_holds_only_the_shown_rows_old_places(self):
        with known():
            previous = rankings_public.pvp(self.payload())["previous"]
        self.assertEqual(previous["umas"], [None, None, 1, None, 2])
        self.assertEqual(previous["cards"], [100])
        self.assertEqual(previous["runs"], ["20-front", "21-front"])
        with known():
            self.assertIsNone(rankings_public.pvp({**self.payload(), "previous": None})["previous"])


class PlayersCutTests(CalculatorTestCase):
    def test_the_wall_cut_to_twenty_and_the_rest_whole(self):
        payload = {
            "generated_at": GENERATED,
            "favourites": [{"uma": uma, "people": 3} for uma in (99, *range(1, 30))],
            "ranks": [{"label": "Team Trials", "share": 1, "rows": [{"name": "A", "share": 1}] * 12}],
            "income": [{"key": "daily_carat"}] * 15,
            "budget": [{"name": "A"}] * 3,
            "selectors": [{"label": "S"}] * 14,
            "previous": {"generated_at": GENERATED, "favourites": [99, 25, 3]},
        }
        with known():
            body = rankings_public.players(payload)
        self.assertEqual([row["uma"] for row in body["favourites"]], list(range(1, FAVOURITES_TOP + 1)))
        for key in ("ranks", "income", "budget", "selectors"):
            self.assertEqual(body[key], payload[key], key)
        self.assertEqual(body["previous"]["favourites"], [None, None, 3])


class PullPlanParityTests(CalculatorTestCase):
    """The fixture both repos run: the port gives the client's order."""

    def test_the_fixture(self):
        fixture = json.loads(FIXTURE.read_text())
        for case in fixture["cases"]:
            rows = rankings_public.pull_plan_rows(fixture["banners"], case["type"], case["sort"], case["showEnded"])
            self.assertEqual([f"{row['type']}-{row['id']}" for row in rows], case["expected"], case)


class PullPlansCutTests(CalculatorTestCase):
    def payload(self):
        banners = [
            {"type": "uma" if n % 2 else "support", "id": n, "status": "ended" if n < 3 else "upcoming",
             "share": n / 100, "start_date": f"2027-01-{n:02d}T00:00:00Z", "spread": None, "also": []}
            for n in range(1, 31)
        ]
        return {
            "generated_at": GENERATED,
            "banners": banners,
            "demand": [{"month": "2027-01", "share": 1}],
            "previous": {"generated_at": GENERATED, "banners": ["uma-29", "support-2", "uma-27", "support-4"]},
        }

    def test_the_next_twenty_by_date_with_the_band_from_every_banner(self):
        body = rankings_public.pull_plans(self.payload(), {})
        self.assertEqual([row["id"] for row in body["banners"]], list(range(3, 3 + PULL_PLANS_TOP)))
        self.assertEqual(body["band"]["ahead"], 28)
        self.assertEqual(body["band"]["most_planned"]["id"], 30)
        self.assertEqual(body["band"]["leader"], 0.3)
        self.assertEqual(body["demand"], self.payload()["demand"])

    def test_filters_from_the_query_string(self):
        body = rankings_public.pull_plans(self.payload(), {"type": "uma", "sort": "planners", "ended": "1"})
        self.assertEqual([row["id"] for row in body["banners"]][:3], [29, 27, 25])
        self.assertEqual(len(body["banners"]), 15)
        self.assertEqual(body["band"]["leader"], 0.29)
        # Last week's order under these filters (support rows out), for the rows shown.
        self.assertEqual(body["previous"]["banners"], ["uma-29", "uma-27"])

    def test_an_unknown_filter_is_the_default(self):
        body = rankings_public.pull_plans(self.payload(), {"type": "x", "sort": "y", "ended": "yes"})
        self.assertEqual([row["id"] for row in body["banners"]], list(range(3, 3 + PULL_PLANS_TOP)))


# The Team Trials numbers refuse a guest while the planner is in early access
# (test_team_trials_counts); these are about the two answers of an open route.
@mock.patch.object(team_trials_views, "EARLY_ACCESS_ONLY", False)
class RoutesTests(CalculatorTestCase):
    """Through the routes: two answers per URL, never cached on the way, and an
    allow-list that fails when a full payload gains a key."""

    def setUp(self):
        self.cm = make_champions_meeting(name="Libra Cup", cm_number=21)
        self.urls = {
            "pvp": f"/rankings/pvp/cm/{self.cm.id}",
            "gallery": f"/rankings/gallery/cm/{self.cm.id}",
            "players": "/rankings/players",
            "pull-plans": "/rankings/pull-plans",
            "team-trials": "/rankings/team-trials",
        }
        self.staff, _ = auth_client(make_user("staff", is_staff=True))

    def test_private_and_varies_by_reader(self):
        for name, url in self.urls.items():
            for client in (APIClient(), self.staff):
                response = client.get(url)
                self.assertEqual(response["Cache-Control"], "private", name)
                self.assertIn("Authorization", response["Vary"], name)

    def test_every_full_key_is_sent_or_left_out_by_name(self):
        for name, url in self.urls.items():
            full = set(self.staff.get(url).json())
            named = rankings_public.SENT[name] | rankings_public.LEFT_OUT[name]
            self.assertEqual(full - named, set(), f"{name}: name the new key in rankings_public.SENT or LEFT_OUT")
            limited = set(APIClient().get(url).json())
            self.assertFalse(limited & rankings_public.LEFT_OUT[name], name)

    def test_guides_allow_list(self):
        full = set(self.staff.get("/rankings/guides").json())
        named = rankings_public.SENT["guides"] | rankings_public.LEFT_OUT["guides"]
        self.assertEqual(full - named, set(), "guides: name the new key in rankings_public.SENT or LEFT_OUT")
        self.assertNotIn("guides", APIClient().get("/rankings/guides").json())


class CutSizesTests(CalculatorTestCase):
    def test_the_client_constants(self):
        # kit/RankedList.tsx start, PullPlans.tsx start, kit/Wall.tsx start.
        self.assertEqual((TOP, PULL_PLANS_TOP, FAVOURITES_TOP), (10, 20, 20))
