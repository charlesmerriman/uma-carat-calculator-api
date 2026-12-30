"""
extract_master_snapshot.py

Reads a game client's own database (master.mdb, a plain SQLite file the Steam
client downloads on every update) and writes the slice this project needs as
JSON. The JSON is COMMITTED; the mdb is not. That is the point:
`manage.py import_game_data` reads the JSON, so every import is reviewable as a
diff and reproducible on a machine without the game.

Two regions, one reader. `--region global` (the default) reads the global
client into scripts/data/master_snapshot/. `--region jp` reads a JP mdb into
scripts/data/jp_snapshot/: the same files, in Japanese, for the skills, outfits
and cards global doesn't have yet. Nobody here runs the JP client, so its mdb
comes from a teammate: since 2026-12-01 the master.mdb itself (read as it is,
with `--skill-icons` for the icons the game leaves blank), before that a CSV
export rebuilt into one first (scripts/jp_export_to_mdb.py).
The two share ids: every global skill exists in JP under the same id (checked
2026-10-23), which is what lets the import match them.

What comes out, one file per concern (all sorted by id, so re-runs diff cleanly):

  meta.json           region, when, from which mdb (size, mtime), and row counts;
                      from the CDN, the version and the master entry's size and
                      hash instead of the mtime (what the daily check compares)
  skills.json         every skill: name, description, rarity, white/gold group,
                      icon, skill point cost, activation conditions, and the
                      raw `effects` (see effect_slots)
  skill_text_ahead.json  global only: skills the client has official English
                      text for but does not define yet: id, name, description
  cards.json          every uma outfit ("card"): names, initial stars, running
                      style, growth bonuses, per-star stats + aptitudes, and
                      the race dress she wears at her top star (race_dresses)
  card_skills.json    which skills each outfit has: unique / innate / awakening
  support_cards.json  every support card: names, rarity, type, character, and
                      a group card's `members` (the umas it stands for)
  support_hints.json  which skills each support card can teach (hints)
  evolutions.json     evolved skills: whose they are, what they evolve from
                      when the game says, and the conditions that unlock them
                      (see extract_evolutions). Empty lists on global so far
  evolution_condition_text.json  global only: the official English text of
                      evolution conditions, keyed by condition id. Like skill
                      names, this text ships before global has the conditions
  objectives.json     each character's career goals on the default route (see
                      extract_objectives). A race goal's name is in the
                      client's language, so the JP file's are Japanese; the
                      import names those from race_names.json
  race_names.json     global only: every race instance's English name, by id
                      (text_data 28), for naming a JP route's races
  support_effects.json  every support card's effects as the game states them:
                      each effect's value at the levels the game names, and
                      the unique effect (see extract_support_effects)
  support_effect_types.json  global only: each effect type's English name and
                      help text ("Friendship Bonus", "Increases the
                      effectiveness of Friendship Training")
  sparks.json         global only: every spark (the game's "factor"), what a
                      veteran's export lists by id: kind, stars and name
  race_links.json     jp only: each CM's and LoH's course id and race
                      conditions, by number, which the admin's "Link courses"
                      reads (see extract_race_links)
  campaigns.json      every campaign: id, start, end (extract_campaigns), which
                      ties a mission logo to its event. A half-TP or a
                      multiplied-rewards campaign also says its effect and
                      value (calculatorapi/career_periods.py reads those)
  story_events.json   every story event: name, start, end, claim deadline,
                      rewards and the free cards it gives (see
                      extract_story_events). Global's are the events it has
                      run; JP's the ones still to come
  free_card_events.json  the other events that give free cards: main story
                      chapters, anniversary missions and fan events, with
                      their dates and the cards and umas they give (see
                      extract_free_card_events)
  support_gachas.json every support gacha with an SR or R rate-up: id, start,
                      end and each rate-up card with its rarity and odds (see
                      extract_support_gachas). The import adds the SRs and Rs
                      to the site's banner with the same day and SSRs
  gachas.json         global only: every banner the game has ever run, the paid
                      one-time and guaranteed ticket ones included, by the
                      game's id (see extract_gachas)
  outside_gacha.json  JP only: the game ids of the umas and support cards that
                      are in no gacha at all, given by events and story
                      chapters (see extract_outside_gacha)
  gacha_pools.json    every normal and "10 Select 2" banner's pool: each
                      rarity's chance, the featured cards and what joined or
                      left since the pool before (see extract_gacha_pools).
                      Served by the API, with no import and no model
  hint_book_stock.json  the hint books no event pays: what the monthly shops
                      sell and a Training Pass and the weekly transfers
                      give, one entry per change of the amounts, and the
                      one-offs (see extract_hint_book_stock)
  characters.json     each character's two UI colours (see extract_characters).
                      Writing it also rewrites the API's merged copy,
                      calculatorapi/data/character_colours.json
  trainings.json      global only: what each training gives in each scenario, at
                      facility levels 1 and 5, the two the file holds (see
                      extract_trainings). The API joins them with the levels
                      between (calculatorapi/trainings.py)
  team_trials.json    global only: Team Trials' rule tables (see
                      extract_team_trials): the score lines, the bonuses, the
                      aptitude rates, the Team Rank steps and the classes. The
                      one of two files the API serves as it is, with no import
                      and no model (calculatorapi/team_trials_rules.py)
  affinity.json       global only: what the game's affinity (the △ ○ ◎ between
                      a trainee and her legacies) is built from (see
                      extract_affinity): the relation groups with their points
                      and members, the three bands, and every win saddle with
                      its group and grade. Served as it is, like
                      team_trials.json (GET /team-trials/affinity)

What the ids encode, because the import asserts on it:

  uma card id   100101  = character 1001, outfit 01   (character = id // 100)
  support id    30024   = leading digit is rarity: 1 R, 2 SR, 3 SSR
  unique skill  100011  = character 1001's base-outfit unique. ★1/★2 characters
                          carry a weaker rarity-3 unique (10271) until ★3, when
                          the rarity-4 one (100271) replaces it.
  white / gold  share skill_data.group_id; group_rate is the tier:
                          1 white, 2 gold, -1 the "×" penalty version

Two places the schema is not what it looks like:

  * card_rarity_data.skill_set is NOT a skill id. It keys the `skill_set` table,
    whose skill_id1 is the unique skill that star level carries.
  * single_mode_hint_gain is keyed per card by `support_card_id`, not by the
    card's `skill_set_id` (which several cards of one character share as
    `hint_id`). Rows with hint_gain_type 1 are stat hints and are skipped.

The global client defines nothing that has not released on global, with one
exception: four JP-only support cards (30058 to 30061) sit in support_card_data
dated 2099-01-01, which is why each card carries its start_date. Its TEXT
runs ahead, though: the names and descriptions of upcoming skills ship before
their definitions, and skill_text_ahead.json carries them. Tutorial cards (ids
above 9,000,000, default_rarity 0) are skipped. Evolved skills (rarity 6) exist
only in JP so far; global's `skill_upgrade_*` tables are empty.

Run from backend/:
    python scripts/extract_master_snapshot.py --dry-run     # counts only
    python scripts/extract_master_snapshot.py               # write the JSON
    python scripts/extract_master_snapshot.py --mdb /path/to/master.mdb
    python scripts/extract_master_snapshot.py --cdn-version 10008795   # no install needed
    python scripts/extract_master_snapshot.py --region jp --mdb /tmp/jp/master.mdb
    python scripts/extract_master_snapshot.py --region jp --mdb /tmp/jp/master.mdb \\
        --skill-icons /tmp/jp/skill_data_processed.csv   # a raw JP mdb: fill its blank icons
    python scripts/extract_master_snapshot.py --region jp --cdn-token 10021500:TRxCkLAWpLLM \\
        --keep-icons                                     # JP from its CDN (the daily check)
"""

# One reader per concern in one file, so the run order and the meta counts live
# beside every reader; past 1,000 lines since the story events (2026-11-17).
# pylint: disable=too-many-lines

import argparse
import csv
import datetime
import json
import re
import sqlite3
import tempfile
from pathlib import Path

DEFAULT_MDB = Path("/mnt/c/Users/Zac82/AppData/LocalLow/Cygames/Umamusume/master/master.mdb")
# Per region. JP has no default mdb: it is always a rebuilt export, wherever
# that was written.
DEFAULT_OUT = {
    "global": Path(__file__).parent / "data" / "master_snapshot",
    "jp": Path(__file__).parent / "data" / "jp_snapshot",
}

# text_data categories. The table is (category, index) -> text; index is the
# id of whatever the category describes.
TEXT_CARD_FULL = 4          # "[Special Dreamer] Special Week"
TEXT_CARD_TITLE = 5         # "[Special Dreamer]"
TEXT_CHARA_NAME = 6         # "Special Week", by character id
TEXT_SKILL_NAME = 47
TEXT_COMMAND_NAME = 55      # "Speed", by training command id (101, 102, ...)
TEXT_SKILL_DESC = 48
TEXT_SUPPORT_FULL = 75      # "[Get Lots of Hugs for Me] Oguri Cap"
TEXT_SUPPORT_TITLE = 76
TEXT_SUPPORT_CHARA = 77
TEXT_EVOLUTION_CONDITION = 290  # "Reach 600 Stamina", by skill_upgrade_condition.id
TEXT_SPARK_NAME = 147       # "Speed", "Oka Sho", by succession_factor.factor_id
TEXT_RACE_INSTANCE = 28     # "Kisaragi Sho", by race_instance.id
TEXT_EFFECT_NAME = 151      # "Friendship Bonus", by support_card_effect_table.type
TEXT_EFFECT_HELP = 154      # "Increases the effectiveness of Friendship Training", by the same type
TEXT_UNIQUE_EFFECT = 155    # "Guts Bonus and Initial Guts", by support card id

# succession_factor.factor_type -> what the spark is, read from the global
# client on 2026-10-27: 1 the five stats (blue in the game), 2 the surface,
# distance and style aptitudes (pink), 3 an outfit's unique skill (green), 4 a
# white skill, 5 a race won, 6 a training scenario, 7 the Carnival bonus. A
# type the game adds later is written as its number, so a review sees it and
# the import skips it until it has a name here.
SPARK_KINDS = {1: "stat", 2: "aptitude", 3: "unique", 4: "skill", 5: "race", 6: "scenario", 7: "carnival"}

TUTORIAL_CARD_MIN_ID = 9_000_000

RUNNING_STYLES = {1: "front", 2: "pace", 3: "late", 4: "end"}

# support_card_data.command_id is the training command the card boosts; 0 with
# support_card_type 2 is a friend card and 3 a group card. Which stat a command
# id means is READ FROM THE GAME (TEXT_COMMAND_NAME), never listed here: the ids
# are not in stat order (102 is Power, 103 Guts, 105 Stamina), and a hand-typed
# table had three of the five wrong until 2026-09-17, which put every stamina,
# power and guts card under the wrong type.
STAT_TYPES = {"speed", "stamina", "power", "guts", "wit"}
# The words each client's TEXT_COMMAND_NAME uses for those five stats. Global's
# are the type names themselves; JP's are the game's Japanese ones.
STAT_WORDS = {
    "global": {name: name for name in STAT_TYPES},
    "jp": {"スピード": "speed", "スタミナ": "stamina", "パワー": "power", "根性": "guts", "賢さ": "wit"},
}
SUPPORT_CARD_TYPES = {2: "friend", 3: "group"}

HINT_GAIN_SKILL = 0   # hint_value_1 is a skill id; type 1 rows are stat hints

# Story events (extract_story_events). text_data 189 is a story event's name,
# by story_event_id. A reward is (item_category, item_id): read off the
# client's own text_data 23 item names on 2026-11-17 (43 "Carats", 41 "Trainee
# Scout Ticket", 111 "Support Card Scout Ticket", 149 "Rainbow Crystal Shard",
# 150 "Gold Crystal Shard"; 2026-12-26: 160 "Book of Hints", 161 "Textbook of
# Hints", 162 "Rare Book of Hints", 163 "Rare Textbook of Hints"); category 51
# is a support card, by its id.
TEXT_STORY_EVENT_NAME = 189
STORY_EVENT_REWARDS = {
    "carats": (90, 43),
    "uma_tickets": (40, 41),
    "support_tickets": (40, 111),
    "ssr_shards": (164, 149),
    "sr_shards": (164, 150),
    "hint_books": (11, 160),
    "hint_textbooks": (11, 161),
    "rare_hint_books": (11, 162),
    "rare_hint_textbooks": (11, 163),
}
STORY_EVENT_CARD_REWARD = 51

