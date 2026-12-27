"""The monthly hint books of the shop and the Training Pass
(models/hint_book_stock.py): the extractor, the deploy's import, the dates the
planner is sent, and the read-only admin page."""

import datetime
import json
import sqlite3
import tempfile
from pathlib import Path

from django.test import override_settings

from calculatorapi.game_data_sources import SNAPSHOT_DIR
from calculatorapi.hint_book_import import plan_hint_books, report_lines, write_hint_books
from calculatorapi.hint_book_stock import stock_payload
from calculatorapi.models import CalculationConstants, HintBookStock

from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import make_timeline, make_user
from .test_skills import import_game_data, write_snapshot
from .test_snapshot_scripts import extractor

UTC = datetime.timezone.utc


def committed(folder):
    return json.loads((SNAPSHOT_DIR.parent / folder / "hint_book_stock.json").read_text(encoding="utf-8"))


GLOBAL_FILE, JP_FILE = committed("master_snapshot"), committed("jp_snapshot")


def step(source, start, *amounts):
    """One entry of hint_book_stock.json."""
    return {"source": source, "start": f"{start}T03:00:00+00:00", "amounts": list(amounts)}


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
    def test_the_committed_files_are_eight_steps(self):
        self.assertEqual(shape(run(GLOBAL_FILE, JP_FILE)), (8, 0, 0, 0))
        shop = HintBookStock.objects.filter(source="shop").order_by("jp_start_at")
        self.assertEqual([row.amounts for row in shop], [[4, 2, 2, 1], [16, 8, 8, 4], [16, 8, 16, 8]])
        # Global's own step is JP's, told apart by its amounts.
        self.assertEqual([row.global_start_at for row in shop],
                         [datetime.datetime(2025, 11, 11, 22, tzinfo=UTC), None, None])
        self.assertEqual(shape(run(GLOBAL_FILE, JP_FILE)), (0, 0, 0, 8))

    def test_global_getting_a_raise_dates_the_row_it_already_has(self):
        run(GLOBAL_FILE, JP_FILE)
        plan = run([*GLOBAL_FILE, step("shop", "2027-04-20", 16, 8, 8, 4)], JP_FILE)
        self.assertEqual(shape(plan), (0, 1, 0, 7))
        self.assertEqual(HintBookStock.objects.get(rare_hint_textbook_amount=4).global_start_at.day, 20)

    def test_a_step_the_game_took_back_goes(self):
        run(GLOBAL_FILE, JP_FILE)
        plan = run(GLOBAL_FILE, [entry for entry in JP_FILE if entry["amounts"] != [16, 8, 16, 8]])
        self.assertEqual(shape(plan), (0, 0, 1, 7))
        self.assertIn("16 / 8 / 16 / 8", report_lines(plan, dry_run=False)[1][0])

    def test_a_missing_file_changes_nothing_of_its_own(self):
        run(GLOBAL_FILE, JP_FILE)
        self.assertEqual(shape(run(GLOBAL_FILE, [])), (0, 0, 0, 8))
        self.assertEqual(shape(run([], JP_FILE)), (0, 0, 0, 8))
        self.assertEqual(shape(run([], [])), (0, 0, 0, 8))
        self.assertEqual(HintBookStock.objects.exclude(global_start_at=None).count(), 1)

    def test_going_back_to_an_old_amount_is_reported_and_never_stops_the_deploy(self):
        plan = run([], [step("shop", "2026-01-01", 1, 1, 1, 1), step("shop", "2026-02-01", 2, 2, 2, 2),
                        step("shop", "2026-03-01", 1, 1, 1, 1), step("club_shop", "2026-03-01", 1, 1, 1, 1)])
        self.assertEqual(len(plan["created"]), 2)
        self.assertEqual(len(plan["notes"]), 2)
        self.assertEqual(HintBookStock.objects.get(hint_book_amount=1).jp_start_at.month, 1)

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
        self.assertIn("monthly hint books: updating 0, creating 8, removing 0", out)
        self.assertEqual(HintBookStock.objects.count(), 8)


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

    def test_the_payload_carries_them(self):
        run(GLOBAL_FILE, JP_FILE)
        rows = self.client.get("/calculator-data").json()["hint_book_stock_data"]
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[0], {
            "source": "shop", "start": "2025-11-11T22:00:00Z", "hint_book_amount": 4, "hint_textbook_amount": 2,
            "rare_hint_book_amount": 2, "rare_hint_textbook_amount": 1,
        })

    def test_an_import_drops_the_cached_payload(self):
        self.client.get("/calculator-data")
        run(GLOBAL_FILE, JP_FILE)
        self.assertEqual(len(self.client.get("/calculator-data").json()["hint_book_stock_data"]), 8)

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
            (3000, 4, 9, 11, 160, 9, 1000, never),  # another shop
        ])
        self.assertEqual(
            [(entry["source"], entry["amounts"]) for entry in extractor.extract_hint_book_stock(self.conn, "jp")],
            [("shop", [4, 0, 0, 1]), ("shop", [16, 0, 0, 1])],
        )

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
