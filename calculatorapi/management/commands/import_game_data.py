"""
Fills the game-data columns on Uma and SupportCard from the committed snapshot.

THE SOURCES, in order of authority (since 2026-10-23):

  1. scripts/data/master_snapshot/*.json, written by
     scripts/extract_master_snapshot.py from the global game client's own
     database. Global always wins.
  2. scripts/data/jp_snapshot/*.json, the same extractor run on a JP mdb:
     the structure of skills global doesn't define, evolutions, and the
     skill links of outfits and cards global doesn't have.
  3. scripts/data/umatl/text.json, UmaTL's English, only ever into the
     `translated_*` columns (skills, conditions, Uma and SupportCard titles),
     a unique effect's `translated_text` and a JP route's race names (marked
     `translated`), which a player reads only while global's are blank.
  4. scripts/data/gametora/names.json, GameTora's skill names, only ever as
     SkillAlias rows: search finds a skill by them, the site never shows them
     (owner and a teammate, 2026-11-12; scripts/fetch_gametora_skill_names.py).

  The two extra sources are read from beside master_snapshot/ (or from
  --jp-snapshot / --umatl); either may be missing, and --global-only ignores
  both. The JP pass's helpers live in calculatorapi/game_data_sources.py.

PER SKILL (matched on game_id), the first path that applies:

  in global's skill table   availability "global" (or "announced" while the
                            version that first defined it isn't live yet:
                            release_values); every game column from
                            global, name and description included
  announced (text ahead)    availability "announced"; global's name and text,
                            JP's exact structure every run (a guess only when
                            the JP snapshot lacks the id, written once)
  JP only                   availability "jp"; JP's structure; global's name
                            and text if the client shipped them (a bonus
                            skill), otherwise the editor's are left alone
  every path                `jp_*` from JP and `translated_*` from UmaTL when
                            loaded; a name this run replaces becomes a SkillAlias,
                            and so does GameTora's name when the skill doesn't
                            already answer to it (aliases are only ever added)

EVOLUTIONS (JP): an outfit's evolution is an `evolved` UmaSkill row; its base
(`evolves_from`) comes from the rank rule (game_data_sources.evolution_base),
written only while empty so an editor's correction sticks; a scenario's or a
succession's base is the game's own. Unlock conditions are replaced as a set
whenever they differ: global's English, UmaTL's, and the Japanese.

`global_release_at` on Uma and SupportCard is set here: the game's own date
for every id in the global snapshot (a card's `start_date`, an outfit's first
gacha; global_release), even one still ahead, and None for every row the
snapshot doesn't hold. It is only half of "on global": the rule, with the
banner half, is calculatorapi/global_release.py. Global outfits and cards get
global's skill links only;
JP's links go to the others, after a name check in English (jp_owner_links).

WHAT IT WRITES, and what it leaves alone:

  StoryEvent   every story event in either snapshot, with its free cards,
               CREATED when missing; what editors own is never touched
               (the rules: calculatorapi/story_event_import.py). And the
               other free card events (main story chapters, anniversary
               missions, fan events) with their cards and umas, keyed by kind
               and id (calculatorapi/free_card_event_import.py).

  SupportsOnSupportBanner  each support gacha's SR and R rate-ups, ADDED
               to the site's banner with the same day and SSRs; never removes
               a link or touches an SSR or an editor's choices
               (calculatorapi/rate_up_import.py)

  GameGacha    every banner in gachas.json by the game's id, created when
               missing, its game columns overwritten, and tied to the site's
               banner while an editor hasn't tied it (calculatorapi/gacha_import.py)

  HintBookStock  the hint books no event pays (the monthly shops, the Training
               Pass, the weekly transfers, a few one-offs), one row per change,
               a mirror of the two files: rows are created, updated AND
               removed (calculatorapi/hint_book_import.py)

  Skill        every column the game owns: name, description, rarity, group,
               tier, icon, cost, conditions, effects, and `availability`
               ("global" here, "announced" below). Matched on `game_id`, and CREATED
               when missing: a skill needs no art of its own (63 generic icons
               are linked afterwards by `link_skill_images`), so there is no
               reason to make an editor add 718 rows by hand. Never touches
               image or admin_comments. `description_detailed` is written only
               when `--gametora FILE` is given (see below).
  Skill, text ahead of release (skill_text_ahead.json): the client ships the
               official English name and description of upcoming skills
               before it defines them. Uniques, their inherited copies and
               general skills (five- and six-digit ids) become rows so a guide
               can name them early. Rarity, group and tier are GUESSED from
               the id and name (guessed_structure) and written only when the
               row is created, so an editor's correction sticks; icon and
               cost stay empty. Name and description follow the game on every
               run. The day the client defines the skill it moves to
               skills.json and every column is overwritten as above. Evolved
               (nine-digit) and event bonus (seven-digit) ids are skipped.
  Uma          title, rarity, running_style, the ten apt_* grades, the five
               base_* stats at the initial star count, the five growth_*
               bonuses, and star_stats (every star level). `rarity` is what
               the selector pickers read, through `Uma.is_three_star`. Matched
               on `game_id`. An outfit global doesn't have takes all of these
               from the JP snapshot EXCEPT rarity and title (JP_SKIPPED_COLUMNS),
               after the same name check as its links. Every outfit in the JP
               snapshot takes jp_name and jp_title.
  SupportCard  card_type, rarity, character_id, title, and group_members (a
               group card's umas, by name). Matched on `game_id`. A card
               global doesn't have takes `card_type` and `character_id` from
               the JP snapshot, after the same name check as its links. Every
               card in the JP snapshot takes jp_name and jp_title.
  UmaSkill     one row per (uma, skill, source) the game lists: unique, innate
               and awakening skills, with `level` (see the model). Rows are
               ADDED and never deleted, so a hand-added row survives. An
               outfit not in our database is skipped along with its rows.
               Except a row borrowed from JP that global has since replaced
               (game_data_sources.superseded_uma_skills).
  SupportCardSkill  `hint` rows from the snapshot's support_hints.json (the
               game's own data) and `event` rows from support_events.json (the
               JP server's lists, scripts/convert_jp_support_events.py; optional).
               A JP-only card reads both from jp_snapshot/. Same add-never-delete
               rule, matched on the card's game_id.
  Spark        every spark in sparks.json (kind, stars, name), keyed on the
               game's own id, created when missing. Optional: a snapshot from
               before 2026-10-27 has none. A kind models/spark.py doesn't name
               is skipped and reported. Never deleted.

  Never: name, image, admin_comments, purpose, is_time_limited. Those are the
  editors'. Never creates an Uma or SupportCard either: a card needs art, and a
  row created here would sit in every picker with a broken image. A snapshot id
  with no row is reported so an editor can add it through the admin, image and
  all, and the next run fills it in.

It is an overwrite, not a merge: the game's value wins on every column above,
every run. That is what makes it idempotent and what the admin's "Game data"
fieldset warns about.

SANITY CHECK: the game's character name must appear in our row's name
("Oguri Cap" in "[Get Lots of Hugs for Me] Oguri Cap" or "Oguri Cap (Summer)").
A miss almost always means the row's game_id is wrong (a mislabeled image), so
the row is reported and skipped rather than overwritten with another card's
numbers.

THE DETAILED DESCRIPTIONS come from a separate file, gametora's skills.json,
whose `desc_en` carries the concrete numbers the game text leaves out. Pass it
with `--gametora path/to/skills.json`: a list of objects with an `id` and a
`desc_en`. Without it that column is left as it is.

Usage:
    python manage.py import_game_data --dry-run    # report only
    python manage.py import_game_data              # prompts
    python manage.py import_game_data --no-input   # scripted
    python manage.py import_game_data --snapshot path/to/dir

Run against PRODUCTION with --dry-run first, read it, then --apply. The rows it
touches are served by /calculator-data, so it drops that cache when done.
"""