# The other free card events (extract_free_card_events). An item category of 51
# is a support card and 50 an uma, both by id. text_data 93 names a main story
# chapter by its part id ("Chapter 3", "Finale Part 2"), 187 a mission event by
# its event_id ("1st Anniversary Celebration Missions\nPart 2"), 248 a fan
# event by its id ("Top Umadol Project"); all three read off the Global client
# on 2026-11-20. Mission event 28 is the permanent replay of old story events,
# whose cards belong to those events, so it is skipped.
FREE_REWARD_TYPES = {51: "card", 50: "uma"}
TEXT_MAIN_STORY_CHAPTER = 93
TEXT_MISSION_EVENT = 187
TEXT_FAN_EVENT = 248
# A gacha's own title ("Spotlight Pretty Derby Scout"), by gacha_data.id.
TEXT_GACHA_NAME = 26
TEXT_SCENARIO_NAME = 119    # "Unity Cup: Shine On, Team Spirit!", by single_mode_scenario.id
# gacha_data.type -> what kind of banner it is, read off the Global client on
# 2026-12-26: 3 the normal banners, 5 the paid ones each player can pull once,
# 2 the guaranteed ticket scouts. 1 is the tutorial's, never written. A type
# the game adds later comes out as "other", which is still a banner with a
# title a player can keep a record of.
GACHA_TUTORIAL = 1
GACHA_KINDS = {3: "rate_up", 5: "paid_once", 2: "ticket"}
STORY_EVENT_REPLAY_MISSIONS = 28
# A main story part dated before this was in the game at launch (the client
# dates parts 1 and 2 to 2017), so it carries no start of its own.
LAUNCH_CUTOFF = datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc)
# The gacha tables date the banners that were there from the start to 2021 and
# 2023, before Global existed, and the ones with no end to 2050. Neither is a
# real date, so extract_gachas writes none.
GLOBAL_LAUNCH = datetime.datetime(2025, 6, 26, tzinfo=datetime.timezone.utc)
NO_END = datetime.datetime(2049, 1, 1, tzinfo=datetime.timezone.utc)
# mission_data's dates are text in the client's own clock: Global's starts read
# 22:00:00, the UTC reset, and JP's read 12:00:00, noon in Japan.
MISSION_TEXT_ZONE = {
    "global": datetime.timezone.utc,
    "jp": datetime.timezone(datetime.timedelta(hours=9)),
}


# The game's column names for the five stats, in the order this project uses.
STAT_COLUMNS = (("speed", "speed"), ("stamina", "stamina"), ("power", "pow"),
                ("guts", "guts"), ("wit", "wiz"))


def stat_block(row, prefix):
    """{speed, stamina, power, guts, wit} read from `<prefix><game column>`."""
    return {ours: row[f"{prefix}{theirs}"] for ours, theirs in STAT_COLUMNS}


def text_map(conn, category):
    """{index: text} for one text_data category."""
    rows = conn.execute(
        'SELECT "index", text FROM text_data WHERE category = ?', (category,)
    )
    return dict(rows.fetchall())


# How many (precondition, condition) slots effect_slots reads. Global's
# skill_data has two; JP's grew a third (the columns on 2026-10-26, the first
# skill to fill them on 2026-12-01).
SKILL_SLOTS = (1, 2, 3)


def slot_condition(row, n):
    """Slot n's condition; "" when this client's skill_data has no such slot."""
    return row[f"condition_{n}"] if f"condition_{n}" in row.keys() else ""


def check_slot_shape(row):
    """
    Stop on a skill whose slots don't look like the ones effect_slots reads,
    rather than drop or misread part of it.

    The import pairs `effects[n - 1]` with `condition_n` by position, so a slot
    may only exist when every slot before it does, and a slot is known by its
    condition (no row has abilities in a later slot without one). A fourth
    slot would be new columns nobody has looked at yet.
    """
    keys = row.keys()
    after_last = SKILL_SLOTS[-1] + 1
    if f"condition_{after_last}" in keys and (
            row[f"condition_{after_last}"] or row[f"ability_type_{after_last}_1"]):
        raise SystemExit(
            f"skill {row['id']} uses skill_data's slot {after_last}; extend SKILL_SLOTS before extracting"
        )
    for n in SKILL_SLOTS[2:]:
        if f"condition_{n}" not in keys:
            continue
        if row[f"ability_type_{n}_1"] and not row[f"condition_{n}"]:
            raise SystemExit(f"skill {row['id']} has slot {n} abilities with no condition_{n}")
        if row[f"condition_{n}"] and not row[f"condition_{n - 1}"]:
            raise SystemExit(f"skill {row['id']} fills slot {n} but not slot {n - 1}")


def load_skill_icons(conn, csv_path):
    """
    {skill id: icon_id} for the skills whose icon the mdb leaves at 0, read
    from a teammate's `skill_data_processed.csv`.

    JP's skill_data has icon_id 0 on some released skills (227 on 2026-12-01),
    which the game draws some other way; the teammate's processed CSV is the same
    table with those filled in. scripts/jp_export_to_mdb.py loads it AS
    skill_data when the mdb is rebuilt from a CSV export. A raw mdb has no
    such step, so the icons come in here.

    The CSV is someone else's file and may be from another day than the mdb,
    so it is only trusted when it is provably the same table: the same ids,
    the same columns, and every value equal apart from icon_id. Anything else
    stops the extract. Only an icon the mdb leaves at 0 is ever filled.
    """
    with open(csv_path, newline="", encoding="utf-8-sig") as handle:
        processed = {int(row["id"]): row for row in csv.DictReader(handle)}
    rows = {row["id"]: row for row in conn.execute("SELECT * FROM skill_data")}
    if set(processed) != set(rows):
        raise SystemExit(
            f"{csv_path} is not this mdb's skill_data: "
            f"{len(set(rows) - set(processed))} skill(s) missing from it, "
            f"{len(set(processed) - set(rows))} the mdb doesn't have"
        )
    icons = {}
    for skill_id, row in rows.items():
        theirs = processed[skill_id]
        if set(theirs) != set(row.keys()):
            raise SystemExit(f"{csv_path} has different columns from this mdb's skill_data")
        for column in row.keys():
            # A CSV holds text only; NULL is written as nothing.
            ours = "" if row[column] is None else str(row[column])
            if column == "icon_id":
                if row[column] and ours != theirs[column]:
                    raise SystemExit(f"{csv_path} changes skill {skill_id}'s icon, which the mdb already sets")
            elif ours != theirs[column]:
                raise SystemExit(
                    f"{csv_path} is not this mdb's skill_data: skill {skill_id}'s {column} differs"
                )
        if not row["icon_id"] and int(theirs["icon_id"] or 0):
            icons[skill_id] = int(theirs["icon_id"])
    print(f"Filled {len(icons)} blank skill icon(s) from {csv_path}")
    return icons


def kept_icons(conn, skills_path):
    """
    {skill id: icon_id} for the skills whose icon the mdb leaves at 0, from the
    COMMITTED skills.json: the icons an earlier refresh filled from the
    teammate's CSV (load_skill_icons), carried forward. The daily check can't
    reach that CSV (it lives in someone's Drive), so it keeps what was filled
    before; a skill new since then stays at 0, and the check's PR says which.
    Only a blank is ever filled, so the game's own icon always wins.
    """
    path = Path(skills_path)
    if not path.is_file():
        return {}
    before = {skill["id"]: skill["icon_id"] for skill in json.loads(path.read_text(encoding="utf-8"))}
    blank = [row["id"] for row in conn.execute("SELECT id FROM skill_data WHERE icon_id = 0")]
    icons = {skill_id: before[skill_id] for skill_id in blank if before.get(skill_id)}
    print(f"Kept {len(icons)} skill icon(s) from {path}; {len(blank) - len(icons)} still blank")
    return icons


def extract_skills(conn, icons=None):
    icons = icons or {}
    names = text_map(conn, TEXT_SKILL_NAME)
    descriptions = text_map(conn, TEXT_SKILL_DESC)
    costs = dict(conn.execute(
        "SELECT id, need_skill_point FROM single_mode_skill_need_point"
    ).fetchall())

    skills = []
    for row in conn.execute("SELECT * FROM skill_data ORDER BY id"):
        check_slot_shape(row)
        skill = {
            "id": row["id"],
            "name": names.get(row["id"], ""),
            "description": descriptions.get(row["id"], ""),
            "rarity": row["rarity"],
            "group_id": row["group_id"],
            "group_rate": row["group_rate"],
            # 0 on some JP skills; `--skill-icons` fills those (load_skill_icons).
            "icon_id": row["icon_id"] or icons.get(row["id"], 0),
            "skill_category": row["skill_category"],
            # Uniques and a handful of white/gold skills have no cost row.
            "cost": costs.get(row["id"]),
            "precondition_1": row["precondition_1"],
            "condition_1": row["condition_1"],
            "precondition_2": row["precondition_2"],
            "condition_2": row["condition_2"],
        }
        # A later slot's pair is written only on a skill that fills it, so a
        # two-slot skill's entry is what it always was (and global's file
        # doesn't change). The import reads a missing pair as "".
        for n in SKILL_SLOTS[2:]:
            if slot_condition(row, n):
                skill[f"precondition_{n}"] = row[f"precondition_{n}"]
                skill[f"condition_{n}"] = row[f"condition_{n}"]
        # 1: the skill rolls against wit before it fires; 0: it always
        # fires once its condition holds (zephyr's horse notes, tentative).
        skill["activate_lot"] = row["activate_lot"]
        skill["effects"] = effect_slots(row)
        skills.append(skill)
    return skills


def effect_slots(row):
    """
    What a skill does, in the game's raw numbers, one entry per condition slot.

    skill_data has up to three slots (SKILL_SLOTS; global has two), each a
    (precondition, condition) pair with its own duration, cooldown and up to
    three abilities. Slot 2 exists only when condition_2 does, and slot 3 only
    when condition_3 does (no row has a later slot's abilities without its
    condition, 2026-12-01; check_slot_shape stops on one that does). The
    first skill with three is JP's 100751 (2026-12-01): each part waits for
    the one before it.

    Kept VERBATIM, like the condition strings: the site's readable effect text
    is built from these in code (calculatorapi/skill_text.py), so a better
    wording never needs a re-extract. The units, from zephyr's horse notes:
    `duration` and `cooldown` are tenths of a millisecond (÷ 10,000 = seconds),
    and most ability values are ÷ 10,000 too, per `type`. A `*_usage` column
    says how the game scales the number (1 = as is).
    """
    slots = []
    for n in SKILL_SLOTS:
        if n > 1 and not slot_condition(row, n):
            break
        abilities = []
        for m in (1, 2, 3):
            ability_type = row[f"ability_type_{n}_{m}"]
            if not ability_type:
                continue
            abilities.append({
                "type": ability_type,
                "value": row[f"float_ability_value_{n}_{m}"],
                "value_usage": row[f"ability_value_usage_{n}_{m}"],
                "value_level_usage": row[f"ability_value_level_usage_{n}_{m}"],
                "additional_activate_type": row[f"additional_activate_type_{n}_{m}"],
                "target_type": row[f"target_type_{n}_{m}"],
                "target_value": row[f"target_value_{n}_{m}"],
            })
        slots.append({
            "duration": row[f"float_ability_time_{n}"],
            "duration_usage": row[f"ability_time_usage_{n}"],
            "cooldown": row[f"float_cooldown_time_{n}"],
            "abilities": abilities,
        })
    return slots


def extract_skill_text_ahead(conn, skills):
    """
    Skills the client has English text for but does not define yet.

    The global client ships the text of upcoming content ahead of the content
    itself: on 2026-10-14 its name table held 1,122 skills against 734
    `skill_data` rows. The other 388 carry the official English name AND
    description: the next months of uniques with their inherited copies,
    general skills from cards to come, two evolved skills per outfit (nine-digit
    ids), and event bonus skills (seven-digit ids). All of it is written here,
    as the game has it; import_game_data decides which kinds become rows.
    """
    names = text_map(conn, TEXT_SKILL_NAME)
    descriptions = text_map(conn, TEXT_SKILL_DESC)
    defined = {skill["id"] for skill in skills}
    return [
        {"id": skill_id, "name": names[skill_id], "description": descriptions.get(skill_id, "")}
        for skill_id in sorted(names)
        if skill_id not in defined and names[skill_id].strip()
    ]


# main_story_data.add_reward_category_1 for an outfit (51 is a support card,
# 90 an item). Every story chapter that gives one also dates it, through its
# part's start_date.
MAIN_STORY_OUTFIT_REWARD = 50


def first_release_dates(conn):
    """
    {outfit id: when it first became obtainable on this region}, the earliest
    of the gachas that offer it and the main story chapters that give it, or
    None when the database has neither table set (the JP mdb rebuilt from a
    CSV export). An outfit is obtainable either way: [Ruler of Japan] Special
    Week is on no gacha and is the reward of main story Part 7 (2026-06-25;
    the owner, 2026-11-14: "obtainable right now"). gacha_available.card_type
    1 is an outfit, 2 a support card. The client dates its "not released here"
    gachas 2099-01-01, so the minimum is a real gacha whenever there is one.
    """
    tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    sources = []
    if {"gacha_available", "gacha_data"} <= tables:
        sources.append(("""
            SELECT a.card_id, g.start_date
            FROM gacha_available a JOIN gacha_data g ON g.id = a.gacha_id
            WHERE a.card_type = 1
        """, ()))
    if {"main_story_data", "main_story_part"} <= tables:
        sources.append(("""
            SELECT d.add_reward_id_1, p.start_date
            FROM main_story_data d JOIN main_story_part p ON p.id = d.part_id
            WHERE d.add_reward_category_1 = ?
        """, (MAIN_STORY_OUTFIT_REWARD,)))
    if not sources:
        return None
    first = {}
    for query, params in sources:
        for card_id, start in conn.execute(query, params):
            first[card_id] = min(start, first.get(card_id, start))
    return first


