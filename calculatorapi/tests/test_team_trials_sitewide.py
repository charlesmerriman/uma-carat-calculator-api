"""
Team Trials across every player (analytics/team_trials_sitewide.py, the
Rankings tab's scores, fire rates, decks and parents; notes/team-trials-plan-2.md
gated add-ons 7 and 8). Who is counted, how the game's ids become the site's,
what is sent (averages, rates and shares, never a count), the free reader's
cut, and that the build's queries don't grow with the players.
"""

import datetime
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from calculatorapi import rankings_public
from calculatorapi.analytics.team_trials_sitewide import match_tally, training_tally
from calculatorapi.models import (
    RankingsSnapshot, Skill, SupportCard, TeamTrialsLineup, TeamTrialsMatch, TeamTrialsMatchRunner, TeamTrialsSlot,
    TrainedUma, Uma,
)
from calculatorapi.rankings_public import TOP
from calculatorapi.rankings_shares import TRIALS_RANKED_RUNS, scored_rows, team_trials_shares
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import auth_client, make_user

STATS = {"speed": 1200, "stamina": 800, "power": 1000, "guts": 400, "wit": 900}
URL = "/rankings/team-trials"


def make_skill(name, game_id, availability="global"):
    return Skill.objects.create(
        name=name, game_id=game_id, description="Does a thing.", availability=availability,
        rarity=1, group_id=game_id // 10, tier=1, icon_id=10011,
    )


def game_object(cards=(), parents=()):
    """A veteran's game object with a deck and parents, by the game's ids."""
    lineage = []
    for index, outfit in enumerate(parents):
        position = (index + 1) * 10
        # Each parent with a grandparent, which must not count as a parent.
        lineage += [{"position_id": position, "card_id": outfit}, {"position_id": position + 1, "card_id": 999901}]
    return {
        "support_card_list": [
            {"position": slot, "support_card_id": card, "limit_break_count": 4} for slot, card in enumerate(cards, 1)
        ],
        "succession_chara_array": lineage,
    }


class SitewideFixture(CalculatorTestCase):  # pylint: disable=too-many-instance-attributes
    def setUp(self):
        self.bakushin = Uma.objects.create(name="Sakura Bakushin O", game_id=100101, image="umas/1.png")
        self.oguri = Uma.objects.create(name="Oguri Cap", game_id=100201, image="umas/2.png")
        self.falcon = Uma.objects.create(name="Smart Falcon", game_id=100301, image="umas/3.png")
        self.kitasan = SupportCard.objects.create(name="Kitasan Black", game_id=30028, image="cards/1.png")
        self.fine = SupportCard.objects.create(name="Fine Motion", game_id=30036, image="cards/2.png")
        self.groundwork = make_skill("Groundwork", 200011)
        self.corners = make_skill("Corner Adept", 200021)
        self.jp_only = make_skill("Not Yet", 200031, availability="jp")
        self.count = 0
        self.moment = timezone.now() - datetime.timedelta(days=1)

    def player(self, is_staff=False):
        self.count += 1
        return make_user(f"player{self.count}", is_staff=is_staff)

    def veteran(self, user, uma, cards=(), parents=(), *, manual=False):  # pylint: disable=too-many-arguments
        self.count += 1
        return TrainedUma.objects.create(
            user=user, uma=uma, source="manual" if manual else "import", import_key=None if manual else self.count,
            game_data=None if manual else game_object(cards, parents), **STATS,
        )

    def match(self, user, runners):
        """A stored match for `user`: `runners` is a list of (race, position,
        uma or None, score, skills, fired, veteran or None)."""
        self.moment += datetime.timedelta(minutes=1)
        match = TeamTrialsMatch.objects.create(user=user, played_at=self.moment, score=1, races_won=0)
        for race, position, uma, score, skills, fired, veteran in runners:
            TeamTrialsMatchRunner.objects.create(
                match=match, race=race, position=position, card=uma.game_id if uma else 1, uma=uma,
                trained_uma=veteran, place=1, score=score, base=score,
                skills=[[skill, 1] for skill in skills], fired=list(fired),
            )
        return match

    def lineup(self, user, slots, kind="current"):
        """`slots` is a list of (race, position, veteran)."""
        lineup = TeamTrialsLineup.objects.create(user=user, kind=kind)
        for race, position, veteran in slots:
            TeamTrialsSlot.objects.create(
                lineup=lineup, race=race, position=position, uma=veteran.uma, style="front", trained_uma=veteran,
            )


