"""
GET /pvp-catalogue: everything the PvP team builder's picker searches.

Public, read-only, the same for everyone, and cached (pvp_catalogue_cache.py).
Fetched once by the builder the first time a picker opens, never on /app load.

    umas           Uma.trainees(): id, name, image, portrait, trained_icon
                   (the game's horseshoe portrait, null until linked), rarity,
                   running_style, character_id, is_variant, on_global, apt
                   ({turf, dirt, ..., end}, 1..8 = G..S, null when unknown),
                   growth (her growth bonuses, below) and skills
                   [{skill, source, level}]
    placeholder_umas
                   Uma.placeholders(), the stand-ins a team slot may hold ("NPC
                   uma"): an uma's fields, with no game id, character,
                   aptitudes or skills, and placeholder: true
    support_cards  every card with art: id, name, image, image_borderless
                   (the frameless texture, null until uploaded), card_type,
                   rarity, title, character_id (the game's 4-digit character,
                   null when unknown), group_members (a group card's umas, by
                   name; [] on any other card), on_global, released_at,
                   gold_types (below) and skills [{skill, source}]. A card NOT
                   out on Global also has gold_skills (below)
                   An uma and a card both say in_gacha: false for one only
                   events give away (outside_gacha.py), which the Pulls tab
                   doesn't offer
    skills         skills ON GLOBAL only: id, name, description, image,
                   rarity, tier, group_id, cost, game_id, version (the
                   label "○ white" / "◎ gold" / ..., for the guide editor),
                   availability ("global", or "announced" for one coming to
                   Global and not out yet: on_global() has both, and the course
                   map's search offers only what is out) and other_names
                   (Skill.search_names: the translation, aliases including
                   GameTora's names, the Japanese name), which every skill
                   search box matches but never shows

    skill_count    how many skills GET /skills lists, for the Encyclopedia's
                   Skills tab

    character_colours  {character id: [main, sub]}: each character's two
                   colours from the game files (character_colours.py), which
                   the Encyclopedia paints her tiles and pages with. Looked up
                   by an uma's or a card's `character_id`; a character the
                   files don't cover is simply absent

    character_nicknames  {character id: [nickname, ...]}: the names players
                   call a character by (models/character_nicknames.py), which
                   every uma and card search box matches but NEVER shows. A
                   map beside the catalogue, never a field of an uma or a card,
                   so nothing that draws one has a nickname to print; and this
                   route is never embedded in a prerendered page, so they reach
                   no page's source. A character nobody typed for is absent

Skills are a lookup table rather than embedded in each card: one skill is
taught by dozens of cards, and the picker's "search by skill" walks from a
skill to its cards anyway. A junction row pointing at a skill not on global is
dropped, so a player never meets a skill the game has not given them yet (the
rule in SkillQuerySet.on_global).

WHY NOT /umas AND /calculator-data
----------------------------------
/umas is three fields a row for the oshi picker, and /calculator-data knows
only cards that were on a banner, with no skills or aptitudes at all. This is
the one route that has both, and it is big (~500 KB raw, ~100 KB gzipped),
which is why it is its own lazily-fetched, cached route.

`on_global` says the card is out on Global right now, by the one rule in
calculatorapi/global_release.py: a confirmed global banner for it has started,
or the game's own release date has passed. (Until 2026-11-14 it was "in the
global client", which ran ahead of the game and, with a stale snapshot, behind
it; until 2026-10-23, "has skill links".) The team builder uses it for
cards on no banner, the launch roster and event rewards, which have no release
date: on global means out, otherwise "Not on global yet". Links are shipped
for on-global cards only, so the builder never counts a JP card's skills.

GOLD SKILLS OF A CARD NOT OUT YET
---------------------------------
`gold_skills` is on a card that is not out on Global, and only there: the gold
skills it will give, hints before events, each once, [] when it gives none.
Whole rows, not links, because most of them are not in `skills` (Global's
only): id, game_id, name (Skill.shown_name: global's, else UmaTL's, else the
Japanese one), image, rarity, tier, version, is_evolved, availability, cost and
uses_translation (credit UmaTL where the name is drawn). The Team Trials
planner draws them, since it plans with cards a player will have later.
A field of its own so `skills` keeps its promise: the team builder, the skill
search, the veteran form and the guide editor read that one as Global only.

FOR THE ENCYCLOPEDIA'S FILTERS
------------------------------
Two facts nothing but its lists read, sent here because the lists are drawn
from this payload:

* An uma's `growth`: only the stats that have a bonus, in percent
  ({"speed": 20, "wit": 10}), {} when every one is 0, null when not imported.
* A card's `gold_types`: the kinds of gold skill it gives, by GET /skills'
  `type` keys (skill_types.py), sorted, each once. On EVERY card, out or not,
  so one filter covers both halves: `skills` carries no type, and a card not
  out sends none. Every gold it gives counts, one not on Global yet included.

Built from plain values() queries rather than serializers: one query per
table for the whole catalogue (never one per card), and a few thousand
junction rows that a nested serializer would walk one by one.
"""

