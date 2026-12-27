"""GET /pvp-catalogue: what it carries, what it leaves out, and its cache."""

import datetime
import importlib

from django.apps import apps as django_apps
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from calculatorapi import pvp_catalogue_cache
from calculatorapi.models import (
    Plan,
    Skill,
    SkillAlias,
    SupportCard,
    SupportCardSkill,
    Uma,
    UmaKind,
    UmaSkill,
)
from calculatorapi.models.uma import uma_kind
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import RELEASED_ON_GLOBAL, make_user


def make_skill(name, game_id, description="Does a thing.", availability="global", rarity=1, tier=1):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    return Skill.objects.create(
        name=name, game_id=game_id, description=description, availability=availability,
        rarity=rarity, group_id=game_id // 10, tier=tier, icon_id=10011,
    )


# Picture URLs go through default_storage, which is Spaces unless told
# otherwise; CI has no bucket, so it would fail there and pass locally.
@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class CatalogueTests(CalculatorTestCase):  # pylint: disable=too-many-public-methods

    def setUp(self):
        self.on_global = make_skill("Groundwork", 200011)
        self.jp_only = make_skill("Not Yet", 200021, availability="jp")
        self.uma = Uma.objects.create(
            name="Maruzensky", game_id=100401, image="umas/100401.png",
            apt_front=8, apt_long=4, global_release_at=RELEASED_ON_GLOBAL,
        )
        Uma.objects.create(name="No Picture", game_id=100501)
        Uma.objects.create(name="(All)", image="umas/all.png")
        self.card = SupportCard.objects.create(
            name="Kitasan Black", game_id=30028, image="support_cards/30028.png",
            card_type="speed", global_release_at=RELEASED_ON_GLOBAL,
        )
        SupportCard.objects.create(name="Blank Card", game_id=30029)
        UmaSkill.objects.create(uma=self.uma, skill=self.on_global, source="unique", level=1)
        UmaSkill.objects.create(uma=self.uma, skill=self.jp_only, source="innate")
        SupportCardSkill.objects.create(support_card=self.card, skill=self.on_global, source="hint")
        SupportCardSkill.objects.create(support_card=self.card, skill=self.jp_only, source="event")

    def fetch(self):
        response = APIClient().get("/pvp-catalogue")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_trainees_only_but_favourites_keep_the_pictures(self):
        """A casual outfit and an NPC are pictures, not racers: out of every PvP
        picker, still on offer as a favourite (GET /umas)."""
        Uma.objects.create(name="Special Week (Casual)", game_id=901001, image="umas/901001.png")
        Uma.objects.create(name="Happy Meek (NPC)", game_id=200101, image="umas/200101.png")
        Uma.objects.create(name="Tazuna Hayakawa (NPC)", game_id=800101, image="umas/800101.png")
        self.assertEqual([uma["name"] for uma in self.fetch()["umas"]], ["Maruzensky"])
        favourites = {uma["name"] for uma in APIClient().get("/umas").json()}
        self.assertTrue({"Special Week (Casual)", "Happy Meek (NPC)", "Tazuna Hayakawa (NPC)"} <= favourites)

    def test_kind_comes_from_the_game_id(self):
        kinds = {game_id: uma_kind(game_id) for game_id in (None, 100401, 199999, 200101, 800101, 901001)}
        self.assertEqual(kinds, {
            None: UmaKind.TRAINEE, 100401: UmaKind.TRAINEE, 199999: UmaKind.TRAINEE,
            200101: UmaKind.NPC, 800101: UmaKind.NPC, 901001: UmaKind.CASUAL,
        })

    def test_shape(self):
        body = self.fetch()
        self.assertEqual([uma["name"] for uma in body["umas"]], ["Maruzensky"])
        uma = body["umas"][0]
        self.assertEqual(uma["character_id"], 1004)
        self.assertFalse(uma["is_variant"])
        self.assertEqual(uma["apt"]["front"], 8)
        self.assertEqual(uma["apt"]["long"], 4)
        self.assertIsNone(uma["apt"]["dirt"])
        self.assertTrue(uma["image"].endswith("umas/100401.png"))
        self.assertEqual([card["name"] for card in body["support_cards"]], ["Kitasan Black"])
        self.assertEqual(body["support_cards"][0]["card_type"], "speed")
        self.assertEqual(body["support_cards"][0]["group_members"], [])

    def test_a_title_is_the_shown_one(self):
        """UmaTL's title only while Global's (or an editor's) is blank: the Encyclopedia's
        search matches on it (notes/encyclopedia-jp-fills-plan.md, PR 3)."""
        Uma.objects.filter(pk=self.uma.pk).update(title="", translated_title="[UmaTL Title]")
        SupportCard.objects.filter(pk=self.card.pk).update(title="[Global Title]", translated_title="[Not Shown]")
        body = self.fetch()
        self.assertEqual(body["umas"][0]["title"], "[UmaTL Title]")
        self.assertEqual(body["support_cards"][0]["title"], "[Global Title]")
        self.assertNotIn("translated_title", body["support_cards"][0])

    def test_counts_every_skill_the_skills_page_lists(self):
        """The Encyclopedia's Skills tab shows its number before the list is
        opened (team board, 2026-11-17): JP-only skills included, as
        GET /skills lists them, though `skills` here is global's only."""
        body = self.fetch()
        self.assertEqual(body["skill_count"], Skill.objects.shown().count())
        self.assertGreater(body["skill_count"], len(body["skills"]))

    def test_every_characters_colours_ride_along_once(self):
        """One map for the whole catalogue (character_colours.py), looked up by character_id."""
        colours = self.fetch()["character_colours"]
        self.assertEqual(colours["1006"], ["#3A7AD2", "#ECE7E7"])  # Oguri Cap

    def test_a_card_sends_its_character_id(self):
        """The Encyclopedia's search finds a card by its character's 4-digit id, the
        same id an uma's outfit starts with (board "Add Searchable Aliases", 2026-11-17)."""
        SupportCard.objects.filter(pk=self.card.pk).update(character_id=1068)
        self.assertEqual(self.fetch()["support_cards"][0]["character_id"], 1068)

    def test_a_card_says_when_it_came_out(self):
        self.assertEqual(self.fetch()["support_cards"][0]["released_at"], "2025-07-01T00:00:00+00:00")

    def test_a_card_dated_ahead_is_not_out_and_shows_no_date(self):
        # The client's 2099 "not released here" mark, or a card shipped early.
        SupportCard.objects.filter(pk=self.card.pk).update(
            global_release_at=datetime.datetime(2099, 1, 1, tzinfo=datetime.timezone.utc)
        )
        pvp_catalogue_cache.invalidate()
        card = self.fetch()["support_cards"][0]
        self.assertEqual((card["released_at"], card["on_global"], card["skills"]), (None, False, []))

    def test_a_card_sends_its_borderless_art_or_null(self):
        # Never a fallback to `image`: the bordered picture has a frame of its
        # own, and the deck draws it unframed (models/support_card.py).
        self.assertIsNone(self.fetch()["support_cards"][0]["image_borderless"])
        SupportCard.objects.filter(pk=self.card.pk).update(
            image_borderless="support_cards_borderless/30028-Kitasan-Black-spd.webp"
        )
        pvp_catalogue_cache.invalidate()
        card = self.fetch()["support_cards"][0]
        self.assertTrue(card["image_borderless"].endswith("support_cards_borderless/30028-Kitasan-Black-spd.webp"))
        self.assertTrue(card["image"].endswith("support_cards/30028.png"))

    def test_a_placeholder_says_so(self):
        SupportCard.objects.create(
            name="SSR Speed", game_id=31000, image="support_cards/31000.png",
            card_type="speed", rarity=3, is_placeholder=True,
        )
        flags = {card["name"]: card["placeholder"] for card in self.fetch()["support_cards"]}
        self.assertEqual(flags, {"Kitasan Black": False, "SSR Speed": True})

    def test_the_placeholder_migration_ticks_only_exact_matches(self):
        migration = importlib.import_module("calculatorapi.migrations.0121_support_card_placeholder")
        exact = SupportCard.objects.create(name="SSR Speed", game_id=31000)
        renamed = SupportCard.objects.create(name="Any SSR Speed", game_id=32000)
        migration.tick_placeholders(django_apps, None)
        exact.refresh_from_db()
        renamed.refresh_from_db()
        self.assertTrue(exact.is_placeholder)
        self.assertFalse(renamed.is_placeholder)
        self.assertFalse(SupportCard.objects.get(name="Kitasan Black").is_placeholder)

    def test_a_group_card_carries_its_umas(self):
        SupportCard.objects.create(
            name="Team Sirius", game_id=30081, image="support_cards/30081.png",
            card_type="group", group_members=["Silence Suzuka", "Special Week"],
        )
        cards = {card["name"]: card for card in self.fetch()["support_cards"]}
        self.assertEqual(cards["Team Sirius"]["group_members"], ["Silence Suzuka", "Special Week"])

    def test_a_card_only_events_give_away_is_not_in_gacha(self):
        # Real ids in the committed file: Haru Urara's and Mejiro
        # McQueen's story cards, and the main story's Special Week.
        for game_id in (30019, 30022):
            SupportCard.objects.create(name=f"Card {game_id}", game_id=game_id, image="support_cards/x.png")
        Uma.objects.create(name="Special Week (Commander)", game_id=100103, image="umas/100103.png")
        body = self.fetch()
        cards = {card["game_id"]: card["in_gacha"] for card in body["support_cards"]}
        self.assertEqual((cards[30028], cards[30019]), (True, False))
        umas = {uma["game_id"]: uma["in_gacha"] for uma in body["umas"]}
        self.assertEqual((umas[100401], umas[100103]), (True, False))

    def test_on_global_is_the_imported_flag_not_having_links(self):
        # A JP card has skill links now (from the JP snapshot), and is still
        # not on global; its links never reach the builder.
        jp_only = SupportCard.objects.create(
            name="JP Card", game_id=30200, image="support_cards/30200.png",
        )
        SupportCardSkill.objects.create(support_card=jp_only, skill=self.on_global, source="hint")
        body = self.fetch()
        flags = {card["name"]: card["on_global"] for card in body["support_cards"]}
        self.assertEqual(flags, {"Kitasan Black": True, "JP Card": False})
        self.assertTrue(body["umas"][0]["on_global"])
        jp_card = next(card for card in body["support_cards"] if card["name"] == "JP Card")
        self.assertEqual(jp_card["skills"], [])

    def test_a_skill_says_whether_it_is_out_or_only_announced(self):
        """The course map's skill search offers only what is out on Global."""
        make_skill("Soon", 200051, availability="announced")
        self.assertEqual(
            {skill["name"]: skill["availability"] for skill in self.fetch()["skills"]},
            {"Groundwork": "global", "Soon": "announced"},
        )

    def test_skills_not_on_global_are_left_out_with_their_links(self):
        body = self.fetch()
        self.assertEqual([skill["name"] for skill in body["skills"]], ["Groundwork"])
        self.assertEqual(
            body["umas"][0]["skills"],
            [{"skill": self.on_global.id, "source": "unique", "level": 1}],
        )
        self.assertEqual(
            body["support_cards"][0]["skills"],
            [{"skill": self.on_global.id, "source": "hint"}],
        )

    def upcoming_card(self, **links):
        """A card not out on Global, with `links` {source: [skills]}."""
        card = SupportCard.objects.create(name="Later Card", game_id=30300, image="support_cards/30300.png")
        for source, skills in links.items():
            for skill in skills:
                SupportCardSkill.objects.create(support_card=card, skill=skill, source=source)
        return card

    def card_named(self, name):
        return next(card for card in self.fetch()["support_cards"] if card["name"] == name)

    def test_a_card_not_out_sends_its_golds_hints_first_each_once(self):
        # Made event-first, so neither the id order nor the source's spelling
        # ("event" sorts before "hint") puts the hint first by luck.
        by_event = make_skill("Clean Sweep", 200031, availability="jp", rarity=2, tier=2)
        by_hint = make_skill("Daring Strike", 200041, rarity=2, tier=2)
        self.upcoming_card(event=[by_event, by_hint], hint=[by_hint, self.on_global, self.jp_only])
        card = self.card_named("Later Card")
        self.assertEqual([gold["name"] for gold in card["gold_skills"]], ["Daring Strike", "Clean Sweep"])
        self.assertEqual(card["gold_skills"][1], {
            "id": by_event.id, "game_id": 200031, "name": "Clean Sweep", "image": None,
            "rarity": 2, "tier": 2, "version": "◎ gold", "is_evolved": False,
            "availability": "jp", "cost": None, "uses_translation": False,
        })
        # `skills` stays what it was: nothing for a card not out, Global's alone in the table.
        self.assertEqual(card["skills"], [])
        self.assertNotIn("Clean Sweep", [skill["name"] for skill in self.fetch()["skills"]])

    def test_a_card_not_out_with_no_gold_says_none(self):
        self.upcoming_card(hint=[self.on_global])
        self.assertEqual(self.card_named("Later Card")["gold_skills"], [])

    def test_a_global_card_sends_no_golds_and_no_skill_not_on_global(self):
        gold = make_skill("Clean Sweep", 200031, availability="jp", rarity=2, tier=2)
        SupportCardSkill.objects.create(support_card=self.card, skill=gold, source="event")
        card = self.card_named("Kitasan Black")
        self.assertNotIn("gold_skills", card)
        self.assertEqual(card["skills"], [{"skill": self.on_global.id, "source": "hint"}])

    def test_a_translated_gold_is_flagged_and_a_japanese_one_is_not(self):
        translated = make_skill("", 200031, availability="jp", rarity=2, tier=2)
        Skill.objects.filter(pk=translated.pk).update(translated_name="Clean Sweep", jp_name="一掃")
        japanese = make_skill("", 200041, availability="jp", rarity=2, tier=2)
        Skill.objects.filter(pk=japanese.pk).update(jp_name="当機立断")
        # No name in any language: never sent (Skill.objects.shown).
        nameless = make_skill("", 200051, availability="jp", rarity=2, tier=2)
        self.upcoming_card(hint=[translated, japanese, nameless])
        self.assertEqual(
            [(gold["name"], gold["uses_translation"]) for gold in self.card_named("Later Card")["gold_skills"]],
            [("Clean Sweep", True), ("当機立断", False)],
        )

    def test_every_card_says_what_kind_of_gold_it_gives(self):
        """The Encyclopedia's Gold skill filter: out on Global or not, each
        kind once, a gold not on Global yet included, a white never."""
        recovery = make_skill("Clean Sweep", 200031, availability="jp", rarity=2, tier=2)
        stamina = make_skill("Deep Breath", 200041, rarity=2, tier=2)
        second = make_skill("Second Wind", 200051, rarity=2, tier=2)
        Skill.objects.filter(pk__in=(recovery.pk, second.pk)).update(icon_id=20022)
        Skill.objects.filter(pk=stamina.pk).update(icon_id=10022)
        self.upcoming_card(hint=[recovery], event=[recovery, stamina, second])
        self.assertEqual(self.card_named("Later Card")["gold_types"], ["recovery", "stat_stamina"])
        self.assertEqual(self.card_named("Kitasan Black")["gold_types"], [])
        SupportCardSkill.objects.create(support_card=self.card, skill=recovery, source="event")
        self.assertEqual(self.card_named("Kitasan Black")["gold_types"], ["recovery"])

    def test_growth_names_only_the_stats_with_a_bonus(self):
        self.assertIsNone(self.fetch()["umas"][0]["growth"])
        for values, sent in (
            ({"speed": 20, "stamina": 0, "power": 0, "guts": 0, "wit": 10}, {"speed": 20, "wit": 10}),
            ({"speed": 0, "stamina": 0, "power": 0, "guts": 0, "wit": 0}, {}),
        ):
            for stat, value in values.items():
                setattr(self.uma, f"growth_{stat}", value)
            self.uma.save()
            self.assertEqual(self.fetch()["umas"][0]["growth"], sent)

    def test_the_golds_cost_the_same_queries_for_any_number_of_cards(self):
        gold = make_skill("Clean Sweep", 200031, availability="jp", rarity=2, tier=2)
        self.upcoming_card(hint=[gold])
        with CaptureQueriesContext(connection) as one:
            self.fetch()
        for number in range(3):
            card = SupportCard.objects.create(
                name=f"Card {number}", game_id=30400 + number, image="support_cards/x.png",
            )
            SupportCardSkill.objects.create(support_card=card, skill=gold, source="hint")
        with CaptureQueriesContext(connection) as four:
            self.fetch()
        self.assertEqual(len(one), len(four))

    def test_a_skill_carries_every_other_name_for_search(self):
        Skill.objects.filter(pk=self.on_global.pk).update(translated_name="Ground Work", jp_name="下準備")
        SkillAlias.objects.create(skill=self.on_global, name="Foundations")  # GameTora's, say
        SkillAlias.objects.create(skill=self.on_global, name="Groundwork")  # its shown name: left out
        [skill] = self.fetch()["skills"]
        self.assertEqual(skill["name"], "Groundwork")
        self.assertEqual(skill["other_names"], ["Ground Work", "Foundations", "下準備"])

    def test_a_second_fetch_is_served_from_the_cache(self):
        self.fetch()
        self.assertIsNotNone(pvp_catalogue_cache.read())
        with CaptureQueriesContext(connection) as queries:
            self.fetch()
        self.assertEqual(len(queries), 0)

    def test_a_catalogue_write_drops_it(self):
        for write in (
            lambda: self.on_global.save(update_fields=["name"]),
            lambda: self.uma.save(update_fields=["name"]),
            self.card.save,
            lambda: UmaSkill.objects.filter(source="innate").delete(),
            lambda: SkillAlias.objects.create(skill=self.on_global, name="Another Name"),
        ):
            self.fetch()
            write()
            self.assertIsNone(pvp_catalogue_cache.read())

    def test_a_plan_save_keeps_it(self):
        self.fetch()
        Plan.objects.create(user=make_user(), name="Main")
        self.assertIsNotNone(pvp_catalogue_cache.read())