class MatchTallyTests(SitewideFixture):
    def test_scores_per_race_and_nobody_on_staff(self):
        self.match(self.player(), [("sprint", 1, self.bakushin, 8000, [], [], None),
                                   ("sprint", 2, self.oguri, 6000, [], [], None)])
        self.match(self.player(), [("sprint", 1, self.bakushin, 7000, [], [], None),
                                   ("mile", 1, None, 9000, [], [], None)])
        self.match(self.player(is_staff=True), [("sprint", 1, self.oguri, 1, [], [], None)])
        counted = match_tally()
        self.assertEqual(counted["by_race"]["sprint"]["umas"], [
            {"uma": self.bakushin.id, "runs": 2, "total": 15000}, {"uma": self.oguri.id, "runs": 1, "total": 6000},
        ])
        # An outfit the site doesn't have yet scores nothing.
        self.assertEqual(counted["by_race"]["mile"]["umas"], [])

    def test_a_fire_rate_is_out_of_the_carriers_in_races_with_a_replay(self):
        ground, corner, jp = 200011, 200021, 200031
        user = self.player()
        # Sprint has a replay (someone fired): Groundwork carried twice, fired once.
        self.match(user, [
            ("sprint", 1, self.bakushin, 1, [ground, corner, jp], [ground, jp], None),
            ("sprint", 2, self.oguri, 1, [ground], [], None),
            # Fired but not carried: never counted.
            ("sprint", 3, self.falcon, 1, [], [corner], None),
            # Mile has no replay: three runners that fired nothing are no misses.
            ("mile", 1, self.oguri, 1, [ground], [], None),
        ])
        counted = match_tally()
        sprint = counted["by_race"]["sprint"]
        self.assertEqual(sprint["replayed"], 3)
        self.assertEqual(sprint["skills"], [
            {"skill": self.groundwork.id, "carried": 2, "fired": 1},
            {"skill": self.corners.id, "carried": 1, "fired": 0},
        ])
        self.assertEqual(counted["by_race"]["mile"], {"umas": [{"uma": self.oguri.id, "runs": 1, "total": 1}],
                                                      "replayed": 0, "skills": []})
        # A JP-only skill is not in the catalogue, so it is not sent at all.
        self.assertNotIn(self.jp_only.id, [row["skill"] for row in counted["skills"]])
        self.assertEqual(counted["replayed"], 3)

    def test_two_queries_whatever_the_players(self):
        for _ in range(4):
            self.match(self.player(), [("sprint", 1, self.bakushin, 1, [200011], [200011], None)])
        with CaptureQueriesContext(connection) as queries:
            match_tally()
        self.assertEqual(len(queries), 2)


