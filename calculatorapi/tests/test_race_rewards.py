"""CM and LoH payouts that change from a later event on (models/race_rank_reward.py).

The server only stores and serves the rows; which row an event pays is the
client's job (frontend `raceRewardAmount`), like the rest of the projection.
"""
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from calculatorapi import public_payload_cache
from calculatorapi.models import (
    CalculationConstants,
    ChampionsMeetingRank,
    ChampionsMeetingRankReward,
    CustomUser,
    LeagueOfHeroesRank,
    LeagueOfHeroesRankReward,
)
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES


def _calculator_data(client):
    res = client.get("/calculator-data")
    assert res.status_code == 200, res.status_code
    return res.json()


class RaceRankRewardApiTests(CalculatorTestCase):
    def setUp(self):
        self.client = APIClient()
        self.champion = ChampionsMeetingRank.objects.create(name="Champion", income_amount=3300)
        self.plat4 = LeagueOfHeroesRank.objects.create(name="Platinum 4", income_amount=3450)

    def test_calculator_data_carries_each_rank_s_rewards_in_event_order(self):
        # Entered out of order, served ascending: the client walks them in order.
        LeagueOfHeroesRankReward.objects.create(rank=self.plat4, from_event_number=6, income_amount=3900)
        LeagueOfHeroesRankReward.objects.create(rank=self.plat4, from_event_number=1, income_amount=2450)
        LeagueOfHeroesRankReward.objects.create(rank=self.plat4, from_event_number=2, income_amount=3450)
        ChampionsMeetingRankReward.objects.create(rank=self.champion, from_event_number=30, income_amount=3800)

        data = _calculator_data(self.client)
        loh = next(r for r in data["league_of_heroes_rank_data"] if r["name"] == "Platinum 4")
        cm = next(r for r in data["champions_meeting_rank_data"] if r["name"] == "Champion")
        self.assertEqual(
            loh["rewards"],
            [
                {"from_event_number": 1, "income_amount": 2450, "day_amounts": []},
                {"from_event_number": 2, "income_amount": 3450, "day_amounts": []},
                {"from_event_number": 6, "income_amount": 3900, "day_amounts": []},
            ],
        )
        self.assertEqual(cm["rewards"], [{"from_event_number": 30, "income_amount": 3800, "day_amounts": []}])
        # The rank's own amount is still sent: it pays every event before the first row.
        self.assertEqual(cm["income_amount"], 3300)

    def test_a_rank_with_no_rows_sends_an_empty_list(self):
        data = _calculator_data(self.client)
        cm = next(r for r in data["champions_meeting_rank_data"] if r["name"] == "Champion")
        self.assertEqual(cm["rewards"], [])

    def test_rewards_cost_one_query_per_kind_however_many_ranks(self):
        # prefetch_related, not a query per rank: count the payload's queries
        # with one rank of each kind, then with three more, and compare.
        def count():
            # A rebuild every time, never the cached payload.
            public_payload_cache.invalidate()
            with CaptureQueriesContext(connection) as ctx:
                _calculator_data(self.client)
            return len(ctx.captured_queries)

        count()  # Warm up: the first build does one-time work of its own.
        before = count()
        for n in range(3):
            rank = ChampionsMeetingRank.objects.create(name=f"Extra {n}", income_amount=n)
            ChampionsMeetingRankReward.objects.create(rank=rank, from_event_number=30, income_amount=n)
            rank = LeagueOfHeroesRank.objects.create(name=f"Extra {n}", income_amount=n)
            LeagueOfHeroesRankReward.objects.create(rank=rank, from_event_number=6, income_amount=n)
        self.assertEqual(count(), before)

    def test_public_rank_endpoints_carry_the_rewards_too(self):
        ChampionsMeetingRankReward.objects.create(rank=self.champion, from_event_number=30, income_amount=3800)
        res = self.client.get("/championsmeetingranks")
        champion = next(r for r in res.json() if r["name"] == "Champion")
        self.assertEqual(champion["rewards"], [{"from_event_number": 30, "income_amount": 3800, "day_amounts": []}])

    def test_one_row_per_rank_and_event_number(self):
        ChampionsMeetingRankReward.objects.create(rank=self.champion, from_event_number=30, income_amount=3800)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ChampionsMeetingRankReward.objects.create(
                rank=self.champion, from_event_number=30, income_amount=4000
            )

    def test_day_amounts_are_served_on_the_rank_and_on_each_row(self):
        # A teammate's LoH #2-5 Platinum 4 split (race-rewards-daily-plan.md).
        self.plat4.day_amounts = [390, 300, 600, 1000, 500, 500, 100, 60]
        self.plat4.full_clean()
        self.plat4.save()
        LeagueOfHeroesRankReward.objects.create(
            rank=self.plat4, from_event_number=6, income_amount=3900,
            day_amounts=[550, 600, 600, 1000, 500, 500, 100, 50],
        )
        loh = next(r for r in _calculator_data(self.client)["league_of_heroes_rank_data"] if r["name"] == "Platinum 4")
        self.assertEqual(loh["day_amounts"], [390, 300, 600, 1000, 500, 500, 100, 60])
        self.assertEqual(loh["rewards"][0]["day_amounts"], [550, 600, 600, 1000, 500, 500, 100, 50])

    def test_a_day_split_must_have_one_amount_per_payout_and_add_up(self):
        cases = (
            (self.champion, [130, 130, 270, 270, 2500], None),  # CM: 5 payouts, sums to 3300
            (self.champion, [], None),  # blank: all at the finals
            (self.champion, [130, 130, 270, 2770], "Enter 5 amounts"),
            (self.champion, [130, 130, 270, 270, 2400], "add up to 3200, not the 3300"),
            (self.plat4, [390, 300, 600, 1000, 500, 500, 160], "Enter 8 amounts"),
            (self.plat4, [390, 300, 600, 1000, 500, 500, 100, -40], "whole numbers"),
        )
        for rank, days, message in cases:
            with self.subTest(rank=rank.name, days=days):
                rank.day_amounts = days
                if message is None:
                    rank.full_clean()
                    continue
                with self.assertRaises(ValidationError) as caught:
                    rank.full_clean()
                self.assertIn(message, str(caught.exception.message_dict["day_amounts"]))
        # An era row is checked against its own total, not the rank's.
        row = ChampionsMeetingRankReward(rank=self.champion, from_event_number=30, income_amount=3800,
                                         day_amounts=[130, 130, 270, 270, 2500])
        with self.assertRaises(ValidationError):
            row.full_clean()

    def test_rows_go_with_their_rank(self):
        LeagueOfHeroesRankReward.objects.create(rank=self.plat4, from_event_number=6, income_amount=3900)
        self.plat4.delete()
        self.assertFalse(LeagueOfHeroesRankReward.objects.exists())


