"""Skills: the imported table, its versions, and the icon linking."""

import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.db import IntegrityError
from django.test import override_settings
from django.urls import reverse

from calculatorapi.management.commands.import_game_data import takes_ahead
from calculatorapi import game_data_versions
from calculatorapi.models import (
    CustomUser, GameDataStatus, GameDataVersion, Skill, SupportCard, SupportCardSkill, Uma, UmaSkill,
)
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES

SNAPSHOT_DIR = Path(__file__).resolve().parents[2] / "scripts" / "data" / "master_snapshot"


def snapshot_skill(skill_id=200012, name="Right-Handed ○", **overrides):
    """One skill as extract_master_snapshot.py writes it: white Right-Handed by default."""
    skill = {
        "id": skill_id, "name": name,
        "description": "Moderately increase performance on right-handed tracks.",
        "rarity": 1, "group_id": 20001, "group_rate": 1,
        "icon_id": 10011, "skill_category": 0, "cost": 90,
        "precondition_1": "", "condition_1": "rotation==1",
        "precondition_2": "", "condition_2": "",
    }
    skill.update(overrides)
    return skill


# One argument per snapshot file, so the count is the file count.
def write_snapshot(  # pylint: disable=too-many-arguments
    directory, skills, card_skills=(), hints=(), *, events=None, ahead=None,
):
    directory = Path(directory)
    (directory / "skills.json").write_text(json.dumps(list(skills)), encoding="utf-8")
    (directory / "cards.json").write_text("[]", encoding="utf-8")
    (directory / "card_skills.json").write_text(json.dumps(list(card_skills)), encoding="utf-8")
    (directory / "support_cards.json").write_text("[]", encoding="utf-8")
    (directory / "support_hints.json").write_text(json.dumps(list(hints)), encoding="utf-8")
    if events is not None:
        (directory / "support_events.json").write_text(json.dumps(list(events)), encoding="utf-8")
    if ahead is not None:
        (directory / "skill_text_ahead.json").write_text(json.dumps(list(ahead)), encoding="utf-8")
    return directory


def ahead_skill(skill_id, name, description="Increase velocity when it counts."):
    """One skill as skill_text_ahead.json carries it: announced, text only."""
    return {"id": skill_id, "name": name, "description": description}


def import_game_data(directory, *flags):
    out = StringIO()
    call_command("import_game_data", "--no-input", "--snapshot", str(directory), *flags, stdout=out)
    return out.getvalue()