def race_dresses(conn):
    """{card id: the race dress of the outfit's top star}.

    card_rarity_data carries a dress per star: a ★1/★2 outfit races in the
    common tracksuit (dress 101) until ★3, and from ★3 up every row of a card
    names its own outfit. So the top star's row is the outfit's dress. It is
    usually the card id, but not always: card 102602 races in dress 102613 and
    100402 in 100430, which is why the icon linker reads this and never the id.
    """
    dresses = {}
    # Ordered by star, so each card ends on its top star's row.
    for card_id, dress_id in conn.execute(
        "SELECT card_id, race_dress_id FROM card_rarity_data ORDER BY card_id, rarity"
    ):
        dresses[card_id] = dress_id
    return dresses


def extract_cards(conn):  # pylint: disable=too-many-locals
    """Outfits with their per-star rows. Also returns the unique-skill rows."""
    full_names = text_map(conn, TEXT_CARD_FULL)
    titles = text_map(conn, TEXT_CARD_TITLE)
    chara_names = text_map(conn, TEXT_CHARA_NAME)

    # skill_set.id -> the unique skill that set carries (skill_id1).
    unique_by_set = dict(conn.execute("SELECT id, skill_id1 FROM skill_set").fetchall())

    rarity_rows = {}
    for row in conn.execute("SELECT * FROM card_rarity_data ORDER BY card_id, rarity"):
        rarity_rows.setdefault(row["card_id"], []).append({
            "star": row["rarity"],
            "unique_skill_id": unique_by_set.get(row["skill_set"]),
            "stats": stat_block(row, ""),
            "max_stats": stat_block(row, "max_"),
            # The game's 1..8 scale: G F E D C B A S.
            "aptitude": {
                "turf": row["proper_ground_turf"], "dirt": row["proper_ground_dirt"],
                "short": row["proper_distance_short"], "mile": row["proper_distance_mile"],
                "medium": row["proper_distance_middle"], "long": row["proper_distance_long"],
                "front": row["proper_running_style_nige"],
                "pace": row["proper_running_style_senko"],
                "late": row["proper_running_style_sashi"],
                "end": row["proper_running_style_oikomi"],
            },
        })

    first_release = first_release_dates(conn)
    dresses = race_dresses(conn)

    cards, card_skills = [], []
    for row in conn.execute("SELECT * FROM card_data ORDER BY id"):
        card_id = row["id"]
        if card_id >= TUTORIAL_CARD_MIN_ID:
            continue
        stars = rarity_rows.get(card_id, [])
        cards.append({
            "id": card_id,
            "chara_id": row["chara_id"],
            "chara_name": chara_names.get(row["chara_id"], ""),
            "name": full_names.get(card_id, ""),
            "title": titles.get(card_id, ""),
            "default_rarity": row["default_rarity"],
            "running_style": RUNNING_STYLES.get(row["running_style"], str(row["running_style"])),
            "growth": stat_block(row, "talent_"),
            # The outfit she races in at her top star (race_dresses). Not the
            # card id: link_borderless_art --kind trained joins the game's
            # trained_chr_icon_<character>_<dress>_<variant> files on it.
            "race_dress_id": dresses.get(card_id),
            "stars": stars,
            # When the outfit first became obtainable on this region (a gacha
            # or a main story reward), as unix seconds: card_data carries no
            # date of its own, unlike support_card_data. None for an outfit
            # nothing in the client gives yet, so it is not out.
            # import_game_data reads this for Uma.global_release_at. Absent on
            # a client with neither table set.
            **({"start_date": first_release.get(card_id)} if first_release is not None else {}),
        })

        # Unique skills: one row per distinct skill, at the first star that
        # carries it. A ★3 card has one; a ★1/★2 card has two (see docstring).
        seen = set()
        for star in stars:
            skill_id = star["unique_skill_id"]
            if skill_id and skill_id not in seen:
                seen.add(skill_id)
                card_skills.append({
                    "card_id": card_id, "skill_id": skill_id,
                    "source": "unique", "level": star["star"],
                })

        # Innate (need_rank 0) and awakening (need_rank 2..5) skills.
        for skill_id, need_rank in conn.execute("""
            SELECT skill_id, need_rank FROM available_skill_set
            WHERE available_skill_set_id = ? ORDER BY need_rank, skill_id
        """, (row["available_skill_set_id"],)):
            card_skills.append({
                "card_id": card_id, "skill_id": skill_id,
                "source": "innate" if need_rank == 0 else "awakening",
                "level": need_rank or None,
            })

    return cards, card_skills


def extract_support_cards(conn, region="global"):
    full_names = text_map(conn, TEXT_SUPPORT_FULL)
    titles = text_map(conn, TEXT_SUPPORT_TITLE)
    chara_names = text_map(conn, TEXT_SUPPORT_CHARA)

    # {101: "speed", ...} in the game's own words, kept to the five stats so an
    # unrelated command name can never become a card type.
    stat_words = STAT_WORDS[region]
    command_types = {
        command_id: stat_words[name.lower()]
        for command_id, name in text_map(conn, TEXT_COMMAND_NAME).items()
        if name.lower() in stat_words
    }
    if set(command_types.values()) != STAT_TYPES:
        raise SystemExit(
            f"text_data category {TEXT_COMMAND_NAME} no longer names all five training "
            f"commands (found {sorted(command_types.values())}); check the category id"
        )

    # A group card stands for several umas, and each counts as that uma's card
    # in a deck (no Team Sirius in Special Week's deck, nor beside her own
    # card). support_card_data.chara_id files the card under ONE of them, so
    # support_card_group is the only place the rest are named. Kept in the
    # game's row order, as character names (category 6, by character id): the
    # team builder matches cards to umas by name, see utils/pvpTeams.ts.
    person_names = text_map(conn, TEXT_CHARA_NAME)
    members = {}
    for card_id, chara_id in conn.execute(
        "SELECT support_card_id, chara_id FROM support_card_group ORDER BY support_card_id, id"
    ):
        if not person_names.get(chara_id):
            raise SystemExit(
                f"support_card_group lists character {chara_id} for card {card_id}, "
                f"which text_data category {TEXT_CHARA_NAME} does not name"
            )
        members.setdefault(card_id, []).append(person_names[chara_id])

    cards = []
    for row in conn.execute("SELECT * FROM support_card_data ORDER BY id"):
        card_id = row["id"]
        card = {
            "id": card_id,
            "chara_id": row["chara_id"],
            "chara_name": chara_names.get(card_id, ""),
            "name": full_names.get(card_id, ""),
            "title": titles.get(card_id, ""),
            "rarity": row["rarity"],
            "card_type": (
                command_types.get(row["command_id"])
                or SUPPORT_CARD_TYPES.get(row["support_card_type"], "?")
            ),
            "skill_set_id": row["skill_set_id"],
            # When the card comes out on this region, as unix seconds. The
            # global client carries a few JP-only cards dated 2099-01-01, its
            # "not released here" mark, so being in the table is not being
            # out (import_game_data reads this for global_release_at).
            "start_date": row["start_date"],
        }
        # Group cards only, so the other 260 rows diff the same as before.
        if card["card_type"] == "group":
            if card_id not in members:
                raise SystemExit(
                    f"group card {card_id} has no support_card_group rows; "
                    "check the table, or the team builder loses its deck rule"
                )
            card["members"] = members[card_id]
        cards.append(card)

    hints = [
        {"support_card_id": card_id, "skill_id": skill_id, "hint_group": group}
        for card_id, skill_id, group in conn.execute("""
            SELECT support_card_id, hint_value_1, hint_group
            FROM single_mode_hint_gain WHERE hint_gain_type = ?
            ORDER BY support_card_id, hint_group, hint_value_1
        """, (HINT_GAIN_SKILL,))
    ]
    return cards, hints


def extract_sparks(conn):
    """
    Every spark: what a veteran passes on when she is a parent. Her export
    lists them as ids (`factor_info_array`, and each parent's), and this is
    what the ids mean. `stars` is the row's `rarity`, 1..3: the export's own
    `level` field is 0 on every spark and says nothing.
    """
    names = text_map(conn, TEXT_SPARK_NAME)
    return [
        {
            "id": row["factor_id"],
            "kind": SPARK_KINDS.get(row["factor_type"], str(row["factor_type"])),
            "stars": row["rarity"],
            "name": names.get(row["factor_id"], ""),
        }
        for row in conn.execute(
            "SELECT factor_id, factor_type, rarity FROM succession_factor ORDER BY factor_id"
        )
    ]


# single_mode_route_race.target_type: 1 is the character's own career goal; 3
# the scenario's finals (turns 74 to 78), the same for everyone, left out.
GOAL_TARGET = 1
# condition_type 1: run a race (condition_id is a single_mode_program id). The
# other kinds (2, 3, 7, 8, 9: 57 rows on 2026-11-12, kind 3 looks like a fan
# count) are extracted as they are, undecoded; the site shows none of them
# until one is confirmed (notes/encyclopedia-plan.md, PR 11).
RACE_GOAL = 1


def extract_objectives(conn):
    """
    Each character's career goals on the default route (scenario_id 0), in
    order: [{"chara_id", "goals": [{"turn", "kind", ...}]}]. A race goal names
    its race through the career program (text_data 28 by race instance, the
    client's own words), with the race's grade code and the placing needed
    (condition_value_1: 1 win, 2/3/5 that place or better, 0 just run it).
    Keyed by CHARACTER, as the game keys them: every outfit shares them.
    A race goal also carries its `race_instance_id`, the same id in both
    clients (1,978 checked against UmaTL's names, 2026-11-14), so a JP route
    can take Global's English name for the race.
    """
    names = text_map(conn, TEXT_RACE_INSTANCE)
    programs = {
        row["id"]: row for row in conn.execute(
            "SELECT p.id, p.race_instance_id, r.grade FROM single_mode_program p "
            "JOIN race_instance ri ON ri.id = p.race_instance_id JOIN race r ON r.id = ri.race_id"
        )
    }
    routes = conn.execute(
        "SELECT chara_id, race_set_id FROM single_mode_route WHERE scenario_id = 0 ORDER BY chara_id, priority"
    ).fetchall()
    found = []
    for route in routes:
        goals = []
        for row in conn.execute(
            "SELECT turn, condition_type, condition_id, condition_value_1, condition_value_2 "
            "FROM single_mode_route_race WHERE race_set_id = ? AND target_type = ? ORDER BY sort_id",
            (route["race_set_id"], GOAL_TARGET),
        ):
            goal = {"turn": row["turn"], "kind": row["condition_type"]}
            program = programs.get(row["condition_id"]) if row["condition_type"] == RACE_GOAL else None
            if program is not None:
                goal.update(race=names.get(program["race_instance_id"], ""), grade=program["grade"],
                            top=row["condition_value_1"], race_instance_id=program["race_instance_id"])
            else:
                goal.update(condition_id=row["condition_id"], value_1=row["condition_value_1"],
                            value_2=row["condition_value_2"])
            goals.append(goal)
        found.append({"chara_id": route["chara_id"], "goals": goals})
    return found


# support_card_effect_table's value columns and the card level each one names.
# A value of -1 means "the game names no value at this level".
EFFECT_LEVEL_COLUMNS = (("init", 1),) + tuple((f"limit_lv{level}", level) for level in range(5, 55, 5))
EFFECT_UNSET = -1
# A real card's id is five digits; the tutorial's copies sit above nine million.
TUTORIAL_CARD_IDS_FROM = 9_000_000


def extract_support_effects(conn, region="global"):
    """
    Each support card's effects, exactly as the game's tables state them:

      [{"id": 30001,
        "effects": [{"type": 1, "levels": {"1": 10, "25": 15, "30": 15, "45": 20}}, ...],
        "unique": {"level": 30, "effects": [{"type": 6, "value": 1}, {"type": 12, "value": 20}],
                   "text": "Guts Bonus and Initial Guts"}}]

    `effects` is support_card_effect_table: one row per card and effect type,
    with a value at SOME of the levels 1, 5, 10 ... 50. Only those named
    levels are kept. What the value is between two of them is not in the
    files: calculatorapi/support_effects.py works it out, by the rule checked
    against real cards, so the snapshot stays a copy of the game.

    `unique` is support_card_unique_effect: the level that unlocks it and up
    to two typed effects. A type of 100 or more is a conditional effect whose
    extra numbers (`params`) nobody here has decoded, so the page words a
    unique effect with the game's OWN sentence (text_data 155, by card id),
    which only the global client has in English. Null for a card with none.
    JP's file has level 1 for every card; support_effects.unlock() knows that
    isn't Global's.
    """
    if not has_table(conn, "support_card_effect_table"):
        return []
    sentences = text_map(conn, TEXT_UNIQUE_EFFECT) if region == "global" else {}
    uniques = {}
    for row in conn.execute("SELECT * FROM support_card_unique_effect ORDER BY id"):
        effects = []
        for slot in ("0", "1"):
            if row[f"type_{slot}"]:
                effect = {"type": row[f"type_{slot}"], "value": row[f"value_{slot}"]}
                params = [row[f"value_{slot}_{index}"] for index in range(1, 5)]
                if any(params):
                    effect["params"] = params
                effects.append(effect)
        unique = {"level": row["lv"], "effects": effects}
        if sentences.get(row["id"], "").strip():
            unique["text"] = sentences[row["id"]].strip()
        uniques[row["id"]] = unique

    cards = {}
    for row in conn.execute(
        "SELECT * FROM support_card_effect_table WHERE id < ? ORDER BY id, type", (TUTORIAL_CARD_IDS_FROM,)
    ):
        levels = {
            str(level): row[column] for column, level in EFFECT_LEVEL_COLUMNS if row[column] != EFFECT_UNSET
        }
        if levels:
            cards.setdefault(row["id"], []).append({"type": row["type"], "levels": levels})
    return [
        {"id": card_id, "effects": effects, "unique": uniques.get(card_id)}
        for card_id, effects in sorted(cards.items())
    ]


