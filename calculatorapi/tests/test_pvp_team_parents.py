"""Parents and grandparents planned for a PvP team's umas (parents.py,
notes/pvp-parents-plan.md). The rules a Team Trials plan shares are
test_team_trials_plans.py's; these are the ones a team adds: grandparents, a
tab older than the field, and what a parent edit must leave alone.
"""

from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext

from calculatorapi.models import PvpRun, PvpRunRunner, PvpTeam, PvpTeamMember, PvpTeamParent, Spark, TrainedUma
from calculatorapi.tests.factories import auth_client, make_user
from calculatorapi.tests.test_pvp_teams import PvpTeamFixture, make_uma
from calculatorapi.tests.test_trained_umas import STATS

SPEED_3, STAMINA_2, MILE_2, RIGHT_HANDED_1 = 103, 202, 3202, 2000101
SHIP_GREEN_2 = 10070102  # Gold Ship's own (100701)


class ParentFixture(PvpTeamFixture):  # pylint: disable=too-many-instance-attributes
    """The team fixture plus four more umas to be parents, some sparks, a
    veteran from the game and one typed by hand."""

    def setUp(self):
        super().setUp()
        self.tamamo = make_uma("Tamamo Cross", 102101)
        self.inari = make_uma("Inari One", 104101)
        self.creek = make_uma("Super Creek", 104501)
        self.biwa = make_uma("Biwa Hayahide", 102301)
        for spark_id, kind, name in (
            (SPEED_3, "stat", "Speed"), (STAMINA_2, "stat", "Stamina"), (MILE_2, "aptitude", "Mile"),
            (RIGHT_HANDED_1, "skill", "Right-Handed"), (SHIP_GREEN_2, "unique", "Legend of the Unsinkable Ship"),
        ):
            Spark.objects.create(id=spark_id, kind=kind, stars=spark_id % 100, name=name)
        self.vet_game = self.veteran(self.gold_ship, source="import", import_key=1, game_data={"card_id": 100701})
        self.vet_typed = self.veteran(self.tamamo)

    def veteran(self, uma, user=None, source="manual", **extra):
        return TrainedUma.objects.create(user=user or self.user, uma=uma, source=source, **STATS, **extra)

    @staticmethod
    def parent(position, uma, veteran=None, sparks=()):
        """A parent as the page sends her, and as the API answers."""
        return {
            "position": position, "uma": uma.id,
            "trained_uma": veteran.id if veteran else None, "sparks": list(sparks),
        }

    def oguri_with(self, *parents):
        return [{**self.members(self.oguri)[0], "parents": list(parents)}]

    def team(self, *parents):
        """A team of Oguri Cap with these parents; its id."""
        response = self.create(members=self.oguri_with(*parents))
        self.assertEqual(response.status_code, 201, response.data)
        return response.json()["id"]

    def put(self, team_id, members, client=None):
        return (client or self.client).put(f"/pvp-teams/{team_id}", {"members": members}, format="json")

    def parents_of(self, team_id, uma=None):
        members = self.client.get(f"/pvp-teams/{team_id}").json()["members"]
        return next(member["parents"] for member in members if member["uma"] == (uma or self.oguri).id)

    def refused(self, message, *parents):
        response = self.create(members=self.oguri_with(*parents))
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(response.json(), {"error": message})
        self.assertFalse(PvpTeam.objects.exists())