class SkillImportTests(CalculatorTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)

    def test_creates_skills_that_do_not_exist(self):
        write_snapshot(self.tmp.name, [
            snapshot_skill(), snapshot_skill(200011, "Right-Handed ◎", group_rate=2, cost=110),
        ])

        out = import_game_data(self.tmp.name)

        self.assertEqual(Skill.objects.count(), 2)
        white = Skill.objects.get(game_id=200012)
        self.assertEqual(white.name, "Right-Handed ○")
        self.assertEqual(white.rarity, 1)
        self.assertEqual(white.tier, 1)
        self.assertEqual(white.group_id, 20001)
        self.assertEqual(white.icon_id, 10011)
        self.assertEqual(white.cost, 90)
        self.assertEqual(white.condition, "rotation==1")
        self.assertIn("creating 2", out)

    def test_updates_the_game_columns_and_keeps_the_editor_ones(self):
        skill = Skill.objects.create(
            game_id=200012, name="Old Name", rarity=1, group_id=20001, tier=1,
            icon_id=10011, image="skills/hand-picked.png", admin_comments="keep",
        )
        write_snapshot(self.tmp.name, [snapshot_skill()])

        import_game_data(self.tmp.name)

        skill.refresh_from_db()
        self.assertEqual(skill.name, "Right-Handed ○")
        self.assertEqual(skill.cost, 90)
        self.assertEqual(skill.image.name, "skills/hand-picked.png")
        self.assertEqual(skill.admin_comments, "keep")

    def test_unique_skill_has_no_cost(self):
        write_snapshot(self.tmp.name, [
            snapshot_skill(100011, "Shooting Star", rarity=5, group_id=10001, cost=None),
        ])

        import_game_data(self.tmp.name)

        self.assertIsNone(Skill.objects.get().cost)

    def test_detailed_description_comes_only_from_the_gametora_file(self):
        write_snapshot(self.tmp.name, [snapshot_skill()])
        gametora = Path(self.tmp.name) / "gametora.json"
        gametora.write_text(json.dumps([
            {"id": "200012", "desc_en": "Speed +0.2 m/s on right-handed tracks."},
            {"id": 999, "desc_en": "not in the snapshot; ignored"},
        ]), encoding="utf-8")

        import_game_data(self.tmp.name)
        self.assertEqual(Skill.objects.get().description_detailed, "")

        import_game_data(self.tmp.name, "--gametora", str(gametora))
        self.assertEqual(
            Skill.objects.get().description_detailed, "Speed +0.2 m/s on right-handed tracks.",
        )

    def test_dry_run_creates_nothing(self):
        write_snapshot(self.tmp.name, [snapshot_skill()])

        out = import_game_data(self.tmp.name, "--dry-run")

        self.assertEqual(Skill.objects.count(), 0)
        self.assertIn("would create 1", out)

    def test_second_run_is_current(self):
        write_snapshot(self.tmp.name, [snapshot_skill()])
        import_game_data(self.tmp.name)

        out = import_game_data(self.tmp.name)

        self.assertIn("already current 1", out)
        self.assertEqual(Skill.objects.count(), 1)

    def test_the_committed_snapshot_imports_every_skill(self):
        # The real files: 718+ defined skills plus the announced ones, every
        # one with a name, and the two halves of every ★1/★2 unique both
        # present (Twin Turbo's announced pair included). Global alone: the
        # JP snapshot's own test is below.
        import_game_data(SNAPSHOT_DIR, "--global-only")

        self.assertGreaterEqual(Skill.objects.count(), 718)
        self.assertFalse(Skill.objects.filter(name="").exists())
        self.assertEqual(Skill.objects.filter(rarity=3).count(), Skill.objects.filter(rarity=4).count())
        defined = Skill.objects.exclude(icon_id__isnull=True)
        # Pinned to the committed snapshot: 63 until the December 2026 Global update (10008810).
        self.assertEqual(defined.values("icon_id").distinct().count(), 81)
        announced = Skill.objects.filter(icon_id__isnull=True)
        # Every text-ahead skill the import takes, counted off the file itself:
        # each refresh moves some to defined (105 on 2026-10-16, 98 on 10-23).
        ahead = json.loads((SNAPSHOT_DIR / "skill_text_ahead.json").read_text(encoding="utf-8"))
        self.assertEqual(announced.count(), sum(1 for skill in ahead if takes_ahead(skill)))
        self.assertGreater(announced.count(), 0)
        self.assertEqual(announced.on_global().count(), announced.count())
        self.assertFalse(announced.filter(game_id__gte=1_000_000).exists())


