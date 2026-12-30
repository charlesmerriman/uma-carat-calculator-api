"""
What each training gives, for Compare's Training table
(calculatorapi/trainings.py, notes/card-compare-plan-2.md).

The extractor's reader runs against a tiny made-up database (no game file
needed). The levels checked in by hand are held to the game's own file at both
ends, so a game update that moves a number fails here.
"""

import json
import sqlite3
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from calculatorapi import trainings

from .base import CalculatorTestCase
from .test_snapshot_scripts import extractor

TRAININGS = ["speed", "stamina", "power", "guts", "wit"]


def training_database():
    """The three tables extract_trainings reads, a few rows each."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE single_mode_scenario (id INTEGER, start_date INTEGER);
        CREATE TABLE single_mode_training_effect (
            id INTEGER, command_id INTEGER, sub_id INTEGER, result_state INTEGER,
            target_type INTEGER, effect_value INTEGER, scenario_id INTEGER);
        CREATE TABLE text_data (id INTEGER, category INTEGER, "index" INTEGER, text TEXT);
        """
    )
    conn.executemany(
        "INSERT INTO single_mode_scenario VALUES (?, ?)", [(1, 1577836800), (3, 1784757600), (9, 1784757600)],
    )
    conn.executemany(
        "INSERT INTO single_mode_training_effect VALUES (0, ?, ?, ?, ?, ?, ?)",
        [
            (101, 1, 2, 1, 11, 1), (101, 1, 2, 30, 4, 1), (101, 1, 2, 10, -21, 1),  # level 1: Energy isn't kept
            (101, 1, 1, 1, 0, 1), (101, 2, 2, 1, 99, 1),                            # a failure, another sub_id
            (601, 1, 2, 1, 15, 1), (601, 1, 2, 30, 4, 1),                           # summer camp, level 5
            (105, 1, 2, 2, 10, 1),                                                  # Stamina with no level 5
            (106, 1, 2, 5, 6, 3), (605, 1, 2, 5, 10, 3),
        ],
    )
    conn.executemany(
        "INSERT INTO text_data VALUES (0, 119, ?, ?)",
        [(1, "The Beginning: URA Finale"), (3, "Brighter Together\\nOur Grand Concert")],
    )
    return conn


class ExtractTrainingsTests(SimpleTestCase):
    def test_levels_one_and_five_of_each_training_with_both(self):
        conn = training_database()
        try:
            found = extractor.extract_trainings(conn)
        finally:
            conn.close()
        self.assertEqual(found, {"scenarios": [
            {"id": 1, "title": "The Beginning: URA Finale", "start": None,  # there from launch
             "trainings": {"speed": {"1": {"speed": 11, "sp": 4}, "5": {"speed": 15, "sp": 4}}}},
            {"id": 3, "title": "Brighter Together Our Grand Concert", "start": "2026-07-22T22:00:00+00:00",
             "trainings": {"wit": {"1": {"wit": 6}, "5": {"wit": 10}}}},
        ]})


class TrainingLevelsTests(SimpleTestCase):
    """The two committed files against each other."""

    def setUp(self):
        self.scenarios, self.levels = trainings.read_files()

    def test_every_global_scenario_has_its_levels_checked_in(self):
        """A new scenario fails here until its levels 2 to 4 are in
        training_levels.json. Compare leaves it out till then."""
        self.assertEqual(sorted(str(scenario["id"]) for scenario in self.scenarios), sorted(self.levels))
        for scenario in self.scenarios:
            known = self.levels[str(scenario["id"])]
            self.assertEqual(list(known["trainings"]), TRAININGS)
            self.assertIn(known["name"], scenario["title"])  # the short name is the game's own words

    def test_the_levels_checked_in_match_the_game_at_both_ends(self):
        compared = 0
        for scenario in self.scenarios:
            for training, ends in scenario["trainings"].items():
                gains = self.levels[str(scenario["id"])]["trainings"][training]
                for index, level in ((0, "1"), (4, "5")):
                    with self.subTest(scenario=scenario["title"], training=training, level=level):
                        self.assertEqual({gain: values[index] for gain, values in gains.items()}, ends[level])
                        compared += len(ends[level])
        # 25 trainings at two levels: three gains each (Wit) up to four (Guts).
        self.assertEqual(compared, 160)

    def test_the_levels_between_only_climb(self):
        """What the game's file can't say about 2 to 4: five numbers each, never one lower than the level before."""
        for scenario_id, known in self.levels.items():
            for training, gains in known["trainings"].items():
                for gain, values in gains.items():
                    with self.subTest(scenario=scenario_id, training=training, gain=gain):
                        self.assertEqual((len(values), sorted(values)), (5, values))


class ByScenarioTests(CalculatorTestCase):
    def test_oldest_first_with_five_levels_each(self):
        found = trainings.by_scenario()
        # Release order, which isn't the game's id order: Trackblazer (4) came before Our Grand Concert (3).
        self.assertEqual([(one["id"], one["name"], one["start"]) for one in found], [
            (1, "URA Finale", None),
            (2, "Unity Cup", "2025-11-06T22:00:00+00:00"),
            (4, "Trackblazer", "2026-03-12T22:00:00+00:00"),
            (3, "Our Grand Concert", "2026-07-22T22:00:00+00:00"),
            (5, "Grandmasters", "2026-12-01T22:00:00+00:00"),
        ])
        # The one training no rule of thumb gets right.
        self.assertEqual(found[0]["trainings"]["guts"], {
            "speed": [5, 5, 5, 5, 6], "power": [5, 5, 5, 5, 5], "guts": [8, 9, 10, 12, 13], "sp": [4, 4, 4, 4, 4],
        })

    def test_the_ends_are_the_games_and_the_middle_ours(self):
        """Different numbers on purpose, to see which file each comes from."""
        scenarios = [{"id": 1, "start": None, "trainings": {
            "speed": {"1": {"speed": 1}, "5": {"speed": 5}}, "wit": {"1": {"wit": 1}, "5": {"wit": 5}},
        }}]
        levels = {"1": {"name": "One", "trainings": {"speed": {"speed": [90, 92, 93, 94, 95]}}}}
        self.assertEqual(trainings.joined(scenarios, levels), [
            {"id": 1, "name": "One", "start": None, "trainings": {"speed": {"speed": [1, 92, 93, 94, 5]}}},
        ])

    def test_a_scenario_without_its_levels_is_left_out(self):
        scenarios = [{"id": 6, "start": None, "trainings": {"speed": {"1": {"speed": 1}, "5": {"speed": 5}}}}]
        self.assertEqual(trainings.joined(scenarios, {}), [])

    def test_the_route_sends_them_and_works_without_the_files(self):
        self.assertEqual(self.client.get("/encyclopedia/card-effects").json()["trainings"],
                         json.loads(json.dumps(trainings.by_scenario())))
        with mock.patch.object(trainings, "SNAPSHOT_DIR", Path("nowhere")):
            self.assertEqual(trainings.joined(*trainings.read_files()), [])
