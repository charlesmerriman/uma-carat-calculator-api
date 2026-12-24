"""Team Trials planned runners (notes/team-trials-plan-2.md, PR 5.2): the
plan routes, the bench's rules, a lineup slot's link to a plan, how an old
tab's save keeps a link it cannot see, and what happens to plans when an
account goes. team_trials_plans.py and team_trials_lineups._plans have the
rules."""

import uuid
from io import StringIO
from types import SimpleNamespace
from unittest import mock

from django.core.management import call_command
from rest_framework.test import APIClient

from calculatorapi.models import (
    TEAM_TRIALS_PLANS_PER_RACE,
    TEAM_TRIALS_TYPED_SPARKS_MAX,
    CustomUser,
    Spark,
    TeamTrialsPlannedCard,
    TeamTrialsPlannedParent,
    TeamTrialsPlannedRunner,
    TeamTrialsSlot,
    TrainedUma,
)
from calculatorapi.views import team_trials as team_trials_view

from .base import CalculatorTestCase
from .factories import auth_client, make_user
from .test_pvp_teams import make_card, make_uma
from .test_team_trials import STATS

PLANS = "/team-trials/planned-runners"


class PlanFixture(CalculatorTestCase):  # pylint: disable=too-many-instance-attributes
    """An early-access account; umas with two outfits each of Oguri Cap and
    Maruzensky; a veteran of Oguri and of Gold Ship; seven cards."""

    def setUp(self):
        self.user = make_user("trainer")
        self.user.early_access = True
        self.user.save(update_fields=["early_access"])
        self.client, _ = auth_client(self.user)
        self.oguri = make_uma("Oguri Cap", 100601)
        self.oguri_xmas = make_uma("Oguri Cap (Christmas)", 100602)
        self.maruzensky = make_uma("Maruzensky", 100401)
        self.maru_summer = make_uma("Maruzensky (Summer)", 100402)
        self.gold_ship = make_uma("Gold Ship", 100701)
        self.vet_oguri = self.veteran(self.oguri)
        self.vet_ship = self.veteran(self.gold_ship)
        self.cards = [make_card(f"Card {n}", 30000 + n) for n in range(1, 8)]

    def veteran(self, uma, user=None):
        return TrainedUma.objects.create(user=user or self.user, uma=uma, source="manual", **STATS)

    def deck(self, count=6):
        return [{"slot": n + 1, "support_card": card.id} for n, card in enumerate(self.cards[:count])]

    def body(self, uma=None, race="mile", **extra):
        return {"race": race, "uma": (uma or self.oguri).id, "style": "late", **extra}

    def put_plan(self, key=None, client=None, **body):
        key = key or uuid.uuid4()
        return key, (client or self.client).put(f"{PLANS}/{key}", self.body(**body), format="json")

    def plan(self, key=None, **body):
        """A plan made through the route, as the page makes one."""
        key, res = self.put_plan(key, **body)
        self.assertEqual(res.status_code, 201, res.content)
        return key

    def refused(self, message, key=None, **body):
        before = TeamTrialsPlannedRunner.objects.count()
        _, res = self.put_plan(key, **body)
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(res.json(), {"error": message})
        self.assertEqual(TeamTrialsPlannedRunner.objects.count(), before)

    @staticmethod
    def slot(uma, veteran=None, style="front", **extra):
        """A slot on the wire as the NEW page sends it: with a `planned_runner`
        key (null unless `extra` names a plan) and a `retrain` key."""
        return {"uma": uma.id, "style": style, "trained_uma": veteran.id if veteran else None,
                "retrain": False, "planned_runner": None, **extra}

    @staticmethod
    def old_slot(uma, veteran=None, style="front", **extra):
        """A slot as an OLD tab sends it: neither `retrain` nor `planned_runner`."""
        return {"uma": uma.id, "style": style, "trained_uma": veteran.id if veteran else None, **extra}

    def put_lineup(self, races, kind="goal"):
        return self.client.put(f"/team-trials/lineups/{kind}", {"races": races}, format="json")

    def saved(self, races, kind="goal"):
        res = self.put_lineup(races, kind)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def lineup_refused(self, races, message, kind="goal"):
        res = self.put_lineup(races, kind)
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(res.json(), {"error": message})

    @staticmethod
    def stored(key):
        return TeamTrialsPlannedRunner.objects.get(key=key)

    @staticmethod
    def slot_of(uma, kind="goal"):
        return TeamTrialsSlot.objects.get(lineup__kind=kind, uma=uma)


# ── PUT: create and replace ──────────────────────────────────────────────────

