"""
The Guides tab counted on the server for a free reader
(calculatorapi/rankings_guides.py, notes/rankings-public-plan.md PR 2): the
client's rules, the floor, and never a raw row.
"""

import json
from pathlib import Path
from unittest import mock

from rest_framework.test import APIClient

from calculatorapi import rankings_guides
from calculatorapi.models import PvpDeck, PvpDeckSlot, PvpGuide, SupportCard
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import auth_client, make_champions_meeting, make_user
from calculatorapi.tests.test_rankings import RankingsFixture

FIXTURE = Path(__file__).parent / "fixtures" / "guide_rankings_parity.json"


def fixture_filters(fixture, case):
    """A fixture case as the filters parse() makes."""
    def opt(key):
        return None if case[key] is None else set(case[key])
    return {
        "kinds": opt("kinds"), "scenarios": opt("scenarios"), "styles": opt("styles"), "tiers": opt("tiers"),
        "types": opt("types"), "events": fixture["events"], "size": case["size"], "from": case["from"],
        "lens": "overall",
    }


class ParityTests(CalculatorTestCase):
    """The fixture the web repo runs too: the same counts, shares, ties and
    opened-row totals as utils/guideRankings.ts."""

    def test_the_fixture(self):
        fixture = json.loads(FIXTURE.read_text())
        types = {int(card): kind for card, kind in fixture["types"].items()}
        known = set(fixture["known_umas"])
        for case in fixture["cases"]:
            filters = fixture_filters(fixture, case)
            counted = rankings_guides.counted_guides(fixture["guides"], filters)
            events = [event for event, _ in counted]
            expected = case["expected"]
            self.assertEqual(events, expected["counted_events"], case["name"])
            self.assertEqual(rankings_guides.counted_decks(counted, filters), expected["decks"], case["name"])
            sent = rankings_guides._sent  # pylint: disable=protected-access
            cards = [sent(rank, events) for rank in rankings_guides.rank_cards(counted, filters, types)]
            self.assertEqual(
                [(c["card"], c["decks"], c["borrows"], c["alternatives"], round(c["share"], 6), c["events"],
                  [list(p) for p in c["by_event"]], [list(p) for p in c["by_style"]], [list(p) for p in c["by_tier"]],
                  c["usage"]) for c in cards],
                [(c["card"], c["decks"], c["borrows"], c["alternatives"], c["share"], c["events"], c["by_event"],
                  c["by_style"], c["by_tier"], c["usage"]) for c in expected["cards"]],
                case["name"],
            )
            umas = [sent(rank, events) for rank in rankings_guides.rank_umas(counted, filters, known)]
            self.assertEqual(
                [(u["uma"], u["stars"], round(u["share"], 6), u["events"], [list(p) for p in u["by_event"]],
                  [list(p) for p in u["by_style"]], u["usage"]) for u in umas],
                [(u["uma"], u["stars"], u["share"], u["events"], u["by_event"], u["by_style"], u["usage"])
                 for u in expected["umas"]],
                case["name"],
            )


def starred_guide(event, *umas):
    """A published guide's rows: thirty full decks (the floor) and the given (uma, stars)."""
    return {
        "kind": "cm", "event": event, "scenario": None,
        "cards": [
            {"card": 1, "deck": event * 100 + deck, "style": "front", "tier": "standard", "role": "main"}
            for deck in range(30)
        ],
        "umas": [{"uma": uma, "style": "front", "stars": stars} for uma, stars in umas],
    }


class StarsTests(CalculatorTestCase):
    """An uma's score is the stars the guides gave her (owner, 2026-12-27)."""

    def limited(self, guides, previous=None):
        payload = {
            "generated_at": "2026-12-27T00:00:00Z", "scenarios": [], "guides": guides,
            "previous": previous and {"generated_at": "2026-12-21T00:00:00Z", "guides": previous},
        }
        with mock.patch.object(rankings_guides, "card_types", return_value={1: "speed"}), \
                mock.patch.object(rankings_guides, "known_ids", return_value=(set(range(1, 20)), set())):
            return rankings_guides.limited(payload, {"events": "cm-1,cm-2", "lens": "umas"})

    def test_stars_rank_her_and_picks_still_ride_along(self):
        # Uma 1: two picks, two stars. Uma 2: one pick, five stars.
        body = self.limited([starred_guide(1, (1, 1), (2, 5)), starred_guide(2, (1, 1))])
        self.assertEqual([(u["uma"], u["stars"], u["picks"]) for u in body["umas"]], [(2, 5, 1), (1, 2, 2)])
        self.assertAlmostEqual(body["umas"][0]["share"], 5 / 7)
        self.assertEqual(body["umas"][0]["usage"], [5, 0])

    def test_the_cut_is_the_top_ten_by_stars(self):
        # Twelve umas, 1 star for the first two seen: they are the two left out.
        umas = [(1, 1), (2, 1), *((uma, 3) for uma in range(3, 13))]
        body = self.limited([starred_guide(1, *umas)])
        self.assertEqual([u["uma"] for u in body["umas"]], list(range(3, 13)))
        self.assertEqual(body["lens_counts"]["umas"], 12)

    def test_last_week_is_counted_in_stars_too(self):
        # By picks uma 1 led last week; by stars uma 2 did, as she does now.
        week = [starred_guide(1, (1, 1), (2, 5)), starred_guide(2, (1, 1))]
        self.assertEqual(self.limited(week, previous=week)["previous"]["umas"], [2, 1])