class SaveTests(ParentFixture):

    def test_a_whole_family_round_trips_in_the_list_and_alone(self):
        family = [
            self.parent(1, self.tamamo, sparks=[SPEED_3, MILE_2, RIGHT_HANDED_1]),
            self.parent(2, self.gold_ship, veteran=self.vet_game),
            self.parent(11, self.inari, sparks=[STAMINA_2]),
            self.parent(12, self.creek),
        ]
        team_id = self.team(*family)
        self.assertEqual(self.parents_of(team_id), family)
        self.assertEqual(self.client.get("/pvp-teams").json()[0]["members"][0]["parents"], family)

    def test_a_member_without_the_key_keeps_her_parents(self):
        """A tab opened before the field autosaves whole teams without it."""
        family = [self.parent(1, self.gold_ship, veteran=self.vet_game), self.parent(2, self.tamamo, sparks=[SPEED_3])]
        team_id = self.team(*family)
        # She changed place, a card went, and somebody joined: still hers.
        silent = self.members(self.maruzensky, self.oguri, cards=False)
        response = self.put(team_id, silent)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.parents_of(team_id), family)
        self.assertEqual(self.parents_of(team_id, self.maruzensky), [])

    def test_another_uma_in_her_place_does_not_inherit_them(self):
        team_id = self.team(self.parent(1, self.tamamo))
        self.put(team_id, self.members(self.maruzensky))
        self.assertEqual(self.parents_of(team_id, self.maruzensky), [])
        self.assertFalse(PvpTeamParent.objects.exists())

    def test_an_empty_list_clears_them(self):
        team_id = self.team(self.parent(1, self.tamamo), self.parent(11, self.inari))
        self.assertEqual(self.put(team_id, self.oguri_with()).status_code, 200)
        self.assertEqual(self.parents_of(team_id), [])

    def test_a_rename_or_a_pin_keeps_them(self):
        family = [self.parent(1, self.tamamo, sparks=[SPEED_3])]
        team_id = self.team(*family)
        for change in ({"name": "Main"}, {"is_focus": True}):
            self.assertEqual(self.client.patch(f"/pvp-teams/{team_id}", change, format="json").status_code, 200)
            self.assertEqual(self.parents_of(team_id), family)

    def test_a_refused_save_leaves_them_as_they_were(self):
        family = [self.parent(1, self.tamamo)]
        team_id = self.team(*family)
        self.assertEqual(self.put(team_id, self.oguri_with(self.parent(1, self.oguri_xmas))).status_code, 400)
        self.assertEqual(self.parents_of(team_id), family)

    def test_parents_stay_saved_under_a_linked_veteran(self):
        """The page shows the veteran's real ones; unlinking brings these back."""
        family = [self.parent(1, self.tamamo)]
        members = self.oguri_with(*family)
        members[0]["trained_uma"] = self.veteran(self.oguri).id
        team_id = self.create(members=members).json()["id"]
        self.assertEqual(self.parents_of(team_id), family)

    def test_a_deleted_veteran_leaves_the_outfit(self):
        team_id = self.team(self.parent(1, self.gold_ship, veteran=self.vet_game))
        self.assertEqual(self.client.delete(f"/trained-umas/{self.vet_game.id}").status_code, 204)
        self.assertEqual(self.parents_of(team_id), [self.parent(1, self.gold_ship)])

    def test_deleting_the_account_deletes_them(self):
        self.team(self.parent(1, self.tamamo))
        self.assertEqual(self.client.delete("/account").status_code, 204)
        self.assertFalse(PvpTeamParent.objects.exists())

    def test_the_database_refuses_a_place_the_game_does_not_have(self):
        self.team()
        member = PvpTeamMember.objects.get()
        with self.assertRaises(IntegrityError), transaction.atomic():
            PvpTeamParent.objects.create(member=member, position=13, uma=self.tamamo)


