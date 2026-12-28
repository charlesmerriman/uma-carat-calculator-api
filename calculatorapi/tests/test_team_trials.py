"""
The Team Trials planner's API (notes/team-trials-plan.md).

The game's rule tables: the extractor's reader runs against a tiny made-up
database (no game file needed); the route against the committed file.
A player's lineups: the model's constraints, what a save refuses, the two
routes, and the veteran's running_style column with its fill.
The weekly log: the week's rule (Monday 15:00 UTC), what a save refuses, and
who may read it.
"""

import datetime
import sqlite3
import tempfile
from importlib import import_module
from pathlib import Path
from unittest import mock

from django.apps import apps
from django.db import IntegrityError, transaction

from calculatorapi import public_payload_cache, team_trials_rules, team_trials_weeks
from calculatorapi.game_data_sources import SNAPSHOT_DIR
from calculatorapi.models import (
    TeamTrialsLineup,
    TeamTrialsSlot,
    TeamTrialsWeek,
    TrainedUma,
)
from calculatorapi.views import team_trials as team_trials_view

from .base import CalculatorTestCase
from .factories import auth_client, make_user
from .test_pvp_teams import make_uma
from .test_snapshot_scripts import extractor

STATS = {"speed": 1200, "stamina": 800, "power": 1000, "guts": 400, "wit": 900}


def rules_database(rank_steps):
    """A database with Team Trials' six tables and the three text categories,
    a few rows each. `rank_steps` is how many Team Rank steps it holds."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE text_data (category INTEGER, "index" INTEGER, text TEXT);
        CREATE TABLE team_stadium_raw_score (
            id INTEGER, priority INTEGER, condition_type INTEGER, condition_value_1 INTEGER,
            condition_value_2 INTEGER, score INTEGER, race_score_name_id INTEGER, sort_order INTEGER);
        CREATE TABLE team_stadium_score_bonus (
            id INTEGER, priority INTEGER, condition_type INTEGER, condition_value_1 INTEGER,
            condition_value_2 INTEGER, score_rate INTEGER);
        CREATE TABLE support_card_team_score_bonus (id INTEGER, level INTEGER, score_rate INTEGER);
        CREATE TABLE team_stadium_evaluation_rate (
            id INTEGER, proper_type INTEGER, proper_rank INTEGER, rate INTEGER);
        CREATE TABLE team_stadium_rank (
            id INTEGER, team_rank INTEGER, team_rank_group INTEGER, team_min_value INTEGER,
            team_max_value INTEGER, item_category INTEGER, item_id INTEGER, item_num INTEGER);
        CREATE TABLE team_stadium_class (
            id INTEGER, team_stadium_id INTEGER, team_class INTEGER, unit_max_num INTEGER,
            class_up_range INTEGER, class_down_range INTEGER);
        """
    )
    conn.executemany(
        "INSERT INTO team_stadium_raw_score VALUES (?, 1, ?, ?, ?, ?, ?, ?)",
        [
            # id, type, value 1, value 2, score, race_score_name_id, sort_order.
            # The two text columns are decoys: the name joins on the row's id.
            (19, 1, 0, 0, 5000, 0, 13),
            (23, 5, 0, 0, -500, 0, 7),
            (26, 8, 3, 10, 2500, 0, 4),   # 1-2 star unique, level 10
            (35, 8, 3, 1, 1500, 0, 4),    # ... level 1
            (36, 8, 4, 10, 3000, 0, 4),   # 3 star unique, level 10
            (45, 8, 4, 1, 2000, 0, 4),    # ... level 1
            (57, 8, 1, 0, 500, 99, 5),
        ],
    )
    conn.executemany(
        "INSERT INTO text_data VALUES (?, ?, ?)",
        [
            (140, 19, "Nose"), (141, 19, "Score obtained for winning by a nose"),
            (140, 23, "Rushed"), (141, 23, "Score deducted for becoming Rushed"),
            (140, 26, "Unique Skill Lvl 10 Activated (1-2★)"),
            (140, 35, "Unique Skill Lvl 1 Activated (1-2★)"),
            (140, 36, "Unique Skill Lvl 10 Activated (3★+)"),
            (140, 45, "Unique Skill Lvl 1 Activated (3★+)"),
            (140, 57, "Skill Activated"),
            # What a join on race_score_name_id (99) or sort_order (13) would pick up.
            (140, 99, "WRONG"), (140, 13, "WRONG"), (140, 0, "WRONG"),
            (148, 1, "Ace Bonus"), (148, 2, "Opponent Rating Bonus"),
        ],
    )
    conn.executemany(
        "INSERT INTO team_stadium_score_bonus VALUES (?, 1, ?, ?, 0, ?)",
        [(1, 1, 1, 1000), (2, 3, 0, 200000)],
    )
    conn.executemany("INSERT INTO support_card_team_score_bonus VALUES (?, ?, ?)", [(2, 25, 2), (1, 20, 1)])
    conn.executemany(
        "INSERT INTO team_stadium_evaluation_rate VALUES (?, ?, ?, ?)",
        [(1, 1, 7, 10000), (2, 1, 8, 10200), (3, 3, 6, 9500)],
    )
    conn.executemany(
        "INSERT INTO team_stadium_rank VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            # Step 1 pays nothing; the rest pay carats (90, 43).
            (step, step, 1 + step // 5, step * 1000, step * 1000 + 999, *((0, 0, 0) if step == 1 else (90, 43, 50)))
            for step in range(1, rank_steps + 1)
        ],
    )
    conn.executemany(
        "INSERT INTO team_stadium_class VALUES (?, 1, ?, ?, ?, ?)",
        [(1, 1, 1, 100, 0), (6, 6, 3, 0, 60)],
    )
    return conn