class ParseTests(CalculatorTestCase):
    def test_absent_is_every_box_and_present_is_exactly_those(self):
        filters = rankings_guides.parse({"styles": "front,pace", "tiers": "", "scenarios": "4,none,x"})
        self.assertIsNone(filters["kinds"])
        self.assertEqual(filters["styles"], {"front", "pace"})
        self.assertEqual(filters["tiers"], set())
        self.assertEqual(filters["scenarios"], {4, None})

    def test_an_unknown_window_or_lens_is_the_default(self):
        filters = rankings_guides.parse({"window": "7", "kinds": "cm,xx"})
        self.assertIsNone(filters["size"])
        self.assertEqual(filters["kinds"], {"cm"})
        self.assertEqual(filters["lens"], "overall")
        self.assertEqual(rankings_guides.parse({"window": "5"})["size"], 5)


class RouteTests(RankingsFixture):
    """Through GET /rankings/guides as a guest."""

    def setUp(self):
        super().setUp()
        # A Supporters-only guide: counted for a free reader, its rows never sent.
        self.paid_cm = make_champions_meeting(name="Taurus Cup", cm_number=24)
        self.paid = PvpGuide.objects.create(champions_meeting=self.paid_cm, visibility="supporters")
        self.secret = SupportCard.objects.create(
            name="Secret Card", card_type="power", rarity=3, image="cards/secret.png",
        )
        deck = PvpDeck.objects.create(guide=self.paid, style="front", label="Standard")
        PvpDeckSlot.objects.create(deck=deck, slot=1, support_card=self.secret)
        for card in (self.kitasan, self.fine):
            card.image = f"cards/{card.id}.png"
            card.save(update_fields=["image"])
        self.events = f"cm-{self.cm.id},loh-{self.loh.id},cm-{self.paid_cm.id}"

    def get(self, **params):
        return APIClient().get("/rankings/guides", {"events": self.events, **params}).json()

    def test_under_the_floor_no_rows(self):
        body = self.get()
        self.assertTrue(body["too_narrow"])
        self.assertEqual((body["cards"], body["umas"]), ([], []))

    def test_counted_with_supporters_guides_and_no_raw_row(self):
        with mock.patch.object(rankings_guides, "FREE_MIN_DECKS", 1):
            body = self.get()
        self.assertFalse(body["too_narrow"])
        self.assertIn(self.secret.id, [rank["card"] for rank in body["cards"]])
        # In the reader's order; the LoH guide holds an uma pick only, and counts.
        self.assertEqual(body["counted_events"], self.events.split(","))
        for rank in body["cards"] + body["umas"]:
            self.assertNotIn("appearances", rank)
        text = json.dumps(body)
        # No deck id, no slot row, no guide rows.
        self.assertNotIn('"deck"', text)
        self.assertNotIn('"guides"', text)

    def test_the_filters_and_lens_apply(self):
        with mock.patch.object(rankings_guides, "FREE_MIN_DECKS", 1):
            power = self.get(lens="power")
            front = self.get(styles="front", tiers="standard")
        self.assertEqual([rank["card"] for rank in power["lens_cards"]], [self.secret.id])
        # The overall ten rides along for the search's "#N overall".
        self.assertIn(self.kitasan.id, [rank["card"] for rank in power["cards"]])
        self.assertEqual(power["lens_counts"]["power"], 1)
        self.assertEqual([rank["card"] for rank in front["lens_cards"]], [self.secret.id])

    def test_the_menus_count_every_guide(self):
        body = self.get(styles="pace")
        # Two CM guides with rows here (the draft is out), one LoH.
        self.assertEqual(body["menu_counts"]["kinds"], {"cm": 2, "loh": 1})
        self.assertEqual(body["menu_counts"]["scenarios"], {str(self.newer.id): 1, str(self.older.id): 1, "none": 1})
        self.assertEqual(body["menu_counts"]["styles"]["front"], 2)
        # Strategy picks decks, not guides: both named scenarios are counted.
        self.assertEqual(body["scenario_count"], 2)

    def test_each_guided_event_names_its_scenario(self):
        # The page's opening scenario boxes need it; whatever the filters.
        body = self.get(styles="pace")
        self.assertEqual(body["guide_scenarios"], {
            f"cm-{self.cm.id}": self.newer.id, f"loh-{self.loh.id}": self.older.id, f"cm-{self.paid_cm.id}": None,
        })

    def test_early_access_gets_the_rows(self):
        client, _ = auth_client(make_user("staff", is_staff=True))
        self.assertIn("guides", client.get("/rankings/guides").json())