class RefusalTests(ParentFixture):

    def test_the_rules_a_plan_has_too(self):
        self.refused("An uma can't be her own parent.", self.parent(1, self.oguri_xmas))
        tamamo = self.parent(1, self.tamamo)
        self.refused("The two parents can't be the same uma.", tamamo, {**tamamo, "position": 2})
        self.refused(
            "A veteran can only be one of the two parents.",
            self.parent(1, self.gold_ship, veteran=self.vet_game),
            self.parent(2, self.gold_ship, veteran=self.vet_game),
        )
        self.refused("A parent has each spark once.", self.parent(1, self.tamamo, sparks=[SPEED_3, SPEED_3]))
        self.refused("One of those sparks isn't in the game.", self.parent(1, self.tamamo, sparks=[999]))
        self.refused("A green spark is her own unique skill.", self.parent(1, self.tamamo, sparks=[SHIP_GREEN_2]))
        self.refused(
            "A veteran's sparks come from your game file.",
            self.parent(1, self.gold_ship, veteran=self.vet_game, sparks=[SPEED_3]),
        )
        self.refused("Casual outfits and NPCs can't be parents.", self.parent(1, make_uma("Trainer", 900101)))

    def test_the_same_rules_one_level_down(self):
        ship = self.parent(1, self.gold_ship)
        self.refused("An uma can't be her own parent.", ship, self.parent(11, self.gold_ship))
        tamamo = self.parent(11, self.tamamo)
        self.refused("The two parents can't be the same uma.", ship, tamamo, {**tamamo, "position": 12})
        self.refused("A parent has each spark once.", ship, self.parent(11, self.tamamo, sparks=[MILE_2, MILE_2]))

    def test_a_grandparent_needs_her_parent(self):
        message = "Pick the parent before her own parents."
        self.refused(message, self.parent(2, self.tamamo), self.parent(11, self.inari))

    def test_nobody_is_planned_under_a_veteran_from_the_game(self):
        self.refused(
            "A veteran's parents come from your game file.",
            self.parent(1, self.gold_ship, veteran=self.vet_game), self.parent(11, self.inari),
        )

    def test_under_a_veteran_typed_by_hand_they_can_be(self):
        self.team(self.parent(1, self.tamamo, veteran=self.vet_typed), self.parent(11, self.inari))

    def test_what_the_game_allows_across_the_two_sides(self):
        """The trainee's own character as a grandparent, and one uma as this
        side's parent and the other side's grandparent, same veteran included."""
        self.team(
            self.parent(1, self.tamamo), self.parent(2, self.gold_ship, veteran=self.vet_game),
            self.parent(11, self.oguri_xmas), self.parent(12, self.gold_ship, veteran=self.vet_game),
        )

    def test_another_players_veteran(self):
        theirs = self.veteran(self.tamamo, user=make_user("stranger"))
        gone = "That veteran isn't in your collection any more."
        self.refused(gone, self.parent(1, self.tamamo, veteran=theirs))
        self.refused(gone, self.parent(1, self.inari), self.parent(11, self.tamamo, veteran=theirs))

    def test_a_shape_no_page_sends(self):
        self.refused("Two parents are in the same place.", self.parent(1, self.tamamo), self.parent(1, self.inari))
        self.refused('"3" is not a valid choice.', self.parent(3, self.tamamo))
        # A `null` is no list: refused, never read as "keep them" or "clear them".
        members = [{**self.members(self.oguri)[0], "parents": None}]
        self.assertEqual(self.create(members=members).status_code, 400)

    def test_somebody_elses_team(self):
        team_id = self.team(self.parent(1, self.tamamo))
        stranger, _ = auth_client(make_user("stranger"))
        self.assertEqual(self.put(team_id, self.oguri_with(), client=stranger).status_code, 404)
        self.assertEqual(len(self.parents_of(team_id)), 1)


class LeftAloneTests(ParentFixture):

    def test_a_parent_edit_moves_no_ticket(self):
        """An unraced ticket follows the team's lineup; parents aren't in it."""
        team_id = self.team()
        run = PvpRun.objects.create(
            user=self.user, champions_meeting=self.cm, stage="day", day=1, ticket=1, team_id=team_id
        )
        PvpRunRunner.objects.create(run=run, position=0, uma=self.oguri, style="front")
        before = list(PvpRunRunner.objects.values_list("id", flat=True))
        response = self.put(team_id, self.oguri_with(self.parent(1, self.tamamo, sparks=[SPEED_3])))
        self.assertEqual(response.json()["tickets_followed"], 0)
        self.assertEqual(list(PvpRunRunner.objects.values_list("id", flat=True)), before)

    def test_the_list_costs_the_same_for_one_team_or_three(self):
        def queries():
            with CaptureQueriesContext(connection) as ran:
                self.assertEqual(self.client.get("/pvp-teams").status_code, 200)
            return len(ran)

        self.team(self.parent(1, self.tamamo))
        queries()  # the first read warms the connection
        one = queries()
        self.team(self.parent(1, self.tamamo), self.parent(2, self.inari))
        self.team(self.parent(1, self.tamamo), self.parent(11, self.inari))
        self.assertEqual(queries(), one)
