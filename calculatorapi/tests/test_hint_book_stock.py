"""The hint books no event pays
(models/hint_book_stock.py): the extractor, the deploy's import, the dates the
planner is sent, and the read-only admin page."""

import datetime
import json
import sqlite3
import tempfile
from pathlib import Path
from unittest import mock

from django.test import override_settings

from calculatorapi.game_data_sources import SNAPSHOT_DIR
from calculatorapi import hint_book_import
from calculatorapi.hint_book_import import plan_hint_books, report_lines, write_hint_books
from calculatorapi.hint_book_stock import stock_payload
from calculatorapi.models import CalculationConstants, HintBookStock, StoryEvent

from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import make_timeline, make_user
from .test_skills import import_game_data, write_snapshot
from .test_snapshot_scripts import extractor

UTC = datetime.timezone.utc


def committed(folder):
    return json.loads((SNAPSHOT_DIR.parent / folder / "hint_book_stock.json").read_text(encoding="utf-8"))


GLOBAL_FILE, JP_FILE = committed("master_snapshot"), committed("jp_snapshot")
# Every row the two files make: JP's 29, all of Global's 7 among them.
ROWS = 29


def step(source, start, *amounts):
    """One entry of hint_book_stock.json."""
    return {"source": source, "start": f"{start}T03:00:00+00:00", "amounts": list(amounts)}


def once(source, game_id, start, *amounts):
    """An entry given once, with the game's id."""
    return {**step(source, start, *amounts), "id": game_id}


def run(global_entries, jp_entries):
    plan = plan_hint_books(global_entries, jp_entries)
    write_hint_books(plan)
    return plan


def shape(plan):
    return tuple(len(plan[key]) for key in ("created", "changed", "removed")) + (plan["unchanged"],)


def steps(source):
    """[(start day or None, four amounts)] of one source, as the planner is sent them."""
    return [
        (row["start"] and row["start"].date().isoformat(),
         [value for key, value in row.items() if key.endswith("_amount")])
        for row in stock_payload() if row["source"] == source
    ]


