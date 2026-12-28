"""
Affinity's game tables for the Team Trials planner (notes/affinity-notes.md).

The extractor's reader runs against a tiny made-up database (no game file
needed); the committed file is held to what the game's own file was read to
say on 2026-12-17 (the notes' worked example); the route serves it whole.
The sum itself is the web's (utils/affinity.ts) and is tested there.
"""

import sqlite3
import tempfile
from pathlib import Path
from unittest import mock

from calculatorapi import team_trials_rules
from calculatorapi.game_data_sources import SNAPSHOT_DIR

from .base import CalculatorTestCase
from .test_snapshot_scripts import extractor


def affinity_database():
    """The four tables extract_affinity reads, a few rows each."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE succession_relation (relation_type INTEGER, relation_point INTEGER);
        CREATE TABLE succession_relation_member (id INTEGER, relation_type INTEGER, chara_id INTEGER);
        CREATE TABLE succession_relation_rank (relation_rank INTEGER, rank_value_min INTEGER, rank_value_max INTEGER);
        CREATE TABLE single_mode_wins_saddle (
            id INTEGER, priority INTEGER, group_id INTEGER, condition INTEGER, win_saddle_type INTEGER,
            race_instance_id_1 INTEGER, race_instance_id_2 INTEGER);
        CREATE TABLE race_instance (id INTEGER, race_id INTEGER);
        CREATE TABLE race (id INTEGER, grade INTEGER);
        """
    )
    # Group 3 has one member and group 4 none: neither can hold a pair.
    conn.executemany("INSERT INTO succession_relation VALUES (?, ?)", [(2, 7), (1, 1), (3, 8), (4, 2)])
    conn.executemany(
        "INSERT INTO succession_relation_member VALUES (?, ?, ?)",
        [(1, 1, 1046), (2, 1, 1001), (3, 2, 1034), (4, 2, 1046), (5, 2, 1020), (6, 3, 1046)],
    )
    conn.executemany(
        "INSERT INTO succession_relation_rank VALUES (?, ?, ?)", [(2, 51, 150), (1, 0, 50), (3, 151, 9999)],
    )
    conn.executemany(
        "INSERT INTO single_mode_wins_saddle VALUES (?, 0, ?, 0, ?, ?, ?)",
        [
            (1, 1, 0, 100501, 101001),  # a title: its first race is a G1 too
            (10, 37, 3, 102301, 0),     # a G1
            (40, 45, 2, 200101, 0),     # a G2
            (155, 18, 3, 999901, 0),    # a G1 whose race the file lacks
        ],
    )
    conn.executemany(
        "INSERT INTO race_instance VALUES (?, ?)", [(100501, 1005), (102301, 1023), (200101, 2001)],
    )
    conn.executemany("INSERT INTO race VALUES (?, ?)", [(1005, 100), (1023, 100), (2001, 200)])
    return conn


class AffinityExtractTests(CalculatorTestCase):
    def setUp(self):
        self.payload = extractor.extract_affinity(affinity_database())

    def test_a_group_carries_its_points_and_sorted_members(self):
        self.assertEqual(
            self.payload["relations"],
            [
                {"type": 1, "point": 1, "members": [1001, 1046]},
                {"type": 2, "point": 7, "members": [1020, 1034, 1046]},
            ],
        )

    def test_a_group_that_cannot_hold_a_pair_is_left_out(self):
        self.assertNotIn(3, [group["type"] for group in self.payload["relations"]])
        self.assertNotIn(4, [group["type"] for group in self.payload["relations"]])

    def test_the_bands_come_in_order(self):
        self.assertEqual(
            self.payload["ranks"],
            [
                {"rank": 1, "min": 0, "max": 50},
                {"rank": 2, "min": 51, "max": 150},
                {"rank": 3, "min": 151, "max": 9999},
            ],
        )

    def test_a_saddle_carries_its_group_type_and_grade(self):
        saddles = {row["id"]: row for row in self.payload["saddles"]}
        self.assertEqual(saddles[1], {"id": 1, "group": 1, "type": 0, "grade": 100})
        self.assertEqual(saddles[10], {"id": 10, "group": 37, "type": 3, "grade": 100})
        self.assertEqual(saddles[40]["grade"], 200)
        # Kept, with no grade, rather than dropped.
        self.assertIsNone(saddles[155]["grade"])


