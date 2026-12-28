"""A banner's full pool: the extractor's gacha_pools.json, the match to our
banners (calculatorapi/gacha_pools.py) and GET /gacha-pools/<kind>/<id>."""

import datetime
import json
import sqlite3
import tempfile
from pathlib import Path
from unittest import mock

from django.test import override_settings

from calculatorapi import gacha_pools
from calculatorapi.models import SupportCard, Uma

from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import make_support_banner, make_timeline, make_uma_banner
from .test_snapshot_scripts import extractor

UTC = datetime.timezone.utc
# A JP banner starts at noon there; our timeline holds that day at 22:00 UTC.
JP_START = datetime.datetime(2025, 6, 13, 3, tzinfo=UTC)
JP_DAY = datetime.datetime(2025, 6, 13, 22, tzinfo=UTC)


def client(*banners):
    """A game file: (gacha id, type, card type, start, [(card, rarity, odds, featured)])."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE gacha_data (id INTEGER, type INTEGER, card_type INTEGER, start_date INTEGER)")
    conn.execute("""CREATE TABLE gacha_available
                    (gacha_id INTEGER, card_id INTEGER, rarity INTEGER, odds INTEGER, is_pickup INTEGER)""")
    for gacha_id, kind, card_type, start, cards in banners:
        conn.execute("INSERT INTO gacha_data VALUES (?, ?, ?, ?)", (gacha_id, kind, card_type, int(start.timestamp())))
        conn.executemany("INSERT INTO gacha_available VALUES (?, ?, ?, ?, ?)", [(gacha_id, *card) for card in cards])
    return conn


# One R and one SR in every pool, so only the SSRs differ.
LOW = [(10001, 1, 790_000, 0), (20001, 2, 180_000, 0)]
FIRST = (30100, 3, 2, JP_START, [*LOW, (30001, 3, 7500, 1), (30002, 3, 11250, 0), (30003, 3, 11250, 0)])
# 30001 has left and 30004 joined.
NEXT = (30101, 3, 2, JP_START + datetime.timedelta(days=9),
        [*LOW, (30002, 3, 11250, 0), (30003, 3, 11250, 0), (30004, 3, 7500, 1)])
SLOTS = [(201, 3, 7500, 0), (301, 3, 7500, 1), (302, 3, 7500, 1)]
SELECT = (30102, 12, 2, JP_START, [*LOW, (30002, 3, 7500, 0), *SLOTS])
RICH_UMA = (30250, 3, 1, JP_START, [
    (100701, 1, 775_000, 0), (100801, 2, 180_000, 0), (100101, 3, 37_500, 0), (105602, 3, 7500, 1),
])


class GachaPoolExtractTests(CalculatorTestCase):
    def test_a_pool_is_written_as_what_changed_since_the_last_of_its_kind(self):
        uma, first, following = extractor.extract_gacha_pools(client(
            (30099, 3, 1, JP_START, [(100101, 3, 30_000, 1)]), FIRST, NEXT))
        self.assertEqual(uma["add"], {"3": [100101]})
        self.assertEqual(first, {
            "id": 30100, "card_type": "support", "select": False, "start": "2025-06-13T03:00:00+00:00",
            "odds": [790_000, 180_000, 30_000], "featured": [[30001, 7500]],
            "add": {"1": [10001], "2": [20001], "3": [30001, 30002, 30003]}, "drop": [],
        })
        self.assertEqual((following["add"], following["drop"]), ({"3": [30004]}, [30001]))

    def test_a_select_banners_slots_are_no_cards_but_count_in_the_odds(self):
        banner = extractor.extract_gacha_pools(client(SELECT))[0]
        self.assertEqual((banner["select"], banner["featured"], banner["odds"][2]), (True, [], 30_000))
        self.assertEqual(banner["add"]["3"], [30002])

    def test_other_kinds_and_a_banner_with_no_pool_are_left_out(self):
        rows = client((20001, 2, 2, JP_START, LOW), (50001, 5, 2, JP_START, LOW), (30200, 3, 2, JP_START, []))
        self.assertEqual(extractor.extract_gacha_pools(rows), [])
        self.assertEqual(extractor.extract_gacha_pools(sqlite3.connect(":memory:")), [])


# CI has no bucket, and an image's URL needs a storage.
@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class GachaPoolCase(CalculatorTestCase):
    """The reader over made-up files."""

    def files(self, jp=(), own=()):
        folder = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(folder.cleanup)
        for region, banners in (("jp", jp), ("own", own)):
            path = Path(folder.name) / region
            path.mkdir()
            (path / gacha_pools.FILE).write_text(
                json.dumps(extractor.extract_gacha_pools(client(*banners))), encoding="utf-8")
        root = Path(folder.name)
        for name, value in (("JP_DIR", root / "jp"), ("SNAPSHOT_DIR", root / "own")):
            patch = mock.patch.object(gacha_pools, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        for cached in (gacha_pools._files, gacha_pools.names):  # pylint: disable=protected-access
            cached.cache_clear()
            self.addCleanup(cached.cache_clear)

    def support_banner(self, *game_ids, picks=None, **dates):
        banner = make_support_banner(make_timeline(**(dates or {"jp_start_date": JP_DAY})))
        for game_id in game_ids:
            banner.support_cards.add(SupportCard.objects.get_or_create(
                game_id=game_id, defaults={"name": f"Card {game_id}"})[0])
        banner.rate_up_picks = picks
        banner.save()
        return banner

    def ask(self, banner, kind="support"):
        answer = self.client.get(f"/gacha-pools/{kind}/{banner.pk}")
        self.assertEqual(answer.status_code, 200)
        return answer.json()["pool"]


class GachaPoolMatchTests(GachaPoolCase):
    def test_a_coming_banner_gets_jps_pool_built_from_the_changes(self):
        self.files(jp=[FIRST, NEXT])
        pool = self.ask(self.support_banner(30004, jp_start_date=JP_DAY + datetime.timedelta(days=9)))
        self.assertEqual(pool["gacha"], 30101)
        self.assertEqual([card["game_id"] for card in pool["cards"]], [30002, 30003, 30004, 20001, 10001])
        self.assertEqual({card["game_id"]: card["rate"] for card in pool["cards"] if card["rate"]}, {30004: 0.0075})

    def test_globals_pool_wins_where_it_has_the_banner(self):
        own = (30100, 3, 2, datetime.datetime(2028, 1, 5, 22, tzinfo=UTC),
               [*LOW, (30001, 3, 7500, 1), (30009, 3, 22500, 0)])
        self.files(jp=[FIRST], own=[own])
        # Found by JP's day while its Global date is only predicted, by either once it is confirmed.
        for dates in ({}, {"global_start_date": datetime.datetime(2028, 1, 5, 22, tzinfo=UTC)}):
            pool = self.ask(self.support_banner(30001, **{"jp_start_date": JP_DAY, **dates}))
            self.assertIn(30009, [card["game_id"] for card in pool["cards"]])
            self.assertNotIn(30002, [card["game_id"] for card in pool["cards"]])

    def test_no_pool_is_never_a_guess(self):
        self.files(jp=[FIRST])
        self.assertIsNone(self.ask(self.support_banner(30002)))  # that day, another card
        self.assertIsNone(self.ask(self.support_banner(30001, 30002)))  # two of the game's banners in one
        self.assertIsNone(self.ask(self.support_banner(30001, jp_start_date=JP_DAY + datetime.timedelta(days=1))))
        self.assertIsNone(self.ask(self.support_banner()))
        self.assertIsNone(self.ask(self.support_banner(30001, global_start_date=JP_DAY)))
        blank = self.support_banner(30001)
        blank.support_cards.add(SupportCard.objects.create(name="No game id", rarity=3))
        self.assertIsNone(self.ask(blank))

    def test_no_file_means_no_pools(self):
        self.files()
        (gacha_pools.JP_DIR / gacha_pools.FILE).unlink()
        self.assertIsNone(self.ask(self.support_banner(30001)))

    def test_a_select_banner_puts_its_own_cards_in_the_slots(self):
        self.files(jp=[SELECT, FIRST])
        pool = self.ask(self.support_banner(30011, 30012, 30013, picks=2))
        self.assertEqual(pool["gacha"], 30102)
        top = [card for card in pool["cards"] if card["rarity"] == 3]
        self.assertEqual([card["game_id"] for card in top], [30002, 30011, 30012, 30013])
        self.assertEqual({card["rate"] for card in top}, {None})
        # An editor hasn't said how many are picked yet: ten featured cards match nothing.
        self.assertIsNone(self.ask(self.support_banner(30011, 30012, 30013)))


class GachaPoolRouteTests(GachaPoolCase):
    def test_the_nine_banners_with_more_three_stars(self):
        self.files(jp=[RICH_UMA])
        banner = make_uma_banner(make_timeline(jp_start_date=JP_DAY))
        # A coming outfit has no rarity on our row: the pool's is used, and a blank is a ★3.
        banner.umas.add(Uma.objects.create(name="Jungle Pocket", game_id=105602, image="umas/105602-JP.png"))
        pool = self.ask(banner, "uma")
        self.assertEqual(pool["odds"], {"1": 0.775, "2": 0.18, "3": 0.045})
        card = next(card for card in pool["cards"] if card["game_id"] == 105602)
        self.assertEqual((card["name"], card["rarity"], card["rate"]), ("Jungle Pocket", 3, 0.0075))
        self.assertEqual((card["portrait"], card["portrait_layers"]), (card["image"], None))
        self.assertTrue(card["image"].endswith("umas/105602-JP.png"))

    def test_a_card_we_have_no_row_for_still_has_its_name(self):
        self.files(jp=[FIRST])
        (gacha_pools.JP_DIR / "support_cards.json").write_text(
            json.dumps([{"id": 10001, "chara_name": "スペシャルウィーク"}, {"id": 30002, "chara_name": "Two"}]),
            encoding="utf-8")
        (gacha_pools.SNAPSHOT_DIR / "support_cards.json").write_text(
            json.dumps([{"id": 10001, "chara_name": "Special Week"}]), encoding="utf-8")
        cards = {card["game_id"]: card for card in self.ask(self.support_banner(30001))["cards"]}
        self.assertEqual((cards[10001]["name"], cards[10001]["id"]), ("Special Week", None))
        self.assertIsNone(cards[10001]["image"])
        self.assertEqual((cards[30002]["name"], cards[30001]["name"]), ("Two", "Card 30001"))

    def test_public_browser_cached_and_a_few_queries(self):
        self.files(jp=[FIRST])
        banner = self.support_banner(30001)
        with self.assertNumQueries(3):
            answer = self.client.get(f"/gacha-pools/support/{banner.pk}")
        self.assertEqual(answer["Cache-Control"], "public, max-age=3600")

    def test_an_unknown_banner_or_kind_is_a_404(self):
        for path in ("support/999999", "step-up/1"):
            self.assertEqual(self.client.get(f"/gacha-pools/{path}").status_code, 404)


class CommittedPoolsTests(CalculatorTestCase):
    """The files in the repo, which the daily check rewrites: their shape, never their numbers."""

    def test_every_pool_builds_and_holds_its_featured_cards(self):
        for directory in (gacha_pools.JP_DIR, gacha_pools.SNAPSHOT_DIR):
            banners = json.loads((directory / gacha_pools.FILE).read_text(encoding="utf-8"))
            self.assertTrue(banners)
            for kind in (gacha_pools.UMA, gacha_pools.SUPPORT):
                cards = {}
                for banner in (one for one in banners if one["card_type"] == kind):
                    for card in banner["drop"]:
                        del cards[card]
                    for rarity, added in banner["add"].items():
                        cards.update(dict.fromkeys(added, int(rarity)))
                    self.assertLessEqual({card for card, _ in banner["featured"]}, set(cards))
                    self.assertEqual(sum(banner["odds"]), gacha_pools.MILLION)
                    self.assertEqual(set(cards.values()), {1, 2, 3})
