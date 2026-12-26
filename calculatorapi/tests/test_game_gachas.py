"""The game's own banner list (models/game_gacha.py): the deploy's import and
its match to the site's banners, GET /game-gachas, and the admin page."""

import datetime
import json
import tempfile
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.utils import timezone

from calculatorapi import public_payload_cache
from calculatorapi.gacha_import import plan_gachas, report_lines, write_gachas
from calculatorapi.models import GameGacha, SupportCard, Uma

from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import make_support_banner, make_timeline, make_uma_banner, make_user
from .test_skills import import_game_data, write_snapshot

DAY = datetime.datetime(2025, 9, 1, 22, tzinfo=datetime.timezone.utc)


def gacha(game_id, cards=(), start=DAY, **fields):
    """One entry of gachas.json: an uma banner unless told otherwise."""
    return {
        "id": game_id, "kind": "rate_up", "card_type": "uma", "title": f"Scout {game_id}",
        "start": start.isoformat() if start else None, "end": None, "once": False,
        "pull_cost": 150, "daily_cost": 50, "rate_ups": list(cards), "whole_pool": False, **fields,
    }


def run(*gachas):
    plan = plan_gachas(list(gachas))
    write_gachas(plan)
    return plan


def text_of(plan):
    return "\n".join(line for line, _ in report_lines(plan, dry_run=True))


class GachaImportTests(CalculatorTestCase):
    def setUp(self):
        self.timeline = make_timeline(global_start_date=DAY, global_end_date=DAY + datetime.timedelta(days=9))

    def uma_banner(self, *game_ids, timeline=None, name="Banner"):
        banner = make_uma_banner(timeline or self.timeline, name)
        for game_id in game_ids:
            banner.umas.add(Uma.objects.get_or_create(game_id=game_id, defaults={"name": f"Uma {game_id}"})[0])
        return banner

    def test_two_banners_on_a_day_are_told_apart_by_their_cards(self):
        first, second = self.uma_banner(100101), self.uma_banner(100201, 100301)
        # An hour out: the day is what counts, not the minute.
        run(gacha(30002, [100201], start=DAY - datetime.timedelta(hours=1)), gacha(30003, [100101]))
        self.assertEqual(GameGacha.objects.get(pk=30002).banner_uma, second)
        self.assertEqual(GameGacha.objects.get(pk=30003).banner_uma, first)

    def test_the_only_banner_that_day_is_it_and_is_reported(self):
        banner = self.uma_banner(100101, name="Wrong version")
        plan = run(gacha(30002, [100102]))
        self.assertEqual(GameGacha.objects.get(pk=30002).banner_uma, banner)
        self.assertIn("by the day alone: 30002 is 'Wrong version'", text_of(plan))
        self.assertIn("30002 rates up 100102, which 'Wrong version' doesn't list", text_of(plan))
        # Still said on the next deploy, once the link is in place.
        self.assertIn("doesn't list", text_of(plan_gachas([gacha(30002, [100102])])))

    def test_the_day_alone_never_takes_a_banner_another_has_the_cards_for(self):
        self.uma_banner(100101)
        run(gacha(30002, [100999]), gacha(30003, [100101]))
        self.assertIsNone(GameGacha.objects.get(pk=30002).banner_uma)
        self.assertIsNotNone(GameGacha.objects.get(pk=30003).banner_uma)

    def test_the_other_kind_and_another_day_are_no_match(self):
        support = make_support_banner(self.timeline)
        support.support_cards.add(SupportCard.objects.create(name="Card", game_id=30001))
        plan = run(gacha(30002, [100101]), gacha(30003, [30001], card_type="support"),
                   gacha(30004, [30001], card_type="support", start=DAY + datetime.timedelta(days=1)))
        self.assertIsNone(GameGacha.objects.get(pk=30002).banner_uma)
        self.assertEqual(GameGacha.objects.get(pk=30003).banner_support, support)
        self.assertIn("no site banner: 30004", text_of(plan))

    def test_a_paid_banner_is_never_tied_to_the_one_that_day(self):
        self.uma_banner(100101)
        run(gacha(50001, [100101], kind="paid_once", once=True), gacha(70001, kind="something new"))
        self.assertIsNone(GameGacha.objects.get(pk=50001).banner_uma)
        self.assertEqual(GameGacha.objects.get(pk=70001).kind, "other")

    def test_an_editors_link_stays_and_the_games_columns_dont(self):
        self.uma_banner(100101)
        chosen = self.uma_banner(100201)
        run(gacha(30002, [100101]))
        GameGacha.objects.filter(pk=30002).update(banner_uma=chosen, title="Typed over", pull_cost=1)
        run(gacha(30002, [100101]))
        row = GameGacha.objects.get(pk=30002)
        self.assertEqual((row.banner_uma, row.title, row.pull_cost), (chosen, "Scout 30002", 150))

    def test_a_second_run_changes_nothing(self):
        self.uma_banner(100101)
        gachas = [gacha(30002, [100101]), gacha(20001, [1, 2], start=None, kind="ticket", whole_pool=True)]
        run(*gachas)
        plan = plan_gachas(gachas)
        self.assertEqual((plan["changed"], plan["created"], plan["unchanged"]), ([], [], 2))
        # The whole ★3 pool is no feature.
        self.assertEqual(GameGacha.objects.get(pk=20001).featured, [])

    def test_a_link_filled_later_when_the_editor_adds_the_banner(self):
        run(gacha(30002, [100101]))
        banner = self.uma_banner(100101)
        run(gacha(30002, [100101]))
        self.assertEqual(GameGacha.objects.get(pk=30002).banner_uma, banner)

    def test_removing_or_renaming_the_site_banner_keeps_the_row(self):
        banner = self.uma_banner(100101)
        run(gacha(30002, [100101]))
        banner.delete()
        self.assertIsNone(GameGacha.objects.get(pk=30002).banner_uma)

    def test_the_command_reads_the_file_and_does_without_it(self):
        with tempfile.TemporaryDirectory() as folder:
            write_snapshot(folder, [])
            import_game_data(folder)
            self.assertEqual(GameGacha.objects.count(), 0)
            (Path(folder) / "gachas.json").write_text(json.dumps([gacha(30002)]), encoding="utf-8")
            self.assertIn("would create 1", import_game_data(folder, "--dry-run"))
            self.assertEqual(GameGacha.objects.count(), 0)
            import_game_data(folder)
        self.assertEqual(GameGacha.objects.get().title, "Scout 30002")

    def test_the_committed_file_imports(self):
        path = Path(__file__).resolve().parents[2] / "scripts/data/master_snapshot/gachas.json"
        gachas = json.loads(path.read_text(encoding="utf-8"))
        run(*gachas)
        self.assertEqual(GameGacha.objects.count(), len(gachas))