def points(relations, *characters):
    """A relation sum as the notes define it: every group holding all of them."""
    return sum(group["point"] for group in relations if all(c in group["members"] for c in characters))


class AffinityFileTests(CalculatorTestCase):
    """The committed file: what the planner is handed on a deploy."""

    def setUp(self):
        team_trials_rules.affinity.cache_clear()
        self.addCleanup(team_trials_rules.affinity.cache_clear)
        self.payload = team_trials_rules.affinity()

    def test_the_bands_are_the_games(self):
        self.assertEqual(
            [(rank["rank"], rank["min"], rank["max"]) for rank in self.payload["ranks"]],
            [(1, 0, 50), (2, 51, 150), (3, 151, 9999)],
        )

    def test_48_g1_saddles_in_34_groups(self):
        # 47 until masterdata 10009000 added a second venue to an existing G1 group.
        g1 = [saddle for saddle in self.payload["saddles"] if saddle["type"] == 3]
        self.assertEqual(len(g1), 48)
        self.assertEqual(len({saddle["group"] for saddle in g1}), 34)
        self.assertEqual({saddle["grade"] for saddle in g1}, {100})
        # Why a G1 is told by type: the titles' first races are G1s too.
        titles = [saddle for saddle in self.payload["saddles"] if saddle["type"] == 0]
        self.assertTrue(titles and all(saddle["grade"] == 100 for saddle in titles))

    def test_the_smart_falcon_lineage_reads_as_the_notes_worked_it(self):
        # notes/affinity-notes.md, "Worked example": Smart Falcon (1046) from
        # Inari One (1034) and Seiun Sky (1020), whose parents were Tamamo
        # Cross (1021), Oguri Cap (1006), Agnes Digital (1019), Kitasan Black (1068).
        relations = self.payload["relations"]
        self.assertEqual(
            [
                points(relations, 1046, 1034),
                points(relations, 1046, 1020),
                points(relations, 1034, 1020),
                points(relations, 1046, 1034, 1021),
                points(relations, 1046, 1034, 1006),
                points(relations, 1046, 1020, 1019),
                points(relations, 1046, 1020, 1068),
            ],
            [20, 16, 25, 9, 10, 8, 15],
        )

    def test_the_groups_points_are_the_four_the_game_uses(self):
        self.assertEqual({group["point"] for group in self.payload["relations"]}, {1, 2, 7, 8})
        self.assertTrue(all(len(group["members"]) >= 2 for group in self.payload["relations"]))

    def test_a_file_missing_a_list_is_refused(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / team_trials_rules.AFFINITY_FILE).write_text('{"relations": [{"type": 1}]}', encoding="utf-8")
        team_trials_rules.affinity.cache_clear()
        with mock.patch.object(team_trials_rules, "SNAPSHOT_DIR", folder):
            with self.assertRaisesMessage(ValueError, "ranks"):
                team_trials_rules.affinity()

    def test_the_file_sits_beside_the_other_snapshots(self):
        self.assertTrue((SNAPSHOT_DIR / team_trials_rules.AFFINITY_FILE).is_file())


class AffinityRouteTests(CalculatorTestCase):
    def test_the_tables_are_public_and_browser_cached(self):
        res = self.client.get("/team-trials/affinity")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["Cache-Control"], "public, max-age=3600")
        body = res.json()
        self.assertEqual(sorted(body), sorted(team_trials_rules.AFFINITY_SECTIONS))
        self.assertEqual(sorted(body["relations"][0]), ["members", "point", "type"])
        self.assertEqual(sorted(body["saddles"][0]), ["grade", "group", "id", "type"])

    def test_the_tables_take_no_other_method(self):
        self.assertEqual(self.client.post("/team-trials/affinity", {}).status_code, 405)