class ImportTests(CalculatorTestCase):
    def test_the_committed_files_and_the_shop_by_its_steps(self):
        self.assertEqual(shape(run(GLOBAL_FILE, JP_FILE)), (ROWS, 0, 0, 0))
        shop = HintBookStock.objects.filter(source="shop").order_by("jp_start_at")
        self.assertEqual([row.amounts for row in shop], [[4, 2, 2, 1], [16, 8, 8, 4], [16, 8, 16, 8]])
        # Global's own step is JP's, told apart by its amounts.
        self.assertEqual([row.global_start_at for row in shop],
                         [datetime.datetime(2025, 11, 11, 22, tzinfo=UTC), None, None])
        self.assertEqual(shape(run(GLOBAL_FILE, JP_FILE)), (0, 0, 0, ROWS))

    def test_global_getting_a_raise_dates_the_row_it_already_has(self):
        run(GLOBAL_FILE, JP_FILE)
        plan = run([*GLOBAL_FILE, step("shop", "2027-04-20", 16, 8, 8, 4)], JP_FILE)
        self.assertEqual(shape(plan), (0, 1, 0, ROWS - 1))
        self.assertEqual(HintBookStock.objects.get(source="shop", rare_hint_textbook_amount=4).global_start_at.day, 20)

    def test_a_step_the_game_took_back_goes(self):
        run(GLOBAL_FILE, JP_FILE)
        plan = run(GLOBAL_FILE, [entry for entry in JP_FILE
                                 if entry["source"] != "shop" or entry["amounts"] != [16, 8, 16, 8]])
        self.assertEqual(shape(plan), (0, 0, 1, ROWS - 1))
        self.assertIn("16 / 8 / 16 / 8", report_lines(plan, dry_run=False)[1][0])

    def test_a_missing_file_changes_nothing_of_its_own(self):
        run(GLOBAL_FILE, JP_FILE)
        self.assertEqual(shape(run(GLOBAL_FILE, [])), (0, 0, 0, ROWS))
        self.assertEqual(shape(run([], JP_FILE)), (0, 0, 0, ROWS))
        self.assertEqual(shape(run([], [])), (0, 0, 0, ROWS))
        self.assertEqual(HintBookStock.objects.exclude(global_start_at=None).count(), len(GLOBAL_FILE))

    def test_going_back_to_an_old_amount_is_reported_and_never_stops_the_deploy(self):
        plan = run([], [step("shop", "2026-01-01", 1, 1, 1, 1), step("shop", "2026-02-01", 2, 2, 2, 2),
                        step("shop", "2026-03-01", 1, 1, 1, 1), step("a_new_shop", "2026-03-01", 1, 1, 1, 1)])
        self.assertEqual(len(plan["created"]), 2)
        self.assertEqual(len(plan["notes"]), 2)
        self.assertEqual(HintBookStock.objects.get(hint_book_amount=1).jp_start_at.month, 1)

    def test_the_three_outings_with_the_same_books_are_three_rows(self):
        run(GLOBAL_FILE, JP_FILE)
        same = HintBookStock.objects.filter(source="outing", rare_hint_textbook_amount=1).order_by("game_id")
        self.assertEqual([(row.game_id, row.amounts) for row in same],
                         [(game_id, [1, 1, 1, 1]) for game_id in (333, 370, 663)])

    def test_a_transfer_request_counts_as_often_as_one_constant_says(self):
        run(GLOBAL_FILE, JP_FILE)
        row = HintBookStock.objects.get(source="transfers")
        self.assertEqual((row.amounts, row.jp_start_at.date()), ([2, 2, 1, 1], datetime.date(2023, 8, 24)))
        # Another count for a type: the same files, one row out and one in.
        with mock.patch.dict(hint_book_import.TRANSFER_TIMES, {2: 1}):
            self.assertEqual(shape(run(GLOBAL_FILE, JP_FILE)), (1, 0, 1, ROWS - 1))
        self.assertEqual(HintBookStock.objects.get(source="transfers").amounts, [1, 1, 1, 1])

    def test_the_deploy_command_reads_both_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, entries in (("master_snapshot", GLOBAL_FILE), ("jp_snapshot", JP_FILE)):
                folder = Path(tmp) / name
                folder.mkdir()
                write_snapshot(folder, [])
                (folder / "evolutions.json").write_text(
                    '{"outfit": [], "scenario": [], "succession": []}', encoding="utf-8")
                (folder / "hint_book_stock.json").write_text(json.dumps(entries), encoding="utf-8")
            out = import_game_data(Path(tmp) / "master_snapshot")
        self.assertIn(f"hint books outside events: updating 0, creating {ROWS}, removing 0", out)
        self.assertEqual(HintBookStock.objects.count(), ROWS)