class SkillTextAheadImportTests(CalculatorTestCase):
    """Skills the client has announced (text only) become rows a guide can name."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        self.defined = [snapshot_skill()]
        self.ahead = [
            ahead_skill(10661, "Engines LIT!"),             # ★1/★2 starting unique
            ahead_skill(100661, "Turbo BLAST!"),            # its ★3 unique
            ahead_skill(110681, "Bring on the Banquet!"),   # an outfit's unique
            ahead_skill(900661, "Turbo BLAST!"),            # the inherited copy
            ahead_skill(202491, "Razor-Sharp Steps"),       # gold: its ...2 sibling exists
            ahead_skill(202492, "Sharp Steps"),             # white
            ahead_skill(202512, "Downhill Turner ◎"),       # the mark decides
            ahead_skill(202513, "Downhill Turner ×"),
            ahead_skill(100902111, "Rough Queen"),          # evolved: skipped
            ahead_skill(1300011, "Energetic Hero"),         # event bonus: skipped
            ahead_skill(202999, "No Text Yet", description=" "),  # no description: skipped
        ]

    def _structure(self, game_id):
        skill = Skill.objects.get(game_id=game_id)
        return (skill.rarity, skill.group_id, skill.tier)

    def test_creates_announced_skills_with_a_guessed_structure(self):
        write_snapshot(self.tmp.name, self.defined, ahead=self.ahead)

        out = import_game_data(self.tmp.name)

        self.assertCountEqual(
            Skill.objects.filter(icon_id__isnull=True).values_list("game_id", flat=True),
            [10661, 100661, 110681, 900661, 202491, 202492, 202512, 202513],
        )
        self.assertEqual(self._structure(10661), (3, 1066, 1))
        self.assertEqual(self._structure(100661), (4, 10066, 1))
        self.assertEqual(self._structure(110681), (5, 11068, 1))
        self.assertEqual(self._structure(900661), (1, 90066, 2))
        self.assertEqual(self._structure(202491), (2, 20249, 2))
        self.assertEqual(self._structure(202492), (1, 20249, 1))
        self.assertEqual(self._structure(202512), (1, 20251, 2))
        self.assertEqual(self._structure(202513), (1, 20251, -1))
        announced = Skill.objects.get(game_id=110681)
        self.assertEqual(announced.name, "Bring on the Banquet!")
        self.assertIsNone(announced.cost)
        # The point of it all: a guide may pick it already.
        self.assertTrue(announced.is_on_global)
        self.assertEqual(announced.availability, "announced")
        self.assertEqual(Skill.objects.get(game_id=200012).availability, "global")
        self.assertIn("creating 9", out)
        self.assertIn("8 of them are text the client shipped ahead of release", out)

    def test_an_editors_correction_sticks_until_the_game_defines_it(self):
        write_snapshot(self.tmp.name, self.defined, ahead=[ahead_skill(202492, "Sharp Steps")])
        import_game_data(self.tmp.name)
        Skill.objects.filter(game_id=202492).update(rarity=2, tier=2)

        # Still announced; the client revised the text.
        write_snapshot(self.tmp.name, self.defined, ahead=[
            ahead_skill(202492, "Sharp Steps", description="Revised text."),
        ])
        import_game_data(self.tmp.name)
        skill = Skill.objects.get(game_id=202492)
        self.assertEqual((skill.rarity, skill.tier), (2, 2))
        self.assertEqual(skill.description, "Revised text.")

        # Released: the game's own values replace every guess.
        write_snapshot(self.tmp.name, self.defined + [snapshot_skill(
            202492, "Sharp Steps", rarity=1, group_id=20249, group_rate=1, icon_id=20011, cost=120,
        )], ahead=[])
        import_game_data(self.tmp.name)
        skill.refresh_from_db()
        self.assertEqual((skill.rarity, skill.tier, skill.icon_id, skill.cost), (1, 1, 20011, 120))
        self.assertEqual(Skill.objects.filter(game_id=202492).count(), 1)
        # And it is on global now, not merely announced.
        self.assertEqual(skill.availability, "global")

    def test_effects_are_stored_verbatim(self):
        effects = [{"duration": 24000, "duration_usage": 1, "cooldown": 5000000,
                    "abilities": [{"type": 27, "value": 3500, "target_type": 1}]}]
        write_snapshot(self.tmp.name, [snapshot_skill(effects=effects)])
        import_game_data(self.tmp.name)
        # Each slot also carries its own (pre)condition, the game's strings.
        self.assertEqual(
            Skill.objects.get(game_id=200012).effects,
            [{"precondition": "", "condition": "rotation==1", **effects[0]}],
        )

    def test_a_third_slot_keeps_its_own_condition(self):
        # JP's 100751 (2026-12-01) is the first skill with three slots. The
        # snapshot writes condition_3 only on such a skill, and each stored
        # slot carries the condition at its own position.
        slot = {"duration": 30000, "duration_usage": 1, "cooldown": 5000000, "abilities": []}
        write_snapshot(self.tmp.name, [snapshot_skill(
            condition_2="is_activate_other_skill_detail==1&phase==2",
            precondition_3="", condition_3="is_activate_other_skill_detail==2&phase==3",
            effects=[slot, slot, slot],
        )])
        import_game_data(self.tmp.name)
        self.assertEqual(
            [stored["condition"] for stored in Skill.objects.get(game_id=200012).effects],
            ["rotation==1", "is_activate_other_skill_detail==1&phase==2",
             "is_activate_other_skill_detail==2&phase==3"],
        )

    def test_only_one_outfit_holds_an_evolved_skill(self):
        evolved = Skill.objects.create(game_id=100101111, name="", rarity=6, group_id=10010111,
                                       tier=1, availability="jp")
        UmaSkill.objects.create(uma=Uma.objects.create(name="Special Week", game_id=100101),
                                skill=evolved, source="evolved", level=3)
        with self.assertRaises(IntegrityError):
            UmaSkill.objects.create(uma=Uma.objects.create(name="Other", game_id=100102),
                                    skill=evolved, source="evolved", level=3)

    def test_a_snapshot_without_the_file_imports_as_before(self):
        write_snapshot(self.tmp.name, self.defined)

        import_game_data(self.tmp.name)

        self.assertEqual(Skill.objects.count(), 1)


class SkillVersionsTests(CalculatorTestCase):
    """The white / gold / × grouping the admin reads back."""

    def setUp(self):
        self.white = Skill.objects.create(
            game_id=200012, name="Right-Handed ○", rarity=1, group_id=20001, tier=1, icon_id=10011,
        )
        self.gold = Skill.objects.create(
            game_id=200011, name="Right-Handed ◎", rarity=1, group_id=20001, tier=2, icon_id=10011,
        )
        self.penalty = Skill.objects.create(
            game_id=200013, name="Right-Handed ×", rarity=1, group_id=20001, tier=-1, icon_id=10014,
        )
        Skill.objects.create(
            game_id=200022, name="Left-Handed ○", rarity=1, group_id=20002, tier=1, icon_id=10011,
        )

    def test_siblings_are_the_same_group_best_tier_first(self):
        self.assertEqual(
            list(self.white.siblings().values_list("game_id", flat=True)), [200011, 200013],
        )

    def test_evolution_link_is_optional_and_self_referencing(self):
        evolved = Skill.objects.create(
            game_id=200011001, name="Right-Handed ◎ (evolved)", rarity=6,
            group_id=20001, tier=2, icon_id=10011, evolves_from=self.gold,
        )
        self.assertEqual(list(self.gold.evolutions.all()), [evolved])
        self.gold.delete()
        evolved.refresh_from_db()
        self.assertIsNone(evolved.evolves_from)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class LinkSkillImagesTests(CalculatorTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        self.override = override_settings(MEDIA_ROOT=self.tmp.name)
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.with_icon = Skill.objects.create(
            game_id=200012, name="Right-Handed ○", rarity=1, group_id=20001, tier=1, icon_id=10011,
        )
        self.same_icon = Skill.objects.create(
            game_id=200022, name="Left-Handed ○", rarity=1, group_id=20002, tier=1, icon_id=10011,
        )
        self.without_icon = Skill.objects.create(
            game_id=200013, name="Right-Handed ×", rarity=1, group_id=20001, tier=-1, icon_id=10014,
        )
        default_storage.save("skills/10011.png", ContentFile(b"png"))

    def _run(self, *flags):
        out = StringIO()
        call_command("link_skill_images", *flags, stdout=out)
        return out.getvalue()

    def test_links_every_skill_whose_icon_file_exists(self):
        out = self._run()

        self.with_icon.refresh_from_db()
        self.same_icon.refresh_from_db()
        self.without_icon.refresh_from_db()
        self.assertEqual(self.with_icon.image.name, "skills/10011.png")
        self.assertEqual(self.same_icon.image.name, "skills/10011.png")
        self.assertFalse(self.without_icon.image)
        self.assertIn("skills/10014.png", out)

    def test_an_announced_skill_is_neither_linked_nor_reported(self):
        # No icon until the game defines it; that is not a missing file.
        announced = Skill.objects.create(
            game_id=110681, name="Bring on the Banquet!", description="Increase velocity...",
            rarity=5, group_id=11068, tier=1,
        )

        out = self._run()

        announced.refresh_from_db()
        self.assertFalse(announced.image)
        self.assertNotIn("None", out)

    def test_leaves_a_hand_picked_image_alone(self):
        self.with_icon.image = "skills/custom.png"
        self.with_icon.save()

        self._run()

        self.with_icon.refresh_from_db()
        self.assertEqual(self.with_icon.image.name, "skills/custom.png")

    def test_dry_run_writes_nothing(self):
        out = self._run("--dry-run")

        self.with_icon.refresh_from_db()
        self.assertFalse(self.with_icon.image)
        self.assertIn("Would link 2", out)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class SkillAdminTests(CalculatorTestCase):

    def setUp(self):
        self.client.force_login(CustomUser.objects.create_superuser(username="boss", password="x"))
        self.white = Skill.objects.create(
            game_id=200012, name="Right-Handed ○", rarity=1, group_id=20001, tier=1, icon_id=10011,
        )
        Skill.objects.create(
            game_id=200011, name="Right-Handed ◎", rarity=1, group_id=20001, tier=2, icon_id=10011,
        )
        Skill.objects.create(
            game_id=200014, name="Right-Handed Demon", rarity=2, group_id=20001, tier=3,
            icon_id=10012,
        )

    def test_change_page_lists_the_other_versions(self):
        res = self.client.get(reverse("admin:calculatorapi_skill_change", args=[self.white.pk]))

        self.assertEqual(res.status_code, 200)
        # The ◎ is a second white; the gold sits above it at tier 3.
        self.assertContains(res, "◎ white Right-Handed ◎ (200011)")
        self.assertContains(res, "◎ gold Right-Handed Demon (200014)")

    def test_search_by_group_id_finds_the_family(self):
        res = self.client.get(reverse("admin:calculatorapi_skill_changelist"), {"q": "20001"})

        self.assertContains(res, "Right-Handed ○")
        self.assertContains(res, "Right-Handed ◎")


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class SkillOnGlobalTests(CalculatorTestCase):
    """
    Who may be shown a skill: the stored `availability`, set by the import.
    Released and announced skills, but never a JP-only one, and an announced
    evolved skill not yet.
    """

    def setUp(self):
        # A group each: the admin's "Versions" column prints a skill's siblings,
        # which would put the released id on the unreleased skill's row.
        def make(game_id, availability, **fields):
            # The game id as the group: unique per row, unlike game_id // 10.
            values = {"name": f"Skill {game_id}", "description": "Does a thing.",
                      "rarity": 1, "tier": 1, "icon_id": 10011, "group_id": game_id}
            values.update(fields)
            return Skill.objects.create(game_id=game_id, availability=availability, **values)

        self.released = make(200012, "global", name="Right-Handed ○")
        self.announced = make(200992, "announced", icon_id=None)
        self.unreleased = make(200993, "jp", name="", description="")
        self.evolved = make(100101111, "global", rarity=6)
        self.announced_evolved = make(100101211, "announced", rarity=6, icon_id=None)

    def test_the_property_and_the_queryset_agree(self):
        shown = [self.released, self.announced, self.evolved]
        hidden = [self.unreleased, self.announced_evolved]
        for skill in shown:
            self.assertTrue(skill.is_on_global, skill)
        for skill in hidden:
            self.assertFalse(skill.is_on_global, skill)
        self.assertCountEqual(Skill.objects.on_global(), shown)
        self.assertCountEqual(Skill.objects.not_on_global(), hidden)

    def test_text_alone_no_longer_puts_a_skill_on_global(self):
        # A JP-only row can carry English (a translation, or a name an editor
        # filled in early). Only the import moves `availability`.
        self.unreleased.name = "Slightly Faster"
        self.unreleased.description = "Slightly increases..."
        self.unreleased.save()

        self.assertNotIn(self.unreleased, Skill.objects.on_global())

    def test_the_shown_name_is_global_first(self):
        skill = Skill(name="", translated_name="Fan Name", jp_name="日本語",
                      description="", translated_description="Fan text.", game_id=1)
        self.assertEqual((skill.shown_name, skill.shown_description), ("Fan Name", "Fan text."))
        self.assertEqual(skill.admin_label, "Fan Name")
        skill.name = "Official Name"
        self.assertEqual(skill.shown_name, "Official Name")
        # Each field on its own: global's name beside the translated description.
        self.assertEqual(skill.shown_description, "Fan text.")
        # No global or UmaTL name: shown in Japanese, never hidden (2026-11-12).
        untranslated = Skill(name="", translated_name="", jp_name="日本語", game_id=2)
        self.assertEqual((untranslated.shown_name, untranslated.admin_label), ("日本語", "日本語"))
        self.assertTrue(untranslated.is_shown)
        self.assertFalse(Skill(name="", game_id=3).is_shown)

    def test_admin_filter_lists_the_unreleased(self):
        self.client.force_login(CustomUser.objects.create_superuser(username="boss", password="x"))
        url = reverse("admin:calculatorapi_skill_changelist")

        not_yet = self.client.get(url, {"on_global": "no"})
        released = self.client.get(url, {"on_global": "yes"})

        self.assertContains(not_yet, "200993")
        self.assertNotContains(not_yet, "200012")
        self.assertContains(released, "200012")
        self.assertNotContains(released, "200993")
        # Listed by its Japanese-less fallback label, still reachable.
        self.assertContains(not_yet, "skill 200993")


class UmaSkillImportTests(CalculatorTestCase):
    """The junction rows: which outfit carries which skill, and how."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        self.ryan = Uma.objects.create(name="Mejiro Ryan", game_id=102701)
        self.skills = [
            snapshot_skill(10271, "Feel the Burn!", rarity=3, group_id=1027, cost=None),
            snapshot_skill(100271, "Let's Pump Some Iron!", rarity=4, group_id=10027, cost=None),
            snapshot_skill(200232, "Innate One"),
            snapshot_skill(200472, "Awakened One"),
        ]
        self.links = [
            {"card_id": 102701, "skill_id": 10271, "source": "unique", "level": 1},
            {"card_id": 102701, "skill_id": 100271, "source": "unique", "level": 3},
            {"card_id": 102701, "skill_id": 200232, "source": "innate", "level": None},
            {"card_id": 102701, "skill_id": 200472, "source": "awakening", "level": 2},
        ]

    def test_links_unique_innate_and_awakening_in_one_run(self):
        # Skills and their links land in the same run: the links resolve
        # against skills created moments earlier in the same transaction.
        write_snapshot(self.tmp.name, self.skills, self.links)

        out = import_game_data(self.tmp.name)

        rows = list(self.ryan.skills.values_list("skill__game_id", "source", "level"))
        self.assertEqual(sorted(rows), [
            (10271, "unique", 1), (100271, "unique", 3),
            (200232, "innate", None), (200472, "awakening", 2),
        ])
        self.assertIn("uma skills: adding 4", out)

    def test_skips_an_outfit_we_do_not_have(self):
        write_snapshot(self.tmp.name, self.skills, [
            {"card_id": 100101, "skill_id": 200232, "source": "innate", "level": None},
        ])

        import_game_data(self.tmp.name)

        self.assertEqual(UmaSkill.objects.count(), 0)

    def test_skips_an_outfit_whose_id_failed_the_name_check(self):
        self.ryan.name = "Special Week"
        self.ryan.save()
        cards = [{
            "id": 102701, "chara_id": 1027, "chara_name": "Mejiro Ryan",
            "name": "[Down the Line] Mejiro Ryan", "title": "[Down the Line]",
            "default_rarity": 1, "running_style": "late",
            "growth": {"speed": 0, "stamina": 0, "power": 20, "guts": 0, "wit": 10},
            "stars": [],
        }]
        write_snapshot(self.tmp.name, self.skills, self.links)
        (Path(self.tmp.name) / "cards.json").write_text(json.dumps(cards), encoding="utf-8")

        out = import_game_data(self.tmp.name)

        self.assertEqual(UmaSkill.objects.count(), 0)
        self.assertIn("name mismatch 1", out)

    def test_never_deletes_a_hand_added_row(self):
        write_snapshot(self.tmp.name, self.skills, self.links)
        import_game_data(self.tmp.name)
        extra = Skill.objects.create(
            game_id=999999, name="Editor's pick", rarity=1, group_id=99999, tier=1, icon_id=10011,
        )
        UmaSkill.objects.create(uma=self.ryan, skill=extra, source="innate", notes="by hand")

        out = import_game_data(self.tmp.name)

        self.assertEqual(self.ryan.skills.count(), 5)
        self.assertIn("already current 4", out)

    def test_level_change_is_applied(self):
        write_snapshot(self.tmp.name, self.skills, self.links)
        import_game_data(self.tmp.name)
        self.links[3]["level"] = 5
        write_snapshot(self.tmp.name, self.skills, self.links)

        out = import_game_data(self.tmp.name)

        self.assertEqual(self.ryan.skills.get(source="awakening").level, 5)
        self.assertIn("updating 1", out)

    def test_dry_run_adds_nothing(self):
        write_snapshot(self.tmp.name, self.skills, self.links)

        out = import_game_data(self.tmp.name, "--dry-run")

        self.assertEqual(UmaSkill.objects.count(), 0)
        self.assertIn("would add 4", out)

    def test_the_committed_snapshot_links_every_outfit(self):
        cards = json.loads((SNAPSHOT_DIR / "cards.json").read_text(encoding="utf-8"))
        Uma.objects.bulk_create([
            Uma(name=card["chara_name"], game_id=card["id"])
            for card in cards if card["id"] != self.ryan.game_id
        ])

        import_game_data(SNAPSHOT_DIR, "--global-only")

        # Expected counts come from the snapshot itself, never a literal: the
        # file grows with every game update, and a pinned number fails the
        # refresh PR for no reason.
        rows = json.loads((SNAPSHOT_DIR / "card_skills.json").read_text(encoding="utf-8"))
        uniques = [row for row in rows if row["source"] == "unique"]
        self.assertEqual(UmaSkill.objects.count(), len(rows))
        self.assertEqual(UmaSkill.objects.filter(source="unique").count(), len(uniques))
        # A ★1/★2 outfit carries two uniques (the weaker one until ★3); every
        # other outfit exactly one.
        two_uniques = [
            uma for uma in Uma.objects.all() if uma.skills.filter(source="unique").count() == 2
        ]
        below_three_star = [card for card in cards if card["default_rarity"] < 3]
        self.assertEqual(len(two_uniques), len(below_three_star))
        self.assertFalse(Uma.objects.filter(skills__isnull=True).exists())


