"""
Team Trials lineups, counted (analytics/team_trials.py, notes/team-trials-plan.md
PR 5): one tally read by the staff dashboard's section and by the Rankings
page's tab. Who is counted, what a plan and a goal lineup add, the floor under
which the tab sends no list, and the free reader's cut.
"""

from unittest import mock

from rest_framework.test import APIClient

from calculatorapi import rankings_public
from calculatorapi.analytics import build_analytics_report, report_tables
from calculatorapi.analytics.team_trials import tally
from calculatorapi.models import RankingsSnapshot, TeamTrialsLineup, TeamTrialsSlot, TrainedUma, Uma
from calculatorapi.rankings_public import FAVOURITES_TOP, TOP
from calculatorapi.rankings_shares import team_trials_shares
from calculatorapi.rankings_snapshots import TEAM_TRIALS_RANKINGS_FLOOR, ranked_lists
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import auth_client, make_user
from calculatorapi.views import team_trials as team_trials_views

STATS = {"speed": 1200, "stamina": 800, "power": 1000, "guts": 400, "wit": 900}
URL = "/rankings/team-trials"


class TeamTrialsCountsFixture(CalculatorTestCase):
    def setUp(self):
        self.bakushin = Uma.objects.create(name="Sakura Bakushin O", image="umas/1.png")
        self.oguri = Uma.objects.create(name="Oguri Cap", image="umas/2.png")
        self.falcon = Uma.objects.create(name="Smart Falcon", image="umas/3.png")
        self.count = 0

    def lineup(self, runners, kind="current", user=None, is_staff=False):
        """A lineup for a new account (or `user`): `runners` is a list of
        (race, position, uma, style, linked)."""
        self.count += 1
        user = user or make_user(f"player{self.count}", is_staff=is_staff)
        lineup = TeamTrialsLineup.objects.create(user=user, kind=kind)
        for race, position, uma, style, linked in runners:
            veteran = TrainedUma.objects.create(user=user, uma=uma, source="manual", **STATS) if linked else None
            TeamTrialsSlot.objects.create(
                lineup=lineup, race=race, position=position, uma=uma, style=style, trained_uma=veteran,
            )
        return user

    def race(self, counted, key):
        return next(row for row in counted["by_race"] if row["race"] == key)


class TallyTests(TeamTrialsCountsFixture):
    def test_linked_runners_of_current_lineups_and_nobody_on_staff(self):
        self.lineup([("sprint", 1, self.bakushin, "front", True), ("sprint", 2, self.oguri, "pace", True)])
        self.lineup([("sprint", 1, self.oguri, "pace", True)])
        self.lineup([("sprint", 1, self.falcon, "front", True)], is_staff=True)
        counted = tally()
        self.assertEqual(counted["lineups"], 2)
        sprint = self.race(counted, "sprint")
        self.assertEqual(sprint["lineups"], 2)
        self.assertEqual(sprint["umas"], [
            {"uma": self.oguri.id, "lineups": 2}, {"uma": self.bakushin.id, "lineups": 1},
        ])
        # The Ace is position 1: each of the two once.
        self.assertEqual(sprint["aces"], [
            {"uma": self.bakushin.id, "lineups": 1}, {"uma": self.oguri.id, "lineups": 1},
        ])
        self.assertEqual(sprint["styles"], {"front": 1, "pace": 2, "late": 0, "end": 0})
        self.assertEqual(self.race(counted, "dirt")["lineups"], 0)

    def test_a_plan_and_a_goal_lineup_never_count_as_a_runner(self):
        user = self.lineup([("mile", 1, self.oguri, "pace", True), ("mile", 2, self.falcon, "front", False)])
        self.lineup([("mile", 1, self.falcon, "front", True), ("dirt", 1, self.bakushin, "front", False)],
                    kind="goal", user=user)
        counted = tally()
        self.assertEqual([row["uma"] for row in self.race(counted, "mile")["umas"]], [self.oguri.id])
        self.assertEqual(counted["goals"], 1)
        # One person planning Smart Falcon on both lineups is one person.
        self.assertEqual(counted["planned"], [
            {"uma": self.bakushin.id, "people": 1}, {"uma": self.falcon.id, "people": 1},
        ])

    def test_three_strategies_is_out_of_the_lineups_with_three_runners(self):
        three = [("long", 1, self.bakushin, "front", True), ("long", 2, self.oguri, "pace", True)]
        self.lineup([*three, ("long", 3, self.falcon, "end", True)])
        self.lineup([*three, ("long", 3, self.falcon, "pace", True)])
        self.lineup(three)
        long = self.race(tally(), "long")
        self.assertEqual((long["lineups"], long["three"], long["spread"]), (3, 2, 1))

    def test_full_is_all_fifteen_linked(self):
        umas = [Uma.objects.create(name=f"Uma {index}") for index in range(15)]
        runners = [
            (race, position, umas[row * 3 + position - 1], "pace", True)
            for row, race in enumerate(("sprint", "mile", "medium", "long", "dirt"))
            for position in (1, 2, 3)
        ]
        self.lineup(runners)
        self.lineup(runners[:14])
        counted = tally()
        self.assertEqual((counted["lineups"], counted["full"]), (2, 1))

    def test_one_query_whatever_the_lineup_count(self):
        for _ in range(4):
            self.lineup([("sprint", 1, self.bakushin, "front", True)])
        with self.assertNumQueries(1):
            tally()