# One command per game-data pass, so each pass's plan, report and write sit
# together; past 1,000 lines since the free card events (2026-11-20).
# pylint: disable=too-many-lines

import datetime
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from calculatorapi import (
    course_zones_cache,
    public_payload_cache,
    pvp_catalogue_cache,
    pvp_guide_cache,
    skills_cache,
)
from calculatorapi.models import GameDataRegion, GameDataStatus, GameDataVersion
from calculatorapi.models import Skill, SkillAlias, SkillEvolutionCondition, Spark, SparkKind, SupportCard, Uma
from calculatorapi.game_data_sources import (
    SNAPSHOT_DIR, SUPPORT_CARD_SKILLS, UMA_SKILLS, SecondarySources, jp_names, jp_owner_links, missing_cards,
    name_matches, plan_evolutions, plan_gametora_aliases, superseded_uma_skills,
)
from calculatorapi.game_data_values import card_values, jp_uma_values, merged, objective_values, uma_values
from calculatorapi.models.skill import SkillAvailability, SkillRarity, SkillTier
from calculatorapi.free_card_event_import import (
    plan_free_card_events, report_lines as free_event_report_lines, write_free_card_events,
)
from calculatorapi.rate_up_import import (
    plan_rate_ups, report_lines as rate_up_report_lines, write_rate_ups,
)
from calculatorapi.gacha_import import plan_gachas, report_lines as gacha_report_lines, write_gachas
from calculatorapi.hint_book_import import (
    plan_hint_books, report_lines as hint_book_report_lines, write_hint_books,
)
from calculatorapi.campaign_import import (
    plan_campaign_ids, report_lines as campaign_report_lines, write_campaign_ids,
)
from calculatorapi.story_event_import import (
    plan_story_events, report_lines as story_report_lines, write_story_events,
)

CONFIRM_PHRASE = "import"

# The plans whose rules live in a module of their own: the key that marks the
# plan, what reports it and what writes it.
_MODULE_PLANS = (
    ("story", story_report_lines, write_story_events),
    ("free_events", free_event_report_lines, write_free_card_events),
    ("rate_ups", rate_up_report_lines, write_rate_ups),
    ("campaigns", campaign_report_lines, write_campaign_ids),
    ("gachas", gacha_report_lines, write_gachas),
    ("hint_books", hint_book_report_lines, write_hint_books),
)

DEFAULT_SNAPSHOT = SNAPSHOT_DIR


def load_snapshot(directory):
    """The snapshot files this command reads, as parsed JSON."""
    directory = Path(directory)
    if not directory.is_dir():
        raise CommandError(f"snapshot directory not found: {directory}")
    files = {}
    for name in ("skills", "cards", "card_skills", "support_cards", "support_hints"):
        path = directory / f"{name}.json"
        if not path.is_file():
            raise CommandError(f"snapshot file missing: {path}")
        files[name] = json.loads(path.read_text(encoding="utf-8"))
    # Optional: event skills come from a server capture, not the mdb, a snapshot
    # from before 2026-10-16 has no text-ahead file, and one from before
    # 2026-10-27 no sparks, and one from before 2026-11-12 no objectives or card effects.
    # Story events arrived 2026-11-17 (notes/story-events-plan.md).
    # Support gachas (each one's SR and R rate-ups) arrived 2026-11-27.
    # The campaign table (the mission logos' ids) arrived 2026-12-02.
    # The game's own banner list (the pull history) arrived 2026-12-26.
    # The hint books outside events arrived 2026-12-27.
    for name in ("support_events", "skill_text_ahead", "sparks", "objectives", "support_effects",
                 "story_events", "free_card_events", "support_gachas", "campaigns", "gachas",
                 "hint_book_stock"):
        path = directory / f"{name}.json"
        files[name] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    # Every race's English name by race instance id, for a JP route's goals; a
    # snapshot from before 2026-11-14 has none.
    # Which CDN version the snapshot is (cdn_version, since 2026-11-28): what a
    # newly defined skill is stamped with (release_values).
    path = directory / "meta.json"
    files["meta"] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    path = directory / "race_names.json"
    files["race_names"] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    # Global's English for evolution conditions, keyed by condition id; a
    # snapshot from before 2026-10-23 has none.
    path = directory / "evolution_condition_text.json"
    files["evolution_condition_text"] = (
        json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    )
    return files