class DateTests(CalculatorTestCase):
    """What the planner is sent. With a factor of 1, every prediction is the
    JP day moved by the anchor's own gap."""

    def setUp(self):
        CalculationConstants.objects.update_or_create(pk=1, defaults={"prediction_factor": 1})
        # The anchor: JP 2023-01-01, Global 2026-01-01, 1,096 days later.
        make_timeline(
            jp_start_date=datetime.datetime(2023, 1, 1, 22, tzinfo=UTC),
            jp_end_date=datetime.datetime(2023, 1, 10, 22, tzinfo=UTC),
            global_start_date=datetime.datetime(2026, 1, 1, 22, tzinfo=UTC),
            global_end_date=datetime.datetime(2026, 1, 10, 22, tzinfo=UTC),
        )

    def test_a_confirmed_step_keeps_its_date_and_the_rest_are_predicted(self):
        run(GLOBAL_FILE, JP_FILE)
        self.assertEqual(steps("shop"), [
            ("2025-11-11", [4, 2, 2, 1]), ("2026-09-01", [16, 8, 8, 4]), ("2027-09-02", [16, 8, 16, 8]),
        ])
        self.assertEqual([day for day, _ in steps("pass_free")], ["2027-08-24", "2029-08-24"])

    def test_the_paid_passes_first_step_is_there_from_the_beginning(self):
        run(GLOBAL_FILE, JP_FILE)
        self.assertEqual([day for day, _ in steps("pass_paid")], [None, "2027-08-24", "2029-08-24"])

    def test_a_step_global_went_past_is_left_out(self):
        run([*GLOBAL_FILE, step("shop", "2026-08-01", 16, 8, 16, 8), step("pass_paid", "2026-08-05", 13, 13, 7, 10)],
            JP_FILE)
        self.assertEqual([amounts for _, amounts in steps("shop")], [[4, 2, 2, 1], [16, 8, 16, 8]])
        # And a Training Pass Global launched has the day it launched.
        self.assertEqual([day for day, _ in steps("pass_paid")], ["2026-08-05", "2029-08-24"])

    def test_each_shop_has_its_own_steps(self):
        run(GLOBAL_FILE, JP_FILE)
        raised = [("2026-09-01", [16, 8, 8, 4]), ("2027-09-02", [16, 8, 16, 8])]
        self.assertEqual(steps("shop_rainbow"), raised)
        self.assertIn(("2026-12-06", [0, 2, 0, 0]), steps("shop_gold"))
        self.assertIn(("2026-12-06", [5, 0, 0, 0]), steps("shop_silver"))
        self.assertEqual(steps("shop_club"), [("2027-10-02", [16, 8, 16, 8])])
        self.assertEqual(steps("shop_club_once"), [("2027-08-25", [16, 8, 16, 8])])

    def test_a_one_off_global_confirmed_is_not_predicted_again(self):
        # Global gave it with other amounts: JP's row for that id is not sent.
        run([once("transfer_event", 26, "2026-10-05", 9, 9, 9, 9)],
            [once("transfer_event", 26, "2023-10-30", 15, 9, 9, 3),
             once("transfer_event", 27, "2023-11-30", 1, 0, 0, 0)])
        self.assertEqual(steps("transfer_event"), [("2026-10-05", [9, 9, 9, 9]), ("2026-11-30", [1, 0, 0, 0])])

    def test_an_outing_pays_with_its_event_and_never_twice(self):
        run([], [once("outing", 370, "2023-08-14", 1, 1, 1, 1), once("outing", 663, "2024-08-24", 1, 1, 1, 1)])
        self.assertEqual([day for day, _ in steps("outing")], ["2026-08-14", "2027-08-25"])
        # The site's event says another day, on a banner of its own.
        banner = make_timeline(global_start_date=datetime.datetime(2026, 8, 20, 22, tzinfo=UTC),
                               global_end_date=datetime.datetime(2026, 8, 30, 22, tzinfo=UTC))
        event = StoryEvent.objects.create(kind="special", game_id=370, banner_timeline=banner)
        # The same id under another kind is another event.
        StoryEvent.objects.create(kind="story", game_id=663, banner_timeline=banner)
        self.assertEqual([day for day, _ in steps("outing")], ["2026-08-20", "2027-08-25"])
        event.rare_hint_book_amount = 1
        event.save()
        self.assertEqual([day for day, _ in steps("outing")], ["2027-08-25"])

    def test_the_payload_carries_them(self):
        run(GLOBAL_FILE, JP_FILE)
        rows = self.client.get("/calculator-data").json()["hint_book_stock_data"]
        self.assertEqual(len(rows), ROWS)
        self.assertEqual(rows[0], {
            "source": "shop", "start": "2025-11-11T22:00:00Z", "hint_book_amount": 4, "hint_textbook_amount": 2,
            "rare_hint_book_amount": 2, "rare_hint_textbook_amount": 1,
        })

    def test_an_import_drops_the_cached_payload(self):
        self.client.get("/calculator-data")
        run(GLOBAL_FILE, JP_FILE)
        self.assertEqual(len(self.client.get("/calculator-data").json()["hint_book_stock_data"]), ROWS)

    def test_one_uma_costs_what_the_game_says(self):
        constants = self.client.get("/calculator-data").json()["calculation_constants"]
        self.assertEqual([constants[f"{name}_per_uma"] for name in (
            "hint_books", "hint_textbooks", "rare_hint_books", "rare_hint_textbooks")], [60, 30, 48, 24])