class DashboardSectionTests(TeamTrialsCountsFixture):
    def test_the_section_names_umas_and_gives_shares_of_the_race(self):
        self.lineup([("sprint", 1, self.bakushin, "front", True)])
        self.lineup([("sprint", 1, self.oguri, "pace", True), ("mile", 1, self.falcon, "front", False)])
        section = build_analytics_report()["team_trials"]
        self.assertEqual(section["lineups"], 2)
        self.assertEqual(section["summary"][0], {"measure": "Current lineups with a runner", "lineups": 2})
        self.assertIn(
            {"race": "Sprint", "uma": "Oguri Cap", "lineups": 1, "share": 50.0, "as_ace": 1}, section["fielded"],
        )
        self.assertEqual(section["planned"], [{"uma": "Smart Falcon", "people": 1}])
        self.assertEqual(len(section["strategies"]), 5)

    def test_it_is_four_tables_on_the_page(self):
        keys = [table["key"] for table in report_tables(build_analytics_report())]
        self.assertEqual(
            [key for key in keys if key.startswith("team_trials")],
            ["team_trials_lineups", "team_trials_fielded", "team_trials_strategies", "team_trials_planned"],
        )

    def test_no_row_is_a_person(self):
        self.lineup([("sprint", 1, self.bakushin, "front", True)])
        text = str(build_analytics_report()["team_trials"])
        self.assertNotIn("player1", text)


class RankingsTabTests(TeamTrialsCountsFixture):
    def crowd(self, lineups, runners):
        for _ in range(lineups):
            self.lineup(runners)

    def test_under_the_floor_no_list_is_sent_only_how_many_more_it_needs(self):
        self.crowd(3, [("sprint", 1, self.bakushin, "front", True)])
        client, _ = auth_client(make_user("staff", is_staff=True))
        body = client.get(URL).json()
        self.assertEqual((body["floor"], body["needs"], body["umas"]), (30, 27, []))
        sprint = next(row for row in body["by_race"] if row["race"] == "sprint")
        # Across every player has no floor (test_team_trials_sitewide); nothing stored here.
        self.assertEqual(sprint, {
            "race": "sprint", "needs": 27, "umas": [], "aces": [], "styles": {}, "spread": None,
            "scores": [], "skills": [], "cards": [], "parents": [],
        })

    def test_at_the_floor_a_race_is_shares_of_the_lineups_holding_it(self):
        both = [("sprint", 1, self.bakushin, "front", True), ("sprint", 2, self.oguri, "pace", True)]
        self.crowd(20, both)
        self.crowd(10, both[:1])
        client, _ = auth_client(make_user("staff", is_staff=True))
        body = client.get(URL).json()
        self.assertEqual(body["needs"], 0)
        self.assertEqual(body["umas"], [{"uma": self.bakushin.id, "share": 1}, {"uma": self.oguri.id, "share": 0.67}])
        sprint, mile = body["by_race"][0], body["by_race"][1]
        self.assertEqual(sprint["aces"], [{"uma": self.bakushin.id, "share": 1}])
        # 30 on Front and 20 on Pace, of 50 runners.
        self.assertEqual(sprint["styles"], {"front": 0.6, "pace": 0.4, "late": 0, "end": 0})
        # Nobody has three runners here, so there is no spread to give.
        self.assertIsNone(sprint["spread"])
        # A race nobody holds still waits for its thirty.
        self.assertEqual((mile["needs"], mile["umas"]), (30, []))

    def test_no_count_of_people_is_sent_and_the_snapshot_keeps_them(self):
        self.crowd(TEAM_TRIALS_RANKINGS_FLOOR, [("sprint", 1, self.bakushin, "front", True)])
        client, _ = auth_client(make_user("staff", is_staff=True))
        body = client.get(URL).json()
        self.assertNotIn("lineups", str(body))
        self.assertEqual(RankingsSnapshot.objects.get(name="team-trials").payload["lineups"], 30)

    def test_last_weeks_order_of_a_list_under_the_floor_is_never_kept(self):
        counted = {
            "lineups": 30, "umas": [{"uma": 1, "lineups": 30}],
            "by_race": [
                {"race": "sprint", "lineups": 30, "umas": [{"uma": 1, "lineups": 30}]},
                {"race": "mile", "lineups": 29, "umas": [{"uma": 2, "lineups": 29}]},
            ],
        }
        self.assertEqual(ranked_lists("team-trials", counted), {"umas": [1], "sprint": [1], "mile": []})

    def test_the_spread_has_its_own_floor(self):
        row = {
            "race": "long", "lineups": 40, "umas": [], "aces": [], "styles": {"front": 40},
            "runners": 40, "three": 29, "spread": 20,
        }
        payload = {"generated_at": "now", "lineups": 40, "umas": [], "by_race": [row], "previous": None}
        self.assertIsNone(team_trials_shares(payload)["by_race"][0]["spread"])
        row["three"] = 30
        self.assertEqual(team_trials_shares(payload)["by_race"][0]["spread"], 0.67)