# Which text-ahead skills become rows, by the length of the id. Evolved skills
# (nine digits) only with the JP snapshot: the global client says nothing about
# which gold skill each one evolves from. Seven-digit ids are event and League
# of Heroes bonus skills, not skills a trainee learns.
AHEAD_ID_LENGTHS = (5, 6)
EVOLVED_ID_LENGTH = 9


def takes_ahead(skill, jp_ids=frozenset()):
    """
    Should this text-ahead skill become an ANNOUNCED row? See AHEAD_ID_LENGTHS.
    An evolved one too once the JP snapshot defines it (`jp_ids`), since that
    gives it its base. A seven-digit bonus skill never: it becomes a JP row
    with global's name, out of the guide picker.
    """
    if not skill["description"].strip():
        return False
    length = len(str(skill["id"]))
    return length in AHEAD_ID_LENGTHS or (length == EVOLVED_ID_LENGTH and skill["id"] in jp_ids)


def guessed_structure(skill_id, name, known_ids):
    """
    Rarity, group and tier for a skill the client has text for but does not
    define yet, read off its id and name. Checked against the 734 skills the
    client does define (2026-10-16):

      group_id   id // 10, for every kind. Right for all of them.
      5 digits   a ★1/★2 outfit's starting unique: rarity 3.
      1xxxx1     an outfit's unique: rarity 4 when that outfit also has a
                 starting unique (the id with the outfit digit dropped,
                 100661 -> 10661), else 5. Right for every unique.
      9xxxx1     a unique's inherited copy: rarity 1, tier 2. Right for all.
      general    the name's own mark (× penalty, ◎, ○); else an `...1` id
                 whose `...2` sibling exists is the gold; else white. Right
                 for 444 of 490: the misses are old penalty skills named
                 without a ×, and tier-3 golds.

    `known_ids` is every id the snapshot knows, defined or not, for the
    sibling checks. A wrong guess is an editor's fix in the Skill admin, and
    the game's own values replace it once the skill is defined.
    """
    digits = str(skill_id)
    group_id = skill_id // 10
    if len(digits) == 5:
        return {"rarity": SkillRarity.UNIQUE_BEFORE_THREE_STAR, "group_id": group_id,
                "tier": SkillTier.WHITE}
    if digits[0] == "1":
        has_starting_unique = digits[1] == "0" and int("1" + digits[2:]) in known_ids
        rarity = SkillRarity.UNIQUE_AT_THREE_STAR if has_starting_unique else SkillRarity.UNIQUE
        return {"rarity": rarity, "group_id": group_id, "tier": SkillTier.WHITE}
    if digits[0] == "9":
        return {"rarity": SkillRarity.WHITE, "group_id": group_id, "tier": SkillTier.GOLD}

    mark = name.rstrip()[-1:]
    if mark == "×":
        rarity, tier = SkillRarity.WHITE, SkillTier.PENALTY
    elif mark == "◎":
        rarity, tier = SkillRarity.WHITE, SkillTier.GOLD
    elif mark == "○":
        rarity, tier = SkillRarity.WHITE, SkillTier.WHITE
    elif skill_id % 10 == 1 and skill_id + 1 in known_ids:
        rarity, tier = SkillRarity.GOLD, SkillTier.GOLD
    else:
        rarity, tier = SkillRarity.WHITE, SkillTier.WHITE
    return {"rarity": rarity, "group_id": group_id, "tier": tier}


def load_gametora(path):
    """{skill id: desc_en} from gametora's skills.json, or {} when no path is given."""
    if not path:
        return {}
    path = Path(path)
    if not path.is_file():
        raise CommandError(f"gametora file not found: {path}")
    entries = json.loads(path.read_text(encoding="utf-8"))
    detailed = {}
    for entry in entries:
        try:
            detailed[int(entry["id"])] = entry.get("desc_en") or ""
        except (KeyError, TypeError, ValueError) as exc:
            raise CommandError(f"gametora entry without a usable id: {entry!r}") from exc
    return detailed


def effects_with_conditions(skill):
    """
    The snapshot's effect slots, each with its own (pre)condition string.

    The snapshot keeps the slots' conditions at the top level
    (`condition_1`, `condition_2`); `Skill.condition` holds slot 1's only, as
    it always has. Copying each slot's pair into its slot makes `effects`
    whole: "when slot 2 fires, it does this". The strings are the game's,
    verbatim. A snapshot from before 2026-10-23 has no effects.
    """
    slots = []
    for n, slot in enumerate(skill.get("effects", []), start=1):
        slots.append({
            "precondition": skill.get(f"precondition_{n}", ""),
            "condition": skill.get(f"condition_{n}", ""),
            **slot,
        })
    return slots


def structure_values(skill):
    """The game-owned structure columns of one snapshot skill, either client's."""
    return {
        "rarity": skill["rarity"],
        "group_id": skill["group_id"],
        "tier": skill["group_rate"],
        "icon_id": skill["icon_id"],
        "cost": skill["cost"],
        "precondition": skill["precondition_1"],
        "condition": skill["condition_1"],
        "effects": effects_with_conditions(skill),
        # A snapshot from before 2026-10-23 has no activate_lot.
        "activate_lot": skill.get("activate_lot"),
    }


def skill_values(skill, detailed):
    """The Skill column values one global snapshot skill implies."""
    values = {
        "name": skill["name"],
        "description": skill["description"],
        **structure_values(skill),
        # In the global client's skill table, so on global, every run.
        "availability": SkillAvailability.GLOBAL,
    }
    if skill["id"] in detailed:
        values["description_detailed"] = detailed[skill["id"]]
    return values


