"""
The game-data scripts under scripts/: rebuilding a JP mdb from a CSV export,
the extractor's effects, evolutions and race dresses, the UmaTL slice, the borderless
card upload's file picking, naming and resize, and what the layered upload sends.

The scripts are not a package, so each is loaded from its path. Everything
runs against tiny made-up databases in a temp folder; no game file is needed.
"""

import csv
import importlib.util
import io
import json
import sqlite3
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image

from .base import CalculatorTestCase

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def load_script(name):
    spec = importlib.util.spec_from_file_location(f"scripts_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rebuild_script = load_script("jp_export_to_mdb")
extractor = load_script("extract_master_snapshot")
umatl = load_script("fetch_umatl")
card_upload = load_script("upload_borderless_cards")
layered_upload = load_script("upload_layered_umas")


def write_export(root, tables, counts=None):
    """
    A CSV export shaped like the teammate's: {table: (columns, rows)}, where
    columns are (name, type, pk). `counts` overrides the catalogue's row counts.
    """
    (root / "masterdata_tables").mkdir()
    schema = {"tables": {}}
    with (root / "masterdata_catalog.csv").open("w", encoding="utf-8-sig", newline="") as f:
        catalogue = csv.writer(f)
        catalogue.writerow(["table_name", "row_count", "column_count", "columns", "count_error"])
        for table, (columns, rows) in tables.items():
            schema["tables"][table] = {"columns": [
                {"cid": i, "name": name, "type": kind, "notnull": 1, "dflt_value": None, "pk": pk}
                for i, (name, kind, pk) in enumerate(columns)
            ]}
            with (root / "masterdata_tables" / f"{table}.csv").open("w", encoding="utf-8-sig", newline="") as t:
                writer = csv.writer(t)
                writer.writerow([name for name, _, _ in columns])
                writer.writerows(rows)
            count = (counts or {}).get(table, len(rows))
            catalogue.writerow([table, count, len(columns), "", ""])
    (root / "masterdata_schema_and_previews.json").write_text(json.dumps(schema), encoding="utf-8")


class JpExportRebuildTests(CalculatorTestCase):
    def setUp(self):
        self.tmp = self.scratch_folder()
        self.export = self.tmp / "export"
        self.export.mkdir()
        self.out = self.tmp / "out" / "master.mdb"

    def test_columns_get_their_declared_types_back(self):
        # The whole point: CSV text "100101" must become the integer 100101,
        # or every id comparison in the extractor matches nothing.
        write_export(self.export, {
            "skill_data": ([("id", "INTEGER", 1), ("condition_1", "TEXT", 0)],
                           [["100101", "order==1&phase>=2"]]),
        })
        rebuild_script.rebuild(self.export, self.out)
        conn = sqlite3.connect(self.out)
        self.assertEqual(
            conn.execute("SELECT typeof(id), id, condition_1 FROM skill_data").fetchone(),
            ("integer", 100101, "order==1&phase>=2"),
        )
        self.assertEqual(conn.execute("SELECT id FROM skill_data WHERE id = 100101").fetchone(), (100101,))

    def test_a_composite_key_is_kept(self):
        write_export(self.export, {
            "text_data": ([("category", "INTEGER", 1), ("index", "INTEGER", 2), ("text", "TEXT", 0)],
                          [["47", "1", "a"], ["48", "1", "b"]]),
        })
        rebuild_script.rebuild(self.export, self.out)
        conn = sqlite3.connect(self.out)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute('INSERT INTO text_data (category, "index", text) VALUES (47, 1, "dup")')

    def test_a_short_csv_stops_the_rebuild(self):
        write_export(
            self.export,
            {"skill_data": ([("id", "INTEGER", 1)], [["1"], ["2"]])},
            counts={"skill_data": 3},
        )
        with self.assertRaisesRegex(SystemExit, "2 rows in the CSV, the catalogue says 3"):
            rebuild_script.rebuild(self.export, self.out)

    def test_a_processed_skill_data_replaces_the_games(self):
        # The teammate's copy fills the icons the game leaves at 0 (2026-11-14).
        columns = [("id", "INTEGER", 1), ("icon_id", "INTEGER", 0)]
        write_export(self.export, {"skill_data": (columns, [["101121", "0"]])})
        with (self.export / "skill_data_processed.csv").open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows([["id", "icon_id"], ["101121", "20013"]])
        rebuild_script.rebuild(self.export, self.out)
        conn = sqlite3.connect(self.out)
        self.assertEqual(conn.execute("SELECT icon_id FROM skill_data WHERE id = 101121").fetchone(), (20013,))

    def test_a_name_that_isnt_the_games_is_refused(self):
        # The export is someone else's file: nothing odd reaches the SQL.
        write_export(self.export, {'x"; DROP TABLE y; --': ([("id", "INTEGER", 1)], [])})
        with self.assertRaisesRegex(SystemExit, "refusing unexpected table name"):
            rebuild_script.rebuild(self.export, self.out)


def skill_row(**overrides):
    """A skill_data row with every effect column, empty unless overridden."""
    row = {"condition_2": "", "float_ability_time_1": 0, "ability_time_usage_1": 1,
           "float_cooldown_time_1": 0, "float_ability_time_2": 0, "ability_time_usage_2": 1,
           "float_cooldown_time_2": 0}
    for n in (1, 2):
        for m in (1, 2, 3):
            row.update({
                f"ability_type_{n}_{m}": 0, f"float_ability_value_{n}_{m}": 0,
                f"ability_value_usage_{n}_{m}": 1, f"ability_value_level_usage_{n}_{m}": 1,
                f"additional_activate_type_{n}_{m}": 0, f"target_type_{n}_{m}": 1,
                f"target_value_{n}_{m}": 0,
            })
    row.update(overrides)
    return row


def slot_three():
    """The third slot's columns as JP's skill_data has them on every row: empty."""
    row = {"precondition_3": "", "condition_3": "", "float_ability_time_3": 0,
           "ability_time_usage_3": 1, "float_cooldown_time_3": 0}
    for m in (1, 2, 3):
        row.update({
            f"ability_type_3_{m}": 0, f"float_ability_value_3_{m}": 0,
            f"ability_value_usage_3_{m}": 1, f"ability_value_level_usage_3_{m}": 1,
            f"additional_activate_type_3_{m}": 0, f"target_type_3_{m}": 1,
            f"target_value_3_{m}": 0,
        })
    return row


class EffectSlotTests(CalculatorTestCase):
    def test_a_one_slot_skill_keeps_its_raw_numbers(self):
        # Xceleration-like: one speed boost, 2.4 s, 500 s cooldown, verbatim.
        slots = extractor.effect_slots(skill_row(
            float_ability_time_1=24000, float_cooldown_time_1=5000000,
            ability_type_1_1=27, float_ability_value_1_1=3500,
        ))
        self.assertEqual(slots, [{
            "duration": 24000, "duration_usage": 1, "cooldown": 5000000,
            "abilities": [{"type": 27, "value": 3500, "value_usage": 1, "value_level_usage": 1,
                           "additional_activate_type": 0, "target_type": 1, "target_value": 0}],
        }])

    def test_slot_two_only_with_a_second_condition(self):
        self.assertEqual(len(extractor.effect_slots(skill_row(ability_type_1_1=27))), 1)
        two = extractor.effect_slots(skill_row(
            ability_type_1_1=27, condition_2="order==1", ability_type_2_1=31, ability_type_2_3=9,
        ))
        self.assertEqual([[a["type"] for a in slot["abilities"]] for slot in two], [[27], [31, 9]])

    def test_slot_three_only_with_a_third_condition(self):
        # JP's skill_data has a third slot's columns on every row; only a
        # skill with a condition_3 has a third slot (100751, 2026-12-01).
        blank = slot_three()
        self.assertEqual(len(extractor.effect_slots(skill_row(
            ability_type_1_1=27, condition_2="order==1", ability_type_2_1=27, **blank,
        ))), 2)
        three = extractor.effect_slots(skill_row(
            ability_type_1_1=27, condition_2="order==1", ability_type_2_1=27,
            **{**blank, "condition_3": "phase==3", "ability_type_3_1": 27,
               "float_ability_value_3_1": 2500, "float_ability_time_3": 30000},
        ))
        self.assertEqual([slot["duration"] for slot in three], [0, 0, 30000])
        self.assertEqual(three[2]["abilities"][0]["value"], 2500)

    def test_a_slot_shape_nobody_has_read_stops_the_extract(self):
        # Slot 3 without slot 2 would be paired with the wrong condition by
        # the import, which matches effects to conditions by position.
        gap = skill_row(id=1, **{**slot_three(), "condition_3": "phase==3", "ability_type_3_1": 27})
        with self.assertRaisesRegex(SystemExit, "fills slot 3 but not slot 2"):
            extractor.check_slot_shape(gap)
        unconditional = skill_row(id=1, condition_2="order==1", **{**slot_three(), "ability_type_3_1": 27})
        with self.assertRaisesRegex(SystemExit, "slot 3 abilities with no condition_3"):
            extractor.check_slot_shape(unconditional)
        fourth = skill_row(id=1, condition_4="phase==3", ability_type_4_1=0)
        with self.assertRaisesRegex(SystemExit, "uses skill_data's slot 4"):
            extractor.check_slot_shape(fourth)
        # Global's table has no third slot at all: nothing to check.
        extractor.check_slot_shape(skill_row(id=1, ability_type_1_1=27))


def skill_db(rows):
    """An in-memory mdb whose skill_data holds `rows` of (id, icon_id, condition_1)."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE skill_data (id INTEGER, icon_id INTEGER, condition_1 TEXT)")
    conn.executemany("INSERT INTO skill_data VALUES (?, ?, ?)", rows)
    return conn


class SkillIconFillTests(CalculatorTestCase):
    """`--skill-icons`: a teammate's skill_data_processed.csv beside a raw JP mdb."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        self.csv_path = Path(tmp.name) / "skill_data_processed.csv"
        self.conn = skill_db([(100011, 20013, "order==1"), (100751, 0, "phase==3")])
        self.addCleanup(self.conn.close)

    def write(self, rows):
        with self.csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["id", "icon_id", "condition_1"])
            writer.writerows(rows)

    def test_only_a_blank_icon_is_filled(self):
        self.write([(100011, 20013, "order==1"), (100751, 20011, "phase==3")])
        self.assertEqual(extractor.load_skill_icons(self.conn, self.csv_path), {100751: 20011})

    def test_a_csv_from_another_days_table_is_refused(self):
        # A changed condition: the CSV is not this mdb's skill_data.
        self.write([(100011, 20013, "order==1"), (100751, 20011, "phase==2")])
        with self.assertRaisesRegex(SystemExit, "skill 100751's condition_1 differs"):
            extractor.load_skill_icons(self.conn, self.csv_path)
        # A skill the mdb has and the CSV doesn't.
        self.write([(100011, 20013, "order==1")])
        with self.assertRaisesRegex(SystemExit, "1 skill\\(s\\) missing from it"):
            extractor.load_skill_icons(self.conn, self.csv_path)

    def test_kept_icons_fill_only_blanks_from_the_committed_snapshot(self):
        # The daily check can't reach the CSV: it keeps what an earlier
        # refresh filled. A skill new since then stays blank.
        conn = skill_db([(100011, 20013, "order==1"), (100751, 0, "phase==3"), (100761, 0, "phase==2")])
        self.addCleanup(conn.close)
        committed = self.csv_path.parent / "skills.json"
        committed.write_text(json.dumps([{"id": 100011, "icon_id": 20099}, {"id": 100751, "icon_id": 20011}]),
                             encoding="utf-8")
        self.assertEqual(extractor.kept_icons(conn, committed), {100751: 20011})
        self.assertEqual(extractor.kept_icons(conn, committed.parent / "missing.json"), {})

    def test_an_icon_the_mdb_sets_is_never_replaced(self):
        self.write([(100011, 20099, "order==1"), (100751, 20011, "phase==3")])
        with self.assertRaisesRegex(SystemExit, "changes skill 100011's icon"):
            extractor.load_skill_icons(self.conn, self.csv_path)