import json
from collections import defaultdict

from django.core.files.storage import default_storage
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import permissions
from rest_framework.decorators import api_view, permission_classes

from calculatorapi import character_colours, outside_gacha, pvp_catalogue_cache
from calculatorapi.not_changed import answer_or_not_changed
from calculatorapi.global_release import game_release_passed, released_cards, released_umas
from calculatorapi.skill_types import skill_type
from calculatorapi.models import (
    CharacterNicknames,
    Skill,
    SkillRarity,
    SupportCard,
    SupportCardSkill,
    SupportCardSkillSource,
    Uma,
    UmaSkill,
)

# The uma's ten aptitude columns, keyed by the short names the client uses.
APTITUDE_FIELDS = (
    "turf", "dirt", "short", "mile", "medium", "long",
    "front", "pace", "late", "end",
)

GROWTH_STATS = ("speed", "stamina", "power", "guts", "wit")


def image_url(name):
    """An image field's stored name -> its URL, or None when unset. The same
    URL an ImageField serializer gives with no request in its context, which
    is how /calculator-data's cached payload builds them too."""
    return default_storage.url(name) if name else None


_url = image_url


def upcoming_golds(out_cards):
    """The gold skills of every card not out on Global: {card id: [row, ...]},
    hints before events, each skill once. Two queries whatever the number of
    cards. See "GOLD SKILLS OF A CARD NOT OUT YET" in the module docstring."""
    rows = {
        skill.id: {
            "id": skill.id,
            "game_id": skill.game_id,
            "name": skill.shown_name,
            "image": _url(skill.image.name if skill.image else ""),
            "rarity": skill.rarity,
            "tier": skill.tier,
            "version": skill.version_label,
            "is_evolved": skill.evolves_from_id is not None,
            "availability": skill.availability,
            "cost": skill.cost,
            "uses_translation": skill.uses_translation,
        }
        for skill in Skill.objects.shown().filter(rarity=SkillRarity.GOLD)
    }
    golds = defaultdict(list)
    links = (
        SupportCardSkill.objects.filter(skill_id__in=rows)
        .exclude(support_card_id__in=out_cards)
        .order_by("support_card_id", "skill_id")
        .values_list("support_card_id", "skill_id", "source")
    )
    # Hints first by name: sorted as text, "event" would come before "hint".
    # The sort is stable, so each half keeps the query's order.
    for card_id, skill_id, _source in sorted(links, key=lambda link: link[2] != SupportCardSkillSource.HINT):
        # A skill a card both hints and gives by event is one skill.
        if rows[skill_id] not in golds[card_id]:
            golds[card_id].append(rows[skill_id])
    return golds


def growth(uma):
    """The stats an outfit has a growth bonus in, {"speed": 20}; None when the
    import hasn't filled them (a blank is unknown, a 0 is a real 0)."""
    bonuses = {stat: getattr(uma, f"growth_{stat}") for stat in GROWTH_STATS}
    if all(value is None for value in bonuses.values()):
        return None
    return {stat: value for stat, value in bonuses.items() if value}


