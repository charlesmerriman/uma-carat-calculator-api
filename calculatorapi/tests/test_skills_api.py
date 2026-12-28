"""GET /skills and GET /skills/<game_id>, and the skill fields a guide now sends."""

from unittest import mock

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from calculatorapi import skills_cache
from calculatorapi.models import (
    PatreonSupporter, PatreonTier, PvpGuide, PvpSkillRecommendation, Skill, SkillAlias,
    SkillEvolutionCondition, SupportCard, SupportCardSkill, Uma, UmaSkill,
)
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import RELEASED_ON_GLOBAL, make_user
from calculatorapi.tests.test_pvp_guides import make_champions_meeting, url

SPEED = [{"precondition": "", "condition": "phase_random==1", "duration": 30000,
          "cooldown": 5000000, "abilities": [{"type": 27, "value": 1500, "value_usage": 1,
                                              "target_type": 1, "target_value": 0}]}]


def make(game_id, **fields):
    values = {"name": f"Skill {game_id}", "description": "Does a thing.", "rarity": 1,
              "group_id": game_id // 10, "tier": 1, "icon_id": 10011}
    values.update(fields)
    return Skill.objects.create(game_id=game_id, **values)


def editor_client():
    """Staff: one of the early-access readers, and the guide editors."""
    client = APIClient()
    client.force_authenticate(make_user("editor", is_staff=True))
    return client


def early_access_readers():
    """{label: user} for the five kinds of reader the early-access rule tells
    apart: the Encyclopedia was gated by it until 2026-11-18, and a guide's
    JP-only skills still are. None is the guest."""
    tier = PatreonTier.objects.create(name="Junior Class", order=10)
    supporter = make_user("supporter")
    PatreonSupporter.objects.create(display_name="Patron", patreon_user_id="7", tier=tier,
                                    is_active=True, linked_user=supporter)
    granted = make_user("tester")
    granted.early_access = True
    granted.save(update_fields=["early_access"])
    return {"guest": None, "plain": make_user("plain"), "supporter": supporter,
            "staff": make_user("staff", is_staff=True), "granted": granted}


def client_for(user):
    client = APIClient()
    if user is not None:
        client.force_authenticate(user)
    return client


# The tables a page is built from. A cached hit reads none of them.
BUILD_TABLES = ("calculatorapi_skill", "calculatorapi_umaskill", "calculatorapi_supportcardskill",
                "calculatorapi_uma\"", "calculatorapi_supportcard\"")


def skill_queries(queries):
    """The captured queries that touched a table a page is built from."""
    return [query["sql"] for query in queries.captured_queries
            if any(table in query["sql"] for table in BUILD_TABLES)]


# One mark each for four of the queries SharedLookups runs, ones no skill's
# own part of a page matches: the owners, the racecourse names, and the
# outfits and cards out on Global.
SHARED_QUERY_MARKERS = (
    "IN ('unique', 'evolved')",
    "LIKE '%Racecourse%'",
    '"calculatorapi_uma"."global_release_at" <=',
    '"calculatorapi_supportcard"."global_release_at" <=',
)


def shared_queries_seen(queries):
    """Which of SHARED_QUERY_MARKERS the captured queries ran."""
    return {marker for marker in SHARED_QUERY_MARKERS
            if any(marker in query["sql"] for query in queries.captured_queries)}


class SkillsGateTests(CalculatorTestCase):
    """The Skills page is open to everyone (owner, 2026-11-18), and so is the
    whole skill card on a guide (owner, 2026-12-28). A guide's JP-only skills
    are not: early access only."""

    def test_everyone_reads_the_list_and_a_page(self):
        make(201351, name="Gourmand")
        for label, user in early_access_readers().items():
            client = client_for(user)
            for path in ("/skills", "/skills/201351"):
                self.assertEqual(client.get(path).status_code, 200, (label, path))

    def test_a_guide_shows_a_player_global_skills_only(self):
        cm = make_champions_meeting()
        guide = PvpGuide.objects.create(champions_meeting=cm, visibility="public",
                                        short_description="[[Fan Skill]] and [[Gourmand]]")
        fan = make(200999, name="", translated_name="Fan Skill", availability="jp")
        gourmand = make(201351, name="Gourmand")
        for skill in (fan, gourmand):
            PvpSkillRecommendation.objects.create(guide=guide, style="front", category="speed", skill=skill)
        body = APIClient().get(url("cm", cm.id)).json()
        self.assertEqual([row["skill"]["name"] for row in body["skill_recommendations"]], ["Gourmand"])
        self.assertEqual(set(body["skill_mentions"]), {"gourmand"})
        # Early access sees both: staff, and now supporters too.
        readers = early_access_readers()
        for label in ("staff", "supporter"):
            body = client_for(readers[label]).get(url("cm", cm.id)).json()
            self.assertEqual(len(body["skill_recommendations"]), 2, label)
            self.assertEqual(set(body["skill_mentions"]), {"fan skill", "gourmand"}, label)

    def test_a_guide_sends_every_reader_the_whole_skill_card(self):
        """The card's facts are the same for a guest as for early access, and
        say nothing the skill's own public page doesn't."""
        make(201350, name="Hungry", group_id=20135, cost=160)
        gourmand = make(201351, name="Gourmand", group_id=20135, rarity=2, tier=2, cost=180,
                        effects=SPEED, activate_lot=1)
        # An evolution only out in Japan: never one of the card's other versions.
        make(201359, name="", translated_name="Feast", rarity=6, group_id=201359,
             availability="jp", evolves_from=gourmand)
        week = Uma.objects.create(name="Special Week", game_id=100101, global_release_at=RELEASED_ON_GLOBAL)
        UmaSkill.objects.create(uma=week, skill=gourmand, source="awakening", level=3)
        card = SupportCard.objects.create(name="Kitasan Black", game_id=30028)
        SupportCardSkill.objects.create(support_card=card, skill=gourmand, source="hint")
        cm = make_champions_meeting()
        guide = PvpGuide.objects.create(champions_meeting=cm, visibility="public", short_description="[[Gourmand]]")
        PvpSkillRecommendation.objects.create(guide=guide, style="front", category="speed", skill=gourmand)

        sent = {}
        for label, user in early_access_readers().items():
            body = client_for(user).get(url("cm", cm.id)).json()
            sent[label] = body["skill_recommendations"][0]["skill"]
            self.assertEqual(body["skill_mentions"]["gourmand"], sent[label], label)
        for label, skill in sent.items():
            self.assertEqual(skill, sent["staff"], label)

        guest = sent["guest"]
        self.assertEqual((guest["game_id"], guest["cost"], guest["total_cost"]), (201351, 180, 340))
        self.assertEqual(guest["readable"]["slots"][0]["when"]["all"][0]["text"], "At a random moment mid-race")
        self.assertEqual([row["name"] for row in guest["sources"]["umas"]], ["Special Week"])
        self.assertEqual([row["name"] for row in guest["sources"]["cards"]], ["Kitasan Black"])
        self.assertEqual([row["name"] for row in guest["versions"]], ["Hungry"])
        page = APIClient().get("/skills/201351").json()
        for fact in ("type", "cost", "total_cost", "readable", "description", "uses_translation", "availability"):
            self.assertEqual(guest[fact], page[fact], fact)


class SkillListTests(CalculatorTestCase):
    def setUp(self):
        self.client = editor_client()
        self.gourmand = make(201351, name="Gourmand", rarity=2, tier=2, translated_name="Glutton",
                             jp_name="食いしん坊")
        self.announced = make(110681, name="Bring on the Banquet!", availability="announced")
        self.fan = make(200999, name="", description="", translated_name="Fan Skill",
                        translated_description="Fan text.", availability="jp")
        self.nameless = make(200998, name="", availability="jp", jp_name="名前だけ")
        SkillAlias.objects.create(skill=self.gourmand, name="Old Gourmand")

    def test_lists_every_skill_by_the_name_a_player_reads(self):
        rows = self.client.get("/skills").json()
        # A skill with no global or UmaTL name is listed by its Japanese one,
        # after the English names (owner and a teammate, 2026-11-12).
        self.assertEqual([row["name"] for row in rows],
                         ["Bring on the Banquet!", "Fan Skill", "Gourmand", "名前だけ"])
        fan = rows[1]
        self.assertEqual((fan["availability"], fan["uses_translation"]), ("jp", True))
        nameless = rows[3]
        self.assertEqual((nameless["game_id"], nameless["uses_translation"]), (self.nameless.game_id, False))
        self.assertEqual(nameless["other_names"], [])

    def test_each_row_carries_its_condition_and_effect_tags(self):
        make(200362, name="Straightaway Adept", effects=[
            {"precondition": "", "condition": "corner==0&distance_type==2", "abilities": [
                {"type": 27, "value": 1500, "target_type": 1, "target_value": 0}]}])
        rows = {row["name"]: row for row in self.client.get("/skills").json()}
        self.assertEqual(rows["Straightaway Adept"]["tags"], ["mile", "speed", "straight"])
        self.assertEqual(rows["Gourmand"]["tags"], [])

    def test_every_other_name_is_there_for_search(self):
        gourmand = next(row for row in self.client.get("/skills").json() if row["name"] == "Gourmand")
        self.assertEqual(gourmand["other_names"], ["Glutton", "Old Gourmand", "食いしん坊"])
        self.assertFalse(gourmand["uses_translation"])

    def test_cached_until_a_skill_changes(self):
        self.client.get("/skills")
        with CaptureQueriesContext(connection) as queries:
            self.client.get("/skills")
        self.assertEqual(skill_queries(queries), [])
        self.announced.name = "Renamed"
        self.announced.save()
        self.assertIn("Renamed", [row["name"] for row in self.client.get("/skills").json()])


class SkillDetailTests(CalculatorTestCase):
    def setUp(self):
        self.client = editor_client()
        self.gourmand = make(201351, name="Gourmand", rarity=2, tier=2)
        self.ruler = make(100101111, name="Gluttonous Ruler", rarity=6, group_id=10010111,
                          availability="announced", evolves_from=self.gourmand,
                          effects=SPEED, activate_lot=1)
        SkillEvolutionCondition.objects.create(
            skill=self.ruler, game_id=10010101, num=1, sub_num=1, timing_type=1, count_type=1,
            text="Attain at least 600 Stamina", translated_text="Reach 600 Stamina.", jp_text="条件",
        )
        SkillEvolutionCondition.objects.create(
            skill=self.ruler, game_id=10010102, num=2, sub_num=1, timing_type=1, count_type=1,
            jp_text="スキルを3個",
        )
        week = Uma.objects.create(name="Special Week", game_id=100101, global_release_at=RELEASED_ON_GLOBAL)
        jp_week = Uma.objects.create(name="Special Week (New)", game_id=100105)
        UmaSkill.objects.create(uma=jp_week, skill=self.gourmand, source="awakening", level=3)
        UmaSkill.objects.create(uma=week, skill=self.gourmand, source="awakening", level=3)
        UmaSkill.objects.create(uma=week, skill=self.ruler, source="evolved", level=3)
        card = SupportCard.objects.create(name="Kitasan Black", game_id=30028, global_release_at=RELEASED_ON_GLOBAL)
        SupportCardSkill.objects.create(support_card=card, skill=self.gourmand, source="hint")

    def test_one_skill_in_full(self):
        body = self.client.get(f"/skills/{self.ruler.game_id}").json()
        self.assertEqual((body["name"], body["version"], body["availability"]),
                         ("Gluttonous Ruler", "evolved", "announced"))
        self.assertEqual(body["readable"]["slots"][0]["when"]["all"][0]["text"],
                         "At a random moment mid-race")
        self.assertTrue(body["readable"]["wit_check"])
        # The game's own code for each slot, lined up with `readable` (the Detailed view).
        self.assertEqual(len(body["raw_conditions"]), len(body["readable"]["slots"]))
        self.assertEqual(body["raw_conditions"][0],
                         {"after": SPEED[0].get("precondition", ""), "when": SPEED[0]["condition"]})
        self.assertEqual(body["evolution"]["from"]["name"], "Gourmand")
        self.assertEqual(body["evolution"]["conditions"], [
            {"text": "Attain at least 600 Stamina", "uses_translation": False, "is_japanese": False},
            {"text": "スキルを3個", "uses_translation": False, "is_japanese": True},
        ])
        self.assertEqual([(row["name"], row["source"], row["level"]) for row in body["sources"]["umas"]],
                         [("Special Week", "evolved", 3)])

    def test_sources_put_what_is_on_global_first(self):
        body = self.client.get(f"/skills/{self.gourmand.game_id}").json()
        self.assertEqual([(row["name"], row["on_global"]) for row in body["sources"]["umas"]],
                         [("Special Week", True), ("Special Week (New)", False)])
        self.assertEqual([row["name"] for row in body["sources"]["cards"]], ["Kitasan Black"])
        self.assertEqual([row["name"] for row in body["evolution"]["into"]], ["Gluttonous Ruler"])

    def test_an_evolved_skills_gold_is_listed_once(self):
        """Its gold is "Evolves from", so not one of its other versions too
        (team board, 2026-11-17); and the gold's page names it under
        "Evolves into" only."""
        evolved = self.client.get(f"/skills/{self.ruler.game_id}").json()
        self.assertEqual(evolved["evolution"]["from"]["name"], "Gourmand")
        self.assertNotIn("Gourmand", [row["name"] for row in evolved["versions"]])
        gold = self.client.get(f"/skills/{self.gourmand.game_id}").json()
        self.assertNotIn("Gluttonous Ruler", [row["name"] for row in gold["versions"]])

    def test_a_double_circle_lists_its_single_circles_givers(self):
        """A hint for the ○ is a hint for the ◎ (team board, 2026-11-17):
        the ◎ lists the ○'s cards and umas, each marked with the ○'s name; a card
        that gives both is listed once, for the ◎."""
        single = make(200431, name="Mile Corners ○", group_id=20043, tier=1)
        double = make(200432, name="Mile Corners ◎", group_id=20043, tier=2)
        kitasan = SupportCard.objects.get(game_id=30028)
        both = SupportCard.objects.create(name="Fine Motion", game_id=30030)
        for giver in (kitasan, both):
            SupportCardSkill.objects.create(support_card=giver, skill=single, source="hint")
        SupportCardSkill.objects.create(support_card=both, skill=double, source="hint")
        week = Uma.objects.get(game_id=100101)
        UmaSkill.objects.create(uma=week, skill=single, source="awakening", level=2)
        body = self.client.get("/skills/200432").json()
        self.assertCountEqual([(row["name"], row["via"]) for row in body["sources"]["cards"]],
                              [("Fine Motion", None), ("Kitasan Black", "Mile Corners ○")])
        self.assertEqual([(row["name"], row["via"]) for row in body["sources"]["umas"]],
                         [("Special Week", "Mile Corners ○")])
        # The ○ keeps its own givers only.
        own = self.client.get("/skills/200431").json()
        self.assertEqual(sorted(row["name"] for row in own["sources"]["cards"]), ["Fine Motion", "Kitasan Black"])
        self.assertTrue(all(row["via"] is None for row in own["sources"]["cards"]))

    def test_an_inherited_copy_takes_no_givers_from_elsewhere(self):
        # A lone white at tier 2 (a unique's inherited copy) has no ○ to borrow from.
        make(900011, name="Shooting Star (inherited)", group_id=90001, tier=2)
        self.assertEqual(self.client.get("/skills/900011").json()["sources"], {"umas": [], "cards": []})

    def test_a_japanese_name_skill_has_a_page_and_an_unknown_one_is_a_404(self):
        make(200998, name="", availability="jp", jp_name="名前だけ")
        self.assertEqual(self.client.get("/skills/200998").json()["name"], "名前だけ")
        make(200997, name="", availability="jp")  # no name at all: still hidden
        self.assertEqual(self.client.get("/skills/200997").status_code, 404)
        self.assertEqual(self.client.get("/skills/1").status_code, 404)

    def test_a_page_is_cached_and_dropped_when_a_source_changes(self):
        self.client.get(f"/skills/{self.gourmand.game_id}")
        with CaptureQueriesContext(connection) as queries:
            self.client.get(f"/skills/{self.gourmand.game_id}")
        self.assertEqual(skill_queries(queries), [])
        SupportCard.objects.filter(name="Kitasan Black").first().delete()
        body = self.client.get(f"/skills/{self.gourmand.game_id}").json()
        self.assertEqual(body["sources"]["cards"], [])

    def test_a_second_page_reuses_what_every_page_shares(self):
        """The shared lookups (views/skills.SharedLookups) are built for the
        first page and read back for the next, so the queries that are the same
        for every skill run once, not once per page."""
        with CaptureQueriesContext(connection) as first:
            self.client.get(f"/skills/{self.gourmand.game_id}")
        with CaptureQueriesContext(connection) as second:
            body = self.client.get(f"/skills/{self.ruler.game_id}").json()
        self.assertEqual(shared_queries_seen(first), set(SHARED_QUERY_MARKERS))
        self.assertEqual(shared_queries_seen(second), set())
        # Built from the kept copy, the page reads the same as a fresh one.
        self.assertEqual(body["owners"], ["Special Week"])
        self.assertEqual(body["evolution"]["from"]["name"], "Gourmand")

    def test_an_edit_reaches_the_next_page_built(self):
        """The shared lookups sit under the pages' generation, so an edit drops
        them with the pages: a renamed outfit is the owner on the next one."""
        self.client.get(f"/skills/{self.gourmand.game_id}")
        week = Uma.objects.get(game_id=100101)
        week.name = "Special Week (Renamed)"
        week.save()
        body = self.client.get(f"/skills/{self.ruler.game_id}").json()
        self.assertEqual(body["owners"], ["Special Week (Renamed)"])

    def test_a_page_expires_with_the_lookups_it_was_built_from(self):
        """A page built 200 s after the shared lookups is kept for the 100 s
        they have left, not a full TTL. "Out on Global" reads the clock
        (global_release.py), so a page kept past them would let the tag lag a
        release by up to twice the TTL."""
        start = 1_900_000_000.0
        ttl = skills_cache.CACHE_TTL_SECONDS
        with mock.patch("time.time", return_value=start):
            self.client.get(f"/skills/{self.gourmand.game_id}")
        with mock.patch("time.time", return_value=start + 200):
            self.client.get(f"/skills/{self.ruler.game_id}")
        with mock.patch("time.time", return_value=start + ttl - 1):
            self.assertIsNotNone(skills_cache.read_detail(self.ruler.game_id))
        with mock.patch("time.time", return_value=start + ttl + 1):
            self.assertIsNone(skills_cache.read_detail(self.ruler.game_id))
            self.assertIsNone(skills_cache.read_shared())

    def test_a_skill_named_in_the_text_still_resolves_from_the_kept_lookups(self):
        """The text context's skill names are lazy (skill_text.LazySkillNames)
        and are kept before anything reads them: a page whose condition names
        another skill still finds the name when it is built from the copy."""
        make(202051, name="Professor of Curvature", rarity=2, tier=2, group_id=20205)
        named = [{**SPEED[0], "condition": "is_used_skill_id==202051"}]
        make(202061, name="Follows the Professor", group_id=20206, effects=named, activate_lot=1)
        self.client.get(f"/skills/{self.gourmand.game_id}")
        page = self.client.get("/skills/202061")
        self.assertContains(page, "After using Professor of Curvature")


class GuideSkillFieldsTests(CalculatorTestCase):
    """What a guide's skill chip now carries, for the hover card."""

    def test_a_jp_only_skill_reaches_the_guide_tagged_and_credited(self):
        cm = make_champions_meeting()
        guide = PvpGuide.objects.create(champions_meeting=cm, visibility="public")
        fan = make(200999, name="", description="", translated_name="Fan Skill",
                   translated_description="Fan text.", availability="jp", effects=SPEED)
        week = Uma.objects.create(name="Special Week (New)", game_id=100105)
        UmaSkill.objects.create(uma=week, skill=fan, source="unique", level=3)
        PvpSkillRecommendation.objects.create(guide=guide, style="front", category="speed", skill=fan)

        [row] = editor_client().get(url("cm", cm.id)).json()["skill_recommendations"]
        skill = row["skill"]
        self.assertEqual((skill["name"], skill["description"]), ("Fan Skill", "Fan text."))
        self.assertEqual((skill["availability"], skill["uses_translation"]), ("jp", True))
        self.assertEqual(skill["readable"]["slots"][0]["effects"][0]["text"], "Velocity +0.15")
        self.assertEqual(skill["sources"], {
            "umas": [{"id": week.id, "name": "Special Week (New)", "source": "unique", "level": 3, "on_global": False}],
            "uma_count": 1, "cards": [], "card_count": 0,
        })
        # A JP outfit's unique is named now that the site labels JP content.
        self.assertEqual(skill["unique_of"], "Special Week (New)")

    def test_an_inherited_copy_names_its_uniques_owner(self):
        # The team, board, 2026-11-19: the inherited version's card had no Umas row.
        cm = make_champions_meeting()
        guide = PvpGuide.objects.create(champions_meeting=cm, visibility="public")
        unique = make(100201, name="Angling and Scheming", rarity=5)
        copy = make(900201, name="Angling and Scheming", rarity=1)
        sky = Uma.objects.create(name="Seiun Sky", game_id=102001)
        UmaSkill.objects.create(uma=sky, skill=unique, source="unique", level=3)
        PvpSkillRecommendation.objects.create(guide=guide, style="front", category="acceleration", skill=copy)

        [row] = editor_client().get(url("cm", cm.id)).json()["skill_recommendations"]
        self.assertEqual(row["skill"]["sources"], {
            "umas": [{"id": sky.id, "name": "Seiun Sky", "source": "inherited", "level": None, "on_global": False}],
            "uma_count": 1, "cards": [], "card_count": 0,
        })


# The pages build image URLs from stored names. CI has no bucket configured, so
# the S3 storage raises there; plain file storage answers anywhere.
@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class SkillOwnersAndTypeTests(CalculatorTestCase):
    """Cost, type, owners and the unique / inherited pair (encyclopedia PR 3)."""

    def setUp(self):
        self.client = editor_client()
        spe = Uma.objects.create(name="Special Week", game_id=100101)
        unique = make(100011, name="Shooting Star", rarity=5, icon_id=0, cost=None)
        make(900011, name="Shooting Star", rarity=1, icon_id=20013, cost=200)
        self.gold = make(200011, name="Gold Skill", rarity=2, icon_id=20012, cost=180)
        evolved = make(100101111, name="Evolved Star", rarity=6, icon_id=20016, evolves_from=self.gold)
        make(200501, name="Passive", icon_id=10011, cost=70)
        make(200601, name="Odd", icon_id=99991)
        UmaSkill.objects.create(uma=spe, skill=unique, source="unique")
        UmaSkill.objects.create(uma=spe, skill=evolved, source="evolved", level=3)

    def rows(self):
        return {row["game_id"]: row for row in self.client.get("/skills").json()}

    def test_cost_and_type_from_the_icon_family(self):
        rows = self.rows()
        self.assertEqual((rows[200011]["cost"], rows[200011]["type"]), (180, "velocity"))
        self.assertEqual((rows[100011]["cost"], rows[100011]["type"]), (None, "unique"))
        # A green is typed by the stat its family raises (a teammate, 2026-11-12).
        self.assertEqual(rows[200501]["type"], "stat_speed")
        # A family nobody placed is "other", never a guess.
        self.assertEqual(rows[200601]["type"], "other")

    def test_a_page_adds_the_whites_under_it_to_the_cost(self):
        make(200012, name="White Skill", group_id=20002, cost=160)
        gold = make(200013, name="Gold Above", rarity=2, group_id=20002, tier=2, cost=170)
        body = self.client.get(f"/skills/{gold.game_id}").json()
        self.assertEqual((body["cost"], body["total_cost"]), (170, 330))
        self.assertIsNone(self.client.get("/skills/100011").json()["total_cost"])
        # The page alone carries it: a list row stays as small as it was.
        self.assertNotIn("total_cost", self.rows()[200013])

    def test_a_unique_and_its_copy_name_their_uma_and_each_other(self):
        rows = self.rows()
        self.assertEqual((rows[100011]["owners"], rows[100011]["pair"]), (["Special Week"], 900011))
        self.assertEqual((rows[900011]["owners"], rows[900011]["pair"]), (["Special Week"], 100011))
        self.assertEqual((rows[200011]["owners"], rows[200011]["pair"]), ([], None))
        self.assertEqual(self.client.get("/skills/900011").json()["pair"]["game_id"], 100011)

    def test_a_unique_shows_whose_it_is_and_wears_her_colours(self):
        """The redesign: her face on the list row, her colours on the skill's page."""
        spe = Uma.objects.get(game_id=100101)
        rows = self.rows()
        self.assertEqual([(uma["id"], uma["game_id"], uma["name"]) for uma in rows[100011]["owner_umas"]],
                         [(spe.id, 100101, "Special Week")])
        self.assertEqual(rows[900011]["owner_umas"], rows[100011]["owner_umas"])
        self.assertEqual(rows[200011]["owner_umas"], [])
        self.assertEqual(self.client.get("/skills/100011").json()["colours"], ["#EE6DCB", "#FFDEF9"])
        # A gold skill is nobody's, so its page keeps its own colour.
        gold = self.client.get("/skills/200011").json()
        self.assertIsNone(gold["colours"])
        self.assertEqual(gold["evolution"]["into"][0]["owner_umas"][0]["game_id"], 100101)

    def test_an_evolution_names_its_uma(self):
        detail = self.client.get("/skills/200011").json()
        self.assertEqual([(row["name"], row["owners"]) for row in detail["evolution"]["into"]],
                         [("Evolved Star", ["Special Week"])])

    def test_a_cards_rarity_and_type_for_hide_r(self):
        card = SupportCard.objects.create(name="Kitasan Black", game_id=10028, rarity=1, card_type="speed")
        SupportCardSkill.objects.create(support_card=card, skill=self.gold, source="hint")
        [row] = self.client.get("/skills/200011").json()["sources"]["cards"]
        self.assertEqual((row["rarity"], row["card_type"]), (1, "speed"))

    def test_a_card_carries_its_title_and_frameless_art(self):
        """The skill page frames each card itself (FramedCard), and a card's name
        is its character's, so the title is what tells two of her cards apart."""
        card = SupportCard.objects.create(
            name="Kitasan Black", title="[Fire at My Heels]", game_id=30028, rarity=3, card_type="speed",
            image_borderless="support_cards_borderless/30028.webp",
        )
        bare = SupportCard.objects.create(name="Tokai Teio", game_id=30111, rarity=3, card_type="wit")
        for row in (card, bare):
            SupportCardSkill.objects.create(support_card=row, skill=self.gold, source="hint")
        rows = {row["game_id"]: row for row in self.client.get("/skills/200011").json()["sources"]["cards"]}
        self.assertEqual(rows[30028]["title"], "[Fire at My Heels]")
        self.assertTrue(rows[30028]["image_borderless"].endswith("support_cards_borderless/30028.webp"))
        self.assertIsNone(rows[30111]["image_borderless"])


class InheritedMentionTests(CalculatorTestCase):
    """`[[Name (inherited)]]` names a unique's inherited copy (the team, 2026-11-20)."""

    def setUp(self):
        self.unique = make(100201, name="Angling and Scheming", rarity=5)
        self.copy = make(900201, name="Angling and Scheming", rarity=1)
        make(200331, name="Groundwork")

    def test_the_suffix_resolves_to_the_copy_and_the_bare_name_to_the_unique(self):
        found = Skill.objects.shown().resolve_names(
            ["Angling and Scheming", "Angling and Scheming (Inherited)", "Groundwork (inherited)"]
        )
        self.assertEqual(found["angling and scheming"], self.unique)
        self.assertEqual(found["angling and scheming (inherited)"], self.copy)
        # A skill with no inherited copy has no such name.
        self.assertNotIn("groundwork (inherited)", found)

    def test_the_save_check_knows_the_suffixed_name(self):
        known = Skill.objects.shown().all_names()
        self.assertIn("angling and scheming (inherited)", known)
        self.assertNotIn("groundwork (inherited)", known)

    def test_a_guide_links_the_mention_as_written(self):
        cm = make_champions_meeting()
        PvpGuide.objects.create(
            champions_meeting=cm, visibility="public", meta_analysis="Take [[Angling and Scheming (inherited)]].",
        )
        mentions = editor_client().get(url("cm", cm.id)).json()["skill_mentions"]
        self.assertEqual(mentions["angling and scheming (inherited)"]["id"], self.copy.id)