class TrainingTallyTests(SitewideFixture):
    def test_a_veteran_counts_once_however_many_matches_she_ran(self):
        user = self.player()
        star = self.veteran(user, self.bakushin, cards=[30028, 30036], parents=[100201, 100301])
        for _ in range(5):
            self.match(user, [("sprint", 1, self.bakushin, 1, [], [], star)])
        self.lineup(user, [("sprint", 1, star)])
        other = self.player()
        self.lineup(other, [("mile", 1, self.veteran(other, self.oguri, cards=[30028], parents=[100101]))])
        counted = training_tally()
        self.assertEqual((counted["decks"], counted["lineages"]), (2, 2))
        self.assertEqual(counted["cards"], [
            {"card": self.kitasan.id, "veterans": 2}, {"card": self.fine.id, "veterans": 1},
        ])
        # Grandparents (11, 21) are not parents.
        self.assertEqual(sorted(row["uma"] for row in counted["parents"]),
                         sorted([self.oguri.id, self.falcon.id, self.bakushin.id]))
        self.assertEqual(counted["by_race"]["sprint"]["decks"], 1)
        self.assertEqual(counted["by_race"]["mile"]["cards"], [{"card": self.kitasan.id, "veterans": 1}])
        bakushin = next(row for row in counted["by_uma"] if row["uma"] == self.bakushin.id)
        self.assertEqual(bakushin["decks"], 1)

    def test_who_is_fielded_staff_plans_goals_and_hand_entries(self):
        user = self.player()
        # On a Goal lineup only: a plan, not a runner.
        self.lineup(user, [("sprint", 1, self.veteran(user, self.bakushin, cards=[30028]))], kind="goal")
        # In the Collection, never fielded.
        self.veteran(user, self.oguri, cards=[30028])
        staff = self.player(is_staff=True)
        self.lineup(staff, [("sprint", 1, self.veteran(staff, self.oguri, cards=[30028]))])
        # A hand entry is fielded but has no deck: no whole to count her in.
        typed = self.player()
        self.lineup(typed, [("long", 1, self.veteran(typed, self.falcon, manual=True))])
        counted = training_tally()
        self.assertEqual((counted["decks"], counted["cards"], counted["by_uma"]), (0, [], []))

    def test_a_file_of_the_wrong_shape_is_passed_over(self):
        user = self.player()
        odd = self.veteran(user, self.bakushin)
        odd.game_data = {
            "support_card_list": [
                {"support_card_id": "30028"}, 5, {"support_card_id": True}, {"support_card_id": 30036},
            ],
            "succession_chara_array": "nope",
        }
        odd.save()
        self.lineup(user, [("sprint", 1, odd)])
        counted = training_tally()
        self.assertEqual(counted["cards"], [{"card": self.fine.id, "veterans": 1}])
        self.assertEqual((counted["lineages"], counted["parents"]), (0, []))

    def test_queries_dont_grow_with_the_players(self):
        def add_player():
            user = self.player()
            self.lineup(user, [("sprint", 1, self.veteran(user, self.bakushin, cards=[30028], parents=[100201]))])

        add_player()
        with CaptureQueriesContext(connection) as few:
            training_tally()
        for _ in range(5):
            add_player()
        with CaptureQueriesContext(connection) as many:
            training_tally()
        self.assertEqual(len(few), len(many))
        self.assertEqual(len(many), 5)


class SharesTests(CalculatorTestCase):
    def test_a_thin_average_never_tops_a_ranked_one(self):
        rows = scored_rows([
            {"uma": 1, "runs": 1, "total": 20000},
            {"uma": 2, "runs": TRIALS_RANKED_RUNS, "total": 7000 * TRIALS_RANKED_RUNS},
            {"uma": 3, "runs": 60, "total": 8000 * 60},
            {"uma": 4, "runs": 3, "total": 3000},
        ])
        self.assertEqual([row["uma"] for row in rows], [3, 2, 4, 1])
        self.assertEqual(rows[0], {"uma": 3, "average": 8000, "marks": 3, "ranked": True})
        self.assertEqual(rows[2], {"uma": 4, "average": 1000, "marks": 1, "ranked": False})

    def test_no_floor_and_no_count_is_sent(self):
        payload = {
            "generated_at": "now", "lineups": 1, "umas": [], "previous": None,
            "by_race": [{"race": "sprint", "lineups": 1, "umas": [], "aces": [], "styles": {}, "runners": 0,
                         "three": 0, "spread": 0}],
            "matches": {
                "replayed": 4, "skills": [{"skill": 7, "carried": 4, "fired": 1}],
                "by_race": {"sprint": {"umas": [{"uma": 1, "runs": 1, "total": 812}], "replayed": 4,
                                       "skills": [{"skill": 7, "carried": 4, "fired": 1}]}},
            },
            "training": {
                "decks": 1, "lineages": 1,
                "cards": [{"card": 5, "veterans": 1}], "parents": [{"uma": 2, "veterans": 1}],
                "by_race": {"sprint": {"decks": 1, "lineages": 1, "cards": [{"card": 5, "veterans": 1}],
                                       "parents": [{"uma": 2, "veterans": 1}]}},
                "by_uma": [{"uma": 1, "decks": 1, "lineages": 1, "cards": [{"card": 5, "veterans": 1}],
                            "parents": [{"uma": 2, "veterans": 1}]}],
            },
        }
        sent = team_trials_shares(payload)
        sprint = sent["by_race"][0]
        # The lineup lists wait for their floor; these don't.
        self.assertEqual(sprint["needs"], 29)
        self.assertEqual(sprint["scores"], [{"uma": 1, "average": 812, "marks": 1, "ranked": False}])
        self.assertEqual(sprint["skills"], [{"skill": 7, "rate": 0.25, "carried": 1}])
        self.assertEqual((sprint["cards"], sprint["parents"]), ([{"card": 5, "share": 1}], [{"uma": 2, "share": 1}]))
        self.assertEqual(sent["skills"], [{"skill": 7, "rate": 0.25, "carried": 1}])
        self.assertEqual(sent["by_uma"], [
            {"uma": 1, "cards": [{"card": 5, "share": 1}], "parents": [{"uma": 2, "share": 1}]},
        ])
        for word in ("runs", "total", "veterans", "decks", "lineages", "replayed", "fired", "matches", "training"):
            self.assertNotIn(f"'{word}'", str(sent), word)