def add_gold_types(cards):
    """Gives each card row its `gold_types`: the type of every gold skill it
    gives, whether or not either is on Global. Two queries whatever the number
    of cards."""
    types = {
        skill_id: skill_type(icon_id, effects)
        for skill_id, icon_id, effects in Skill.objects.shown().filter(rarity=SkillRarity.GOLD)
        .values_list("id", "icon_id", "effects")
    }
    by_card = defaultdict(set)
    links = SupportCardSkill.objects.filter(skill_id__in=types).values_list("support_card_id", "skill_id")
    for card_id, skill_id in links:
        by_card[card_id].add(types[skill_id])
    for card in cards:
        card["gold_types"] = sorted(by_card[card["id"]])


def _uma_row(uma, on_global, skills):
    """One uma as the pickers draw her."""
    return {
        "id": uma.id,
        "name": uma.name,
        "game_id": uma.game_id,
        "image": _url(uma.image.name),
        # The borderless cut when there is one (Uma.portrait). The builder
        # draws the bordered art; the portrait is there for the drawer's
        # small tiles, where a rarity border reads as a frame in a frame.
        "portrait": _url(uma.portrait.name),
        # The layered art for every framed tile, or None (Uma.portrait_layers).
        "portrait_layers": uma.portrait_layers,
        "portrait_layers_small": uma.portrait_layers_small,
        # The game's horseshoe portrait (Uma.trained_icon), or None: the
        # Team Trials page draws it in place of its drawn ring.
        "trained_icon": _url(uma.trained_icon.name if uma.trained_icon else ""),
        # Global's or an editor's title, else UmaTL's (Uma.shown_title):
        # the Encyclopedia's search matches on it, and its lists credit UmaTL.
        "title": uma.shown_title,
        "rarity": uma.rarity,
        "running_style": uma.running_style,
        # Two outfits of one character may not share a team (the game's
        # CM rule). The client checks with this; pvp_teams.py re-checks.
        "character_id": uma.character_id,
        "is_variant": uma.is_costume_variant,
        "on_global": on_global,
        "in_gacha": uma.game_id not in outside_gacha.game_ids(),
        "apt": {key: getattr(uma, f"apt_{key}") for key in APTITUDE_FIELDS},
        "growth": growth(uma),
        "skills": skills,
    }