def live_global_version():
    """The Global game data version marked live in the admin, or None."""
    return (GameDataVersion.objects.filter(region=GameDataRegion.GLOBAL, status=GameDataStatus.LIVE)
            .values_list("version", flat=True).first())


def release_values(row, snapshot_version, live_version):
    """
    `global_since_version` and `availability` for a skill in global's skill
    table (owner, 2026-11-28). The version is stamped once: when the skill is
    new, or turns global from announced or JP only, and the snapshot names its
    version. A skill already global before versions were recorded keeps None,
    which is never held. Held = stamped with a version newer than the live one:
    a staged snapshot's skill reads "announced" until that version goes live.
    """
    since = row.global_since_version if row is not None else None
    already_global = row is not None and row.availability == SkillAvailability.GLOBAL
    if since is None and snapshot_version is not None and not already_global:
        since = snapshot_version
    held = since is not None and live_version is not None and since > live_version
    return {
        "global_since_version": since,
        "availability": SkillAvailability.ANNOUNCED if held else SkillAvailability.GLOBAL,
    }


def support_values(card):
    """The SupportCard column values one snapshot support card implies."""
    return {
        "title": card["title"],
        "card_type": card["card_type"],
        "rarity": card["rarity"],
        "character_id": card["chara_id"],
        # Only group cards carry `members` in the snapshot; every other card
        # is written back to [] so a card that stops being one is cleared.
        "group_members": card.get("members", []),
    }


# Global's first banners opened here. The client dates every launch card
# 2021-02-24, JP's launch day: 20 of 20 cards on a launch banner read that.
GLOBAL_LAUNCH = datetime.datetime(2025, 6, 26, 22, 0, tzinfo=datetime.timezone.utc)


def global_release(card):
    """
    When an outfit or card comes out on Global by the game's own data
    (Uma/SupportCard.global_release_at): the snapshot's `start_date` (a
    card's own; an outfit's first gacha or main story reward), never earlier
    than Global's launch, and None when the snapshot gives no date (an
    outfit nothing in the client gives yet). Stored
    even when it is still ahead: the client ships cards before release, and
    dates its JP-only ones 2099-01-01. global_release.py compares it with now
    when a page is served, so a dated card turns on by itself on the day.
    """
    start = card.get("start_date")
    if start is None:
        return None
    return max(GLOBAL_LAUNCH, datetime.datetime.fromtimestamp(start, tz=datetime.timezone.utc))


def no_longer_in_snapshot(by_game_id, cards):
    """
    (row, diff) pairs for the rows the global snapshot doesn't hold but which
    carry a global release date: the game no longer dates them, so neither do
    we (a banner can still release them, global_release.py).
    """
    in_snapshot = {card["id"] for card in cards}
    return [
        (row, {"global_release_at": None})
        for game_id, row in by_game_id.items()
        if game_id not in in_snapshot and row.global_release_at is not None
    ]