def evolution_db(with_side_tables=True):
    """An in-memory mdb holding only the tables extract_evolutions reads."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE text_data (category INTEGER, "index" INTEGER, text TEXT);
        CREATE TABLE skill_upgrade_description (id INTEGER, card_id INTEGER, rank INTEGER,
                                                skill_id INTEGER, start_date INTEGER);
        CREATE TABLE skill_upgrade_condition (id INTEGER, description_id INTEGER, num INTEGER,
                                              sub_num INTEGER, timing_type INTEGER, count_type INTEGER);
        INSERT INTO skill_upgrade_description VALUES (100101111, 100101, 3, 100101111, 1677207600);
        INSERT INTO skill_upgrade_condition VALUES (10010101, 100101111, 1, 1, 1, 1);
        INSERT INTO skill_upgrade_condition VALUES (10010102, 100101111, 2, 1, 1, 1);
        INSERT INTO text_data VALUES (290, 10010101, 'Reach 600 Stamina');
    """)
    if with_side_tables:
        conn.executescript("""
            CREATE TABLE skill_upgrade_speciality (id INTEGER, scenario_id INTEGER,
                                                   base_skill_id INTEGER, skill_id INTEGER, start_date INTEGER);
            CREATE TABLE skill_upgrade_succession_skill (id INTEGER, card_id INTEGER,
                                                         base_skill_id INTEGER, skill_id INTEGER, start_date INTEGER);
            INSERT INTO skill_upgrade_speciality VALUES (407011, 7, 202801, 407011, 1708743600);
            INSERT INTO skill_upgrade_succession_skill VALUES (901351, 113501, 901351, 91101351, 1766322600);
            INSERT INTO skill_upgrade_condition VALUES (90135101, 901351, 1, 1, 3, 2);
        """)
    return conn