class SupportCardSkillImportTests(CalculatorTestCase):
    """Hints from the game's data, events from gametora's file, on one inline."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        self.card = SupportCard.objects.create(name="Oguri Cap", game_id=30024)
        self.skills = [snapshot_skill(200222, "Hinted"), snapshot_skill(200562, "From an event")]
        self.hints = [
            {"support_card_id": 30024, "skill_id": 200222, "hint_group": 1},
            # The same skill in a second hint group must not become two rows.
            {"support_card_id": 30024, "skill_id": 200222, "hint_group": 4},
        ]
        self.events = [{"support_card_id": 30024, "skill_id": 200562}]

    def test_hints_and_events_land_with_their_source(self):
        write_snapshot(self.tmp.name, self.skills, hints=self.hints, events=self.events)

        out = import_game_data(self.tmp.name)

        rows = sorted(self.card.skills.values_list("skill__game_id", "source"))
        self.assertEqual(rows, [(200222, "hint"), (200562, "event")])
        self.assertIn("support card skills: adding 2", out)

    def test_events_file_is_optional(self):
        write_snapshot(self.tmp.name, self.skills, hints=self.hints)

        import_game_data(self.tmp.name)

        self.assertEqual(list(self.card.skills.values_list("source", flat=True)), ["hint"])

    def test_skips_a_card_we_do_not_have(self):
        write_snapshot(self.tmp.name, self.skills, hints=[
            {"support_card_id": 30025, "skill_id": 200222, "hint_group": 1},
        ])

        import_game_data(self.tmp.name)

        self.assertEqual(SupportCardSkill.objects.count(), 0)

    def test_never_deletes_and_is_idempotent(self):
        write_snapshot(self.tmp.name, self.skills, hints=self.hints, events=self.events)
        import_game_data(self.tmp.name)
        extra = Skill.objects.create(
            game_id=999999, name="Editor's pick", rarity=1, group_id=99999, tier=1, icon_id=10011,
        )
        SupportCardSkill.objects.create(support_card=self.card, skill=extra, source="event")

        out = import_game_data(self.tmp.name)

        self.assertEqual(self.card.skills.count(), 3)
        self.assertIn("already current 2", out)

    def test_the_committed_snapshot_links_every_card(self):
        cards = json.loads((SNAPSHOT_DIR / "support_cards.json").read_text(encoding="utf-8"))
        SupportCard.objects.bulk_create([
            SupportCard(name=card["chara_name"], game_id=card["id"])
            for card in cards if card["id"] != self.card.game_id
        ])

        import_game_data(SNAPSHOT_DIR)

        events = json.loads((SNAPSHOT_DIR / "support_events.json").read_text(encoding="utf-8"))
        hints = json.loads((SNAPSHOT_DIR / "support_hints.json").read_text(encoding="utf-8"))
        # One row per (card, skill): a skill in two hint groups is still one row.
        hint_pairs = {(hint["support_card_id"], hint["skill_id"]) for hint in hints}
        self.assertEqual(
            SupportCardSkill.objects.filter(source="hint").count(), len(hint_pairs),
        )
        self.assertEqual(SupportCardSkill.objects.filter(source="event").count(), len(events))
        # Some cards have no hints at all (friend, group, Haru Urara).
        hintless = {card["id"] for card in cards} - {card_id for card_id, _ in hint_pairs}
        self.assertEqual(
            SupportCard.objects.exclude(skills__source="hint").distinct().count(),
            len(hintless),
        )


class InheritedUniqueTests(CalculatorTestCase):
    """Skill.is_inherited_unique: the white copy of a unique a runner inherits."""

    def test_a_nine_then_five_digit_white_is_an_inherited_unique(self):
        skill = Skill.objects.create(game_id=900011, name="Lead the Pack", rarity=1, group_id=90001, tier=2)
        self.assertTrue(skill.is_inherited_unique)

    def test_an_ordinary_white_a_unique_and_an_evolved_skill_are_not(self):
        cases = [
            (200012, 1),  # an ordinary ○ white
            (100011, 5),  # an outfit's own unique
            (900011001, 6),  # an evolved skill: nine digits, not six
        ]
        for game_id, rarity in cases:
            skill = Skill.objects.create(
                game_id=game_id, name=f"Skill {game_id}", rarity=rarity, group_id=game_id // 10, tier=1,
            )
            self.assertFalse(skill.is_inherited_unique, game_id)


class SkillVersionGateTests(CalculatorTestCase):
    """A staged snapshot's skills wait for their version to be marked live
    (owner, 2026-11-28; import_game_data.release_values)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)

    def snapshot(self, version, skills):
        write_snapshot(self.tmp.name, skills)
        (Path(self.tmp.name) / "meta.json").write_text(json.dumps({"cdn_version": version}), encoding="utf-8")
        return import_game_data(self.tmp.name, "--global-only")

    @staticmethod
    def live(version):
        GameDataVersion.objects.update_or_create(
            version=version, defaults={"master_size": 1, "master_hash": "0" * 32, "status": GameDataStatus.LIVE})

    def test_with_no_live_version_nothing_is_held_and_new_skills_are_stamped(self):
        self.snapshot(10008800, [snapshot_skill()])
        skill = Skill.objects.get(game_id=200012)
        self.assertEqual((skill.availability, skill.global_since_version), ("global", 10008800))

    def test_a_skill_newer_than_the_live_version_reads_announced_until_mark_live(self):
        self.live(10008795)
        self.snapshot(10008800, [snapshot_skill()])
        self.assertEqual(Skill.objects.get(game_id=200012).availability, "announced")
        # Announced and not evolved: guides may still name it, tagged "Coming to global".
        self.assertTrue(Skill.objects.on_global().filter(game_id=200012).exists())
        staged = GameDataVersion.objects.create(version=10008800, master_size=1, master_hash="1" * 32)
        self.assertEqual(game_data_versions.mark_live(staged), (1, 0))
        self.assertEqual(Skill.objects.get(game_id=200012).availability, "global")
        # A re-import agrees with the flip, and rolling back holds it again.
        self.snapshot(10008800, [snapshot_skill()])
        self.assertEqual(Skill.objects.get(game_id=200012).availability, "global")
        self.assertEqual(game_data_versions.mark_live(GameDataVersion.objects.get(version=10008795)), (0, 1))
        self.assertEqual(Skill.objects.get(game_id=200012).availability, "announced")

    def test_a_held_evolved_skill_is_not_on_global(self):
        self.live(10008795)
        self.snapshot(10008800, [snapshot_skill(110011, "Evolved One", rarity=6)])
        self.assertFalse(Skill.objects.on_global().filter(game_id=110011).exists())

    def test_a_skill_global_before_versions_keeps_no_stamp_and_is_never_held(self):
        write_snapshot(self.tmp.name, [snapshot_skill()])
        import_game_data(self.tmp.name, "--global-only")  # no meta.json: a Steam-era snapshot
        self.live(10008795)
        self.snapshot(10008800, [snapshot_skill()])
        skill = Skill.objects.get(game_id=200012)
        self.assertEqual((skill.availability, skill.global_since_version), ("global", None))

    def test_the_stamp_is_written_once(self):
        self.snapshot(10008800, [snapshot_skill()])
        self.snapshot(10008805, [snapshot_skill()])
        self.assertEqual(Skill.objects.get(game_id=200012).global_since_version, 10008800)