class Command(BaseCommand):
    help = "Fill Uma and SupportCard game-data columns from the committed master snapshot."

    def add_arguments(self, parser):
        parser.add_argument(
            "--snapshot", default=DEFAULT_SNAPSHOT,
            help="Directory holding the snapshot JSON (default: scripts/data/master_snapshot).",
        )
        parser.add_argument(
            "--gametora", default=None,
            help="gametora's skills.json, for description_detailed. Optional.",
        )
        parser.add_argument(
            "--jp-snapshot", default=None,
            help="The JP snapshot directory (default: jp_snapshot/ beside --snapshot, if there).",
        )
        parser.add_argument(
            "--umatl", default=None,
            help="The UmaTL slice directory (default: umatl/ beside --snapshot, if there).",
        )
        parser.add_argument(
            "--gametora-names", default=None,
            help="GameTora's skill names directory (default: gametora/ beside --snapshot, if there).",
        )
        parser.add_argument(
            "--global-only", action="store_true",
            help="Ignore the JP snapshot, UmaTL and GameTora's names: the import as it was before 2026-10-23.",
        )
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report what would change without writing anything.",
        )
        parser.add_argument(
            "--no-input", action="store_true",
            help="Skip the confirmation prompt (for scripted runs).",
        )

    def handle(self, *args, **options):
        snapshot = load_snapshot(options["snapshot"])
        detailed = load_gametora(options["gametora"])
        sources = (
            SecondarySources.empty() if options["global_only"]
            else SecondarySources(
                options["snapshot"], options["jp_snapshot"], options["umatl"], options["gametora_names"],
            )
        )
        evolutions = plan_evolutions(sources, snapshot["evolution_condition_text"])
        jp_links = jp_owner_links(sources, snapshot)

        uma_plan = self._plan("uma", Uma, snapshot["cards"], uma_values)
        support_plan = self._plan(
            "support card", SupportCard, snapshot["support_cards"], support_values,
        )
        uma_names, card_names = jp_names(
            sources,
            uma_plan["distrusted"] | jp_links["uma_distrusted"],
            support_plan["distrusted"] | jp_links["card_distrusted"],
        )
        trusted_umas = set(Uma.objects.exclude(game_id=None).values_list("game_id", flat=True)) - (
            uma_plan["distrusted"] | jp_links["uma_distrusted"])
        self._add_values(uma_plan, Uma, merged(
            uma_names,
            {game_id: jp_uma_values(card) for game_id, card in jp_links["uma_cards"].items()},
            objective_values(
                snapshot["objectives"], trusted_umas,
                sources.jp.get("objectives", []) if sources.jp else [], snapshot["race_names"],
                sources.umatl.get("race_names", {}) if sources.umatl else {},
            ),
        ))
        self._add_values(support_plan, SupportCard, card_values(snapshot, sources, card_names, jp_links, support_plan))
        known_skills = (
            {skill["id"] for skill in snapshot["skills"]}
            | {skill["id"] for skill in snapshot["skill_text_ahead"]}
            | set(sources.jp_skills)
        )
        plans = [
            self._plan_skills(
                snapshot["skills"], detailed, snapshot["skill_text_ahead"], sources, evolutions,
                release=(snapshot["meta"].get("cdn_version"), live_global_version()),
            ),
            uma_plan,
            support_plan,
            self._plan_junction(
                UMA_SKILLS,
                [
                    (row["card_id"], row["skill_id"], row["source"], row["level"])
                    for row in snapshot["card_skills"]
                ] + evolutions["junction"] + jp_links["uma_rows"],
                known_skills, distrusted=uma_plan["distrusted"] | jp_links["uma_distrusted"],
                removed=superseded_uma_skills(snapshot["card_skills"], sources.jp["card_skills"])
                if sources.jp else (),
            ),
            self._plan_junction(
                SUPPORT_CARD_SKILLS,
                [
                    (row["support_card_id"], row["skill_id"], "hint", None)
                    for row in snapshot["support_hints"]
                ] + [
                    (row["support_card_id"], row["skill_id"], "event", None)
                    for row in snapshot["support_events"]
                ] + jp_links["card_rows"],
                known_skills, distrusted=support_plan["distrusted"] | jp_links["card_distrusted"],
            ),
            self._plan_evolution_links(evolutions, known_skills),
            self._plan_sparks(snapshot["sparks"]),
            plan_story_events(
                snapshot["story_events"], sources.jp.get("story_events", []) if sources.jp else [],
            ),
            plan_free_card_events(
                snapshot["free_card_events"],
                sources.jp.get("free_card_events", []) if sources.jp else [],
            ),
            plan_rate_ups(
                snapshot["support_gachas"],
                sources.jp.get("support_gachas", []) if sources.jp else [],
            ),
            plan_campaign_ids(
                snapshot["campaigns"], sources.jp.get("campaigns", []) if sources.jp else [],
            ),
            plan_gachas(snapshot["gachas"]),
            plan_hint_books(
                snapshot["hint_book_stock"],
                sources.jp.get("hint_book_stock", []) if sources.jp else [],
            ),
        ]
        if sources.jp is not None:
            plans.append(self._jp_notice(jp_links, evolutions))
        self._report(plans, options["dry_run"])

        if not any(
            plan["changed"] or plan.get("created") or plan.get("conditions") or plan.get("aliases")
            or plan.get("gametora_aliases") or plan.get("removed") or plan.get("new_cards")
            for plan in plans
        ):
            self.stdout.write(self.style.SUCCESS("\nNothing to write."))
            return

        if options["dry_run"]:
            self.stdout.write(self.style.WARNING("\nDry run: nothing written."))
            return

        if not options["no_input"]:
            if input(f'\nType "{CONFIRM_PHRASE}" to apply: ').strip() != CONFIRM_PHRASE:
                self.stdout.write(self.style.ERROR("Aborted."))
                return

        self.stdout.write(self.style.SUCCESS(f"\nUpdated {self._write(plans)} row(s)."))

    @staticmethod
    def _plan(label, model, cards, values_for):
        """
        Match every snapshot card to a row and work out what would change.

        Rows are matched on game_id in one query; the loop then only touches
        Python objects, so a dry run is as cheap as it looks.
        """
        by_game_id = {row.game_id: row for row in model.objects.exclude(game_id__isnull=True)}
        changed, mismatched = [], []
        # The same list Admin mode's "missing from the game files" check reads.
        missing = [f"{card['id']}  {card['name']}" for card in missing_cards(cards, by_game_id)]
        current = set()  # game_ids already as the game says; _add_values may move one out
        distrusted = set()  # game_ids the name check rejected; junctions skip them too

        for card in cards:
            row = by_game_id.get(card["id"])
            if row is None:
                continue
            if not name_matches(row.name, card["chara_name"]):
                mismatched.append(
                    f"pk={row.pk} '{row.name}' has game_id {card['id']}, which the game "
                    f"says is '{card['name']}'; check the id"
                )
                distrusted.add(card["id"])
                continue
            # The game's own release date, even one still ahead: whether it is
            # out is global_release.py's call, made when a page is served.
            values = {**values_for(card), "global_release_at": global_release(card)}
            diff = {
                column: value for column, value in values.items()
                if getattr(row, column) != value
            }
            if diff:
                changed.append((row, diff))
            else:
                current.add(card["id"])

        changed += no_longer_in_snapshot(by_game_id, cards)

        return {
            "label": label, "changed": changed, "unchanged": len(current), "current": current,
            "missing": missing, "mismatched": mismatched, "distrusted": distrusted,
        }

    @staticmethod
    def _add_values(plan, model, values_by_id):
        """
        Fold the JP snapshot's columns ({game id: {column: value}}) into a
        global plan: JP-only rows' facts, and every row's JP name.

        A row the plan already changes gets them in the same diff, so it is
        saved once. A row the plan counted as current and that changes here
        stops being counted, so the report's numbers still add up. The
        callers never send a column global's values set for the same row
        (JP facts only for JP-only rows, and jp_* columns global doesn't
        have), so nothing here overrides global.
        """
        pending = {row.game_id: diff for row, diff in plan["changed"]}
        for row in model.objects.filter(game_id__in=values_by_id):
            diff = {
                column: value for column, value in values_by_id[row.game_id].items()
                if getattr(row, column) != value
            }
            if not diff:
                continue
            if row.game_id in pending:
                pending[row.game_id].update(diff)
                continue
            plan["changed"].append((row, diff))
            pending[row.game_id] = diff
            if row.game_id in plan["current"]:
                plan["current"].discard(row.game_id)
                plan["unchanged"] -= 1

    @staticmethod
    def _plan_skills(skills, detailed, ahead=(), sources=None, evolutions=None, release=(None, None)):  # pylint: disable=too-many-locals,too-many-arguments,too-many-positional-arguments
        """
        Like _plan, but a skill with no row is CREATED rather than reported:
        `created` holds unsaved Skill instances, `changed` (row, diff) pairs.

        Three paths, in order of authority (the module docstring has the
        full table):
          1. in global's skill table: every game column from global;
          2. announced (`ahead`, the text-ahead file): global's name and
             text, and JP's exact structure when the JP snapshot defines it,
             else a guessed one written once;
          3. JP only: JP's structure; global's name and text if the client
             shipped them, else the editor's are left alone.
        `release` is (the snapshot's CDN version, the live one): path 1 stores
        a skill newer than the live version as announced (release_values).
        Every path also takes the JP and UmaTL text slots, and a name the
        import replaces is kept as an alias (`aliases`), and so is a new
        GameTora name (`gametora_aliases`, plan_gametora_aliases).
        """
        sources = sources or SecondarySources.empty()
        evolutions = evolutions or plan_evolutions(sources, {})
        by_game_id = {row.game_id: row for row in Skill.objects.all()}
        changed, created, aliases, unchanged = [], [], [], 0

        def plan_row(game_id, values, create_values):
            nonlocal unchanged
            values = {**values, **sources.text_slots(game_id)}
            if game_id in evolutions["scenarios"] or game_id in evolutions["bases"]:
                values["evolution_scenario"] = evolutions["scenarios"].get(game_id)
            row = by_game_id.get(game_id)
            if row is None:
                created.append(Skill(game_id=game_id, **values, **create_values))
                return
            diff = {
                column: value for column, value in values.items()
                if getattr(row, column) != value
            }
            for column in ("name", "translated_name"):
                if column in diff and getattr(row, column):
                    aliases.append((game_id, getattr(row, column)))
            if diff:
                changed.append((row, diff))
            else:
                unchanged += 1

        for skill in skills:
            values = skill_values(skill, detailed)
            values.update(release_values(by_game_id.get(skill["id"]), *release))
            plan_row(skill["id"], values, {})

        defined = {skill["id"] for skill in skills}
        ahead_by_id = {skill["id"]: skill for skill in ahead}
        known_ids = defined | set(ahead_by_id)
        taken = [
            skill for skill in ahead
            if skill["id"] not in defined and takes_ahead(skill, sources.jp_skills)
        ]
        for skill in taken:
            values = {"name": skill["name"], "description": skill["description"],
                      "availability": SkillAvailability.ANNOUNCED}
            jp = sources.jp_skills.get(skill["id"])
            if jp is not None:
                # The game's own values, every run: no guessing (owner, 2026-10-16).
                plan_row(skill["id"], {**values, **structure_values(jp)}, {})
            else:
                plan_row(skill["id"], values,
                         guessed_structure(skill["id"], skill["name"], known_ids))

        handled = defined | {skill["id"] for skill in taken}
        jp_only = 0
        for game_id, jp in sources.jp_skills.items():
            if game_id in handled:
                continue
            jp_only += 1
            values = {**structure_values(jp), "availability": SkillAvailability.JP}
            text = ahead_by_id.get(game_id)
            if text is not None:  # global shipped its English (a bonus skill, say)
                values.update(name=text["name"], description=text["description"])
            plan_row(game_id, values, {})
        gametora_aliases, gametora_clashes = plan_gametora_aliases(
            sources.gametora_names, by_game_id.values(), changed, created, aliases,
        )
        return {
            "label": "skill", "changed": changed, "created": created, "aliases": aliases,
            "unchanged": unchanged, "missing": [], "mismatched": [], "ahead": len(taken),
            "jp_only": jp_only, "gametora_aliases": gametora_aliases,
            "gametora_clashes": gametora_clashes,
        }

    @staticmethod
    def _plan_sparks(sparks):
        """
        Like _plan_skills without the editors: every spark is the game's, so a
        missing row is created and a changed one overwritten. `skipped` counts
        the kinds models/spark.py has no name for yet.
        """
        by_id = Spark.objects.in_bulk()
        kinds = set(SparkKind.values)
        changed, created, unchanged, skipped = [], [], 0, 0
        for spark in sparks:
            if spark["kind"] not in kinds:
                skipped += 1
                continue
            values = {"kind": spark["kind"], "stars": spark["stars"], "name": spark["name"]}
            row = by_id.get(spark["id"])
            if row is None:
                created.append(Spark(id=spark["id"], **values))
                continue
            diff = {column: value for column, value in values.items() if getattr(row, column) != value}
            if diff:
                changed.append((row, diff))
            else:
                unchanged += 1
        return {
            "label": "spark", "spark": True, "changed": changed, "created": created,
            "unchanged": unchanged, "skipped_kinds": skipped, "missing": [], "mismatched": [],
        }

    @staticmethod
    def _write_sparks(plan):
        for row, diff in plan["changed"]:
            for column, value in diff.items():
                setattr(row, column, value)
            row.save(update_fields=list(diff))
        Spark.objects.bulk_create(plan["created"])
        return len(plan["changed"]) + len(plan["created"])

    @staticmethod
    def _plan_junction(spec, rows, known_skills, distrusted=frozenset(), removed=()):
        """
        Junction rows to add or update, as (owner game_id, skill game_id, source, level).

        Shared by UmaSkill and SupportCardSkill (whose `level` is always None).
        Skills are resolved by game_id at write time, after the skill rows of
        this same run exist, so a first run does not report every skill as
        missing. What can be missing is the owner: a snapshot card with no row
        here is reported once by its own plan, so its skills are skipped
        quietly. So is a card that plan `distrusted`: an id the name check
        rejected is no better a key for its skills than for its stats.
        """
        owner_ids = set(
            spec.owner_model.objects.exclude(game_id__isnull=True)
            .values_list("game_id", flat=True)
        ) - set(distrusted)
        known = known_skills | set(Skill.objects.values_list("game_id", flat=True))
        existing = spec.existing_levels()

        plan = {
            "label": spec.label, "changed": [], "created": [], "unchanged": 0,
            "missing": [], "mismatched": [], "junction": spec, "removed": list(removed),
        }
        seen = set()
        for owner_id, skill_id, source, level in rows:
            key = (owner_id, skill_id, source)
            if key in seen or owner_id not in owner_ids:
                continue  # a duplicate pairing (a hint in two groups), or no row
            seen.add(key)
            if skill_id not in known:
                plan["missing"].append(
                    f"skill {skill_id} for {spec.label} {owner_id} is in no snapshot"
                )
            elif key not in existing:
                plan["created"].append((*key, level))
            elif spec.has_level and existing[key] != level:
                plan["changed"].append((*key, level))
            else:
                plan["unchanged"] += 1
        return plan

    @staticmethod
    def _jp_notice(jp_links, evolutions):
        """The report's "JP data" section: what the JP pass skipped or trusted."""
        return {
            "label": "JP data", "notice": True, "changed": [],
            "lines": jp_links["lines"] + evolutions["unruled"] + [
                f"{jp_links['unchecked']} JP outfit(s) or card(s) with no English name to "
                "check against (a character global doesn't have, or a group card): links trusted",
            ],
        }

    @staticmethod
    def _plan_evolution_links(evolutions, known_skills):
        """
        `evolves_from` links and unlock conditions, written after this run's
        skill rows exist (a base is often created in the same run).

        A base from the game (scenario, succession) follows it every run. A
        base from the rank rule is written only while the link is empty, so
        an editor's correction in the Skill admin sticks. Conditions are game
        data: an evolved skill's set is replaced whenever it differs.
        """
        existing_ids = set(Skill.objects.values_list("game_id", flat=True))
        evolved_ids = set(evolutions["bases"]) | set(evolutions["conditions"])
        current = dict(
            Skill.objects.filter(game_id__in=evolved_ids)
            .values_list("game_id", "evolves_from__game_id")
        )
        plan = {"label": "evolution", "evolution": True, "changed": [], "conditions": [],
                "unchanged": 0, "missing": [], "mismatched": []}
        for evolved, base in sorted(evolutions["bases"].items()):
            if base not in known_skills and base not in existing_ids:
                plan["missing"].append(f"evolved skill {evolved}: its base {base} is in no snapshot")
                continue
            now = current.get(evolved)
            if evolved in evolutions["ruled"] and now is not None:
                continue  # the rule's pick, or an editor's correction of it
            if now != base:
                plan["changed"].append((evolved, base))

        fields = ("game_id", "num", "sub_num", "timing_type", "count_type",
                  "text", "translated_text", "jp_text")
        have = {}
        for row in SkillEvolutionCondition.objects.filter(
            skill__game_id__in=evolved_ids,
        ).values("skill__game_id", *fields).order_by("game_id"):
            have.setdefault(row.pop("skill__game_id"), []).append(row)
        for evolved, conditions in sorted(evolutions["conditions"].items()):
            wanted = sorted(conditions, key=lambda condition: condition["game_id"])
            if have.get(evolved, []) != wanted:
                plan["conditions"].append((evolved, wanted))
            else:
                plan["unchanged"] += 1
        return plan

    @staticmethod
    def _write_evolutions(plan):
        """Links in one bulk update, conditions replaced per skill in bulk."""
        ids = {evolved for evolved, _ in plan["changed"]} | {base for _, base in plan["changed"]}
        ids |= {evolved for evolved, _ in plan["conditions"]}
        pks = dict(Skill.objects.filter(game_id__in=ids).values_list("game_id", "pk"))
        linked = list(Skill.objects.filter(game_id__in=[evolved for evolved, _ in plan["changed"]]))
        bases = dict(plan["changed"])
        for skill in linked:
            skill.evolves_from_id = pks[bases[skill.game_id]]
        Skill.objects.bulk_update(linked, ["evolves_from"])

        replaced = [pks[evolved] for evolved, _ in plan["conditions"]]
        SkillEvolutionCondition.objects.filter(skill_id__in=replaced).delete()
        SkillEvolutionCondition.objects.bulk_create([
            SkillEvolutionCondition(skill_id=pks[evolved], **condition)
            for evolved, conditions in plan["conditions"]
            for condition in conditions
        ])
        return len(linked) + len(replaced)

    @staticmethod
    def _write_junction(plan):
        """Resolve the game ids to rows now that every skill exists, then add."""
        spec = plan["junction"]
        owners = {
            row.game_id: row for row in spec.owner_model.objects.exclude(game_id__isnull=True)
        }
        skills = {skill.game_id: skill for skill in Skill.objects.all()}
        spec.model.objects.bulk_create([
            spec.model(**spec.fields(owners[owner_id], skills[skill_id], source, level))
            for owner_id, skill_id, source, level in plan["created"]
        ])
        for owner_id, skill_id, source, level in plan["changed"]:
            spec.model.objects.filter(
                **spec.fields(owners[owner_id], skills[skill_id], source)
            ).update(level=level)
        spec.model.objects.filter(pk__in=[row.pk for row in plan["removed"]]).delete()
        return len(plan["created"]) + len(plan["changed"]) + len(plan["removed"])

    @staticmethod
    def _write(plans):
        """
        Every row in one transaction, so a crash halfway leaves the columns as
        they were rather than half of one import and half of the last.
        """
        written = 0
        with transaction.atomic():
            for plan in plans:
                if plan.get("notice"):
                    continue
                if plan.get("junction"):
                    written += Command._write_junction(plan)
                    continue
                if plan.get("evolution"):
                    written += Command._write_evolutions(plan)
                    continue
                if plan.get("spark"):
                    written += Command._write_sparks(plan)
                    continue
                writer = next((write for key, _, write in _MODULE_PLANS if plan.get(key)), None)
                if writer is not None:
                    written += writer(plan)
                    continue
                for row, diff in plan["changed"]:
                    for column, value in diff.items():
                        setattr(row, column, value)
                    row.save(update_fields=list(diff))
                    written += 1
                new_rows = plan.get("created", [])
                Skill.objects.bulk_create(new_rows)
                written += len(new_rows)
                # Old names, now that every skill row exists. A name already
                # kept is skipped by the unique constraint.
                aliases = plan.get("aliases", []) + plan.get("gametora_aliases", [])
                if aliases:
                    pks = dict(Skill.objects.filter(
                        game_id__in={game_id for game_id, _ in aliases},
                    ).values_list("game_id", "pk"))
                    SkillAlias.objects.bulk_create(
                        [SkillAlias(skill_id=pks[game_id], name=name) for game_id, name in aliases],
                        ignore_conflicts=True,
                    )
        # Per-row saves already fire the invalidation signal, but the invariant
        # is that a bulk writer drops the cache itself, so this does too.
        public_payload_cache.invalidate()
        pvp_catalogue_cache.invalidate()
        pvp_guide_cache.invalidate()
        skills_cache.invalidate()
        # A skill's condition places its zones on every course map.
        course_zones_cache.invalidate()
        return written

    def _report_skill_notes(self, plan):
        """The skill plan's JP-only count and new aliases, and the spark plan's
        unknown kinds, when there are any."""
        if plan.get("skipped_kinds"):
            self.stdout.write(self.style.WARNING(
                f"    {plan['skipped_kinds']} of a kind models/spark.py doesn't name yet, skipped"
            ))
        if plan.get("jp_only"):
            self.stdout.write(f"    {plan['jp_only']} are JP-only skills, kept out of the team builder")
        if plan.get("aliases"):
            self.stdout.write(f"    {len(plan['aliases'])} replaced name(s) kept as aliases")
        if plan.get("gametora_aliases"):
            self.stdout.write(
                f"    {len(plan['gametora_aliases'])} GameTora name(s) added as search aliases"
            )
        for game_id, name, other in plan.get("gametora_clashes", []):
            # Still added: resolve_names ranks shown names before aliases, so
            # the other skill keeps the name. Listed so a person can look.
            self.stdout.write(self.style.WARNING(
                f"    GameTora's name for {game_id}, {name!r}, is also skill {other}'s name"
            ))

    def _report_jp_plan(self, plan, verb, dry_run):
        """Report the JP pass's two plan kinds and the story events; False for any other plan."""
        lines = next((report for key, report, _ in _MODULE_PLANS if plan.get(key)), None)
        if lines is not None:
            for line, warning in lines(plan, dry_run):
                self.stdout.write(self.style.WARNING(line) if warning else line)
            return True
        if plan.get("notice"):
            self.stdout.write(f"\n{plan['label']}:")
            for line in plan["lines"]:
                self.stdout.write(self.style.WARNING(f"    {line}"))
            return True
        if plan.get("evolution"):
            self.stdout.write(
                f"\nevolutions: {verb.lower()} {len(plan['changed'])} base link(s), "
                f"{'would replace' if dry_run else 'replacing'} the conditions of "
                f"{len(plan['conditions'])}, already current {plan['unchanged']}"
            )
            for line in plan["missing"]:
                self.stdout.write(self.style.WARNING(f"    {line}"))
            return True
        return False

    def _report(self, plans, dry_run):
        verb = "Would update" if dry_run else "Updating"
        for plan in plans:
            label = plan["label"]
            created = plan.get("created")
            if self._report_jp_plan(plan, verb, dry_run):
                continue
            if plan.get("junction"):
                self.stdout.write(
                    f"\n{label}s: {'would add' if dry_run else 'adding'} {len(created)}, "
                    f"{verb.lower()} {len(plan['changed'])}, already current {plan['unchanged']}"
                )
                removals = [  # superseded_uma_skills: borrowed from JP, replaced by global since
                    f"{'would remove' if dry_run else 'removing'} {row.uma.game_id} level {row.level} "
                    f"skill {row.skill.game_id}: JP's, global has replaced it" for row in plan["removed"]
                ]
                for line in removals + plan["missing"]:
                    self.stdout.write(self.style.WARNING(f"    {line}"))
                continue
            if created is not None:
                # Skills: created rather than reported missing.
                self.stdout.write(
                    f"\n{label}s: {verb.lower()} {len(plan['changed'])}, "
                    f"{'would create' if dry_run else 'creating'} {len(created)}, "
                    f"already current {plan['unchanged']}"
                )
                if plan.get("ahead"):
                    self.stdout.write(
                        f"    {plan['ahead']} of them are text the client shipped ahead of "
                        f"release: the JP client's structure when the JP snapshot has it, "
                        f"else rarity and tier are guesses until global defines them"
                    )
                self._report_skill_notes(plan)
            else:
                self.stdout.write(
                    f"\n{label}s: {verb.lower()} {len(plan['changed'])}, "
                    f"already current {plan['unchanged']}, "
                    f"not in database {len(plan['missing'])}, "
                    f"name mismatch {len(plan['mismatched'])}"
                )
            for row, diff in plan["changed"]:
                columns = ", ".join(sorted(diff))
                self.stdout.write(f"    pk={row.pk:<5} {row.name[:40]:<40} {columns}")
            if plan["missing"]:
                self.stdout.write(self.style.WARNING(
                    f"  Not in database ({len(plan['missing'])}); add through the admin, "
                    "with an image, and re-run:"
                ))
                for line in plan["missing"]:
                    self.stdout.write(f"    {line}")
            if plan["mismatched"]:
                self.stdout.write(self.style.WARNING(
                    f"  Name mismatch ({len(plan['mismatched'])}); left alone:"
                ))
                for line in plan["mismatched"]:
                    self.stdout.write(f"    {line}")