class TeamTrialsExtractTests(CalculatorTestCase):
    def setUp(self):
        self.payload = extractor.extract_team_trials(rules_database(rank_steps=76))
        self.scores = {row["id"]: row for row in self.payload["scores"]}

    def test_a_score_line_is_named_by_its_own_id(self):
        self.assertEqual(self.scores[19]["name"], "Nose")
        self.assertEqual(self.scores[19]["description"], "Score obtained for winning by a nose")
        # Row 57 carries race_score_name_id 99, which names something else.
        self.assertEqual(self.scores[57]["name"], "Skill Activated")
        self.assertNotIn("WRONG", {row["name"] for row in self.payload["scores"]})

    def test_a_penalty_keeps_its_negative_score(self):
        self.assertEqual(self.scores[23]["score"], -500)

    def test_a_unique_is_keyed_by_rarity_and_level(self):
        by_key = {
            (row["condition_value_1"], row["condition_value_2"]): row["score"]
            for row in self.payload["scores"] if row["condition_type"] == 8
        }
        self.assertEqual(by_key[(3, 1)], 1500)   # 1-2 star, level 1
        self.assertEqual(by_key[(3, 10)], 2500)
        self.assertEqual(by_key[(4, 1)], 2000)   # 3 star, level 1
        self.assertEqual(by_key[(4, 10)], 3000)

    def test_bonuses_carry_their_names_and_rates(self):
        self.assertEqual(
            [(row["name"], row["score_rate"]) for row in self.payload["bonuses"]],
            [("Ace Bonus", 1000), ("Opponent Rating Bonus", 200000)],
        )
        # Sorted by level, whatever order the table holds them in.
        self.assertEqual(self.payload["support_bonus"], [
            {"level": 20, "score_rate": 1}, {"level": 25, "score_rate": 2},
        ])

    def test_a_rank_step_carries_its_range_and_carats(self):
        first, second = self.payload["rank_steps"][:2]
        self.assertEqual(first, {"step": 1, "group": 1, "min": 1000, "max": 1999, "carats": 0, "name": "F"})
        self.assertEqual((second["carats"], second["name"]), (50, "E"))

    def test_a_step_the_game_adds_later_is_left_unnamed(self):
        steps = self.payload["rank_steps"]
        self.assertEqual(steps[74]["name"], "UD9")
        self.assertEqual((steps[75]["step"], steps[75]["name"]), (76, None))

    def test_classes_say_how_many_run_a_race(self):
        self.assertEqual(self.payload["classes"][0]["runners_per_race"], 1)
        self.assertEqual(self.payload["classes"][1], {
            "team_class": 6, "runners_per_race": 3, "class_up_range": 0, "class_down_range": 60,
        })

    def test_the_hand_list_names_every_step_once(self):
        names = extractor.TEAM_RANK_NAMES
        self.assertEqual(sorted(names), list(range(1, 76)))
        self.assertEqual(len(set(names.values())), 75)
        # The ladder's corners, read off the game's icons.
        self.assertEqual([names[step] for step in (1, 2, 5, 30, 33, 35, 36, 45, 46, 66, 75)],
                         ["F", "E", "E3", "SS", "SS3", "SS5", "UG", "UG9", "UF", "UD", "UD9"])