class RouteTests(SitewideFixture):
    def test_nothing_of_one_account_reaches_the_page(self):
        user = self.player()
        star = self.veteran(user, self.bakushin, cards=[30028], parents=[100201])
        star.memo = "my secret build"
        star.note = "my secret note"
        star.save()
        self.match(user, [("sprint", 1, self.bakushin, 8123, [200011], [200011], star)])
        client, _ = auth_client(make_user("staff", is_staff=True))
        body = client.get(URL).json()
        sprint = body["by_race"][0]
        self.assertEqual(sprint["scores"], [{"uma": self.bakushin.id, "average": 8123, "marks": 1, "ranked": False}])
        self.assertEqual(sprint["skills"], [{"skill": self.groundwork.id, "rate": 1, "carried": 1}])
        text = str(body)
        kept_private = (
            "my secret build", "my secret note", user.username,
            "'user'", "'trained_uma'", "'match'", "played_at", "import_key",
        )
        for private in kept_private:
            self.assertNotIn(private, text)
        # The snapshot keeps the counts, which never reach a browser.
        kept = RankingsSnapshot.objects.get(name="team-trials").payload
        self.assertEqual(kept["matches"]["by_race"]["sprint"]["umas"][0]["runs"], 1)

    def test_one_build_per_half_day(self):
        client, _ = auth_client(make_user("staff", is_staff=True))
        client.get(URL)
        with CaptureQueriesContext(connection) as queries:
            client.get(URL)
        # The reader's own session and early-access checks only: nothing counted again.
        self.assertFalse([query for query in queries if "teamtrialsmatchrunner" in query["sql"].lower()])


class FreeReaderCutTests(CalculatorTestCase):
    def test_each_list_to_ten_after_what_the_page_cant_draw_and_only_opened_umas(self):
        umas = [{"uma": uma, "share": 0.5} for uma in range(1, 30)]
        scores = [{"uma": uma, "average": 9000 - uma, "marks": 1, "ranked": False} for uma in range(1, 30)]
        cards = [{"card": card, "share": 0.5} for card in range(100, 130)]
        skills = [{"skill": skill, "rate": 0.5, "carried": 0.5} for skill in range(500, 530)]
        race = {
            "race": "sprint", "needs": 0, "umas": umas[:12], "aces": [], "styles": {}, "spread": None,
            "scores": scores, "skills": skills, "cards": cards, "parents": umas,
        }
        payload = {
            "generated_at": "now", "floor": 30, "needs": 0, "umas": [], "by_race": [race], "previous": None,
            "skills": skills, "cards": cards, "parents": umas,
            "by_uma": [{"uma": uma, "cards": [], "parents": []} for uma in range(1, 30)],
        }
        # Uma 1 and card 100 have no picture.
        known = (frozenset(range(2, 30)), frozenset(range(101, 130)))
        with mock.patch.object(rankings_public, "known_ids", return_value=known):
            cut = rankings_public.team_trials(payload)
        sprint = cut["by_race"][0]
        self.assertEqual([row["uma"] for row in sprint["scores"]], list(range(2, 2 + TOP)))
        self.assertEqual([row["card"] for row in sprint["cards"]], list(range(101, 101 + TOP)))
        self.assertEqual(len(sprint["skills"]), TOP)
        self.assertEqual((len(cut["skills"]), len(cut["cards"]), len(cut["parents"])), (TOP, TOP, TOP))
        # Only the umas whose rows the reader can open.
        self.assertEqual({row["uma"] for row in cut["by_uma"]}, set(range(2, 2 + TOP)) | set(range(2, 12)))