class ExtractorTests(CalculatorTestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.row_factory = sqlite3.Row

    def test_the_shop_changes_when_one_rows_end_meets_the_nexts_start(self):
        self.conn.execute("""CREATE TABLE item_exchange (item_exchange_top_id, change_item_limit_type,
            change_item_limit_num, change_item_category, change_item_id, change_item_num, start_date, end_date)""")
        never = 2543011199
        self.conn.executemany("INSERT INTO item_exchange VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
            (2000, 4, 2, 11, 160, 2, 1000, 1999),   # 2 x 2 books, until the raise
            (2000, 4, 4, 11, 160, 4, 2000, never),  # 4 x 4 after it
            (2000, 4, 1, 11, 163, 1, 1000, never),
            (2000, 1, 9, 11, 160, 9, 1000, never),  # not a monthly row
            (2000, 4, 9, 40, 41, 9, 1000, never),   # not a book
            (3000, 4, 9, 11, 160, 9, 1000, never),  # a shop nobody counts
            (7001, 4, 2, 11, 161, 1, 1000, never),
            (8000, 1, 2, 11, 160, 8, 1500, 1900),   # the Club Point shop's first lot
            (8000, 4, 2, 11, 160, 8, 1901, never),
            (1002, 1, 1, 11, 162, 32, 5000, 6000),  # a limited Monies shop
            (12002, 1, 1, 11, 162, 32, 5000, 6000),  # an anniversary shop: a site event
        ])
        self.assertEqual(
            [(entry["source"], entry["amounts"]) for entry in extractor.extract_hint_book_stock(self.conn, "jp")],
            [("shop", [4, 0, 0, 1]), ("shop", [16, 0, 0, 1]), ("shop_gold", [0, 2, 0, 0]),
             ("shop_club", [16, 0, 0, 0]), ("shop_club_once", [16, 0, 0, 0]), ("monies_shop", [0, 0, 32, 0])],
        )

    def test_a_monthly_lot_reissued_later_was_monthly_all_along(self):
        # JP 10021530: the old monthly rows became once-ever ones beside the new.
        self.conn.execute("""CREATE TABLE item_exchange (item_exchange_top_id, change_item_limit_type,
            change_item_limit_num, change_item_category, change_item_id, change_item_num, start_date, end_date)""")
        self.conn.executemany("INSERT INTO item_exchange VALUES (8000, ?, 16, 11, 160, 1, ?, ?)", [
            (1, 1000, 1999),        # the first lot
            (1, 2000, 9000),        # monthly until the game turned it into this
            (4, 8000, 2524618799),
        ])
        entries = extractor.extract_hint_book_stock(self.conn, "jp")
        self.assertEqual([(entry["source"], entry["start"], entry["amounts"]) for entry in entries], [
            ("shop_club", "1970-01-01T00:33:20+00:00", [16, 0, 0, 0]),
            ("shop_club_once", "1970-01-01T00:16:40+00:00", [16, 0, 0, 0]),
        ])

    def one_offs(self):
        return [(entry["id"], entry["amounts"]) for entry in extractor.extract_hint_book_stock(self.conn, "jp")]

    def test_transfers_are_read_by_the_request_and_say_their_type(self):
        self.conn.executescript("""
            CREATE TABLE transfer_rotation_schedule (id, start_date);
            CREATE TABLE transfer_rotation_data (id, schedule_id);
            CREATE TABLE transfer_rotation_detail (id, rotation_id, limited_type);
            CREATE TABLE transfer_rotation_reward (rotation_id, odds, item_category, item_id, item_num);
            INSERT INTO transfer_rotation_schedule VALUES (1, 1000);
            INSERT INTO transfer_rotation_data VALUES (1, 1), (2, 1);
            INSERT INTO transfer_rotation_detail VALUES (11, 1, 2), (12, 1, 1), (21, 2, 2), (22, 2, 1);
            INSERT INTO transfer_rotation_reward VALUES
                (11, 1000000, 11, 160, 1), (11, 1000000, 11, 161, 1), (12, 1000000, 11, 162, 1),
                (12, 300000, 11, 163, 5),
                (21, 1000000, 11, 160, 1), (21, 1000000, 11, 161, 1), (22, 1000000, 11, 162, 2);
        """)
        # The lesser week counts, and a reward by chance doesn't.
        self.assertEqual(extractor.extract_hint_book_stock(self.conn, "jp"), [
            {"source": "transfers", "start": "1970-01-01T00:16:40+00:00", "amounts": [1, 1, 1, 0],
             "limited_types": [2, 2, 1, 0]},
        ])

    def test_an_outing_gives_each_of_its_places_sets_once(self):
        self.conn.executescript("""
            CREATE TABLE campaign_data (campaign_id, start_time);
            CREATE TABLE campaign_walking_data (campaign_id);
            CREATE TABLE campaign_walking_chara (campaign_id, chara_id, location_1, location_2, location_3);
            CREATE TABLE campaign_walking_location (id, reward_set_id);
            CREATE TABLE campaign_walking_reward_set (reward_set_id, item_category, item_id, item_num, limit_num);
            INSERT INTO campaign_data VALUES (333, 1000);
            INSERT INTO campaign_walking_data VALUES (333);
            INSERT INTO campaign_walking_chara VALUES (333, 1001, 1, 2, 3), (333, 1002, 1, 2, 0);
            INSERT INTO campaign_walking_location VALUES (1, 6), (2, 6), (3, 7), (4, 8);
            INSERT INTO campaign_walking_reward_set VALUES (6, 11, 160, 1, 1), (7, 11, 161, 1, 2), (8, 11, 162, 9, 9);
        """)
        self.assertEqual(self.one_offs(),
                         [(333, [1, 2, 0, 0])])

    def test_daily_races_count_each_difficultys_first_clear(self):
        self.conn.executescript("""
            CREATE TABLE daily_race (id, group_id, start_date, first_clear_item_category_1, first_clear_item_id_1,
                first_clear_item_num_1);
            INSERT INTO daily_race VALUES (1, 1, 500, 90, 43, 100), (6, 4, 1000, 11, 160, 1), (7, 4, 1000, 11, 160, 3);
        """)
        self.assertEqual(self.one_offs(),
                         [(4, [4, 0, 0, 0])])

    def test_passes_are_dated_by_their_first_and_the_placeholder_is_skipped(self):
        self.conn.executescript("""
            CREATE TABLE training_report_pass (normal_reward_set, special_reward_set, start_date, end_date);
            CREATE TABLE training_report_normal_reward (reward_set, reward_item_category, reward_item_id, reward_item_num);
            CREATE TABLE training_report_special_reward (reward_set, reward_item_category, reward_item_id, reward_item_num);
            INSERT INTO training_report_pass VALUES (1, 1, '2024/2/24 12:00:00', '2024/3/25 11:59:59');
            INSERT INTO training_report_pass VALUES (1, 1, '2024/3/25 12:00:00', '2024/4/24 11:59:59');
            INSERT INTO training_report_pass VALUES (2, 1, '2024/4/24 12:00:00', '2024/5/24 11:59:59');
            INSERT INTO training_report_pass VALUES (9, 9, '2024/5/24 12:00:00', '2050/12/31 23:59:59');
            INSERT INTO training_report_normal_reward VALUES (1, 91, 59, 8000);
            INSERT INTO training_report_normal_reward VALUES (2, 11, 161, 3), (2, 11, 161, 4);
            INSERT INTO training_report_special_reward VALUES (1, 11, 160, 7);
        """)
        # Noon in Japan. No free step for the two passes that gave no free books.
        self.assertEqual(extractor.extract_hint_book_stock(self.conn, "jp"), [
            {"source": "pass_free", "start": "2024-04-24T03:00:00+00:00", "amounts": [0, 7, 0, 0]},
            {"source": "pass_paid", "start": "2024-02-24T03:00:00+00:00", "amounts": [7, 0, 0, 0]},
        ])

    def test_a_client_without_the_tables_has_no_steps(self):
        self.assertEqual(extractor.extract_hint_book_stock(self.conn, "global"), [])


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class AdminTests(CalculatorTestCase):
    def test_the_page_is_to_look_at(self):
        run(GLOBAL_FILE, JP_FILE)
        user = make_user("root", is_staff=True)
        user.is_superuser = True
        user.save()
        self.client.force_login(user)
        page = "/admin/calculatorapi/hintbookstock/"
        self.assertContains(self.client.get(page), "Friend Point shop, a month")
        self.assertEqual(self.client.get(f"{page}add/").status_code, 403)
        row = HintBookStock.objects.first()
        self.assertEqual(self.client.post(f"{page}{row.pk}/change/", {"source": "shop"}).status_code, 403)
        self.assertEqual(self.client.post(f"{page}{row.pk}/delete/", {"post": "yes"}).status_code, 403)