class EvolutionExtractTests(CalculatorTestCase):
    def test_an_outfit_evolution_with_its_conditions_and_text(self):
        evolutions = extractor.extract_evolutions(evolution_db())
        [outfit] = evolutions["outfit"]
        self.assertEqual(
            (outfit["skill_id"], outfit["card_id"], outfit["rank"]), (100101111, 100101, 3),
        )
        # The game names no base for an outfit evolution, so nor does the file.
        self.assertNotIn("base_skill_id", outfit)
        self.assertEqual([c["id"] for c in outfit["conditions"]], [10010101, 10010102])
        self.assertEqual([c["text"] for c in outfit["conditions"]], ["Reach 600 Stamina", ""])

    def test_conditions_join_on_the_rows_own_id_not_the_skill_id(self):
        # Succession row 901351 evolves into skill 91101351; its condition
        # names 901351.
        [succession] = extractor.extract_evolutions(evolution_db())["succession"]
        self.assertEqual((succession["skill_id"], succession["base_skill_id"]), (91101351, 901351))
        self.assertEqual([c["id"] for c in succession["conditions"]], [90135101])

    def test_a_client_without_the_side_tables_reads_as_empty(self):
        evolutions = extractor.extract_evolutions(evolution_db(with_side_tables=False))
        self.assertEqual((evolutions["scenario"], evolutions["succession"]), ([], []))
        self.assertEqual(len(evolutions["outfit"]), 1)