class CmTicketCaratsTests(CalculatorTestCase):
    """What a logged ticket pays, and which Finals result each rank row is."""

    TABLE = {
        "cm_carats_graded_round1": [10, 15, 20, 30, 40, 50],
        "cm_carats_graded_round2_a": [20, 30, 40, 50, 75, 150],
        "cm_carats_graded_round2_b": [15, 20, 30, 40, 50, 100],
        "cm_carats_open_round1": [5, 10, 15, 20, 25, 30],
        "cm_carats_open_round2_a": [15, 20, 30, 40, 50, 100],
        "cm_carats_open_round2_b": [10, 15, 20, 30, 40, 50],
        "cm_free_tickets_a_day": 3,
        "cm_extra_ticket_carats": 30,
        "cm_finals_open_b_carats": [700, 600, 500],
        "cm_finals_open_b_later_carats": [1200, 1050, 900],
        "cm_finals_open_b_later_from": 30,
        "cm_finals_open_b_uma_tickets": [2, 2, 1],
        "cm_finals_open_b_support_tickets": [1, 0, 0],
    }

    def test_calculator_data_carries_every_cell(self):
        constants = _calculator_data(APIClient())["calculation_constants"]
        self.assertEqual({name: constants[name] for name in self.TABLE}, self.TABLE)

    def test_a_row_of_the_table_is_six_whole_numbers(self):
        constants = CalculationConstants.load()
        constants.full_clean()
        for wrong in ([10, 15, 20, 30, 40], [10, 15, 20, 30, 40, -1], [10, 15, 20, 30, 40, 2.5],
                      [10, 15, 20, 30, 40, True], [], {"0": 10}, "10"):
            with self.subTest(value=wrong):
                constants.cm_carats_open_round1 = wrong
                with self.assertRaises(ValidationError) as caught:
                    constants.full_clean()
                self.assertEqual(list(caught.exception.message_dict), ["cm_carats_open_round1"])

    def test_two_rows_never_share_a_default_list(self):
        one, other = CalculationConstants(), CalculationConstants()
        self.assertEqual(one.cm_carats_open_round1, other.cm_carats_open_round1)
        self.assertIsNot(one.cm_carats_open_round1, other.cm_carats_open_round1)

    def test_a_cm_rank_says_which_finals_result_it_is(self):
        ChampionsMeetingRank.objects.create(
            name="Champion", income_amount=3300, finals_league="graded", finals_group="A", finals_place=1
        )
        ChampionsMeetingRank.objects.create(name="None", income_amount=0)
        LeagueOfHeroesRank.objects.create(name="Platinum 4", income_amount=3450)
        data = _calculator_data(APIClient())
        finishes = {
            rank["name"]: (rank["finals_league"], rank["finals_group"], rank["finals_place"])
            for rank in data["champions_meeting_rank_data"]
        }
        self.assertEqual(finishes, {"Champion": ("graded", "A", 1), "None": ("", "", None)})
        self.assertNotIn("finals_league", data["league_of_heroes_rank_data"][0])

    def test_a_finish_is_whole_or_blank_and_belongs_to_one_row(self):
        ChampionsMeetingRank.objects.create(name="None", income_amount=0)
        ChampionsMeetingRank.objects.create(name="Also none", income_amount=0)  # Blanks never clash.
        ChampionsMeetingRank.objects.create(
            name="Champion", income_amount=3300, finals_league="graded", finals_group="A", finals_place=1
        )
        for wrong in (
            {"finals_league": "graded"},
            {"finals_league": "graded", "finals_group": "A"},
            {"finals_place": 1},
            {"finals_league": "graded", "finals_group": "A", "finals_place": 1},
        ):
            with self.subTest(finish=wrong):
                with self.assertRaises(ValidationError):
                    ChampionsMeetingRank(name="Another", income_amount=1, **wrong).full_clean()
                with self.assertRaises(IntegrityError), transaction.atomic():
                    ChampionsMeetingRank.objects.create(name="Another", income_amount=1, **wrong)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class RaceRankRewardAdminTests(CalculatorTestCase):
    """The rows are edited inline on the rank's own page."""

    @classmethod
    def setUpTestData(cls):
        cls.superuser = CustomUser.objects.create_superuser(username="boss", password="x")

    def setUp(self):
        self.client.force_login(self.superuser)

    def test_each_rank_page_shows_its_rewards_inline(self):
        cm = ChampionsMeetingRank.objects.create(name="Champion", income_amount=3300)
        loh = LeagueOfHeroesRank.objects.create(name="Platinum 4", income_amount=3450)
        for name, rank, related in (
            ("championsmeetingrank", cm, "from a later meeting"),
            ("leagueofheroesrank", loh, "from a later league"),
        ):
            with self.subTest(model=name):
                res = self.client.get(reverse(f"admin:calculatorapi_{name}_change", args=[rank.pk]))
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, related, msg_prefix=name, status_code=200)

    def test_the_constants_page_lists_every_constant(self):
        # The page's fieldsets are typed by hand, and a constant missing from
        # them can't be edited anywhere.
        constants = CalculationConstants.load()
        res = self.client.get(reverse("admin:calculatorapi_calculationconstants_change", args=[constants.pk]))
        self.assertEqual(res.status_code, 200)
        # pylint: disable-next=protected-access
        editable = {field.name for field in CalculationConstants._meta.fields if field.name != "id"}
        self.assertEqual(editable - set(res.context["adminform"].form.fields), set())