def build_catalogue():
    """The catalogue as a plain dict. The view caches it rendered."""
    skills = []
    # `version` ("○ white", "◎ gold", ...) and `game_id` are for the guide
    # editor's skill picker and its paste-from-the-sheet matching; the team
    # builder ignores both.
    for skill in Skill.objects.on_global().prefetch_related("aliases").order_by("name", "id"):
        skills.append({
            "id": skill.id,
            "name": skill.name,
            "description": skill.description,
            "image": _url(skill.image.name if skill.image else ""),
            "rarity": skill.rarity,
            "tier": skill.tier,
            "group_id": skill.group_id,
            "cost": skill.cost,
            "game_id": skill.game_id,
            "version": skill.version_label,
            "availability": skill.availability,
            "other_names": skill.search_names,
        })
    global_ids = {skill["id"] for skill in skills}
    # Out on Global right now (global_release.py), one query each.
    now = timezone.now()
    out_umas, out_cards = released_umas(now), released_cards(now)

    uma_skills = defaultdict(list)
    for row in UmaSkill.objects.filter(skill_id__in=global_ids, uma_id__in=out_umas).values(
        "uma_id", "skill_id", "source", "level"
    ).order_by("uma_id", "source", "level", "skill_id"):
        uma_skills[row["uma_id"]].append(
            {"skill": row["skill_id"], "source": row["source"], "level": row["level"]}
        )

    card_skills = defaultdict(list)
    for row in SupportCardSkill.objects.filter(
        skill_id__in=global_ids, support_card_id__in=out_cards,
    ).values(
        "support_card_id", "skill_id", "source"
    ).order_by("support_card_id", "source", "skill_id"):
        card_skills[row["support_card_id"]].append(
            {"skill": row["skill_id"], "source": row["source"]}
        )

    golds = upcoming_golds(out_cards)

    # Trainees only: a casual outfit or an NPC is a picture, not a racer (Uma.trainees).
    umas = [
        _uma_row(uma, uma.id in out_umas, uma_skills.get(uma.id, []))
        for uma in Uma.trainees().order_by("name", "id")
    ]
    # The stand-ins for a team slot, apart from `umas` so that only a page that
    # asks for them can offer them: nearly every list of umas on the site reads
    # `umas`, and a tab older than this key never meets one it can't explain.
    placeholder_umas = [
        {**_uma_row(uma, False, []), "placeholder": True} for uma in Uma.placeholders().order_by("name", "id")
    ]

    support_cards = []
    for card in (
        SupportCard.objects.exclude(image="").exclude(image__isnull=True)
        .order_by("name", "id")
        # group_members: a group card's umas, by name, which the builder's
        # deck rules treat as that many cards. [] on every other card.
        # character_id: the game's 4-digit character, which the Encyclopedia's
        # search matches (an uma's is its outfit id's first four digits).
        .values("id", "name", "game_id", "image", "image_borderless", "card_type", "rarity", "title",
                "translated_title", "group_members", "is_placeholder", "global_release_at", "character_id")
    ):
        # Global's or an editor's title, else UmaTL's (SupportCard.shown_title).
        card["title"] = card["title"] or card.pop("translated_title")
        card.pop("translated_title", None)
        card["image"] = _url(card["image"])
        # The texture the site frames itself (FramedCard), null when there is
        # none: never a fallback to `image`, which has a frame of its own.
        card["image_borderless"] = _url(card["image_borderless"])
        card["on_global"] = card["id"] in out_cards
        card["in_gacha"] = card["game_id"] not in outside_gacha.game_ids()
        # The Collection's and the Encyclopedia's Release date sorts, for cards on no banner: the
        # game's date once it has passed (global_release.game_release_passed).
        # Selectors never read this: models/support_card.py says why.
        released = game_release_passed(card.pop("global_release_at"), now)
        card["released_at"] = released.isoformat() if released else None
        # A stand-in ("your best SSR Speed card"): always out, see SupportCard.
        card["placeholder"] = card.pop("is_placeholder")
        card["skills"] = card_skills.get(card["id"], [])
        if not card["on_global"]:
            card["gold_skills"] = golds.get(card["id"], [])
        support_cards.append(card)
    add_gold_types(support_cards)

    return {
        "umas": umas, "placeholder_umas": placeholder_umas, "support_cards": support_cards, "skills": skills,
        "character_colours": character_colours.table(),
        "character_nicknames": CharacterNicknames.as_map(),
        # The Encyclopedia's Skills tab shows how many there are before its
        # list is opened (team board, 2026-11-17): the same rule as
        # GET /skills (Skill.objects.shown()), so the two numbers agree.
        "skill_count": Skill.objects.shown().count(),
    }


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def pvp_catalogue(request):
    """Answered with the cached bytes verbatim. Unlike /calculator-data there
    is no per-user half to merge in, so nothing here needs the parsed dict. A
    browser that already holds these bytes is told so instead."""
    entry = pvp_catalogue_cache.read()
    if entry is None:
        # Re-read under the lock: a thread that waited finds the stored bytes.
        with pvp_catalogue_cache.rebuild_lock:
            entry = pvp_catalogue_cache.read()
            if entry is None:
                entry = pvp_catalogue_cache.store(
                    json.dumps(build_catalogue(), separators=(",", ":")).encode()
                )
    # Bytes already rendered, so JsonResponse (which serialises a dict) would
    # undo the point of caching them.
    return answer_or_not_changed(
        request, entry.tag,
        lambda: HttpResponse(entry.json, content_type="application/json"),  # pylint: disable=http-response-with-content-type-json
    )
