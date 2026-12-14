"""
The Team Trials planner's API (notes/team-trials-plan.md).

PR 1: the game's rule tables. The extractor's reader runs against a tiny
made-up database (no game file needed); the route against the committed file.
"""

import sqlite3
import tempfile
from pathlib import Path
from unittest import mock

from calculatorapi import team_trials_rules
from calculatorapi.game_data_sources import SNAPSHOT_DIR

from .base import CalculatorTestCase
from .test_snapshot_scripts import extractor


def rules_database(rank_steps):
    """A database with Team Trials' six tables and the three text categories,
    a few rows each. `rank_steps` is how many Team Rank steps it holds."""
    conn = sqlite3.connect(Path(tempfile.mkdtemp()) / "master.mdb")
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
        folder = Path(tempfile.mkdtemp())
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