class GameGachaListTests(CalculatorTestCase):
    def test_started_banners_only_for_anyone(self):
        now = timezone.now()
        banner = make_uma_banner()
        GameGacha.objects.create(id=30002, card_type="uma", title="Ran", starts_at=now - datetime.timedelta(days=3),
                                 featured=[100101], banner_uma=banner)
        GameGacha.objects.create(id=30003, card_type="uma", title="Ahead", starts_at=now + datetime.timedelta(days=3))
        GameGacha.objects.create(id=20001, card_type="uma", kind="ticket", title="From the start")
        answer = self.client.get("/game-gachas")
        self.assertEqual(answer.status_code, 200)
        rows = answer.json()["gachas"]
        self.assertEqual([row["id"] for row in rows], [30002, 20001])
        self.assertEqual((rows[0]["banner_uma"], rows[0]["banner_support"], rows[0]["featured"]),
                         (banner.pk, None, [100101]))

    def test_a_write_leaves_the_calculator_payload_cached(self):
        self.client.get("/calculator-data")
        self.assertIsNotNone(public_payload_cache.read())
        GameGacha.objects.create(id=30002, card_type="uma")
        self.assertIsNotNone(public_payload_cache.read())


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class GameGachaAdminTests(CalculatorTestCase):
    def setUp(self):
        user = make_user("root", is_staff=True)
        user.is_superuser = True
        user.save()
        self.client.force_login(user)

    def test_only_the_links_change_and_nothing_is_deleted(self):
        GameGacha.objects.create(id=30002, card_type="uma", title="Kept")
        banner = make_uma_banner()
        page = "/admin/calculatorapi/gamegacha/30002/change/"
        self.assertEqual(self.client.get("/admin/calculatorapi/gamegacha/").status_code, 200)
        self.assertEqual(self.client.get(page).status_code, 200)
        self.client.post(page, {"banner_uma": banner.pk, "banner_support": "", "title": "Changed"})
        row = GameGacha.objects.get(pk=30002)
        self.assertEqual((row.banner_uma, row.title), (banner, "Kept"))
        self.assertEqual(self.client.post("/admin/calculatorapi/gamegacha/30002/delete/").status_code, 403)

    def test_a_banner_can_be_added_by_hand(self):
        answer = self.client.post("/admin/calculatorapi/gamegacha/add/", {
            "id": 30999, "title": "New", "kind": "rate_up", "card_type": "support", "pull_cost": 150,
            "daily_cost": 50, "featured": "[30001]",
        })
        self.assertEqual(answer.status_code, 302)
        self.assertEqual(GameGacha.objects.get(pk=30999).featured, [30001])

    def test_a_link_of_the_other_kind_is_refused(self):
        for fields in ({"banner_support": make_support_banner()}, {"featured": ["100101"]}, {"featured": {}}):
            with self.assertRaises(ValidationError):
                GameGacha(id=30002, card_type="uma", **fields).full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            GameGacha.objects.create(id=30002, card_type="uma", banner_uma=make_uma_banner(),
                                     banner_support=make_support_banner())