def extract_support_effect_types(conn):
    """[{"type": 1, "name": "Friendship Bonus", "help": "Increases the ..."}], the game's own English."""
    helps = text_map(conn, TEXT_EFFECT_HELP)
    return [
        {"type": effect_type, "name": name.strip(), "help": helps.get(effect_type, "").strip()}
        for effect_type, name in sorted(text_map(conn, TEXT_EFFECT_NAME).items())
        if name.strip()
    ]


def has_table(conn, name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone() is not None


# The four hint books, in the order every list of them uses (Book, Textbook,
# Rare Book, Rare Textbook), as STORY_EVENT_REWARDS names them.
HINT_BOOKS = tuple(STORY_EVENT_REWARDS[key] for key in (
    "hint_books", "hint_textbooks", "rare_hint_books", "rare_hint_textbooks",
))
# The shops that restock every month (item_exchange_top ids): Friend Points,
# the three Cleats and Club Points. A monthly row carries limit type 4; type 1
# is once ever.
MONTHLY_SHOPS = {
    "shop": 2000, "shop_rainbow": 7000, "shop_gold": 7001, "shop_silver": 7002, "shop_club": 8000,
}
SHOP_MONTHLY_LIMIT = 4
SHOP_ONCE_LIMIT = 1
# Shops whose once-ever rows are nobody else's. The Test Coin (11xxx) and
# anniversary (12xxx) shops are events on the site and pay their books there.
# The Club Point shop opened with one lot before its first monthly restock, and
# 1000 to 1999 are the limited Monies shops.
ONCE_SHOPS = {"shop_club_once": (8000, 8000), "monies_shop": (1000, 1999)}
# `odds` of a transfer reward that is always given.
CERTAIN = 1000000


def _hint_book_amounts(rows):
    """[books, textbooks, rare books, rare textbooks] summed from (category, id, amount) rows."""
    amounts = [0] * len(HINT_BOOKS)
    for category, item_id, amount in rows:
        if (category, item_id) in HINT_BOOKS:
            amounts[HINT_BOOKS.index((category, item_id))] += amount
    return amounts


def _steps(source, dated):
    """[(start, amounts)] in date order as the file's entries: one per CHANGE.
    Nothing is written for the time before the first books."""
    steps, last = [], [0] * len(HINT_BOOKS)
    for start, amounts in dated:
        if amounts != last:
            steps.append({"source": source, "start": start.isoformat(), "amounts": amounts})
            last = amounts
    return steps


def _reissued(conn, shop):
    """
    {row id: the day it was reissued} for the once-ever rows of a monthly shop
    that used to be its monthly ones.

    JP 10021530 (2026-12-28) gave the Club Point shop new monthly rows from
    2027-01-01 and turned the old ones, monthly since 2024-10-01, into once-ever
    rows that run on beside them to April. Read as written, the shop would have
    had no monthly books before 2027. So a once-ever row still on sale when the
    same lot starts again as a monthly one was monthly until that day. The
    shop's real first lot ended the second its monthly rows began, so it isn't one.
    """
    rows = conn.execute("""
        SELECT old.rowid AS id, MIN(new.start_date) AS reissued
        FROM item_exchange old JOIN item_exchange new
          ON new.item_exchange_top_id = old.item_exchange_top_id
         AND new.change_item_category = old.change_item_category AND new.change_item_id = old.change_item_id
         AND new.change_item_num = old.change_item_num AND new.change_item_limit_num = old.change_item_limit_num
        WHERE old.item_exchange_top_id = ? AND old.change_item_limit_type = ? AND new.change_item_limit_type = ?
          AND old.start_date < new.start_date AND new.start_date <= old.end_date
        GROUP BY old.rowid""", (shop, SHOP_ONCE_LIMIT, SHOP_MONTHLY_LIMIT))
    return {row["id"]: row["reissued"] for row in rows}


def _shop_steps(conn, source, shop):
    """One monthly shop: what it sells in a month, from each day that changes it."""
    reissued = _reissued(conn, shop)
    rows = [
        (_unix(row["start_date"]), _unix(reissued.get(row["row"], row["end_date"] + 1) - 1),
         (row["change_item_category"], row["change_item_id"],
          row["change_item_num"] * row["change_item_limit_num"]))
        for row in conn.execute(
            "SELECT rowid AS row, * FROM item_exchange WHERE item_exchange_top_id = ?", (shop,),
        )
        if (row["change_item_limit_type"] == SHOP_MONTHLY_LIMIT or row["row"] in reissued)
        and (row["change_item_category"], row["change_item_id"]) in HINT_BOOKS
    ]
    # A step's rows stop at 11:59:59 and the next one's begin at 12:00:00, so
    # the amounts are read a second after an end, never at it.
    second = datetime.timedelta(seconds=1)
    changes = {start for start, _, _ in rows} | {end + second for _, end, _ in rows}
    return _steps(source, [
        (at, _hint_book_amounts(item for start, end, item in rows if start <= at <= end))
        for at in sorted(changes) if at < NO_END
    ])


def _pass_steps(conn, region):
    """
    The Training Pass (`training_report_pass`), per finished pass: `pass_free`
    is what everyone gets, `pass_paid` what buying it ADDS on top. Dated by
    the pass each amount begins with.
    """
    halves = {}
    for source, column, table in (
        ("pass_free", "normal_reward_set", "training_report_normal_reward"),
        ("pass_paid", "special_reward_set", "training_report_special_reward"),
    ):
        sets = {}
        for row in conn.execute(f"SELECT * FROM {table}"):
            sets.setdefault(row["reward_set"], []).append(
                (row["reward_item_category"], row["reward_item_id"], row["reward_item_num"]))
        halves[source] = (column, sets)
    passes = []
    for row in conn.execute("SELECT * FROM training_report_pass"):
        start, end = (_mission_text_instant(row[column], MISSION_TEXT_ZONE[region])
                      for column in ("start_date", "end_date"))
        # One with no end is the game's placeholder, not a pass that gives no
        # books: JP's 9999 runs from the last dated pass to 2050.
        if start and end and end < NO_END:
            passes.append((start, row))
    passes.sort(key=lambda entry: entry[0])
    return [
        step
        for source, (column, sets) in halves.items()
        for step in _steps(source, [
            (start, _hint_book_amounts(sets.get(row[column], ()))) for start, row in passes
        ])
    ]


def _once(source, dated):
    """One-off entries, [(game id, start, amounts)] in date order. `id` tells
    two apart: the Uma Outings all pay the same four amounts."""
    return [
        {"source": source, "id": game_id, "start": start.isoformat(), "amounts": amounts}
        for game_id, start, amounts in sorted(dated, key=lambda entry: (entry[1], entry[0]))
        if any(amounts)
    ]


def _once_shops(conn):
    """What the ONCE_SHOPS sell once ever, one entry per shop: its first day and all of it."""
    entries = []
    for source, (first, last) in ONCE_SHOPS.items():
        shops = {}
        for row in conn.execute(
            "SELECT rowid AS row, * FROM item_exchange WHERE item_exchange_top_id BETWEEN ? AND ? "
            "AND change_item_limit_type = ?",
            (first, last, SHOP_ONCE_LIMIT),
        ):
            if row["row"] in _reissued(conn, row["item_exchange_top_id"]):
                continue
            if (row["change_item_category"], row["change_item_id"]) in HINT_BOOKS:
                shops.setdefault(row["item_exchange_top_id"], []).append(row)
        entries += _once(source, [
            (shop, _unix(min(row["start_date"] for row in rows)), _hint_book_amounts(
                (row["change_item_category"], row["change_item_id"],
                 row["change_item_num"] * row["change_item_limit_num"]) for row in rows))
            for shop, rows in shops.items()
        ])
    return entries


def _transfer_steps(conn):
    """
    The weekly transfer requests (`transfer_rotation_*`, JP from 2023-08-24): a
    new rotation of three every Monday. `amounts` is each request filled ONCE.

    HOW OFTEN a request can be filled is its `limited_type`, which the files
    never explain, so it is written beside the amounts (`limited_types`, one per
    book) and the import decides (hint_book_import.TRANSFER_TIMES). The pointer
    there is: in the transfer EVENTS a rank 3, 2 and 1 request carry 1, 3 and 5
    in every one that has all three, which reads as a count.

    Every rotation has paid the same so far. Should one differ, the smallest
    figure of each book is written: never more than any week gives.
    """
    rotations = {}
    for row in conn.execute("""
        SELECT s.start_date, r.id AS rotation, d.limited_type, w.item_category, w.item_id, w.item_num
        FROM transfer_rotation_schedule s
        JOIN transfer_rotation_data r ON r.schedule_id = s.id
        JOIN transfer_rotation_detail d ON d.rotation_id = r.id
        LEFT JOIN transfer_rotation_reward w ON w.rotation_id = d.id AND w.odds = ?
    """, (CERTAIN,)):
        rotations.setdefault(row["start_date"], {}).setdefault(row["rotation"], []).append(row)
    dated, limits = [], {}
    for start, weeks in sorted(rotations.items()):
        weekly = [
            _hint_book_amounts((row["item_category"], row["item_id"], row["item_num"]) for row in rows)
            for rows in weeks.values()
        ]
        dated.append((_unix(start), [min(amounts) for amounts in zip(*weekly)]))
        types = {(row["item_category"], row["item_id"]): row["limited_type"] for rows in weeks.values() for row in rows}
        limits[_unix(start).isoformat()] = [types.get(book, 0) for book in HINT_BOOKS]
    return [{**step, "limited_types": limits[step["start"]]} for step in _steps("transfers", dated)]


def _transfer_events(conn):
    """The transfer events that give books: every request that does, filled once."""
    events = {}
    for row in conn.execute("""
        SELECT e.transfer_event_id AS id, e.start_date, w.item_category, w.item_id, w.item_num
        FROM transfer_event_data e
        JOIN transfer_event_detail d ON d.transfer_event_id = e.transfer_event_id
        JOIN transfer_event_reward w ON w.transfer_detail_id = d.transfer_detail_id AND w.odds = ?
    """, (CERTAIN,)):
        events.setdefault((row["id"], row["start_date"]), []).append(
            (row["item_category"], row["item_id"], row["item_num"]))
    return _once("transfer_event", [
        (key[0], _unix(key[1]), _hint_book_amounts(items)) for key, items in events.items()])


def _outings(conn):
    """
    The Uma Outings (`campaign_walking_*`), by campaign id. Where a trainee can
    be taken decides the reward sets a campaign has, and each set is given
    `limit_num` times in one campaign.
    """
    sets = {}
    for row in conn.execute("SELECT * FROM campaign_walking_reward_set"):
        sets.setdefault(row["reward_set_id"], []).append(
            (row["item_category"], row["item_id"], row["item_num"] * row["limit_num"]))
    outings = {}
    for row in conn.execute("""
        SELECT DISTINCT w.campaign_id, c.start_time, l.reward_set_id
        FROM campaign_walking_data w
        JOIN campaign_data c ON c.campaign_id = w.campaign_id
        JOIN campaign_walking_chara p ON p.campaign_id = w.campaign_id
        JOIN campaign_walking_location l ON l.id IN (p.location_1, p.location_2, p.location_3)
    """):
        outings.setdefault((row["campaign_id"], row["start_time"]), []).extend(sets.get(row["reward_set_id"], ()))
    return _once("outing", [
        (key[0], _unix(key[1]), _hint_book_amounts(items)) for key, items in outings.items()])


def _daily_races(conn):
    """The Daily Races' first clears, by race group: every difficulty beaten once. What
    a race drops after that is chance, so it isn't here."""
    groups = {}
    for row in conn.execute("SELECT * FROM daily_race"):
        starts, items = groups.setdefault(row["group_id"], ([], []))
        won = [
            (row[f"first_clear_item_category_{slot}"], row[f"first_clear_item_id_{slot}"],
             row[f"first_clear_item_num_{slot}"])
            for slot in (1, 2, 3) if f"first_clear_item_id_{slot}" in row.keys()
        ]
        if any((category, item) in HINT_BOOKS for category, item, _ in won):
            starts.append(row["start_date"])
            items += won
    return _once("daily_race", [
        (group, _unix(min(starts)), _hint_book_amounts(items)) for group, (starts, items) in groups.items() if starts
    ])


def extract_hint_book_stock(conn, region):
    """
    The hint books no event on the site pays (notes/hint-books-plan.md, PR 2 and
    "The missing sources"), in HINT_BOOKS' order. Two shapes:

      a STEP     what a source gives each time, from `start` until its next
                 entry: the five monthly shops, a Training Pass's two halves
                 (`pass_free`, `pass_paid`), the weekly `transfers`. Written
                 once per CHANGE.
      a ONE-OFF  given once, at `start`, with the game's `id`: the Club Point
                 shop's first lot, the limited Monies shop, the transfer events,
                 the Uma Outings, the Daily Races' first clears.

    The import puts both clients' entries in HintBookStock
    (calculatorapi/hint_book_import.py), Global's as the date it happened and
    JP's as the one to predict from. A client without a table (Global gets them
    later than JP) has none of its entries.
    """
    entries = []
    if has_table(conn, "item_exchange"):
        for source, shop in MONTHLY_SHOPS.items():
            entries += _shop_steps(conn, source, shop)
        entries += _once_shops(conn)
    if has_table(conn, "training_report_pass"):
        entries += _pass_steps(conn, region)
    for table, read in (
        ("transfer_rotation_schedule", _transfer_steps), ("transfer_event_data", _transfer_events),
        ("campaign_walking_data", _outings), ("daily_race", _daily_races),
    ):
        if has_table(conn, table):
            entries += read(conn)
    return entries


def extract_race_links(conn):
    """Which course each Champions Meeting and League of Heroes runs on, by number.

    The game names it: a CM round (`champions_race_condition`) or a LoH stage
    (`heroes_race_condition`) points at a race instance, the instance at a race,
    the race at its course set. The admin's "Link courses" reads this file to
    link events to RaceCourse rows (notes/course-map-plan.md), so a snapshot
    refresh is what brings a new event's course.

    Every round of one event has run on one course so far. If a future event
    ever doesn't, its `course` is null and `courses` lists them all, for an
    editor to pick by hand. The conditions are round 0's / stage 0's, as the
    game codes them (0 is random); "Link courses" turns them into words.
    """
    if not has_table(conn, "champions_race_condition"):
        return {"champions": {}, "heroes": {}}
    course_of = dict(conn.execute(
        "SELECT race_instance.id, race.course_set FROM race_instance"
        " JOIN race ON race.id = race_instance.race_id"
    ).fetchall())

    def entry(courses, season, weather, ground):
        courses = sorted(set(courses))
        found = {"course": courses[0] if len(courses) == 1 else None,
                 "season": season, "weather": weather, "ground": ground}
        if len(courses) != 1:
            found["courses"] = courses
        return found

    champions = {}
    rounds = conn.execute(
        "SELECT champions_id, round_id, race_instance_id, race_condition_id"
        " FROM champions_race_condition ORDER BY champions_id, round_id"
    ).fetchall()
    for number in sorted({row["champions_id"] for row in rounds}):
        own = [row for row in rounds if row["champions_id"] == number]
        condition = conn.execute(
            "SELECT season, weather, ground FROM race_condition WHERE id = ?",
            (own[0]["race_condition_id"],),
        ).fetchone()
        champions[str(number)] = entry(
            [course_of[row["race_instance_id"]] for row in own], *condition,
        )

    heroes = {}
    stages = conn.execute(
        "SELECT heroes_id, stage, race_instance_id, season, weather, ground"
        " FROM heroes_race_condition ORDER BY heroes_id, stage"
    ).fetchall()
    for number in sorted({row["heroes_id"] for row in stages}):
        own = [row for row in stages if row["heroes_id"] == number]
        heroes[str(number)] = entry(
            [course_of[row["race_instance_id"]] for row in own],
            own[0]["season"], own[0]["weather"], own[0]["ground"],
        )
    return {"champions": champions, "heroes": heroes}


def extract_evolutions(conn):
    """
    Evolved skills: whose, from what, and how they unlock. Three kinds:

      outfit      skill_upgrade_description: one outfit's own evolution of a
                  skill it learns, unlocked at awakening `rank` (3, 5 or 7)
      scenario    skill_upgrade_speciality: a training scenario's evolution
      succession  skill_upgrade_succession_skill: an inherited unique's

    The scenario and succession tables name the base (`base_skill_id`). The
    OUTFIT table does not, and no other table does either (searched all 626 JP
    tables, 2026-10-23). The import fills that link by a rule the owner
    approved (an outfit has exactly one gold skill at that awakening rank);
    this file keeps only what the game says.

    Conditions join on each table's own `id` (skill_upgrade_condition's
    `description_id`), which is NOT always the evolved skill's id: a succession
    row 901351 evolves into skill 91101351. Each condition keeps the game's raw
    numbers and its text from TEXT_EVOLUTION_CONDITION, in the client's language.
    `upgrade_type` (1 outfit, 2 scenario, 3 succession) is a JP-only column and
    is not copied: the list a condition sits in already says it.
    """
    texts = text_map(conn, TEXT_EVOLUTION_CONDITION)
    conditions = {}
    for row in conn.execute("SELECT * FROM skill_upgrade_condition ORDER BY id"):
        conditions.setdefault(row["description_id"], []).append({
            "id": row["id"],
            "num": row["num"],
            "sub_num": row["sub_num"],
            "timing_type": row["timing_type"],
            "count_type": row["count_type"],
            "text": texts.get(row["id"], ""),
        })

    outfit = [
        {"skill_id": row["skill_id"], "card_id": row["card_id"], "rank": row["rank"],
         "start_date": row["start_date"], "conditions": conditions.get(row["id"], [])}
        for row in conn.execute("SELECT * FROM skill_upgrade_description ORDER BY skill_id")
    ]
    # Global's client has no rows in either of these, and no table at all
    # for some, so a missing table reads as empty.
    scenario = [
        {"skill_id": row["skill_id"], "scenario_id": row["scenario_id"],
         "base_skill_id": row["base_skill_id"], "start_date": row["start_date"],
         "conditions": conditions.get(row["id"], [])}
        for row in (
            conn.execute("SELECT * FROM skill_upgrade_speciality ORDER BY skill_id")
            if has_table(conn, "skill_upgrade_speciality") else []
        )
    ]
    succession = [
        {"skill_id": row["skill_id"], "card_id": row["card_id"],
         "base_skill_id": row["base_skill_id"], "start_date": row["start_date"],
         "conditions": conditions.get(row["id"], [])}
        for row in (
            conn.execute("SELECT * FROM skill_upgrade_succession_skill ORDER BY skill_id")
            if has_table(conn, "skill_upgrade_succession_skill") else []
        )
    ]
    return {"outfit": outfit, "scenario": scenario, "succession": succession}


# chara_data's colours are six hex digits with no "#", in either case.
HEX_COLOUR = re.compile(r"^[0-9A-Fa-f]{6}$")
# The game leaves a character it never draws a training screen for (a
# trainer, a reporter) at plain white. That is "unset", not a colour.
UNSET_COLOUR = "FFFFFF"


def extract_characters(conn):
    """
    Each character's two UI colours: chara_data.ui_color_main and
    ui_color_sub, the pair the game paints her training screens in (Oguri
    Cap: 3A7AD2 blue, ECE7E7 pale grey). The Encyclopedia paints her page
    with them (notes/encyclopedia-redesign-plan.md).

    Keyed by CHARACTER: every outfit and support card of hers shares them.
    A row whose main colour is unset is skipped, and a value that is not six
    hex digits stops the run: these end up in a style attribute, and the JP
    half comes from a teammate's export.
    """
    characters = []
    for row in conn.execute("SELECT id, ui_color_main, ui_color_sub FROM chara_data ORDER BY id"):
        primary, sub = (str(row[key] or "").strip() for key in ("ui_color_main", "ui_color_sub"))
        if not primary or primary.upper() == UNSET_COLOUR:
            continue
        for value in (primary, sub):
            if not HEX_COLOUR.match(value):
                raise SystemExit(f"chara_data {row['id']}: {value!r} is not a six-digit hex colour")
        characters.append({"id": row["id"], "colour_main": f"#{primary.upper()}", "colour_sub": f"#{sub.upper()}"})
    return characters


# The API's copy: one {character id: [main, sub]} for both clients, read by
# calculatorapi/character_colours.py.
COLOURS_FILE = Path(__file__).resolve().parent.parent / "calculatorapi" / "data" / "character_colours.json"


def _iso(unix_seconds):
    if not unix_seconds:
        return None
    return datetime.datetime.fromtimestamp(unix_seconds, datetime.timezone.utc).isoformat()


def _unix(value):
    """An instant from the client's unix seconds, as ISO 8601 UTC; None for 0/blank."""
    if not value:
        return None
    return datetime.datetime.fromtimestamp(int(value), datetime.timezone.utc)


def _mission_text_instant(text, zone):
    """mission_data's "2025/11/03 22:00:00" (or "2021/9/30 4:59:59") in `zone`, as UTC."""
    match = re.match(r"\s*(\d{4})/(\d{1,2})/(\d{1,2})\s+(\d{1,2}):(\d{2})(?::(\d{2}))?", str(text or ""))
    if not match:
        return None
    year, month, day, hour, minute, second = (int(part or 0) for part in match.groups())
    local = datetime.datetime(year, month, day, hour, minute, second, tzinfo=zone)
    return local.astimezone(datetime.timezone.utc)


def _columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _rewards(pairs):
    """[{"type", "id"}] from (category, id) pairs, cards before umas, each once."""
    seen = []
    for category, item_id in pairs:
        kind = FREE_REWARD_TYPES.get(int(category))
        if kind and {"type": kind, "id": int(item_id)} not in seen:
            seen.append({"type": kind, "id": int(item_id)})
    return sorted(seen, key=lambda reward: (reward["type"] != "card", reward["id"]))


def extract_free_card_events(conn, region):
    """
    The events that give free cards and are NOT story events, for the rows
    under their banners on the Timeline (notes/story-events-plan-2.md):

      main_story   one per main story part (`main_story_part`): its start, and
                   the card or uma a chapter's `add_reward_*` gives. Never ends.
      anniversary  one per mission event (`mission_data.event_id`) whose
                   missions give a card: an anniversary's Part 2 missions. Its
                   window is its missions' earliest start and latest end.
      special      one per fan event (`fan_raid_data`), with its personal and
                   shared goal rewards. The JP export carries no fan events.

    Each: {"kind", "id", "name", "start", "end", "rewards": [{"type", "id"}]}.
    `id` is the game's id within its kind. `name` is the client's own (English
    on Global, Japanese on JP; the import keeps JP's out of sight). `start` is
    None for a main story part the game has had since launch, and `end` is None
    for every main story part. Copies are not counted: five of each card on
    every event, one of each uma.

    Returns [] when the database has none of the tables.
    """
    return (_main_story_events(conn, region) + _mission_events(conn, region)
            + _fan_events(conn))


def _main_story_events(conn, region):
    """One per main story part whose chapters give a card or an uma."""
    if not (has_table(conn, "main_story_part") and has_table(conn, "main_story_data")):
        return []
    names = text_map(conn, TEXT_MAIN_STORY_CHAPTER)
    columns = _columns(conn, "main_story_data")
    slots = [slot for slot in (1, 2, 3) if f"add_reward_category_{slot}" in columns]
    has_section = "section_id" in _columns(conn, "main_story_part")
    events = []
    for row in conn.execute("SELECT * FROM main_story_part ORDER BY id"):
        row = dict(row)
        part_id = int(row["id"])
        pairs = []
        for slot in slots:
            pairs += conn.execute(
                f"SELECT add_reward_category_{slot}, add_reward_id_{slot} FROM main_story_data"
                f" WHERE part_id = ? AND add_reward_category_{slot} IN (50, 51)", (part_id,),
            ).fetchall()
        rewards = _rewards(pairs)
        if not rewards:
            continue
        start = _unix(row.get("start_date"))
        # The act: JP's parts carry their section; Global's (Act 1 only so
        # far) don't, and the game numbers Act 2's parts from 21.
        act = int(row["section_id"]) if has_section else (1 if part_id < 20 else 2)
        chapter = names.get(part_id, "")
        events.append({
            "kind": "main_story", "id": part_id,
            "name": f"Main Story Act {act}, {chapter}" if chapter and region == "global" else chapter,
            "start": start.isoformat() if start and start >= LAUNCH_CUTOFF else None,
            "end": None, "rewards": rewards,
        })
    return events


def _mission_events(conn, region):
    """One per mission event (not the story event replay) whose missions give a card."""
    if not has_table(conn, "mission_data"):
        return []
    names = text_map(conn, TEXT_MISSION_EVENT)
    zone = MISSION_TEXT_ZONE[region]
    events = []
    for (event_id,) in conn.execute(
        "SELECT DISTINCT event_id FROM mission_data WHERE item_category IN (50, 51)"
        " AND event_id NOT IN (0, ?) ORDER BY event_id", (STORY_EVENT_REPLAY_MISSIONS,),
    ).fetchall():
        rows = conn.execute(
            "SELECT item_category, item_id, start_date, end_date FROM mission_data"
            " WHERE event_id = ?", (event_id,),
        ).fetchall()
        starts = [i for i in (_mission_text_instant(r[2], zone) for r in rows) if i]
        ends = [i for i in (_mission_text_instant(r[3], zone) for r in rows) if i]
        name = str(names.get(event_id, "")).replace("\\n", " ").replace("\n", " ")
        events.append({
            "kind": "anniversary", "id": int(event_id), "name": " ".join(name.split()),
            "start": min(starts).isoformat() if starts else None,
            "end": max(ends).isoformat() if ends else None,
            "rewards": _rewards((r[0], r[1]) for r in rows if int(r[0]) in FREE_REWARD_TYPES),
        })
    return events


def _fan_events(conn):
    """One per fan event whose personal or shared goals give a card or an uma."""
    if not has_table(conn, "fan_raid_data"):
        return []
    names = text_map(conn, TEXT_FAN_EVENT)
    tables = [t for t in ("fan_raid_individual_reward", "fan_raid_all_reward") if has_table(conn, t)]
    events = []
    for row in conn.execute("SELECT * FROM fan_raid_data ORDER BY fan_raid_id"):
        row = dict(row)
        fan_id = int(row["fan_raid_id"])
        pairs = []
        for table in tables:
            pairs += conn.execute(
                f"SELECT item_category, item_id FROM {table}"
                " WHERE fan_raid_id = ? AND item_category IN (50, 51)", (fan_id,),
            ).fetchall()
        rewards = _rewards(pairs)
        if not rewards:
            continue
        start, end = _unix(row.get("start_date")), _unix(row.get("end_date"))
        events.append({
            "kind": "special", "id": fan_id, "name": names.get(fan_id, ""),
            "start": start.isoformat() if start else None,
            "end": end.isoformat() if end else None,
            "rewards": rewards,
        })
    return events


# The two campaign effects the Calculator's Careers setting reads
# (calculatorapi/career_periods.py), as `campaign_data` numbers them:
# effect_type_1 = 1 multiplies a race's rewards (the value is a percentage,
# 200 or 300), 4 sets what starting a career costs in TP (15).
CAREER_EFFECTS = (1, 4)
# target_type 1 is "careers"; target_id then names ONE scenario, 0 for all.
CAREER_TARGET = 1
# A campaign that starts a clock per player: effect_value_1 is its seconds.
PLAYER_WINDOW_TARGET = 11
# The longest a real career campaign has run is 47 days. Anything past this is
# not a stretch of the calendar everybody shares (see career_effects).
CAREER_CAMPAIGN_MAX_DAYS = 60


def career_effects(conn):
    """
    {campaign id: {"effect", "value"[, "window_seconds"]}} for the campaigns
    that change what a career costs or its races pay, for everybody.

    Left out:
      - a campaign for one scenario (target_id is not 0)
      - one longer than CAREER_CAMPAIGN_MAX_DAYS: the returning players' (to
        2049) and the launch one. A rule and not a list of ids, so the next
        one like them stays out too.

    One long row is real: New Year's triple is dated to 2050, because it lasts
    72 hours from the moment each player draws the fortune. Its `open_flag_id`
    names the campaign that starts that clock and holds its length, which goes
    in as `window_seconds`. (The returning players' row has a flag as well, but
    it names no such campaign.)
    """
    windows = dict(conn.execute(
        "SELECT campaign_id, effect_value_1 FROM campaign_data WHERE target_type = ?",
        (PLAYER_WINDOW_TARGET,),
    ).fetchall())
    effects = {}
    for campaign_id, effect, value, flag, start, end in conn.execute(
        "SELECT campaign_id, effect_type_1, effect_value_1, open_flag_id, start_time, end_time"
        " FROM campaign_data WHERE target_type = ? AND target_id = 0 AND effect_type_1 IN (?, ?)",
        (CAREER_TARGET, *CAREER_EFFECTS),
    ):
        row = {"effect": effect, "value": value}
        if windows.get(flag):
            row["window_seconds"] = windows[flag]
        elif end - start > CAREER_CAMPAIGN_MAX_DAYS * 86400:
            continue
        effects[campaign_id] = row
    return effects


def extract_campaigns(conn):
    """
    Every campaign the client knows (`campaign_data`): its id and its two
    instants. A campaign's mission logo is named by this id
    (`tex_campaign_mission_logo_<id>`), and the sheet's Missions and Race
    Missions rows carry no id, so the import ties a row to the one logo
    campaign that starts on its day (calculatorapi/campaign_import.py,
    notes/carat-data-sheet-plan.md PR 10). The two regions share ids for the
    same campaign (63 of 64 rows both date, checked 2026-12-02).

    The few that change a career's TP or its races' rewards say so as well
    (career_effects); every other row has the three keys only.
    """
    effects = career_effects(conn)
    return [
        {"id": campaign_id, "start": _iso(start), "end": _iso(end), **effects.get(campaign_id, {})}
        for campaign_id, start, end in conn.execute(
            "SELECT campaign_id, start_time, end_time FROM campaign_data ORDER BY campaign_id"
        )
    ]


def extract_story_events(conn):
    """
    Every story event: its name, its three instants, what it pays and which
    support cards it gives away. The Timeline draws one under its banner
    (notes/story-events-plan.md).

    The instants: `start_date`, `ending_date` (the event's last moment, with
    its banner) and `end_date` (the last moment to claim rewards, three days
    later on every Global event so far). Written as `start`, `end`, `claim_end`.

    A REWARD TOTAL READS FOUR TABLES, and the first version of this sum read
    two and came out 360 carats and a copy short (2026-11-17):

      story_event_point_reward     the points ladder
      story_event_roulette_bingo   one row per roulette SHEET, each pointing at
        -> story_event_bingo_reward  a reward set. Two sheets can share a set,
                                   and each sheet pays it, so the join counts
                                   the set once per sheet. The looping last
                                   sheet (can_loop = 1) is left out: it repeats
                                   without end and pays nothing listed here.
      story_event_story_data       each story chapter's add_reward_* (7 x 30
                                   carats, and a card copy on the last one)
      story_event_mission          the event's missions

    Summed this way the files give the team's figure on 48 of the 57 JP events
    and on 16 of the 22 Global ones (the Carat Data Sheet, checked
    2026-11-17). Where they differ the team's figure wins: the import writes
    these only as a starting value (see import_game_data).

    `cards` is each support card id the event gives, SSRs first. Every event
    gives five copies of each (a teammate), so no count is kept.

    None when the database has no story event tables.
    """
    if not has_table(conn, "story_event_data"):
        return None
    names = text_map(conn, TEXT_STORY_EVENT_NAME)

    def total(event_id, category, item_id):
        amount = 0
        if has_table(conn, "story_event_point_reward"):
            amount += conn.execute(
                "SELECT COALESCE(SUM(item_num), 0) FROM story_event_point_reward"
                " WHERE story_event_id = ? AND item_category = ? AND item_id = ?",
                (event_id, category, item_id),
            ).fetchone()[0]
        if has_table(conn, "story_event_roulette_bingo"):
            amount += conn.execute(
                "SELECT COALESCE(SUM(b.item_num), 0) FROM story_event_roulette_bingo r"
                " JOIN story_event_bingo_reward b ON b.reward_set_id = r.reward_set_id"
                " WHERE r.story_event_id = ? AND r.can_loop = 0"
                " AND b.item_category = ? AND b.item_id = ?",
                (event_id, category, item_id),
            ).fetchone()[0]
        if has_table(conn, "story_event_story_data"):
            for slot in (1, 2):
                amount += conn.execute(
                    f"SELECT COALESCE(SUM(add_reward_num_{slot}), 0) FROM story_event_story_data"
                    f" WHERE story_event_id = ? AND add_reward_category_{slot} = ?"
                    f" AND add_reward_id_{slot} = ?",
                    (event_id, category, item_id),
                ).fetchone()[0]
        if has_table(conn, "story_event_mission"):
            amount += conn.execute(
                "SELECT COALESCE(SUM(item_num), 0) FROM story_event_mission"
                " WHERE story_event_id = ? AND item_category = ? AND item_id = ?",
                (event_id, category, item_id),
            ).fetchone()[0]
        return amount

    def cards(event_id):
        found = set()
        queries = [
            ("story_event_point_reward",
             "SELECT item_id FROM story_event_point_reward"
             " WHERE story_event_id = ? AND item_category = ?"),
            ("story_event_roulette_bingo",
             "SELECT b.item_id FROM story_event_roulette_bingo r"
             " JOIN story_event_bingo_reward b ON b.reward_set_id = r.reward_set_id"
             " WHERE r.story_event_id = ? AND b.item_category = ?"),
            ("story_event_story_data",
             "SELECT add_reward_id_1 FROM story_event_story_data"
             " WHERE story_event_id = ? AND add_reward_category_1 = ?"),
        ]
        for table, query in queries:
            if has_table(conn, table):
                found.update(card_id for (card_id,) in
                             conn.execute(query, (event_id, STORY_EVENT_CARD_REWARD)))
        # SSRs first (a support id's leading digit is its rarity), then by id.
        return sorted(found, key=lambda card_id: (-(card_id // 10_000), card_id))

    events = []
    for row in conn.execute(
        "SELECT story_event_id, start_date, ending_date, end_date FROM story_event_data"
        " ORDER BY story_event_id"
    ):
        event_id = row["story_event_id"]
        events.append({
            "id": event_id,
            "name": names.get(event_id, "").strip(),
            "start": _iso(row["start_date"]),
            "end": _iso(row["ending_date"]),
            "claim_end": _iso(row["end_date"]),
            "rewards": {
                key: total(event_id, category, item_id)
                for key, (category, item_id) in STORY_EVENT_REWARDS.items()
            },
            "cards": cards(event_id),
        })
    return events


def extract_support_gachas(conn):
    """
    Every support card gacha with an SR or R rate-up: its id, start, end and
    every rate-up card (SSRs included, which is how the import finds the site's
    banner: the same day and the same SSRs). notes/banner-sr-r-plan.md.

    A rate-up is a gacha_available row with recommend_order above 0; `odds` is
    the card's own chance out of 1,000,000 (7500 = 0.75%). Kept for checking a
    rate against the rule, which the site applies itself. Gachas with only SSR
    rate-ups are left out: the import has nothing to add to them.
    """
    if not {"gacha_data", "gacha_available"} <= {
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }:
        return []
    rate_ups = {}
    for row in conn.execute(
        """SELECT a.gacha_id, a.card_id, a.rarity, a.odds, a.recommend_order
             FROM gacha_available a JOIN gacha_data g ON g.id = a.gacha_id
            WHERE g.card_type = 2 AND a.recommend_order > 0
            ORDER BY a.gacha_id, a.recommend_order DESC, a.card_id"""
    ):
        rate_ups.setdefault(int(row["gacha_id"]), []).append({
            "card": int(row["card_id"]), "rarity": int(row["rarity"]), "odds": int(row["odds"]),
        })
    gachas = []
    for row in conn.execute("SELECT id, start_date, end_date FROM gacha_data WHERE card_type = 2 ORDER BY id"):
        cards = rate_ups.get(int(row["id"]), [])
        if not any(card["rarity"] < 3 for card in cards):
            continue
        gachas.append({
            "id": int(row["id"]),
            "start": _iso(int(row["start_date"] or 0)),
            "end": _iso(int(row["end_date"] or 0)),
            "rate_ups": cards,
        })
    return gachas


def extract_outside_gacha(conn):
    """
    Every uma and support card the client holds that no gacha has ever had in
    its pool, by game id: what story events, main story chapters and the like
    give away. Nobody can pull one, so the Pulls tab doesn't offer it.

    Read from JP's file only. The two clients share ids, every Global gacha
    card is in a JP gacha too, and JP knows the cards still to come here.
    """
    if not has_table(conn, "gacha_available"):
        return []
    # The game leaves the pools of some old banners out of its file, but each
    # of their cards is in the pool of another one.
    pulled = {int(row[0]) for row in conn.execute("SELECT DISTINCT card_id FROM gacha_available")}
    held = {int(row[0]) for table in ("card_data", "support_card_data") for row in conn.execute(f"SELECT id FROM {table}")}
    return sorted(held - pulled)


def extract_gachas(conn):
    """
    Every banner this client has run, by the game's own id: what a player's
    pull history hangs off (models/game_gacha.py, notes/pull-history-plan.md).
    Global only: JP's ids are the same, but its banners haven't run here.

    `rate_ups` is every ★3 or SSR the banner marks as recommended, which is what
    finds the site's banner. On a banner with no feature of its own (the
    launch pool, the paid and ticket ones) the game marks the WHOLE ★3 pool,
    up to 97 cards; `whole_pool` says so, and the import then features none.
    """
    if not (has_table(conn, "gacha_data") and has_table(conn, "gacha_available")):
        return []
    titles = text_map(conn, TEXT_GACHA_NAME)
    rate_ups, pools = {}, {}
    for row in conn.execute(
        "SELECT gacha_id, card_id, recommend_order FROM gacha_available WHERE rarity = 3 ORDER BY gacha_id, card_id"
    ):
        gacha_id = int(row["gacha_id"])
        pools[gacha_id] = pools.get(gacha_id, 0) + 1
        if int(row["recommend_order"] or 0) > 0:
            rate_ups.setdefault(gacha_id, []).append(int(row["card_id"]))
    gachas = []
    for row in conn.execute("SELECT * FROM gacha_data WHERE type != ? ORDER BY id", (GACHA_TUTORIAL,)):
        gacha_id = int(row["id"])
        start, end = _unix(row["start_date"]), _unix(row["end_date"])
        cards = rate_ups.get(gacha_id, [])
        gachas.append({
            "id": gacha_id,
            "kind": GACHA_KINDS.get(int(row["type"]), "other"),
            "card_type": "support" if int(row["card_type"]) == 2 else "uma",
            # Some titles are broken over two lines for the game's own banner.
            "title": " ".join(titles.get(gacha_id, "").split()),
            "start": start.isoformat() if start and start >= GLOBAL_LAUNCH else None,
            "end": end.isoformat() if end and end < NO_END else None,
            "once": bool(row["only_once_flag"]),
            "pull_cost": int(row["cost_single"] or 0),
            "daily_cost": int(row["daily_pay_cost"] or 0),
            "rate_ups": cards,
            "whole_pool": bool(cards) and len(cards) == pools[gacha_id],
        })
    return gachas


# The banners whose pool the planner's simulator rolls: a normal one (3), and
# JP's "10 Select 2" (12), whose pool holds slots for the ten and not the cards.
POOL_TYPES = {3: False, 12: True}
# A real card's id has five digits or more; below that is a select banner's slot.
FIRST_CARD_ID = 10_000


def extract_gacha_pools(conn):
    """
    The full pool of every banner of POOL_TYPES this client still holds one for
    (calculatorapi/gacha_pools.py reads it, notes/pull-simulator-plan.md).

    `odds` is each rarity's chance out of 1,000,000, R (★1) first. `featured` is
    [card, its own odds]. Every other card of a rarity shares what is left of it
    evenly: that is how the game's own numbers come out, to 1 in 1,000,000.

    A new banner's pool is nearly the last one's, so each is written as what
    joined (`add`, by rarity) and left (`drop`) since the pool of the same kind
    before it, in id order. A select banner's slots (301 and 302 the picks, 201
    to 208 the other eight) are left out, and its picks are nobody's yet, so
    `featured` has only an SR or R there.
    """
    if not (has_table(conn, "gacha_data") and has_table(conn, "gacha_available")):
        return []
    pools = {}
    for row in conn.execute("SELECT gacha_id, card_id, rarity, odds, is_pickup FROM gacha_available ORDER BY card_id"):
        pools.setdefault(int(row["gacha_id"]), []).append(tuple(int(value) for value in tuple(row)[1:]))
    banners, before = [], {1: {}, 2: {}}
    for row in conn.execute("SELECT id, type, card_type, start_date FROM gacha_data ORDER BY id"):
        rows = pools.get(int(row["id"]))
        if int(row["type"]) not in POOL_TYPES or not rows:
            continue
        kind = int(row["card_type"])
        odds = {1: 0, 2: 0, 3: 0}
        for _card, rarity, chance, _pickup in rows:
            odds[rarity] += chance
        cards = {card: rarity for card, rarity, _chance, _pickup in rows if card >= FIRST_CARD_ID}
        add = {}
        for card, rarity in cards.items():
            if card not in before[kind]:
                add.setdefault(str(rarity), []).append(card)
        banners.append({
            "id": int(row["id"]),
            "card_type": "support" if kind == 2 else "uma",
            "select": POOL_TYPES[int(row["type"])],
            "start": _iso(int(row["start_date"] or 0)),
            "odds": list(odds.values()),
            "featured": [[card, chance] for card, _rarity, chance, pickup in rows if pickup and card in cards],
            "add": dict(sorted(add.items())),
            "drop": sorted(set(before[kind]) - set(cards)),
        })
        before[kind] = cards
    return banners


# text_data categories that name Team Trials' rows. Each is keyed by the
# row's own id: raw score 19 is "Nose", and text 141/19 is "Score obtained for
# winning by a nose".
TEXT_TEAM_SCORE_NAME = 140
TEXT_TEAM_SCORE_DESCRIPTION = 141
TEXT_TEAM_BONUS_NAME = 148

# The item a Team Rank step pays: carats (item_category 90, item_id 43).
TEAM_RANK_CARATS = (90, 43)

# The name the game shows for each Team Rank step, by step. NOT in the game's
# database (text_data was searched for "UG9", "UD9", "SS5" and "UF7" on
# 2026-12-14: nothing); it is drawn into the step's icon, so this list was
# read off the 75 icons (tex_team_rank_icon_001 to _075), one by one. A step
# the game adds later is not in here and gets `name: null`, never a guess:
# the page then shows its icon and number alone.
TEAM_RANK_NAMES = dict(enumerate(
    ["F"]
    + ["E", "E1", "E2", "E3"]
    + ["D", "D1", "D2", "D3"]
    + ["C", "C1", "C2", "C3"]
    + ["B", "B1", "B2", "B3"]
    + ["A", "A1", "A2", "A3", "A4", "A5"]
    + ["S", "S1", "S2", "S3", "S4", "S5"]
    + ["SS", "SS1", "SS2", "SS3", "SS4", "SS5"]
    + [f"{tier}{n or ''}" for tier in ("UG", "UF", "UE", "UD") for n in range(10)],
    start=1,
))


def extract_team_trials(conn):
    """
    Team Trials' rule tables, whole (notes/team-trials-plan.md, PR 1). About
    210 rows in six lists, read only by the Team Trials planner and never
    joined to anything, which is why they ship as this one file and not as
    models (backend/docs/data-model.md, "Team Trials rules").

      scores            team_stadium_raw_score: what one runner's race pays,
                        line by line (a placing, a winning margin, a skill
                        firing ...), with the game's own name and description.
                        `condition_type` says what the line is about and the
                        two values say which case: for a skill line,
                        `condition_value_1` is the skill's rarity (1 white,
                        2 rare, 3 a 1-2 star unique, 4 and 5 a 3 star unique,
                        6 evolved) and `condition_value_2` a unique's level.
                        A penalty's score is negative.
      bonuses           team_stadium_score_bonus: Ace, opponent rating, the
                        streaks. `score_rate` is hundredths of a percent
                        (1000 = +10%), except the opponent row's 200000,
                        which is the constant in its formula.
      support_bonus     support_card_team_score_bonus: what one support card
                        at a level adds, in the same hundredths.
      evaluation_rates  team_stadium_evaluation_rate: how much of a runner's
                        evaluation counts toward Team Rank at each aptitude
                        letter. `proper_type` 1 and 2 are distance and surface
                        (one table), 3 the strategy; `proper_rank` 1..8 is G..S;
                        `rate` is hundredths of a percent (10200 = 102%).
      rank_steps        team_stadium_rank: each Team Rank step's group, range,
                        carats and name (TEAM_RANK_NAMES; null when unnamed).
      classes           team_stadium_class: runners per race and the class-up
                        and class-down ranges, per class.
    """
    names = text_map(conn, TEXT_TEAM_SCORE_NAME)
    descriptions = text_map(conn, TEXT_TEAM_SCORE_DESCRIPTION)
    bonus_names = text_map(conn, TEXT_TEAM_BONUS_NAME)
    return {
        "scores": [
            {
                "id": row["id"],
                "condition_type": row["condition_type"],
                "condition_value_1": row["condition_value_1"],
                "condition_value_2": row["condition_value_2"],
                "score": row["score"],
                # Joined on the row's OWN id, not race_score_name_id (0 on
                # most rows) and not sort_order (shared by a whole family).
                "name": names.get(row["id"], ""),
                "description": descriptions.get(row["id"], ""),
            }
            for row in conn.execute("SELECT * FROM team_stadium_raw_score ORDER BY id")
        ],
        "bonuses": [
            {
                "id": row["id"],
                "condition_type": row["condition_type"],
                "condition_value_1": row["condition_value_1"],
                "condition_value_2": row["condition_value_2"],
                "score_rate": row["score_rate"],
                "name": bonus_names.get(row["id"], ""),
            }
            for row in conn.execute("SELECT * FROM team_stadium_score_bonus ORDER BY id")
        ],
        "support_bonus": [
            {"level": row["level"], "score_rate": row["score_rate"]}
            for row in conn.execute("SELECT * FROM support_card_team_score_bonus ORDER BY level")
        ],
        "evaluation_rates": [
            {"proper_type": row["proper_type"], "proper_rank": row["proper_rank"], "rate": row["rate"]}
            for row in conn.execute(
                "SELECT * FROM team_stadium_evaluation_rate ORDER BY proper_type, proper_rank"
            )
        ],
        "rank_steps": [
            {
                "step": row["team_rank"],
                "group": row["team_rank_group"],
                "min": row["team_min_value"],
                "max": row["team_max_value"],
                "carats": (
                    row["item_num"]
                    if (row["item_category"], row["item_id"]) == TEAM_RANK_CARATS else 0
                ),
                "name": TEAM_RANK_NAMES.get(row["team_rank"]),
            }
            for row in conn.execute("SELECT * FROM team_stadium_rank ORDER BY team_rank")
        ],
        "classes": [
            {
                "team_class": row["team_class"],
                "runners_per_race": row["unit_max_num"],
                "class_up_range": row["class_up_range"],
                "class_down_range": row["class_down_range"],
            }
            for row in conn.execute("SELECT * FROM team_stadium_class ORDER BY team_class")
        ],
    }


def extract_affinity(conn):
    """
    What the game's affinity is built from (notes/affinity-notes.md), whole,
    for the Team Trials planner. Read only by that page and never joined to
    anything, so it ships as a file the API serves as it is, like
    team_trials.json.

      relations   succession_relation + succession_relation_member: each
                  relation group's `type`, its `point` (1, 2, 7 or 8) and the
                  character ids that belong to it (`members`, sorted). A pair
                  or trio of umas scores the points of every group holding all
                  of them. The file does not name the groups. Global's client
                  lists only the characters out on Global, so a group with
                  fewer than two of them can't hold any pair yet and is left
                  out; a character with no group at all is one the client
                  doesn't know (the page then treats her parts as unknown,
                  never as 0).
      ranks       succession_relation_rank: each band's `rank` (1 △, 2 ○,
                  3 ◎) and its `min` and `max` total.
      saddles     single_mode_wins_saddle: every win saddle (a veteran's
                  `win_saddle_id_array` lists them by id) with its `group`
                  (the same race at another venue shares one), its `type`
                  and the `grade` of its first race (race.grade: 100 G1,
                  200 G2, 300 G3). Type 3 is a single G1 race; type 0 is a
                  title such as the Triple Crown, whose first race is a G1
                  too, so a G1 is told by `type`, never by `grade` alone.
    """
    members = {}
    for row in conn.execute(
        "SELECT relation_type, chara_id FROM succession_relation_member ORDER BY relation_type, chara_id"
    ):
        members.setdefault(row["relation_type"], []).append(row["chara_id"])
    relations = [
        {"type": row["relation_type"], "point": row["relation_point"], "members": members[row["relation_type"]]}
        for row in conn.execute("SELECT * FROM succession_relation ORDER BY relation_type")
        if len(members.get(row["relation_type"], ())) >= 2
    ]
    ranks = [
        {"rank": row["relation_rank"], "min": row["rank_value_min"], "max": row["rank_value_max"]}
        for row in conn.execute("SELECT * FROM succession_relation_rank ORDER BY relation_rank")
    ]
    # LEFT JOIN: a saddle whose race the file lacks keeps a null grade rather
    # than vanishing (none does in 10008900).
    saddles = [
        {"id": row["id"], "group": row["group_id"], "type": row["win_saddle_type"], "grade": row["grade"]}
        for row in conn.execute(
            """
            SELECT s.id, s.group_id, s.win_saddle_type, r.grade
            FROM single_mode_wins_saddle s
            LEFT JOIN race_instance ri ON ri.id = s.race_instance_id_1
            LEFT JOIN race r ON r.id = ri.race_id
            ORDER BY s.id
            """
        )
    ]
    return {"relations": relations, "ranks": ranks, "saddles": saddles}


# A training's command at facility level 1, and its summer camp one. A camp
# trains at level 5, so that row is level 5's numbers.
TRAINING_COMMANDS = {
    "speed": (101, 601), "stamina": (105, 602), "power": (102, 603), "guts": (103, 604), "wit": (106, 605),
}
# single_mode_training_effect.target_type. Type 10 is Energy, which nothing here reads.
TRAINING_GAINS = {1: "speed", 2: "stamina", 3: "power", 4: "guts", 5: "wit", 30: "sp"}
TRAINING_SUCCEEDED = 2  # result_state


def extract_trainings(conn):
    """
    What each training gives in each scenario, before any card or mood
    (notes/card-compare-plan-2.md), for Compare's Training table. One list,
    `scenarios`, in id order:

      id         single_mode_scenario.id
      title      the scenario's full name in the client's language
      start      when it came out, UTC; None for the one there from launch
      trainings  training -> facility level ("1" and "5") -> what a success
                 gives: the stats and "sp" (skill points)

    LEVELS 2 TO 4 ARE NOT IN THE FILE. It holds a row for level 1 and one for
    the summer camp, which trains at level 5. The three between are checked in
    by hand (calculatorapi/data/training_levels.json), and a test holds that
    file to this one at both ends.

    A training without its two rows is left out, and so is a scenario with none.
    """
    gains = {}
    for row in conn.execute(
        """
        SELECT scenario_id, command_id, target_type, effect_value FROM single_mode_training_effect
        WHERE result_state = ? AND sub_id = 1 ORDER BY scenario_id, command_id, target_type
        """,
        (TRAINING_SUCCEEDED,),
    ):
        if row["target_type"] in TRAINING_GAINS:
            command = gains.setdefault((row["scenario_id"], row["command_id"]), {})
            command[TRAINING_GAINS[row["target_type"]]] = row["effect_value"]
    titles = text_map(conn, TEXT_SCENARIO_NAME)
    scenarios = []
    for row in conn.execute("SELECT id, start_date FROM single_mode_scenario ORDER BY id"):
        trainings = {}
        for training, (first, camp) in TRAINING_COMMANDS.items():
            ends = {"1": gains.get((row["id"], first)), "5": gains.get((row["id"], camp))}
            if all(ends.values()):
                trainings[training] = ends
        if not trainings:
            continue
        start = _unix(row["start_date"])
        scenarios.append({
            "id": row["id"],
            # The game writes a line break as the two characters "\\n".
            "title": " ".join(titles.get(row["id"], "").replace("\\n", " ").split()),
            "start": start.isoformat() if start and start > GLOBAL_LAUNCH else None,
            "trainings": trainings,
        })
    return {"scenarios": scenarios}


# The snapshot files the API serves as they are, with no import and no model
# (calculatorapi/team_trials_rules.py; trainings.json is joined with the levels
# between first, calculatorapi/trainings.py): the table that says the client has
# them, and the reader.
SERVED_FILES = {
    "team_trials.json": ("team_stadium_raw_score", extract_team_trials),
    "affinity.json": ("succession_relation", extract_affinity),
    "trainings.json": ("single_mode_training_effect", extract_trainings),
}
# What meta.json counts of each (count name: list): the lists that grow with the game.
SERVED_COUNTS = {
    "team_trials.json": {"team_trials_scores": "scores", "team_trials_rank_steps": "rank_steps"},
    "affinity.json": {"affinity_relations": "relations", "affinity_saddles": "saddles"},
    "trainings.json": {"training_scenarios": "scenarios"},
}


def served_files(conn):
    """Every served file whose tables this client has."""
    return {name: reader(conn) for name, (table, reader) in SERVED_FILES.items() if has_table(conn, table)}


def merged_character_colours(snapshot_dirs):
    """Both snapshots' characters.json as one map. Global's pair wins where
    both have a character: it is the client a player here looks at."""
    merged = {}
    for directory in snapshot_dirs:  # later directories only fill what is missing
        path = directory / "characters.json"
        if not path.is_file():
            continue
        for row in json.loads(path.read_text(encoding="utf-8")):
            merged.setdefault(str(row["id"]), [row["colour_main"], row["colour_sub"]])
    return dict(sorted(merged.items(), key=lambda item: int(item[0])))


# One local per snapshot file, plus the options.
def extract(mdb_path, region="global", skill_icons=None, keep_icons_from=None):  # pylint: disable=too-many-locals
    conn = sqlite3.connect(f"file:{mdb_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row  # columns by name, so no positional unpacking
    try:
        # The teammate's CSV first (checked against this mdb); the committed
        # icons fill whatever it didn't.
        icons = load_skill_icons(conn, skill_icons) if skill_icons else {}
        if keep_icons_from:
            icons = {**kept_icons(conn, keep_icons_from), **icons}
        skills = extract_skills(conn, icons)
        cards, card_skills = extract_cards(conn)
        support_cards, support_hints = extract_support_cards(conn, region)
        evolutions = extract_evolutions(conn)
        support_effects = extract_support_effects(conn, region)
        # Text ahead of definitions is a global thing: JP defines what it
        # names, and global's English is the text worth having early. So are
        # the spark names: global's English is what a veteran card shows.
        region_only = {}
        if region == "global":
            region_only = {
                "skill_text_ahead.json": extract_skill_text_ahead(conn, skills),
                "evolution_condition_text.json": {
                    str(condition_id): text
                    for condition_id, text in sorted(text_map(conn, TEXT_EVOLUTION_CONDITION).items())
                    if text.strip()
                },
                "sparks.json": extract_sparks(conn),
                # Every banner Global has run, for the pull history.
                "gachas.json": extract_gachas(conn),
                "race_names.json": {
                    str(race_id): text
                    for race_id, text in sorted(text_map(conn, TEXT_RACE_INSTANCE).items())
                    if text.strip()
                },
                "support_effect_types.json": extract_support_effect_types(conn),
            }
            # Team Trials' rule tables, affinity's and the trainings: read by the API, no import.
            region_only.update(served_files(conn))
        # The course links come from JP's tables: they know every event
        # global will run, while global's stop at the events it has run.
        if region == "jp":
            region_only = {
                "race_links.json": extract_race_links(conn),
                "outside_gacha.json": extract_outside_gacha(conn),
            }
        # Both clients: JP's routes cover the characters global doesn't have.
        region_only["objectives.json"] = extract_objectives(conn)
        region_only["characters.json"] = extract_characters(conn)
        # Both clients: global's are the events it has run (with English
        # names), JP's the ones still to come.
        if has_table(conn, "story_event_data"):
            region_only["story_events.json"] = extract_story_events(conn)
        # Both clients, the same way: the main story chapters, anniversary
        # missions and fan events that give free cards.
        region_only["free_card_events.json"] = extract_free_card_events(conn, region)
        # Both clients: each support gacha's SR and R rate-ups, for the
        # import's rate-up half (global's are the gachas it has run, JP's the
        # rest).
        region_only.update({
            "support_gachas.json": extract_support_gachas(conn),
            # Both clients: every banner's full pool, for the pull simulator.
            "gacha_pools.json": extract_gacha_pools(conn),
        })
        # Both clients: the hint books no event pays.
        region_only["hint_book_stock.json"] = extract_hint_book_stock(conn, region)
        # Both clients: the campaign table, for the mission logos (PR 10).
        if has_table(conn, "campaign_data"):
            region_only["campaigns.json"] = extract_campaigns(conn)
    finally:
        conn.close()

    stat = mdb_path.stat()
    counts = {
        "skills": len(skills),
        "cards": len(cards),
        "card_skills": len(card_skills),
        "support_cards": len(support_cards),
        "support_hints": len(support_hints),
        "evolutions_outfit": len(evolutions["outfit"]),
        "evolutions_scenario": len(evolutions["scenario"]),
        "evolutions_succession": len(evolutions["succession"]),
        "support_effects": len(support_effects),
    }
    files = {
        "skills.json": skills,
        "cards.json": cards,
        "card_skills.json": card_skills,
        "support_cards.json": support_cards,
        "support_hints.json": support_hints,
        "evolutions.json": evolutions,
        "support_effects.json": support_effects,
    }
    if region == "jp":
        counts.update({f"race_links_{kind}": len(region_only["race_links.json"][kind])
                       for kind in ("champions", "heroes")})
        counts["outside_gacha"] = len(region_only["outside_gacha.json"])
        counts["objectives"] = len(region_only["objectives.json"])
        counts["characters"] = len(region_only["characters.json"])
        if "story_events.json" in region_only:
            counts["story_events"] = len(region_only["story_events.json"])
        counts["free_card_events"] = len(region_only["free_card_events.json"])
        counts["support_gachas"] = len(region_only["support_gachas.json"])
        counts["gacha_pools"] = len(region_only["gacha_pools.json"])
        counts["hint_book_stock"] = len(region_only["hint_book_stock.json"])
        if "campaigns.json" in region_only:
            counts["campaigns"] = len(region_only["campaigns.json"])
    else:
        counts.update({
            name.removesuffix(".json"): len(payload)
            for name, payload in region_only.items() if name not in SERVED_FILES
        })
        # A served file is one object of several lists, counted by SERVED_COUNTS.
        for name, counted in SERVED_COUNTS.items():
            if name in region_only:
                counts.update({key: len(region_only[name][section]) for key, section in counted.items()})
    files.update(region_only)
    meta = {
        "region": region,
        "extracted_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "mdb_size_bytes": stat.st_size,
        "mdb_modified_at": datetime.datetime.fromtimestamp(
            stat.st_mtime, datetime.timezone.utc
        ).isoformat(timespec="seconds"),
        "counts": counts,
    }
    return {"meta.json": meta, **files}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    parser.add_argument("--region", choices=sorted(DEFAULT_OUT), default="global",
                        help="which client the mdb is from (default: global)")
    parser.add_argument("--mdb", type=Path, help="path to master.mdb (required for jp)")
    parser.add_argument("--cdn-version", type=int, metavar="N",
                        help="global only: download version N's master.mdb from the game's CDN "
                             "instead of reading a local file (scripts/cdn_masterdata.py)")
    parser.add_argument("--skill-icons", type=Path, metavar="CSV",
                        help="a skill_data_processed.csv for this same mdb: fills the skill icons "
                             "the mdb leaves at 0 (a raw JP mdb); refused unless the rest matches")
    parser.add_argument("--cdn-token", metavar="TOKEN",
                        help="jp only: download this build's master.mdb from the JP CDN, a token "
                             "like 10021500:TRxCkLAWpLLM (scripts/cdn_masterdata.py)")
    parser.add_argument("--keep-icons", action="store_true",
                        help="fill the skill icons the mdb leaves at 0 from the committed "
                             "skills.json (what an earlier --skill-icons filled)")
    parser.add_argument("--out", type=Path, help="output directory (default: per region)")
    parser.add_argument("--dry-run", action="store_true", help="print counts, write nothing")
    parser.add_argument("--only", action="append", metavar="FILE",
                        help="write only this file (e.g. objectives.json), leaving the rest as committed; repeatable")
    args = parser.parse_args()

    if args.cdn_version is not None:
        if args.region != "global" or args.mdb is not None:
            raise SystemExit("--cdn-version is global only, and replaces --mdb")
        # The temp folder lives until the extract is written; the 17.7 MB mdb
        # is never kept, only the JSON (the point of the snapshot).
        with tempfile.TemporaryDirectory() as tmp:
            run(args, cdn_download(args.cdn_version, Path(tmp)))
        return
    if args.cdn_token is not None:
        if args.region != "jp" or args.mdb is not None:
            raise SystemExit("--cdn-token is jp only, and replaces --mdb")
        with tempfile.TemporaryDirectory() as tmp:
            run(args, cdn_download_jp(args.cdn_token, Path(tmp)))
        return
    run(args, None)


def cdn_download(version, folder):
    """Fetch `version`'s master.mdb into `folder`: (path, the meta fields it adds)."""
    # A sibling script, not a package: importable because `python scripts/...`
    # puts scripts/ on sys.path. Imported here so the tests, which load this
    # file by path, never need the network module.
    import cdn_masterdata  # pylint: disable=import-outside-toplevel,import-error
    path = folder / "master.mdb"
    entry = cdn_masterdata.download_mdb(version, path)
    print(f"Downloaded {version}'s master.mdb from the CDN ({path.stat().st_size} bytes)")
    return path, {
        "cdn_version": entry["version"],
        "cdn_master_size": entry["size"],
        "cdn_master_hash": entry["hash"],
    }


def cdn_download_jp(token, folder):
    """cdn_download() for a JP build token. The token is kept in meta.json: the
    build number alone can't fetch the build again."""
    import cdn_masterdata  # pylint: disable=import-outside-toplevel,import-error
    path = folder / "master.mdb"
    entry = cdn_masterdata.jp_download_mdb(token, path)
    print(f"Downloaded JP {token}'s master.mdb from the CDN ({path.stat().st_size} bytes)")
    return path, {
        "cdn_version": entry["version"],
        "cdn_token": entry["token"],
        "cdn_master_size": entry["size"],
        "cdn_master_hash": entry["hash"],
    }


def run(args, cdn):
    """Extract and write. `cdn` is (mdb path, meta fields) for a CDN download."""
    if cdn is not None:
        args.mdb = cdn[0]
    if args.mdb is None:
        if args.region != "global":
            raise SystemExit("--region jp needs --mdb (the JP master.mdb, or one rebuilt "
                             "from a CSV export with scripts/jp_export_to_mdb.py)")
        args.mdb = DEFAULT_MDB
    args.out = args.out or DEFAULT_OUT[args.region]
    if not args.mdb.is_file():
        raise SystemExit(f"master.mdb not found at {args.mdb}")

    if args.skill_icons is not None and not args.skill_icons.is_file():
        raise SystemExit(f"skill icons CSV not found at {args.skill_icons}")
    keep_from = args.out / "skills.json" if args.keep_icons else None
    files = extract(args.mdb, args.region, args.skill_icons, keep_from)
    if cdn is not None:
        # A downloaded file's mtime is the moment of the download, which says
        # nothing about the game data; the version and hash say everything.
        files["meta.json"].pop("mdb_modified_at")
        files["meta.json"].update(cdn[1])
    for name, count in files["meta.json"]["counts"].items():
        print(f"{name:<24} {count:>6}")

    if args.dry_run:
        print("\nDry run: nothing written.")
        return

    args.out.mkdir(parents=True, exist_ok=True)
    if args.only:
        # A new file from a NEWER mdb than the committed snapshot, without
        # refreshing the rest (a content update is its own change).
        files = {name: payload for name, payload in files.items() if name in args.only}
    for name, payload in files.items():
        (args.out / name).write_text(
            json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8",
        )
    print(f"\nWrote {len(files)} file(s) to {args.out}")
    if "characters.json" in files:
        colours = merged_character_colours([DEFAULT_OUT["global"], DEFAULT_OUT["jp"]])
        COLOURS_FILE.write_text(json.dumps(colours, indent=1) + "\n", encoding="utf-8")
        print(f"Merged {len(colours)} characters' colours into {COLOURS_FILE}")


if __name__ == "__main__":
    main()