class FreeReaderCutTests(CalculatorTestCase):
    def payload(self):
        rows = [{"uma": uma, "share": 0.5} for uma in range(1, 40)]
        return {
            "generated_at": "2026-12-14T00:00:00+00:00", "floor": 30, "needs": 0,
            "umas": [{"uma": 99, "share": 0.9}, *rows],
            "by_race": [
                {"race": "sprint", "needs": 0, "umas": rows, "aces": rows, "styles": {"front": 1}, "spread": 0.4},
            ],
            "previous": {"generated_at": "then", "umas": [30, 1, 2], "sprint": [25, 1]},
        }

    def test_the_wall_to_twenty_and_each_race_list_to_ten_after_what_the_page_cant_draw(self):
        known = (frozenset(range(1, 40)), frozenset())
        with mock.patch.object(rankings_public, "known_ids", return_value=known):
            cut = rankings_public.team_trials(self.payload())
        self.assertTrue(cut["limited"])
        self.assertEqual([row["uma"] for row in cut["umas"]], list(range(1, FAVOURITES_TOP + 1)))
        sprint = cut["by_race"][0]
        self.assertEqual((len(sprint["umas"]), len(sprint["aces"])), (TOP, TOP))
        self.assertEqual((sprint["styles"], sprint["spread"]), ({"front": 1}, 0.4))
        # Last week's places of the rows sent, and nobody else's.
        self.assertEqual(cut["previous"]["umas"], [None, 1, 2])
        self.assertEqual(cut["previous"]["sprint"], [None, 1])

    # Once the planner is open to everyone; each state is set here, so the test
    # holds whichever way the switch stands.
    @mock.patch.object(team_trials_views, "EARLY_ACCESS_ONLY", False)
    def test_through_the_route_a_guest_and_a_plain_account_get_the_cut(self):
        plain, _ = auth_client(make_user("plain"))
        for client in (APIClient(), plain):
            response = client.get(URL)
            self.assertTrue(response.json()["limited"])
            self.assertEqual(response["Cache-Control"], "private")

    @mock.patch.object(team_trials_views, "EARLY_ACCESS_ONLY", True)
    def test_while_the_planner_is_in_early_access_so_are_its_numbers(self):
        plain, _ = auth_client(make_user("plain"))
        for client in (APIClient(), plain):
            response = client.get(URL)
            self.assertEqual(response.status_code, 403)
            self.assertEqual(set(response.json()), {"error"})
        # The three ways in (benefits.early_access): here the tester's switch and staff.
        granted = make_user("tester")
        granted.early_access = True
        granted.save(update_fields=["early_access"])
        tester, _ = auth_client(granted)
        staff, _ = auth_client(make_user("staff", is_staff=True))
        for client in (tester, staff):
            response = client.get(URL)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("limited", response.json())