class PlanPutTests(PlanFixture):

    def test_a_plan_is_created_and_read_back_with_the_lineups(self):
        key = uuid.uuid4()
        parents = [{"position": 1, "uma": self.gold_ship.id, "trained_uma": self.vet_ship.id},
                   {"position": 2, "uma": self.maruzensky.id}]
        _, res = self.put_plan(key, target_score=21000, cards=self.deck(), parents=parents)
        self.assertEqual(res.status_code, 201, res.content)
        plan = res.json()
        self.assertEqual(plan["key"], str(key))
        self.assertEqual((plan["race"], plan["uma"], plan["style"], plan["target_score"], plan["order"]),
                         ("mile", self.oguri.id, "late", 21000, 0))
        self.assertEqual(plan["cards"], self.deck())
        self.assertEqual(plan["parents"], [
            {"position": 1, "uma": self.gold_ship.id, "trained_uma": self.vet_ship.id, "sparks": []},
            {"position": 2, "uma": self.maruzensky.id, "trained_uma": None, "sparks": []},
        ])
        listed = self.client.get("/team-trials/lineups").json()
        self.assertEqual(listed, {"current": None, "goal": None, "planned_runners": [plan]})

    def test_a_new_plan_goes_to_the_foot_of_its_race(self):
        first, second = self.plan(), self.plan(uma=self.gold_ship)
        other_race = self.plan(race="long")
        self.assertEqual([self.stored(key).order for key in (first, second, other_race)], [0, 1, 0])

    def test_a_put_replaces_the_plan_whole_and_keeps_its_place(self):
        key = self.plan(cards=self.deck(), parents=[{"position": 1, "uma": self.gold_ship.id}])
        self.plan(uma=self.gold_ship)
        _, res = self.put_plan(key, style="pace", target_score=18000, cards=self.deck(2))
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.json()["style"], res.json()["target_score"], res.json()["order"]), ("pace", 18000, 0))
        self.assertEqual(res.json()["cards"], self.deck(2))
        self.assertEqual(res.json()["parents"], [])
        self.assertEqual(TeamTrialsPlannedRunner.objects.count(), 2)
        self.assertEqual(TeamTrialsPlannedCard.objects.count(), 2)
        self.assertFalse(TeamTrialsPlannedParent.objects.exists())

    def test_a_new_style_is_copied_onto_every_slot_holding_her(self):
        key = self.plan()
        for kind in ("current", "goal"):
            self.saved({"mile": [self.slot(self.oguri, planned_runner=str(key))]}, kind)
        self.put_plan(key, style="end")
        self.assertEqual(set(TeamTrialsSlot.objects.values_list("style", flat=True)), {"end"})

    def test_the_same_uma_may_be_planned_twice_in_a_race(self):
        self.plan()
        self.plan()
        self.assertEqual(TeamTrialsPlannedRunner.objects.filter(uma=self.oguri, race="mile").count(), 2)

    def test_keys_are_per_account(self):
        key = self.plan()
        other = make_user("other")
        other.early_access = True
        other.save(update_fields=["early_access"])
        client, _ = auth_client(other)
        _, res = self.put_plan(key, client=client, uma=self.gold_ship, race="long")
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(TeamTrialsPlannedRunner.objects.filter(key=key).count(), 2)
        self.assertEqual(TeamTrialsPlannedRunner.objects.get(key=key, user=self.user).uma, self.oguri)
        self.assertEqual(len(client.get("/team-trials/lineups").json()["planned_runners"]), 1)

    def test_refused_a_changed_race_or_uma(self):
        key = self.plan()
        self.refused("A plan keeps its uma and race.", key, race="long")
        self.refused("A plan keeps its uma and race.", key, uma=self.gold_ship)

    def test_refused_a_plan_past_the_benchs_cap(self):
        for _ in range(TEAM_TRIALS_PLANS_PER_RACE):
            last = self.plan()
        self.refused(f"A race can hold up to {TEAM_TRIALS_PLANS_PER_RACE} plans.")
        # A full bench can still be edited, and another race is its own bench.
        self.assertEqual(self.put_plan(last, style="end")[1].status_code, 200)
        self.plan(race="long")

    def test_refused_a_deck_pvp_teams_would_refuse(self):
        seven = self.deck(6) + [{"slot": 6, "support_card": self.cards[6].id}]
        self.refused("A deck holds 6 cards.", cards=seven)
        same_slot = [{"slot": 1, "support_card": self.cards[0].id}, {"slot": 1, "support_card": self.cards[1].id}]
        self.refused("Two cards are in the same slot.", cards=same_slot)
        twice = [{"slot": 1, "support_card": self.cards[0].id}, {"slot": 6, "support_card": self.cards[0].id}]
        self.refused("A deck can't hold the same card twice.", cards=twice)
        self.refused("One of those support cards isn't on the site any more.",
                     cards=[{"slot": 1, "support_card": 999999}])
        self.refused("Ensure this value is less than or equal to 6.",
                     cards=[{"slot": 7, "support_card": self.cards[0].id}])

    def test_a_placeholder_may_stand_in_twice(self):
        any_speed = self.cards[0]
        any_speed.is_placeholder = True
        any_speed.save(update_fields=["is_placeholder"])
        self.plan(cards=[{"slot": 1, "support_card": any_speed.id}, {"slot": 2, "support_card": any_speed.id}])

    def test_refused_a_runner_who_cannot_race(self):
        casual = make_uma("Trainer", 900101)
        self.refused("Casual outfits and NPCs can't race in a team.", uma=casual)
        self.refused("One of those umas isn't on the site any more.", uma=SimpleNamespace(id=999999))

    def test_refused_a_parent_of_the_runners_own_character(self):
        self.refused("An uma can't be her own parent.", parents=[{"position": 1, "uma": self.oguri_xmas.id}])
        self.refused("An uma can't be her own parent.", parents=[{"position": 2, "uma": self.oguri.id}])

    def test_refused_two_parents_of_one_character(self):
        self.refused("The two parents can't be the same uma.",
                     parents=[{"position": 1, "uma": self.maruzensky.id}, {"position": 2, "uma": self.maru_summer.id}])
        self.refused("The two parents can't be the same uma.", uma=self.gold_ship,
                     parents=[{"position": 1, "uma": self.oguri.id}, {"position": 2, "uma": self.oguri.id}])
        # The other parent's veteran counts as her outfit.
        self.refused("The two parents can't be the same uma.", uma=self.gold_ship,
                     parents=[{"position": 1, "uma": self.oguri.id, "trained_uma": self.vet_oguri.id},
                              {"position": 2, "uma": self.oguri_xmas.id}])

    def test_two_parents_of_different_characters_are_allowed(self):
        self.plan(parents=[{"position": 1, "uma": self.maruzensky.id}, {"position": 2, "uma": self.gold_ship.id}])
        # No game id, so no character id: each is matched by herself alone.
        self.plan(uma=self.gold_ship,
                  parents=[{"position": 1, "uma": make_uma("Unlisted A", None).id},
                           {"position": 2, "uma": make_uma("Unlisted B", None).id}])

    def test_refused_parents_the_game_would_not_take(self):
        same_place = [{"position": 1, "uma": self.gold_ship.id}, {"position": 1, "uma": self.maruzensky.id}]
        self.refused("Two parents are in the same place.", parents=same_place)
        self.refused("Ensure this value is less than or equal to 2.",
                     parents=[{"position": 3, "uma": self.gold_ship.id}])
        self.refused("Casual outfits and NPCs can't be parents.",
                     parents=[{"position": 1, "uma": make_uma("Trainer", 900101).id}])

    def test_refused_a_veteran_not_yours_or_of_another_outfit(self):
        theirs = self.veteran(self.gold_ship, user=make_user("other"))
        self.refused("That veteran isn't in your collection any more.",
                     parents=[{"position": 1, "uma": self.gold_ship.id, "trained_uma": theirs.id}])
        other_outfit = [{"position": 1, "uma": self.oguri_xmas.id, "trained_uma": self.vet_oguri.id}]
        self.refused("A veteran can only run as her own outfit.", uma=self.maruzensky, parents=other_outfit)

    def test_refused_one_veteran_as_both_parents(self):
        both = [{"position": 1, "uma": self.gold_ship.id, "trained_uma": self.vet_ship.id},
                {"position": 2, "uma": self.gold_ship.id, "trained_uma": self.vet_ship.id}]
        self.refused("A veteran can only be one of the two parents.", parents=both)

    def test_a_deleted_veteran_leaves_the_parent_outfit(self):
        key = self.plan(parents=[{"position": 1, "uma": self.gold_ship.id, "trained_uma": self.vet_ship.id}])
        self.vet_ship.delete()
        parent = self.stored(key).parents.get()
        self.assertEqual((parent.uma, parent.trained_uma), (self.gold_ship, None))

    def test_refused_a_plan_with_no_strategy_or_race_the_game_has(self):
        self.refused('"runaway" is not a valid choice.', style="runaway")
        self.refused('"turf" is not a valid choice.', race="turf")

    def test_the_routes_keep_to_the_switch_and_a_key(self):
        # Open to every account; the switch still locks them in one line.
        self.user.early_access = False
        self.user.save(update_fields=["early_access"])
        self.assertEqual(self.put_plan()[1].status_code, 201)
        with mock.patch.object(team_trials_view, "EARLY_ACCESS_ONLY", True):
            self.assertEqual(self.put_plan()[1].status_code, 403)
            self.assertEqual(self.client.delete(f"{PLANS}/{uuid.uuid4()}").status_code, 403)
            order = self.client.put(f"{PLANS}/order", {"race": "mile", "keys": []}, format="json")
            self.assertEqual(order.status_code, 403)
        self.assertEqual(APIClient().put(f"{PLANS}/{uuid.uuid4()}", self.body(), format="json").status_code, 401)
        self.assertEqual(self.client.put(f"{PLANS}/not-a-key", self.body(), format="json").status_code, 404)