class TeamTrialsRulesFileTests(CalculatorTestCase):
    """The committed file itself: what the page will be handed on a deploy."""

    def setUp(self):
        team_trials_rules.rules.cache_clear()
        self.addCleanup(team_trials_rules.rules.cache_clear)

    def test_every_step_in_the_committed_file_is_named_and_in_order(self):
        steps = team_trials_rules.rules()["rank_steps"]
        self.assertEqual([step["step"] for step in steps], list(range(1, len(steps) + 1)))
        self.assertEqual(
            [step["name"] for step in steps],
            [extractor.TEAM_RANK_NAMES.get(step["step"]) for step in steps],
        )
        # Each step starts where the one before it ends.
        for before, after in zip(steps, steps[1:]):
            self.assertEqual(before["max"] + 1, after["min"])

    def test_the_owners_team_rank_reads_ss3(self):
        # The one step seen in the game (the owner's Edit Team screen, 2026-12-10).
        step = next(s for s in team_trials_rules.rules()["rank_steps"] if s["min"] <= 284_204 <= s["max"])
        self.assertEqual((step["name"], step["group"]), ("SS3", 8))

    def test_a_file_missing_a_list_is_refused(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / team_trials_rules.RULES_FILE).write_text('{"scores": [{"id": 1}]}', encoding="utf-8")
        with mock.patch.object(team_trials_rules, "SNAPSHOT_DIR", folder):
            with self.assertRaisesMessage(ValueError, "bonuses"):
                team_trials_rules.rules()

    def test_the_file_sits_beside_the_other_snapshots(self):
        self.assertTrue((SNAPSHOT_DIR / team_trials_rules.RULES_FILE).is_file())


class TeamTrialsRulesRouteTests(CalculatorTestCase):
    def test_the_rules_are_public_and_browser_cached(self):
        res = self.client.get("/team-trials/rules")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["Cache-Control"], "public, max-age=3600")
        body = res.json()
        self.assertEqual(sorted(body), sorted(team_trials_rules.SECTIONS))
        self.assertEqual(
            sorted(body["scores"][0]),
            ["condition_type", "condition_value_1", "condition_value_2", "description", "id", "name", "score"],
        )
        self.assertEqual(sorted(body["rank_steps"][0]), ["carats", "group", "max", "min", "name", "step"])
        self.assertEqual(
            sorted(body["classes"][0]), ["class_down_range", "class_up_range", "runners_per_race", "team_class"],
        )

    def test_the_rules_take_no_other_method(self):
        self.assertEqual(self.client.post("/team-trials/rules", {}).status_code, 405)


# ── A player's lineups ───────────────────────────────────────────────────────

# GET /team-trials/lineups for an account that has saved nothing.
NO_LINEUPS = {"current": None, "goal": None, "planned_runners": []}


class LineupFixture(CalculatorTestCase):  # pylint: disable=too-many-instance-attributes
    """An early-access account, a few umas (two outfits of one character) and
    a veteran of two of them."""

    def setUp(self):
        self.user = make_user("trainer")
        self.user.early_access = True
        self.user.save(update_fields=["early_access"])
        self.client, _ = auth_client(self.user)
        self.oguri = make_uma("Oguri Cap", 100601)
        self.oguri_xmas = make_uma("Oguri Cap (Christmas)", 100602)
        self.maruzensky = make_uma("Maruzensky", 100401)
        self.gold_ship = make_uma("Gold Ship", 100701)
        self.vet_oguri = self.veteran(self.oguri)
        self.vet_maru = self.veteran(self.maruzensky)

    def veteran(self, uma, user=None, **extra):
        return TrainedUma.objects.create(user=user or self.user, uma=uma, source="manual", **STATS, **extra)

    @staticmethod
    def slot(uma, style="front", veteran=None, **targets):
        return {"uma": uma.id, "style": style, "trained_uma": veteran.id if veteran else None, **targets}

    def put(self, races, kind="current", client=None):
        return (client or self.client).put(f"/team-trials/lineups/{kind}", {"races": races}, format="json")

    def refused(self, races, message, kind="current"):
        res = self.put(races, kind)
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(res.json(), {"error": message})
        # A refused save leaves nothing behind, not even an empty lineup.
        self.assertFalse(TeamTrialsSlot.objects.exists())


