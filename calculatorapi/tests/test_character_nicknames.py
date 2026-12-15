"""Character nicknames (notes/character-nicknames-plan.md): one record per
character, search-only. What these pin: the clean-up rules, the map on
/pvp-catalogue and its cache drop, and that no payload about an uma or a card
(the ones a page draws, or embeds) ever carries a nickname."""

import json

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from calculatorapi import public_payload_cache, pvp_catalogue_cache
from calculatorapi.models import AdminChange, CharacterNicknames, CustomUser, SupportCard, Uma
from calculatorapi.views.support_card import SupportCardSerializer
from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import auth_client, make_user

NICK = "Gorushi"


def nicknames(character_id, names):
    record = CharacterNicknames(character_id=character_id, names=names)
    record.full_clean()
    record.save()
    return record


class CleanTests(CalculatorTestCase):

    def test_trims_drops_blanks_and_repeats_ignoring_case(self):
        record = nicknames(1007, "  Golshi \n\ngolshi\nG-Ship\n  Gorushi  Sama \n")
        self.assertEqual(record.names, "Golshi\nG-Ship\nGorushi Sama")
        self.assertEqual(record.as_list(), ["Golshi", "G-Ship", "Gorushi Sama"])

    def test_holds_a_line_and_a_record_to_their_limits(self):
        with self.assertRaises(ValidationError):
            nicknames(1007, "x" * 61)
        with self.assertRaises(ValidationError):
            nicknames(1007, "\n".join(f"Name {n}" for n in range(31)))

    def test_one_record_per_character(self):
        nicknames(1007, "Golshi")
        with self.assertRaises(ValidationError):
            nicknames(1007, "Again")

    def test_kana_and_kanji_are_kept(self):
        self.assertEqual(nicknames(1007, "ゴルシ\n黄金船").as_list(), ["ゴルシ", "黄金船"])


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class CatalogueTests(CalculatorTestCase):

    def setUp(self):
        self.uma = Uma.objects.create(name="Gold Ship", game_id=100701, image="umas/100701.png")
        self.card = SupportCard.objects.create(
            name="Gold Ship", game_id=30005, character_id=1007, image="support_cards/30005.png",
            card_type="speed", rarity=3,
        )

    def catalogue(self):
        return json.loads(APIClient().get("/pvp-catalogue").content)

    def test_the_map_rides_beside_the_catalogue_and_a_save_drops_the_cache(self):
        self.assertEqual(self.catalogue()["character_nicknames"], {})
        record = nicknames(1007, "Golshi\nGorushi")
        self.assertEqual(self.catalogue()["character_nicknames"], {"1007": ["Golshi", "Gorushi"]})
        record.names = "Golshi"
        record.save()
        self.assertEqual(self.catalogue()["character_nicknames"], {"1007": ["Golshi"]})
        # A record emptied out leaves no key behind.
        record.names = ""
        record.save()
        self.assertEqual(self.catalogue()["character_nicknames"], {})

    def test_the_map_costs_one_query(self):
        nicknames(1007, "Golshi")
        nicknames(1006, "Oguri")
        pvp_catalogue_cache.invalidate()
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(set(CharacterNicknames.as_map()), {"1006", "1007"})
        self.assertEqual(len(queries), 1)

    def test_no_uma_or_card_payload_carries_a_nickname(self):
        nicknames(1007, NICK)
        catalogue = self.catalogue()
        for row in catalogue["umas"] + catalogue["support_cards"]:
            self.assertNotIn(NICK, json.dumps(row))
        client = APIClient()
        for path in (
            "/umas", "/skills",
            f"/encyclopedia/umas/{self.uma.game_id}", f"/encyclopedia/cards/{self.card.game_id}",
        ):
            with self.subTest(path=path):
                response = client.get(path)
                # A 404 would pass the check below for the wrong reason.
                self.assertEqual(response.status_code, 200, path)
                self.assertNotIn(NICK, response.content.decode(), path)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class CalculatorDataTests(CalculatorTestCase):
    """The planner's searches read the map from /calculator-data (PR 3)."""

    def test_the_map_is_a_top_level_key_and_nowhere_else(self):
        public_payload_cache.invalidate()
        self.assertEqual(APIClient().get("/calculator-data").json()["character_nicknames"], {})
        nicknames(1007, NICK)
        # A save drops the cached payload, like any content.
        data = APIClient().get("/calculator-data").json()
        self.assertEqual(data.pop("character_nicknames"), {"1007": [NICK]})
        self.assertNotIn(NICK, json.dumps(data))

    def test_the_ids_a_search_looks_nicknames_up_by(self):
        Uma.objects.create(name="Gold Ship", game_id=100701, image="umas/100701.png")
        self.assertEqual(APIClient().get("/umas").json()[0]["game_id"], 100701)
        card = SupportCard.objects.create(
            name="Gold Ship", game_id=30005, character_id=1007, card_type="speed", rarity=3,
        )
        self.assertEqual(SupportCardSerializer(card).data["character_id"], 1007)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class AdminTests(CalculatorTestCase):

    def setUp(self):
        self.root = CustomUser.objects.create_superuser(username="boss", password="x")
        self.client.force_login(self.root)
        Uma.objects.create(name="Gold Ship", game_id=100701)
        SupportCard.objects.create(name="Oguri Cap", game_id=30006, character_id=1006, card_type="speed", rarity=3)

    def test_the_list_names_each_character_in_a_fixed_number_of_queries(self):
        url = reverse("admin:calculatorapi_characternicknames_changelist")
        nicknames(1007, "Golshi")
        self.client.get(url)  # warm the per-process caches first
        with CaptureQueriesContext(connection) as one:
            response = self.client.get(url)
        self.assertContains(response, "Gold Ship")
        nicknames(1006, "Oguri")
        for character_id in range(2000, 2010):
            Uma.objects.create(name=f"Uma {character_id}", game_id=character_id * 100 + 1)
            nicknames(character_id, f"Nick {character_id}")
        with CaptureQueriesContext(connection) as twelve:
            response = self.client.get(url)
        self.assertContains(response, "Oguri Cap")
        self.assertContains(response, "Uma 2009")
        self.assertEqual(len(one), len(twelve))

    def test_the_add_form_takes_the_character_id(self):
        response = self.client.get(reverse("admin:calculatorapi_characternicknames_add") + "?character_id=1007")
        self.assertContains(response, 'value="1007"')


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class AdminModeTests(CalculatorTestCase):
    """Typed in Admin view and the Lab, through the engine, on the trail."""

    def setUp(self):
        root = make_user("root", is_staff=True)
        root.is_superuser = True
        root.save(update_fields=["is_superuser"])
        self.api, _ = auth_client(root)

    def test_the_add_form_opens_with_her_id_and_a_change_is_on_the_trail(self):
        form = self.api.get("/site-admin/characternicknames/new", {"character_id": 1007}).json()
        # A query parameter arrives as text; the form takes it as the number.
        self.assertEqual(str(form["values"]["character_id"]), "1007")
        made = self.api.post(
            "/site-admin/characternicknames", {"fields": {"character_id": 1007, "names": "Golshi"}}, format="json"
        )
        self.assertEqual(made.status_code, 201, made.content[:400])
        record = CharacterNicknames.objects.get(character_id=1007)
        changed = self.api.get(f"/site-admin/characternicknames/{record.pk}").json()
        response = self.api.patch(
            f"/site-admin/characternicknames/{record.pk}",
            {"fields": {"names": "Golshi\nGorushi"}, "version": changed["version"]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content[:400])
        record.refresh_from_db()
        self.assertEqual(record.as_list(), ["Golshi", "Gorushi"])
        self.assertEqual(AdminChange.objects.filter(object_id=str(record.pk)).count(), 2)

    def test_the_list_filters_by_character(self):
        nicknames(1007, "Golshi")
        nicknames(1006, "Oguri")
        listing = self.api.get("/site-admin/characternicknames", {"character_id": 1007}).json()
        self.assertEqual(listing["count"], 1)
        # The Encyclopedia's Nicknames tool opens rows[0], so it must be hers,
        # and a character with none must list nothing (then the tool adds).
        self.assertEqual(listing["rows"][0]["label"], "Character 1007")
        empty = self.api.get("/site-admin/characternicknames", {"character_id": 1001}).json()
        self.assertEqual(empty["rows"], [])

    def test_the_lab_adds_one(self):
        response = self.api.post("/site-admin/lab/publish", {"writes": [
            {"op": "create", "resource": "characternicknames",
             "body": {"fields": {"character_id": 1007, "names": "Golshi\ngolshi"}}},
        ]}, format="json")
        self.assertEqual(response.status_code, 200, response.content[:400])
        self.assertEqual(CharacterNicknames.objects.get(character_id=1007).names, "Golshi")