def release_db(with_story=True):
    """Two outfits on gachas (one also on a 2099 one) and, with the story
    tables, one given only by a main story chapter."""
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE gacha_data (id INTEGER, start_date INTEGER);
        CREATE TABLE gacha_available (gacha_id INTEGER, card_id INTEGER, card_type INTEGER);
        INSERT INTO gacha_data VALUES (1, 1751493600), (2, 4070908800), (3, 1762380000);
        INSERT INTO gacha_available VALUES (2, 100101, 1), (1, 100101, 1), (3, 106501, 1),
                                           (1, 30028, 2);
    """)
    if with_story:
        conn.executescript("""
            CREATE TABLE main_story_part (id INTEGER, start_date INTEGER);
            CREATE TABLE main_story_data (id INTEGER, part_id INTEGER,
                add_reward_category_1 INTEGER, add_reward_id_1 INTEGER);
            INSERT INTO main_story_part VALUES (7, 1782424800);
            INSERT INTO main_story_data VALUES (713, 7, 50, 100103), (714, 7, 51, 30105),
                                               (715, 7, 90, 43);
        """)
    return conn


class FirstReleaseTests(CalculatorTestCase):
    def test_an_outfit_takes_its_earliest_gacha_never_the_2099_mark(self):
        first = extractor.first_release_dates(release_db())
        self.assertEqual((first[100101], first[106501]), (1751493600, 1762380000))
        self.assertNotIn(30028, first)  # a support card's gacha row

    def test_a_main_story_reward_dates_an_outfit_on_no_gacha(self):
        # [Ruler of Japan] Special Week, the reward of main story Part 7.
        first = extractor.first_release_dates(release_db())
        self.assertEqual(first[100103], 1782424800)
        self.assertNotIn(30105, first)  # category 51 is a support card
        self.assertNotIn(43, first)

    def test_a_client_without_the_story_tables_still_dates_gachas(self):
        first = extractor.first_release_dates(release_db(with_story=False))
        self.assertEqual(sorted(first), [100101, 106501])

    def test_a_client_with_neither_table_set_gives_none(self):
        self.assertIsNone(extractor.first_release_dates(sqlite3.connect(":memory:")))


class OutsideGachaTests(CalculatorTestCase):
    def test_what_no_pool_has_ever_held(self):
        conn = release_db()
        conn.executescript("""
            CREATE TABLE card_data (id INTEGER);
            CREATE TABLE support_card_data (id INTEGER);
            INSERT INTO card_data VALUES (100101), (100103), (106501);
            INSERT INTO support_card_data VALUES (30028), (30105), (30019);
        """)
        self.assertEqual(extractor.extract_outside_gacha(conn), [30019, 30105, 100103])

    def test_a_client_without_the_table_gives_none(self):
        self.assertEqual(extractor.extract_outside_gacha(sqlite3.connect(":memory:")), [])


class GachaExtractTests(CalculatorTestCase):
    """gachas.json: every banner the client has run but the tutorial's."""

    def setUp(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript("""
            CREATE TABLE gacha_data (id INTEGER, type INTEGER, card_type INTEGER, start_date INTEGER,
                end_date INTEGER, only_once_flag INTEGER, cost_single INTEGER, daily_pay_cost INTEGER);
            CREATE TABLE gacha_available (gacha_id INTEGER, card_id INTEGER, rarity INTEGER, recommend_order INTEGER);
            CREATE TABLE text_data (category INTEGER, "index" INTEGER, text TEXT);
            INSERT INTO gacha_data VALUES
                (10001, 1, 1, 1609513200, 2524651140, 0, 150, 50),
                (20001, 2, 1, 1609513200, 2524662000, 0, 0, 0),
                (30004, 3, 1, 1750897800, 1751493599, 0, 150, 50),
                (50016, 5, 2, 1764626400, 2524651140, 1, 150, 0),
                (60001, 9, 2, 1764626400, 1765403999, 0, 150, 50);
            INSERT INTO gacha_available VALUES
                (20001, 100101, 3, 1), (20001, 100201, 3, 2),
                (30004, 101501, 3, 1), (30004, 100101, 3, 0), (30004, 102701, 1, 2),
                (50016, 30001, 3, 1);
            INSERT INTO text_data VALUES (26, 30004, 'Spotlight Pretty\nDerby Scout'), (4, 30004, 'another');
        """)
        self.gachas = {row["id"]: row for row in extractor.extract_gachas(conn)}

    def test_every_banner_but_the_tutorial_by_its_kind(self):
        self.assertEqual({key: row["kind"] for key, row in self.gachas.items()},
                         {20001: "ticket", 30004: "rate_up", 50016: "paid_once", 60001: "other"})
        self.assertEqual(self.gachas[50016]["card_type"], "support")
        self.assertTrue(self.gachas[50016]["once"])
        self.assertEqual(self.gachas[30004]["title"], "Spotlight Pretty Derby Scout")

    def test_a_date_that_is_no_real_date_is_blank(self):
        self.assertEqual((self.gachas[20001]["start"], self.gachas[20001]["end"]), (None, None))
        self.assertEqual(self.gachas[30004]["start"], "2025-06-26T00:30:00+00:00")
        self.assertIsNone(self.gachas[50016]["end"])

    def test_a_rate_up_is_a_marked_top_rarity_card(self):
        self.assertEqual((self.gachas[30004]["rate_ups"], self.gachas[30004]["whole_pool"]), ([101501], False))
        self.assertTrue(self.gachas[20001]["whole_pool"])
        self.assertEqual((self.gachas[60001]["rate_ups"], self.gachas[60001]["whole_pool"]), ([], False))

    def test_a_client_without_the_tables_gives_none(self):
        self.assertEqual(extractor.extract_gachas(sqlite3.connect(":memory:")), [])


class RaceDressTests(CalculatorTestCase):
    """cards.json's race_dress_id, which the trained-icon linker joins on."""

    def test_the_top_stars_dress_never_the_card_id(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE card_rarity_data (card_id INTEGER, rarity INTEGER, race_dress_id INTEGER)")
        conn.executemany("INSERT INTO card_rarity_data VALUES (?, ?, ?)", [
            # A ★2 outfit races in the common tracksuit until ★3.
            (101101, 5, 101101), (101101, 2, 101), (101101, 3, 101101), (101101, 4, 101101),
            # Air Groove (Wedding): the dress is not her card id.
            (102602, 3, 102613), (102602, 4, 102613), (102602, 5, 102613),
        ])
        self.assertEqual(extractor.race_dresses(conn), {101101: 101101, 102602: 102613})


class UmaTLSliceTests(CalculatorTestCase):
    def test_keeps_only_wanted_ids_sorted_and_drops_blanks(self):
        full = {
            "47": {"20": "Beta", "3": "Alpha", "99": "Not ours", "5": "  "},
            "48": {"3": "Does a thing"},
            "290": {"10010101": "Reach 600 Stamina"},
            "6": {"1001": "Special Week"},  # a category we never take
        }
        wanted = {
            "skill_names": {"3", "5", "20"},
            "skill_descriptions": {"3", "5", "20"},
            "evolution_conditions": {"10010101", "10010102"},
        }
        text = umatl.slice_text(full, wanted)
        self.assertEqual(list(text["skill_names"].items()), [("3", "Alpha"), ("20", "Beta")])
        self.assertEqual(text["skill_descriptions"], {"3": "Does a thing"})
        self.assertEqual(text["evolution_conditions"], {"10010101": "Reach 600 Stamina"})
        self.assertEqual(set(text), set(umatl.CATEGORIES))

    def test_titles_uniques_and_races_with_their_whitespace_collapsed(self):
        """notes/encyclopedia-jp-fills-plan.md, PR 3: UmaTL's sentences carry the client's line
        breaks and double spaces; the slice collapses them and never changes a word. The skill
        categories keep their text as first sliced."""
        full = {
            "5": {"100101": "[Special Dreamer]"},
            "76": {"30134": "[Ambitious]", "99999": "Not ours"},
            "155": {"20001": "Skill Pt bonus and initial \nWit increase", "30134": "Training bonus scaling "
                    "with learnt  speed skills, up to 5"},
            "28": {"902790": "Junior Make Debut"},
            "47": {"3": "Keeps  its  spaces"},
        }
        wanted = {"outfit_titles": {"100101"}, "card_titles": {"30134"}, "unique_effects": {"20001", "30134"},
                  "race_names": {"902790"}, "skill_names": {"3"}}
        text = umatl.slice_text(full, wanted)
        self.assertEqual(text["outfit_titles"], {"100101": "[Special Dreamer]"})
        self.assertEqual(text["card_titles"], {"30134": "[Ambitious]"})
        self.assertEqual(text["unique_effects"], {
            "20001": "Skill Pt bonus and initial Wit increase",
            "30134": "Training bonus scaling with learnt speed skills, up to 5",
        })
        self.assertEqual(text["race_names"], {"902790": "Junior Make Debut"})
        self.assertEqual(text["skill_names"], {"3": "Keeps  its  spaces"})

    def test_the_wanted_ids_come_from_the_jp_snapshot(self):
        wanted = umatl.wanted_ids(SCRIPTS / "data" / "jp_snapshot")
        self.assertIn("100101", wanted["outfit_titles"])
        self.assertIn("30001", wanted["card_titles"])
        self.assertEqual(wanted["unique_effects"], wanted["card_titles"])
        self.assertIn("902790", wanted["race_names"])  # a JP-only route's debut


class UploadBorderlessCardsTests(CalculatorTestCase):
    """scripts/upload_borderless_cards.py, short of the upload itself: which
    files it takes from the Drive download, what it names them, and the resize.
    Tiny made-up PNGs; no game file and no Space."""

    @staticmethod
    def png(size=(12, 16), colour=(200, 40, 40)):
        out = io.BytesIO()
        Image.new("RGB", size, colour).save(out, "PNG")
        return out.getvalue()

    def write_zip(self, path, entries):
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in entries.items():
                archive.writestr(name, data)

    def test_takes_card_textures_only_and_each_card_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            textures = "Data/jp/scraper/Game Images/support_cards/"
            self.write_zip(root / "one.zip", {
                f"{textures}tex_support_card_30024__tex_support_card_30024__Texture2D__-1.png": self.png(),
                # Not a card texture: an uma's, a six-digit id, a stray file.
                f"{textures}tex_chara_100101__x.png": self.png(),
                f"{textures}tex_support_card_300240__x.png": self.png(),
                "Data/jp/notes.txt": b"hello",
                "Data/shared/support_cards.json": json.dumps([
                    {"id": 10089, "name_en": "Jungle Pocket"},
                ]),
            })
            # The same card unzipped beside its zip, plus one more.
            folder = root / "one" / "Data" / "jp" / "scraper" / "Game Images" / "support_cards"
            folder.mkdir(parents=True)
            (folder / "tex_support_card_30024__tex_support_card_30024__Texture2D__-1.png").write_bytes(self.png())
            (folder / "tex_support_card_10089__tex_support_card_10089__Texture2D__7.png").write_bytes(self.png())

            found, names = card_upload.read_sources([root / "one.zip", root / "one"])

        self.assertEqual(sorted(found), [10089, 30024])
        self.assertEqual(names, {10089: "Jungle Pocket"})

    def test_names_follow_the_bordered_pictures(self):
        global_cards = {30024: {"chara_name": "Oguri Cap", "card_type": "power"}}
        jp_cards = {
            30024: {"chara_name": "オグリキャップ", "card_type": "power"},
            10089: {"chara_name": "ジャングルポケット", "card_type": "speed"},
            30081: {"chara_name": "チームシリウス", "card_type": "group"},
            10094: {"chara_name": "佐岳メイ", "card_type": "friend"},
        }
        drive_names = {30024: "Should Lose", 10089: "Jungle Pocket", 10094: "Mei Satake"}

        def name(game_id):
            return card_upload.file_name(game_id, global_cards, jp_cards, drive_names)

        # Global's name wins; a JP-only card takes the download's English.
        self.assertEqual(name(30024), "30024-Oguri-Cap-pwr.webp")
        self.assertEqual(name(10089), "10089-Jungle-Pocket-spd.webp")
        self.assertEqual(name(10094), "10094-Mei-Satake-pls.webp")
        # No English name anywhere: the id and the type, never the Japanese.
        self.assertEqual(name(30081), "30081-grp.webp")

    def test_shrinks_to_the_sites_card_size_as_webp(self):
        webp = card_upload.to_webp(self.png(size=(1536, 2048)))

        with Image.open(io.BytesIO(webp)) as image:
            self.assertEqual((image.format, image.size), ("WEBP", (450, 600)))


class UploadLayeredUmasTests(CalculatorTestCase):
    """scripts/upload_layered_umas.py, against a stand-in for the Space."""

    NAME = "100101-Special-Week"

    def sent(self, *there):
        """{key: put_object's arguments} for one pair, with `there` in the Space."""
        def picture():
            out = io.BytesIO()
            Image.new("RGBA", (360, 360), (200, 40, 40, 255)).save(out, "PNG")
            return out.getvalue()

        space = mock.Mock()
        space.get_paginator.return_value.paginate.side_effect = lambda **wanted: [
            {"Contents": [{"Key": key} for key in there if key.startswith(wanted["Prefix"])]}]
        secrets = {f"DO_SPACES_{name}": "x" for name in ("BUCKET_NAME", "ENDPOINT_URL", "ACCESS_KEY", "SECRET_KEY")}
        with (
            mock.patch("boto3.client", return_value=space), mock.patch("dotenv.load_dotenv"),
            mock.patch.dict("os.environ", secrets), mock.patch("builtins.print"),
        ):
            layered_upload.upload(
                {layer: {f"{self.NAME}.png": picture} for layer in ("base", "foreground")}, [f"{self.NAME}.png"])
        return {call.kwargs["Key"]: call.kwargs for call in space.put_object.call_args_list}

    def test_new_art_goes_up_in_both_sizes(self):
        sent = self.sent()
        self.assertEqual({key: Image.open(io.BytesIO(args["Body"])).width for key, args in sent.items()}, {
            f"umas_layered/base/{self.NAME}.webp": 360, f"umas_layered/foreground/{self.NAME}.webp": 360,
            f"umas_layered_small/base/{self.NAME}.webp": 192, f"umas_layered_small/foreground/{self.NAME}.webp": 209,
        })
        self.assertEqual({args["CacheControl"] for args in sent.values()}, {"public, max-age=604800"})

    def test_what_is_there_is_never_sent_again(self):
        there = (f"umas_layered/base/{self.NAME}.webp", f"umas_layered/foreground/{self.NAME}.webp")
        self.assertEqual(set(self.sent(*there)), {name.replace("layered", "layered_small") for name in there})