class LineupModelTests(LineupFixture):

    def setUp(self):
        super().setUp()
        self.lineup = TeamTrialsLineup.objects.create(user=self.user, kind="current")

    def make(self, **fields):
        fields = {"lineup": self.lineup, "race": "mile", "position": 1, "uma": self.oguri, "style": "pace", **fields}
        return TeamTrialsSlot.objects.create(**fields)

    def test_one_lineup_of_each_kind_per_account(self):
        TeamTrialsLineup.objects.create(user=self.user, kind="goal")
        TeamTrialsLineup.objects.create(user=make_user("rival"), kind="current")
        with self.assertRaises(IntegrityError), transaction.atomic():
            TeamTrialsLineup.objects.create(user=self.user, kind="current")

    def test_a_place_holds_one_runner(self):
        self.make()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(uma=self.maruzensky)

    def test_a_race_has_three_places(self):
        for position in (0, 4):
            with self.assertRaises(IntegrityError), transaction.atomic():
                self.make(position=position)

    def test_one_veteran_one_place_but_plans_may_repeat(self):
        self.make(trained_uma=self.vet_oguri)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(race="dirt", trained_uma=self.vet_oguri)
        # Two plans (no veteran) are two NULLs, which the constraint leaves alone.
        self.make(race="long", uma=self.maruzensky)
        self.make(race="sprint", uma=self.gold_ship)

    def test_a_target_letter_is_one_to_eight_or_blank(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.make(target_distance=9)
        self.make(target_distance=8, target_surface=1)

    def test_a_deleted_veteran_leaves_a_plan(self):
        slot = self.make(trained_uma=self.vet_oguri)
        self.vet_oguri.delete()
        slot.refresh_from_db()
        self.assertIsNone(slot.trained_uma_id)
        self.assertEqual(slot.uma_id, self.oguri.id)

    def test_saving_a_lineup_never_drops_the_public_payload(self):
        # The page auto-saves; a model missing from _IRRELEVANT_MODELS would
        # drop the catalogue on every edit (the 2026-09-23 outage).
        self.assertFalse(public_payload_cache.affects_public_payload(TeamTrialsLineup))
        self.assertFalse(public_payload_cache.affects_public_payload(TeamTrialsSlot))


class LineupSaveTests(LineupFixture):

    def test_a_lineup_saves_whole_and_reads_back(self):
        res = self.put({
            "mile": [self.slot(self.oguri, "pace", self.vet_oguri), None, self.slot(self.gold_ship, "end")],
            "dirt": [self.slot(self.maruzensky, "front", self.vet_maru)],
        })
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertEqual(body["kind"], "current")
        self.assertEqual(sorted(body["races"]), ["dirt", "long", "medium", "mile", "sprint"])
        blank = {"target_score": None, "target_distance": None, "target_surface": None, "target_style": None,
                 "retrain": False, "planned_runner": None}
        self.assertEqual(body["races"]["mile"], [
            {"uma": self.oguri.id, "style": "pace", "trained_uma": self.vet_oguri.id, **blank},
            None,   # an empty place keeps the third runner third
            {"uma": self.gold_ship.id, "style": "end", "trained_uma": None, **blank},
        ])
        self.assertEqual(body["races"]["sprint"], [None, None, None])
        # The Ace is position 1.
        self.assertEqual(TeamTrialsSlot.objects.get(race="dirt").position, 1)
        self.assertEqual(
            self.client.get("/team-trials/lineups").json(), {"current": body, "goal": None, "planned_runners": []},
        )

    def test_a_save_replaces_the_lineup(self):
        self.put({"mile": [self.slot(self.oguri, "pace", self.vet_oguri)]})
        self.put({"long": [self.slot(self.gold_ship, "end")]})
        self.assertEqual(
            list(TeamTrialsSlot.objects.values_list("race", "uma_id")), [("long", self.gold_ship.id)],
        )
        self.assertEqual(TeamTrialsLineup.objects.count(), 1)

    def test_the_two_lineups_are_saved_apart(self):
        self.put({"mile": [self.slot(self.oguri, "pace", self.vet_oguri)]})
        self.put({"mile": [self.slot(self.gold_ship, "end")]}, kind="goal")
        both = self.client.get("/team-trials/lineups").json()
        self.assertEqual(both["current"]["races"]["mile"][0]["uma"], self.oguri.id)
        self.assertEqual(both["goal"]["races"]["mile"][0]["uma"], self.gold_ship.id)

    def test_an_empty_lineup_is_a_save_too(self):
        self.put({"mile": [self.slot(self.oguri)]})
        res = self.put({})
        self.assertEqual(res.status_code, 200)
        self.assertFalse(TeamTrialsSlot.objects.exists())

    def test_a_plan_keeps_its_targets(self):
        self.put({"mile": [self.slot(
            self.gold_ship, "end", target_score=18000, target_distance=8, target_surface=7, target_style=7,
        )]})
        slot = TeamTrialsSlot.objects.get()
        self.assertEqual(
            (slot.target_score, slot.target_distance, slot.target_surface, slot.target_style), (18000, 8, 7, 7),
        )

    def test_a_goal_slot_may_be_the_same_uma_stronger(self):
        self.put({"mile": [self.slot(self.oguri, "pace", self.vet_oguri, target_score=19000)]}, kind="goal")
        slot = TeamTrialsSlot.objects.get()
        self.assertEqual((slot.trained_uma_id, slot.target_score), (self.vet_oguri.id, 19000))

    def test_the_current_lineup_drops_a_target_on_a_slot_with_a_veteran(self):
        self.put({"mile": [self.slot(self.oguri, "pace", self.vet_oguri, target_score=19000, target_distance=8)]})
        slot = TeamTrialsSlot.objects.get()
        self.assertEqual((slot.target_score, slot.target_distance), (None, None))

    def test_refused_one_veteran_in_two_places(self):
        self.refused(
            {"mile": [self.slot(self.oguri, "pace", self.vet_oguri)],
             "dirt": [self.slot(self.oguri, "pace", self.vet_oguri)]},
            "A veteran can only run in one place on the team.",
        )

    def test_refused_one_character_twice_whatever_the_outfit(self):
        self.refused(
            {"mile": [self.slot(self.oguri)], "dirt": [self.slot(self.oguri_xmas)]},
            "A team can't have two outfits of the same uma.",
        )

    def test_refused_the_same_uma_twice(self):
        self.refused(
            {"mile": [self.slot(self.oguri), self.slot(self.oguri)]},
            "A team can't have the same uma twice.",
        )

    def test_refused_a_veteran_of_another_outfit(self):
        self.refused(
            {"mile": [self.slot(self.oguri_xmas, "pace", self.vet_oguri)]},
            "A veteran can only run as her own outfit.",
        )

    def test_refused_another_accounts_veteran(self):
        theirs = self.veteran(self.gold_ship, user=make_user("rival"))
        self.refused(
            {"mile": [self.slot(self.gold_ship, "end", theirs)]},
            "That veteran isn't in your collection any more.",
        )

    def test_refused_an_uma_that_cannot_race(self):
        # A kind is read off the game id: 9xxxxx is a casual outfit, 2xxxxx an NPC.
        for name, game_id in (("Special Week (Casual)", 901001), ("Happy Meek (NPC)", 200101)):
            self.refused(
                {"mile": [self.slot(make_uma(name, game_id))]}, "Casual outfits and NPCs can't race in a team.",
            )

    def test_refused_a_fourth_runner_in_a_race(self):
        extra = make_uma("Vodka", 100801)
        res = self.put({"mile": [self.slot(uma) for uma in (self.oguri, self.maruzensky, self.gold_ship, extra)]})
        self.assertEqual(res.status_code, 400)
        self.assertFalse(TeamTrialsSlot.objects.exists())

    def test_refused_a_race_team_trials_does_not_have(self):
        res = self.put({"marathon": [self.slot(self.oguri)]})
        self.assertEqual(res.json(), {"error": "There is no marathon race in Team Trials."})

    def test_refused_a_strategy_a_slot_cannot_hold(self):
        # "runaway" and "everyone" are PvP guide styles, not a slot's.
        for style in ("runaway", "everyone"):
            self.assertEqual(self.put({"mile": [self.slot(self.oguri, style)]}).status_code, 400)

    def test_refused_a_kind_that_is_neither_lineup(self):
        res = self.put({"mile": [self.slot(self.oguri)]}, kind="backup")
        self.assertEqual(res.json(), {"error": "Pick the current lineup or the goal lineup."})

    def test_a_refused_save_leaves_the_saved_lineup_as_it_was(self):
        self.put({"mile": [self.slot(self.oguri, "pace", self.vet_oguri)]})
        res = self.put({"mile": [self.slot(self.oguri)], "dirt": [self.slot(self.oguri_xmas)]})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(TeamTrialsSlot.objects.get().trained_uma_id, self.vet_oguri.id)


class LineupAccessTests(LineupFixture):

    def test_a_guest_is_turned_away(self):
        self.assertEqual(self.client_class().get("/team-trials/lineups").status_code, 401)
        self.assertEqual(self.put({}, client=self.client_class()).status_code, 401)

    def test_the_switch_still_locks_out_an_account_without_early_access(self):
        # The page is open; the switch is kept so it can be held back again in one line.
        client, _ = auth_client(make_user("latecomer"))
        with mock.patch.object(team_trials_view, "EARLY_ACCESS_ONLY", True):
            self.assertEqual(client.get("/team-trials/lineups").status_code, 403)
            res = self.put({"mile": [self.slot(self.gold_ship)]}, client=client)
            self.assertEqual(res.status_code, 403)
        self.assertFalse(TeamTrialsLineup.objects.exists())

    def test_staff_are_early(self):
        client, _ = auth_client(make_user("editor", is_staff=True))
        self.assertEqual(client.get("/team-trials/lineups").json(), NO_LINEUPS)

    def test_every_account_gets_in(self):
        client, _ = auth_client(make_user("latecomer"))
        self.assertEqual(client.get("/team-trials/lineups").status_code, 200)
        self.assertEqual(self.put({"mile": [self.slot(self.gold_ship)]}, client=client).status_code, 200)

    def test_a_lineup_is_its_owners_alone(self):
        self.put({"mile": [self.slot(self.oguri, "pace", self.vet_oguri)]})
        rival = make_user("rival", is_staff=True)
        client, _ = auth_client(rival)
        self.assertEqual(client.get("/team-trials/lineups").json(), NO_LINEUPS)


# ── The veteran's trained strategy ───────────────────────────────────────────

class RunningStyleTests(LineupFixture):

    @staticmethod
    def fill():
        import_module("calculatorapi.migrations.0172_fill_trained_uma_running_style").fill(apps, None)

    def imported(self, key, game_data, **extra):
        return TrainedUma.objects.create(
            user=self.user, uma=self.oguri, source="import", import_key=key, game_data=game_data, **STATS, **extra,
        )

    def test_the_fill_reads_the_game_object_and_sets_blanks_only(self):
        late = self.imported(1, {"running_style": 3})
        already = self.imported(2, {"running_style": 3}, running_style=1)
        self.fill()
        late.refresh_from_db()
        already.refresh_from_db()
        self.assertEqual(late.running_style, 3)
        self.assertEqual(already.running_style, 1)   # never overwritten

    def test_the_fill_leaves_what_it_cannot_read(self):
        rows = [
            self.imported(1, {"running_style": 9}),        # out of range
            self.imported(2, {"running_style": "2"}),      # not a number
            self.imported(3, {"running_style": True}),     # a bool is an int in Python
            self.imported(4, {"speed": 1200}),             # the key is missing
            self.imported(5, ["not", "an", "object"]),
            self.vet_oguri,                                # a hand entry: no game object
        ]
        self.fill()
        for row in rows:
            row.refresh_from_db()
            self.assertIsNone(row.running_style)

    def test_the_fill_is_a_no_op_without_veterans(self):
        TrainedUma.objects.all().delete()
        self.fill()   # nothing to read, nothing raised
        self.assertFalse(TrainedUma.objects.exists())

    def test_an_import_fills_it_and_the_list_sends_it(self):
        item = {
            "import_key": 77, "uma": self.gold_ship.id, **STATS, "rank_score": 17000, "apt": {}, "skills": [],
            "game_data": {"running_style": 4, "rank": 17},
        }
        res = self.client.post("/trained-umas/import", {"items": [item]}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        by_key = {row["import_key"]: row for row in self.client.get("/trained-umas").json()}
        self.assertEqual(by_key[77]["running_style"], 4)
        # A hand entry has no trained strategy.
        self.assertIsNone(by_key[None]["running_style"])

    def test_a_reimport_updates_it_in_place(self):
        veteran = self.imported(77, {"running_style": 4}, running_style=4)
        item = {
            "import_key": 77, "uma": self.oguri.id, **STATS, "rank_score": 17000, "apt": {}, "skills": [],
            "game_data": {"running_style": 2},
        }
        self.client.post("/trained-umas/import", {"items": [item]}, format="json")
        veteran.refresh_from_db()
        self.assertEqual(veteran.running_style, 2)

    def test_a_style_outside_the_games_four_is_refused_by_the_database(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.veteran(self.gold_ship, running_style=5)


# ── The weekly log ───────────────────────────────────────────────────────────

def utc(year, month, day, hour=0, minute=0):
    return datetime.datetime(year, month, day, hour, minute, tzinfo=datetime.timezone.utc)


class WeekStartTests(CalculatorTestCase):
    """team_trials_weeks.week_start(): the one place a moment becomes a week."""

    def test_the_week_turns_over_on_monday_at_15_utc(self):
        monday = datetime.date(2026, 12, 7)
        before = datetime.date(2026, 11, 30)
        self.assertEqual(team_trials_weeks.week_start(utc(2026, 12, 7, 14, 59)), before)
        self.assertEqual(team_trials_weeks.week_start(utc(2026, 12, 7, 15, 0)), monday)
        self.assertEqual(team_trials_weeks.week_start(utc(2026, 12, 13, 23, 0)), monday)
        self.assertEqual(team_trials_weeks.week_start(utc(2026, 12, 14, 3, 0)), monday)

    def test_a_moment_in_another_zone_is_read_in_utc(self):
        # Monday 23:30 in Tokyo is Monday 14:30 UTC: still last week's.
        tokyo = datetime.timezone(datetime.timedelta(hours=9))
        moment = datetime.datetime(2026, 12, 7, 23, 30, tzinfo=tokyo)
        self.assertEqual(team_trials_weeks.week_start(moment), datetime.date(2026, 11, 30))

    def test_a_year_boundary(self):
        # Friday 2027-01-01 sits in the week of Monday 2026-12-28.
        self.assertEqual(team_trials_weeks.week_start(utc(2027, 1, 1, 12)), datetime.date(2026, 12, 28))


class WeekFixture(LineupFixture):
    NOW = utc(2026, 12, 16, 12)
    THIS_WEEK = "2026-12-14"
    LAST_WEEK = "2026-12-07"

    def setUp(self):
        super().setUp()
        clock = mock.patch.object(team_trials_weeks.timezone, "now", return_value=self.NOW)
        clock.start()
        self.addCleanup(clock.stop)

    def put_week(self, week, client=None, **fields):
        body = {"best_score": 500000, **fields}
        return (client or self.client).put(f"/team-trials/weeks/{week}", body, format="json")


class WeekLogTests(WeekFixture):

    def test_a_week_saves_and_the_log_reads_newest_first(self):
        self.put_week(self.LAST_WEEK, class_name="Class 6", best_score=512640, races_won=5, matches=5,
                      top_uma=self.oguri.id, top_score=43110, ended="stayed")
        res = self.put_week(self.THIS_WEEK, class_name="Class 6", best_score=881171, races_won=4, matches=3)
        self.assertEqual(res.status_code, 200, res.content)
        body = self.client.get("/team-trials/weeks").json()
        self.assertEqual(body["this_week"], self.THIS_WEEK)
        self.assertEqual([week["week_start"] for week in body["weeks"]], [self.THIS_WEEK, self.LAST_WEEK])
        last = body["weeks"][1]
        wanted = {
            "class_name": "Class 6", "best_score": 512640, "races_won": 5, "matches": 5,
            "top_uma": self.oguri.id, "top_score": 43110, "ended": "stayed",
        }
        self.assertEqual({key: last[key] for key in wanted}, wanted)

    def test_a_second_save_replaces_the_weeks_row(self):
        self.put_week(self.LAST_WEEK, best_score=400000, top_uma=self.oguri.id, top_score=30000)
        self.put_week(self.LAST_WEEK, best_score=450000, matches=2)
        row = TeamTrialsWeek.objects.get()
        self.assertEqual((row.best_score, row.matches, row.top_uma, row.top_score), (450000, 2, None, None))

    def test_only_a_score_is_needed(self):
        res = self.put_week(self.THIS_WEEK)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(
            {key: res.json()[key] for key in ("class_name", "races_won", "matches", "top_uma", "ended")},
            {"class_name": "", "races_won": None, "matches": 1, "top_uma": None, "ended": ""},
        )

    def test_a_weeks_note_is_saved_kept_by_a_save_without_it_and_cleared(self):
        """The player's note on the week (notes/team-trials-plan-3.md, T13)."""
        res = self.put_week(self.LAST_WEEK, note="Swapped the Mile Ace.\nLost Dirt.")
        self.assertEqual(res.json()["note"], "Swapped the Mile Ace.\nLost Dirt.")
        # Setting how the week ended (or a page older than the field) leaves the note out.
        self.put_week(self.LAST_WEEK, ended="stayed")
        row = TeamTrialsWeek.objects.get()
        self.assertEqual((row.ended, row.note), ("stayed", "Swapped the Mile Ace.\nLost Dirt."))
        listed = self.client.get("/team-trials/weeks").json()["weeks"][0]
        self.assertEqual(listed["note"], "Swapped the Mile Ace.\nLost Dirt.")
        self.put_week(self.LAST_WEEK, note="")
        self.assertEqual(TeamTrialsWeek.objects.get().note, "")
        # A new week left without one starts blank.
        self.assertEqual(self.put_week(self.THIS_WEEK).json()["note"], "")

    def test_a_weeks_note_is_capped(self):
        self.assertEqual(self.put_week(self.LAST_WEEK, note="x" * 1001).status_code, 400)
        self.assertFalse(TeamTrialsWeek.objects.exists())

    def test_a_week_is_removed(self):
        self.put_week(self.LAST_WEEK)
        self.assertEqual(self.client.delete(f"/team-trials/weeks/{self.LAST_WEEK}").status_code, 204)
        self.assertFalse(TeamTrialsWeek.objects.exists())
        # Removing a week that is not there is the same answer.
        self.assertEqual(self.client.delete(f"/team-trials/weeks/{self.LAST_WEEK}").status_code, 204)

    def refused(self, week, message, **fields):  # pylint: disable=arguments-differ
        res = self.put_week(week, **fields)
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(res.json(), {"error": message})
        self.assertFalse(TeamTrialsWeek.objects.exists())

    def test_refused_a_day_that_is_not_a_monday(self):
        self.refused("2026-12-09", "A Team Trials week starts on a Monday.")

    def test_refused_a_week_that_has_not_started(self):
        self.refused("2026-12-21", "That week has not started yet.")

    def test_refused_a_week_before_the_game(self):
        self.refused("2019-01-07", "That week is before the game came out.")

    def test_refused_an_address_that_is_no_date(self):
        self.refused("last-week", "That is not a week.")

    def test_refused_an_ending_for_the_week_still_running(self):
        self.refused(self.THIS_WEEK, "This week is still running.", ended="up")

    def test_refused_more_races_won_than_a_match_has(self):
        res = self.put_week(self.LAST_WEEK, races_won=6)
        self.assertEqual(res.status_code, 400)
        self.assertFalse(TeamTrialsWeek.objects.exists())

    def test_refused_a_top_runner_that_cannot_race(self):
        npc = make_uma("Trainer", 900101)
        self.refused(self.LAST_WEEK, "That uma can't be a week's top runner.", top_uma=npc.id)

    def test_one_row_a_week_in_the_database(self):
        TeamTrialsWeek.objects.create(user=self.user, week_start=datetime.date(2026, 12, 7), best_score=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TeamTrialsWeek.objects.create(user=self.user, week_start=datetime.date(2026, 12, 7), best_score=2)

    def test_removing_an_uma_leaves_the_week_standing(self):
        self.put_week(self.LAST_WEEK, top_uma=self.gold_ship.id, top_score=40000)
        self.gold_ship.delete()
        self.assertIsNone(TeamTrialsWeek.objects.get().top_uma)

    def test_saving_a_week_never_drops_the_public_payload(self):
        self.assertIn("teamtrialsweek", public_payload_cache._IRRELEVANT_MODELS)  # pylint: disable=protected-access


class WeekAccessTests(WeekFixture):

    def test_a_guest_is_turned_away(self):
        self.assertEqual(self.client_class().get("/team-trials/weeks").status_code, 401)
        self.assertEqual(self.put_week(self.LAST_WEEK, client=self.client_class()).status_code, 401)

    def test_open_to_every_account_and_locked_by_the_switch(self):
        client, _ = auth_client(make_user("latecomer"))
        self.assertEqual(client.get("/team-trials/weeks").status_code, 200)
        with mock.patch.object(team_trials_view, "EARLY_ACCESS_ONLY", True):
            self.assertEqual(client.get("/team-trials/weeks").status_code, 403)
            self.assertEqual(self.put_week(self.LAST_WEEK, client=client).status_code, 403)
            self.assertEqual(client.delete(f"/team-trials/weeks/{self.LAST_WEEK}").status_code, 403)

    def test_a_log_is_its_owners_alone(self):
        self.put_week(self.LAST_WEEK)
        client, _ = auth_client(make_user("rival", is_staff=True))
        self.assertEqual(client.get("/team-trials/weeks").json()["weeks"], [])
        # Removing the same week from another account touches nothing.
        client.delete(f"/team-trials/weeks/{self.LAST_WEEK}")
        self.assertTrue(TeamTrialsWeek.objects.filter(user=self.user).exists())