# ── DELETE and the order ─────────────────────────────────────────────────────

class PlanDeleteAndOrderTests(PlanFixture):

    def test_a_plan_is_removed_with_its_deck_and_parents(self):
        key = self.plan(cards=self.deck(), parents=[{"position": 1, "uma": self.gold_ship.id}])
        self.assertEqual(self.client.delete(f"{PLANS}/{key}").status_code, 204)
        self.assertFalse(TeamTrialsPlannedRunner.objects.exists())
        self.assertFalse(TeamTrialsPlannedCard.objects.exists() or TeamTrialsPlannedParent.objects.exists())
        # Gone already, or never there: still a 204 (a retried delete).
        self.assertEqual(self.client.delete(f"{PLANS}/{key}").status_code, 204)

    def test_refused_while_a_slot_holds_her(self):
        key = self.plan()
        self.saved({"mile": [self.slot(self.oguri, planned_runner=str(key))]}, "current")
        res = self.client.delete(f"{PLANS}/{key}")
        self.assertEqual((res.status_code, res.json()), (400, {"error": "Take her off the lineup first."}))
        self.saved({"mile": [self.slot(self.oguri)]}, "current")
        self.assertEqual(self.client.delete(f"{PLANS}/{key}").status_code, 204)

    def test_another_accounts_delete_touches_nothing(self):
        key = self.plan()
        other = make_user("other")
        other.early_access = True
        other.save(update_fields=["early_access"])
        client, _ = auth_client(other)
        self.assertEqual(client.delete(f"{PLANS}/{key}").status_code, 204)
        self.assertTrue(TeamTrialsPlannedRunner.objects.filter(key=key).exists())

    def order(self, race, keys):
        res = self.client.put(f"{PLANS}/order", {"race": race, "keys": [str(key) for key in keys]}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return [uuid.UUID(plan["key"]) for plan in res.json()["planned_runners"]]

    def test_a_bench_is_reordered(self):
        a, b, c = self.plan(), self.plan(uma=self.gold_ship), self.plan(uma=self.maruzensky)
        long_plan = self.plan(race="long")
        self.assertEqual(self.order("mile", [c, a, b]), [c, a, b])
        self.assertEqual([self.stored(key).order for key in (c, a, b)], [0, 1, 2])
        # A key the race does not hold is skipped; one left out follows.
        self.assertEqual(self.order("mile", [b, uuid.uuid4(), long_plan, b]), [b, c, a])
        self.assertEqual(self.stored(long_plan).order, 0)
        listed = self.client.get("/team-trials/lineups").json()["planned_runners"]
        self.assertEqual([plan["key"] for plan in listed if plan["race"] == "mile"], [str(b), str(c), str(a)])


# ── The lineup save, from a page that knows plans ────────────────────────────

class LineupPlanTests(PlanFixture):

    def test_a_slot_runs_a_plan_with_its_style_and_target(self):
        key = self.plan(target_score=19500)
        body = self.saved({"mile": [self.slot(self.oguri, style="front", planned_runner=str(key), target_score=1)]})
        sent = body["races"]["mile"][0]
        self.assertEqual((sent["planned_runner"], sent["style"], sent["target_score"]), (str(key), "late", None))
        self.assertEqual(self.stored(key).target_score, 19500)

    def test_a_stronger_veteran_may_hold_a_plan_and_a_plain_one_may_not(self):
        key = str(self.plan())
        self.saved({"mile": [self.slot(self.oguri, self.vet_oguri, retrain=True, planned_runner=key)]})
        self.assertEqual(self.slot_of(self.oguri).planned_runner, self.stored(key))
        self.saved({"mile": [self.slot(self.oguri, self.vet_oguri, retrain=False, planned_runner=key)]})
        self.assertIsNone(self.slot_of(self.oguri).planned_runner)
        self.saved({"mile": [self.slot(self.oguri, self.vet_oguri, retrain=True, planned_runner=key)]}, "current")
        self.assertIsNone(self.slot_of(self.oguri, "current").planned_runner)

    def test_one_plan_may_stand_in_both_lineups(self):
        key = str(self.plan())
        self.saved({"mile": [self.slot(self.oguri, planned_runner=key)]}, "current")
        self.saved({"mile": [self.slot(self.oguri, planned_runner=key)]}, "goal")
        self.assertEqual(self.stored(key).slots.count(), 2)

    def test_null_unlinks_and_the_plan_stays_on_the_bench(self):
        key = str(self.plan())
        self.saved({"mile": [self.slot(self.oguri, planned_runner=key)]})
        self.saved({"mile": [self.slot(self.oguri, planned_runner=None)]})
        self.assertIsNone(self.slot_of(self.oguri).planned_runner)
        self.assertTrue(TeamTrialsPlannedRunner.objects.filter(key=key).exists())

    def test_refused_a_plan_that_is_not_the_slots(self):
        mile_oguri = str(self.plan())
        long_oguri = str(self.plan(race="long"))
        self.lineup_refused({"mile": [self.slot(self.gold_ship, planned_runner=mile_oguri)]},
                            "A plan keeps its uma and race.")
        self.lineup_refused({"mile": [self.slot(self.oguri, planned_runner=long_oguri)]},
                            "A plan keeps its uma and race.")
        self.lineup_refused({"mile": [self.slot(self.oguri, planned_runner=str(uuid.uuid4()))]},
                            "That plan isn't on your list any more.")
        self.lineup_refused({"mile": [self.slot(self.oguri, planned_runner=mile_oguri)],
                             "long": [self.slot(self.gold_ship, planned_runner=mile_oguri)]},
                            "A plan can only run in one place on the team.")
        self.assertFalse(TeamTrialsSlot.objects.exists())

    def test_refused_another_accounts_plan(self):
        other = make_user("other")
        theirs = TeamTrialsPlannedRunner.objects.create(user=other, key=uuid.uuid4(), race="mile", uma=self.oguri,
                                                        style="late")
        self.lineup_refused({"mile": [self.slot(self.oguri, planned_runner=str(theirs.key))]},
                            "That plan isn't on your list any more.")


# ── A plan's note ───────────────────────────────────────────────────────────

class PlanNoteTests(PlanFixture):
    """The player's own note on a planned uma (notes/team-trials-plan-3.md, T13)."""

    def test_a_note_is_saved_read_back_and_replaced(self):
        key = self.plan(note="Wit build.\nNeeds Groundwork.")
        self.assertEqual(self.stored(key).note, "Wit build.\nNeeds Groundwork.")
        listed = self.client.get("/team-trials/lineups").json()["planned_runners"]
        self.assertEqual(listed[0]["note"], "Wit build.\nNeeds Groundwork.")
        # The second PUT is a replace: its note is written too.
        _, res = self.put_plan(key, note="Speed build")
        self.assertEqual((res.status_code, res.json()["note"]), (200, "Speed build"))
        self.assertEqual(self.stored(key).note, "Speed build")

    def test_a_new_plan_without_one_starts_blank(self):
        _, res = self.put_plan()
        self.assertEqual(res.json()["note"], "")

    def test_a_save_without_the_key_keeps_it_and_an_empty_one_clears_it(self):
        key = self.plan(note="Keep me")
        # A page older than the field sends the plan whole, minus the note.
        _, res = self.put_plan(key, target_score=20000)
        self.assertEqual((res.json()["note"], res.json()["target_score"]), ("Keep me", 20000))
        self.put_plan(key, note="")
        self.assertEqual(self.stored(key).note, "")

    def test_a_note_is_capped(self):
        self.refused("Ensure this field has no more than 1000 characters.", note="x" * 1001)
        self.assertEqual(self.put_plan(note="x" * 1000)[1].status_code, 201)

    def test_another_account_cannot_touch_it(self):
        key = self.plan(note="private")
        rival, _ = auth_client(make_user("rival", is_staff=True))
        # The same key from another account is that account's own new plan.
        rival.put(f"{PLANS}/{key}", self.body(note="mine"), format="json")
        self.assertEqual(TeamTrialsPlannedRunner.objects.get(user=self.user).note, "private")
        self.assertEqual(rival.get("/team-trials/lineups").json()["planned_runners"][0]["note"], "mine")


# ── The lineup save, from a tab loaded before plans ──────────────────────────

class OldTabTests(PlanFixture):
    """An old tab sends no `planned_runner` key (nor `retrain`). Its save keeps
    the plan the old slot held: the same veteran, or the same uma for a plan
    slot, in the same race."""

    def link(self, uma, veteran=None, race="mile", **plan):
        key = str(self.plan(uma=uma, race=race, **plan))
        self.saved({race: [self.slot(uma, veteran, retrain=veteran is not None, planned_runner=key)]})
        return key

    def test_a_plan_slot_keeps_its_plan_wherever_it_stands_in_the_race(self):
        key = self.link(self.gold_ship)
        body = self.saved({"mile": [self.old_slot(self.oguri), self.old_slot(self.gold_ship)]})
        self.assertEqual(body["races"]["mile"][1]["planned_runner"], key)

    def test_its_target_goes_to_the_plan_and_a_null_leaves_the_plans(self):
        key = self.link(self.gold_ship, target_score=18000)
        self.saved({"mile": [self.old_slot(self.gold_ship, target_score=19000)]})
        self.assertEqual(self.stored(key).target_score, 19000)
        self.assertIsNone(self.slot_of(self.gold_ship).target_score)
        # Its next save sends back the null a linked slot reads as.
        self.saved({"mile": [self.old_slot(self.gold_ship, target_score=None)]})
        self.assertEqual(self.stored(key).target_score, 19000)
        self.assertEqual(self.slot_of(self.gold_ship).planned_runner.key, uuid.UUID(key))

    def test_a_slot_moved_to_another_race_leaves_its_plan(self):
        self.link(self.gold_ship)
        self.saved({"long": [self.old_slot(self.gold_ship)]})
        self.assertIsNone(self.slot_of(self.gold_ship).planned_runner)

    def test_the_slot_takes_the_plans_style(self):
        self.link(self.gold_ship)
        self.saved({"mile": [self.old_slot(self.gold_ship, style="front")]})
        self.assertEqual(self.slot_of(self.gold_ship).style, "late")

    def test_a_stronger_veteran_keeps_her_plan_over_two_saves(self):
        key = self.link(self.oguri, self.vet_oguri, target_score=21000)
        # The tab's first save still holds the target it loaded.
        self.saved({"mile": [self.old_slot(self.oguri, self.vet_oguri, target_score=21000)]})
        # Its answer put the slot's NULL into the tab, which sends it next.
        self.saved({"mile": [self.old_slot(self.oguri, self.vet_oguri, target_score=None)]})
        slot = self.slot_of(self.oguri)
        self.assertEqual((slot.retrain, slot.planned_runner.key, slot.target_score), (True, uuid.UUID(key), None))
        self.assertEqual(self.stored(key).target_score, 21000)

    def test_a_stronger_veteran_whose_plan_has_no_target_stays_stronger(self):
        # A deck and parents, no target yet: still hers, still stronger.
        key = self.link(self.oguri, self.vet_oguri, cards=self.deck())
        self.saved({"mile": [self.old_slot(self.oguri, self.vet_oguri)]})
        slot = self.slot_of(self.oguri)
        self.assertEqual((slot.retrain, slot.planned_runner.key), (True, uuid.UUID(key)))

    def test_a_veteran_with_no_plan_is_still_read_from_her_target(self):
        self.saved({"mile": [self.old_slot(self.oguri, self.vet_oguri)]})
        self.assertFalse(self.slot_of(self.oguri).retrain)
        self.saved({"mile": [self.old_slot(self.oguri, self.vet_oguri, target_score=20000)]})
        self.assertTrue(self.slot_of(self.oguri).retrain)

    def test_a_plan_slot_that_gains_a_veteran_is_a_new_place(self):
        self.link(self.oguri)
        self.saved({"mile": [self.old_slot(self.oguri, self.vet_oguri, target_score=20000)]})
        slot = self.slot_of(self.oguri)
        self.assertEqual((slot.retrain, slot.planned_runner, slot.target_score), (True, None, 20000))

    def test_an_old_tabs_lineup_save_keeps_the_plans_note(self):
        key = self.link(self.gold_ship, note="Late surger build")
        self.saved({"mile": [self.old_slot(self.gold_ship)]})
        self.assertEqual(self.stored(key).note, "Late surger build")

    def test_the_other_lineups_link_is_not_borrowed(self):
        key = str(self.plan(uma=self.gold_ship))
        self.saved({"mile": [self.slot(self.gold_ship, planned_runner=key)]}, "current")
        self.saved({"mile": [self.old_slot(self.gold_ship)]}, "goal")
        self.assertIsNone(self.slot_of(self.gold_ship, "goal").planned_runner)
        self.assertEqual(self.slot_of(self.gold_ship, "current").planned_runner.key, uuid.UUID(key))


# ── Reading, and the account going ───────────────────────────────────────────

class PlanReadAndAccountTests(PlanFixture):

    def fill(self):
        """Plans with decks and parents, slotted across both lineups."""
        races = {}
        for race, uma in (("sprint", self.oguri), ("mile", self.gold_ship), ("long", self.maruzensky)):
            key = str(self.plan(uma=uma, race=race, cards=self.deck(),
                                parents=[{"position": 1, "uma": self.maru_summer.id if uma != self.maruzensky
                                          else self.gold_ship.id}]))
            races[race] = [self.slot(uma, planned_runner=key)]
            self.plan(uma=uma, race=race, cards=self.deck(3))   # one on the bench too
        self.saved(races, "current")
        self.saved(races, "goal")

    def test_the_lineups_read_is_a_fixed_number_of_queries(self):
        self.fill()
        # The token (with its account), lineups, slots (their plans joined),
        # plans, cards, parents: the same however many plans there are or how
        # many slots hold them. (The page is open, so no early-access check
        # reads the supporter row; with the switch on it is one more.)
        with self.assertNumQueries(6):
            body = self.client.get("/team-trials/lineups").json()
        self.assertEqual(len(body["planned_runners"]), 6)
        self.assertTrue(all(body[kind]["races"]["mile"][0]["planned_runner"] for kind in ("current", "goal")))

    def test_deleting_the_account_erases_its_plans(self):
        self.fill()
        client = APIClient()
        client.force_authenticate(self.user)
        self.assertEqual(client.delete("/account").status_code, 204)
        for model in (TeamTrialsPlannedRunner, TeamTrialsPlannedCard, TeamTrialsPlannedParent, TeamTrialsSlot):
            self.assertFalse(model.objects.exists(), model.__name__)

    def test_the_purge_leaves_plans_with_the_account_row(self):
        # purge_user_pii keeps the account row and strips who it was; a plan,
        # like a lineup, holds no personal data, so it stays (unreachable).
        self.fill()
        call_command("purge_user_pii", "--no-input", stdout=StringIO())
        self.assertTrue(CustomUser.objects.filter(pk=self.user.pk).exists())
        self.assertEqual(TeamTrialsPlannedRunner.objects.filter(user=self.user).count(), 6)
        self.assertEqual(TeamTrialsSlot.objects.filter(planned_runner__isnull=False).count(), 6)


# ── A borrowed parent's typed sparks ─────────────────────────────────────────

class TypedSparkTests(PlanFixture):
    """A parent who is not the player's veteran carries the sparks the player
    typed from the game's screen (team_trials_plans._check_sparks)."""

    # The game's factor ids: the spark's own number then its stars.
    SPEED_1, SPEED_3, STAMINA_2 = 101, 103, 202
    TURF_3, MILE_2 = 1103, 3202
    CORNERING_1, CORNERING_2, ARIMA_1 = 2000101, 2000102, 1000101
    SHIP_GREEN_2, MARU_GREEN_1 = 10070102, 10040101   # Gold Ship's 100701, Maruzensky's 100401

    def setUp(self):
        super().setUp()
        for spark_id, kind, name in (
            (101, "stat", "Speed"), (103, "stat", "Speed"), (202, "stat", "Stamina"),
            (1103, "aptitude", "Turf"), (3202, "aptitude", "Mile"),
            (2000101, "skill", "Right-Handed"), (2000102, "skill", "Right-Handed"),
            (1000101, "race", "Arima Kinen"),
            (10070102, "unique", "Legend of the Unsinkable Ship"), (10040101, "unique", "Red Shift"),
        ):
            Spark.objects.create(id=spark_id, kind=kind, stars=spark_id % 100, name=name)

    def ship(self, sparks=None, position=1, **extra):
        """Gold Ship as a borrowed parent, with `sparks` if given (else the key is left out)."""
        parent = {"position": position, "uma": self.gold_ship.id, **extra}
        if sparks is not None:
            parent["sparks"] = sparks
        return parent

    def stored_sparks(self, key):
        return [parent.sparks for parent in self.stored(key).parents.all()]

    def test_typed_sparks_are_saved_and_read_back(self):
        sparks = [self.SPEED_3, self.TURF_3, self.SHIP_GREEN_2, self.CORNERING_1, self.ARIMA_1]
        key, res = self.put_plan(parents=[self.ship(sparks), {"position": 2, "uma": self.maruzensky.id}])
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual([parent["sparks"] for parent in res.json()["parents"]], [sparks, []])
        listed = self.client.get("/team-trials/lineups").json()["planned_runners"][0]
        self.assertEqual(listed, res.json())
        self.assertEqual(self.stored_sparks(key), [sparks, []])

    def test_a_save_without_the_key_keeps_them_and_an_empty_list_clears_them(self):
        key = self.plan(parents=[self.ship([self.SPEED_3, self.MILE_2])])
        # A page older than the field sends the parent without `sparks`.
        self.put_plan(key, style="pace", parents=[self.ship()])
        self.assertEqual(self.stored_sparks(key), [[self.SPEED_3, self.MILE_2]])
        self.put_plan(key, parents=[self.ship([])])
        self.assertEqual(self.stored_sparks(key), [[]])

    def test_a_new_outfit_or_place_or_a_veteran_does_not_inherit_them(self):
        key = self.plan(parents=[self.ship([self.SPEED_3])])
        self.put_plan(key, parents=[{"position": 1, "uma": self.maruzensky.id}])
        self.assertEqual(self.stored_sparks(key), [[]])

        key = self.plan(parents=[self.ship([self.SPEED_3])])
        self.put_plan(key, parents=[self.ship(position=2)])
        self.assertEqual(self.stored_sparks(key), [[]])

        key = self.plan(parents=[self.ship([self.SPEED_3])])
        self.put_plan(key, parents=[self.ship(trained_uma=self.vet_ship.id)])
        self.assertEqual(self.stored_sparks(key), [[]])

    def test_refused_sparks_on_a_linked_veteran(self):
        self.refused("A veteran's sparks come from your game file.",
                     parents=[self.ship([self.SPEED_3], trained_uma=self.vet_ship.id)])
        # An empty list on her is no sparks, so it is fine.
        self.plan(parents=[self.ship([], trained_uma=self.vet_ship.id)])

    def test_refused_a_spark_the_game_does_not_have(self):
        self.refused("One of those sparks isn't in the game.", parents=[self.ship([self.SPEED_3, 104])])

    def test_refused_a_spark_twice_or_at_two_star_levels(self):
        self.refused("A parent has each spark once.", parents=[self.ship([self.SPEED_3, self.SPEED_3])])
        self.refused("A parent has each spark once.", parents=[self.ship([self.CORNERING_1, self.CORNERING_2])])

    def test_refused_a_second_blue_pink_or_green(self):
        self.refused("A parent has one blue spark.", parents=[self.ship([self.SPEED_1, self.STAMINA_2])])
        self.refused("A parent has one pink spark.", parents=[self.ship([self.TURF_3, self.MILE_2])])
        self.refused("A parent has one green spark.", parents=[self.ship([self.SHIP_GREEN_2, self.MARU_GREEN_1])])

    def test_refused_a_green_spark_that_is_not_hers(self):
        self.refused("A green spark is her own unique skill.", parents=[self.ship([self.MARU_GREEN_1])])
        self.plan(parents=[{"position": 1, "uma": self.maruzensky.id, "sparks": [self.MARU_GREEN_1]}])

    def test_refused_a_list_that_is_not_ids_or_too_long(self):
        self.refused("A valid integer is required.", parents=[self.ship([True])])
        self.refused("A valid integer is required.", parents=[self.ship(["fast"])])
        too_many = list(range(1, TEAM_TRIALS_TYPED_SPARKS_MAX + 2))
        self.refused(f"Ensure this field has no more than {TEAM_TRIALS_TYPED_SPARKS_MAX} elements.",
                     parents=[self.ship(too_many)])

    def test_every_white_kind_may_be_typed_with_the_rest(self):
        sparks = [self.SPEED_1, self.MILE_2, self.CORNERING_2, self.ARIMA_1]
        self.plan(uma=self.maruzensky, parents=[self.ship(sparks), {"position": 2, "uma": self.oguri.id,
                                                                     "sparks": [self.STAMINA_2]}])

    def test_the_spark_list_is_public_and_cached(self):
        res = APIClient().get("/team-trials/sparks")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["Cache-Control"], "public, max-age=3600")
        sparks = res.json()["sparks"]
        self.assertEqual(len(sparks), 10)
        self.assertEqual(sparks[0], {"id": 101, "kind": "stat", "stars": 1, "name": "Speed"})
        self.assertEqual([spark["id"] for spark in sparks], sorted(spark["id"] for spark in sparks))
