"""
What changed between two states of a PvP guide, as facts and then as sentences.

The input is the guide as ONE document (pvp_guide_document.serialize), once
from before a sitting of edits and once from now. Four steps, in the order a
caller takes them:

  known(before, after)     drops what has left the catalogue since (queries)
  diff(before, after)      the list of changes, in reading order (pure)
  with_names(changes)      saves each thing's name in the change, so its line
                           survives the thing being deleted (queries)
  lines(changes, edits)    the sentences one reader sees (queries, one per table)

FACTS, NOT SENTENCES. A change is a dict of ids and values that goes into a
JSON column as it is. The sentence is built when the guide is read, so a line
about a skill only out in Japan can be hidden from one reader and shown to
another, and follows the skill when it gets its global name.

A CHANGE:
  key    names the THING, never what happened to it: "uma:late:12",
         "skill:front:acceleration:1234", "card:55:300". An editor's rewording
         or deletion is stored by key, and the entry is worked out again on
         every save, so a key comes from the "before" side wherever there is
         one (that side stands still for the whole sitting) and never holds a
         new value, a position or a count.
  kind   uma, skill, card, deck, stats, comp, ranking, scenario, text or note:
         what the roll-up counts.
  what   added, removed, stars, tier, ...: which sentence.
  style  a PvpStyle value, or None for what belongs to the whole guide.
  ...    the ids and values that sentence needs (ID_FIELDS lists the ids).

SILENT UNLESS NAMED. compared() copies out only the fields the comparison
reads. Order, limit breaks, the borrow mark, visibility, the construction
switch and the editors' own comments are not among them, and a field added to
the document later stays silent until it is added here on purpose.
`is_highlighted` is read, but only to know how a deck's rows are drawn.
"""

import re
from collections import defaultdict, deque

from .models import Scenario, Skill, SupportCard, SupportCardRarity, SupportCardType, Uma
from .models.pvp_guide import STYLE_RANK, PvpSkillCategory, PvpStyle
from .models.skill import INHERITED_SUFFIX

# Lines about notes ("Updated the note for ..."). The team asked for them and
# said they may prove too much; False turns the whole kind off, in entries
# already stored too, and touches nothing else.
NOTE_LINES = True

# More lines than this of one kind on one style become one ("Changed 9 skills
# on Front."), so copying a whole guide over another stays readable.
ROLL_UP_ABOVE = 6

STATS = ("speed", "stamina", "power", "guts", "wit")

# Every field of a change that holds a catalogue id -> its table.
ID_FIELDS = {
    "uma": "uma",
    "skill": "skill",
    "card": "card",
    "from_card": "card",
    "to_card": "card",
    "from_scenario": "scenario",
    "to_scenario": "scenario",
}

EVERYONE = PvpStyle.EVERYONE.value


# ── What is compared ─────────────────────────────────────────────────────────

def compared(document):
    """Only the sections and fields the comparison reads. Older documents lack
    the newer fields, so everything is read with a default."""
    def rows(section, *fields):
        return [{field: _value(row, field) for field in fields} for row in document.get(section) or []]

    decks = []
    for deck in document.get("decks") or []:
        decks.append({
            "id": deck.get("id"),
            "style": deck.get("style"),
            "label": deck.get("label") or "",
            "note": deck.get("note") or "",
            "is_highlighted": bool(deck.get("is_highlighted")),
            "slots": [
                {
                    "slot": slot.get("slot"), "order": slot.get("order") or 0,
                    "support_card": slot.get("support_card"), "note": slot.get("note") or "",
                }
                for slot in deck.get("slots") or []
            ],
        })
    return {
        "scenario": document.get("scenario"),
        "style_ranking": document.get("style_ranking") or "",
        "short_description": document.get("short_description") or "",
        "meta_analysis": document.get("meta_analysis") or "",
        "stat_configs": rows("stat_configs", "style", "label", *STATS, "footnote"),
        "team_comps": rows("team_comps", "text", "note"),
        "uma_recommendations": rows("uma_recommendations", "style", "uma", "stars", "role", "note"),
        "skill_recommendations": rows("skill_recommendations", "style", "category", "tier", "skill", "note"),
        "style_notes": rows("style_notes", "style", "body"),
        "decks": decks,
    }


# Fields that are ids or numbers, where a missing one is None and not "".
_NOT_TEXT = {"uma", "stars", "skill", "tier"}


def _value(row, field):
    value = row.get(field)
    return value if field in _NOT_TEXT else value or ""


def known(before, after):
    """Both documents without the umas, skills, cards and scenario that are no
    longer in the catalogue. Deleting one takes its rows out of the guide with
    no save, and the next entry would otherwise say an editor removed it. A
    skill with no name left counts as gone, because the guide stops showing it.
    One query per table."""
    documents = [compared(before), compared(after)]
    wanted = {"uma": set(), "skill": set(), "card": set(), "scenario": set()}
    for document in documents:
        wanted["uma"].update(row["uma"] for row in document["uma_recommendations"])
        wanted["skill"].update(row["skill"] for row in document["skill_recommendations"])
        wanted["card"].update(slot["support_card"] for deck in document["decks"] for slot in deck["slots"])
        wanted["scenario"].add(document["scenario"])
    tables = {
        "uma": Uma.objects, "skill": Skill.objects.shown(), "card": SupportCard.objects, "scenario": Scenario.objects,
    }
    there = {}
    for table, ids in wanted.items():
        ids.discard(None)
        there[table] = set(tables[table].filter(pk__in=ids).values_list("pk", flat=True)) if ids else set()

    for document in documents:
        document["uma_recommendations"] = [
            row for row in document["uma_recommendations"] if row["uma"] in there["uma"]
        ]
        document["skill_recommendations"] = [
            row for row in document["skill_recommendations"] if row["skill"] in there["skill"]
        ]
        for deck in document["decks"]:
            deck["slots"] = [
                slot for slot in deck["slots"]
                if slot["support_card"] is None or slot["support_card"] in there["card"]
            ]
        if document["scenario"] not in there["scenario"]:
            document["scenario"] = None
    return tuple(documents)


# ── The comparison ───────────────────────────────────────────────────────────

def diff(before, after):
    """Every change from one document to the other, in the order an entry lists
    them. Pure: no queries, and nothing outside compared() is looked at."""
    before, after = compared(before), compared(after)
    changes = [
        *_uma_changes(before["uma_recommendations"], after["uma_recommendations"]),
        *_skill_changes(before["skill_recommendations"], after["skill_recommendations"]),
        *_deck_changes(before["decks"], after["decks"]),
        *_stat_changes(before["stat_configs"], after["stat_configs"]),
        *_ranking_changes(before["style_ranking"], after["style_ranking"]),
        *_comp_changes(before["team_comps"], after["team_comps"]),
        *_scenario_changes(before["scenario"], after["scenario"]),
        *_text_changes(before, after),
    ]
    # Two rows can share an identity (a stand-in card held twice, two unnamed
    # stat rows of one style). The later ones get a number.
    seen = defaultdict(int)
    for change in changes:
        key = change["key"]
        seen[key] += 1
        if seen[key] > 1:
            change["key"] = f"{key}:{seen[key]}"
    return changes


def _change(key, kind, what, style=None, **facts):
    return {"key": key, "kind": kind, "what": what, "style": style, **facts}


def _squash(text):
    """A text without its spacing: a change in spacing alone is no change."""
    return "".join((text or "").split())


def _same(one, other):
    return _squash(one) == _squash(other)


def _match(before, after, *identities):
    """Pair the rows of two lists: ([(before, after)], [gone], [new]), pairs and
    new rows in the order of `after`, gone ones in the order of `before`.

    `identities` are functions from a row to what identifies it, strictest
    first: whatever the first one can't pair is offered to the next. None from
    one of them means the row can't be paired that way.
    """
    partner = {}
    left = list(range(len(before)))
    for identity in identities:
        waiting = defaultdict(deque)
        for i in left:
            value = identity(before[i])
            if value is not None:
                waiting[value].append(i)
        for j, row in enumerate(after):
            if j not in partner and waiting.get(identity(row)):
                partner[j] = waiting[identity(row)].popleft()
        taken = set(partner.values())
        left = [i for i in left if i not in taken]
    return (
        [(before[partner[j]], row) for j, row in enumerate(after) if j in partner],
        [before[i] for i in left],
        [row for j, row in enumerate(after) if j not in partner],
    )


def _by_style(changes, notes):
    """One section's changes by style, in the guide's order, a style's notes
    after its other lines."""
    return sorted([*changes, *notes], key=lambda change: STYLE_RANK.get(change["style"], len(STYLE_RANK)))


def _uma_changes(before, after):
    changes, notes = [], []
    pairs, gone, new = _match(before, after, lambda row: (row["style"], row["uma"]))
    partner = {(row["style"], row["uma"]): old for old, row in pairs}
    for row in after:
        style, uma = row["style"], row["uma"]
        key = f"uma:{style}:{uma}"
        if row in new:
            changes.append(_change(key, "uma", "added", style, uma=uma, stars=row["stars"]))
            continue
        old = partner[(style, uma)]
        if old["stars"] != row["stars"] and None not in (old["stars"], row["stars"]):
            changes.append(_change(key, "uma", "stars", style, uma=uma, **{"from": old["stars"], "to": row["stars"]}))
        if not _same(old["role"], row["role"]):
            changes.append(_change(f"{key}:role", "uma", "role", style, uma=uma, to=row["role"].strip()))
        if not _same(old["note"], row["note"]):
            notes.append(_change(f"note:{key}", "note", "uma", style, uma=uma))
    changes += [
        _change(f"uma:{row['style']}:{row['uma']}", "uma", "removed", row["style"], uma=row["uma"]) for row in gone
    ]
    return _by_style(changes, notes)


def _skill_changes(before, after):
    """A skill is one row per style AND category. Paired in its own category
    first, so one that is in two categories keeps both; then by style, which is
    a move from one category to another."""
    changes, notes = [], []
    pairs, gone, new = _match(
        before, after,
        lambda row: (row["style"], row["skill"], row["category"]),
        lambda row: (row["style"], row["skill"]),
    )
    partner = {(row["style"], row["skill"], row["category"]): old for old, row in pairs}
    for row in after:
        style, skill = row["style"], row["skill"]
        if row in new:
            # No category in the key: refiling a skill added in this sitting
            # must not make it another line.
            key = f"skill:{style}:new:{skill}"
            changes.append(_change(key, "skill", "added", style, skill=skill, tier=row["tier"]))
            continue
        old = partner[(style, skill, row["category"])]
        key = f"skill:{style}:{old['category']}:{skill}"
        tiers = {"from": old["tier"], "to": row["tier"]}
        if old["category"] != row["category"]:
            changes.append(_change(
                key, "skill", "moved", style, skill=skill,
                from_category=old["category"], to_category=row["category"], **tiers,
            ))
        elif old["tier"] != row["tier"]:
            changes.append(_change(key, "skill", "tier", style, skill=skill, **tiers))
        if not _same(old["note"], row["note"]):
            notes.append(_change(f"note:{key}", "note", "skill", style, skill=skill))
    for row in gone:
        key = f"skill:{row['style']}:{row['category']}:{row['skill']}"
        changes.append(_change(key, "skill", "removed", row["style"], skill=row["skill"]))
    return _by_style(changes, notes)


# ── Decks ────────────────────────────────────────────────────────────────────

def _deck_changes(before, after):
    """By id; then, for a deck a restore or a copy brought back with a new id,
    by style and label. Kept deck by deck: its name, its cards, its notes."""
    changes = []
    pairs, gone, new = _match(
        before, after,
        lambda deck: deck["id"],
        lambda deck: (deck["style"], _squash(deck["label"])),
    )
    partner = {id(deck): old for old, deck in pairs}
    for deck in after:
        style, label = deck["style"], deck["label"].strip()
        if deck in new:
            changes.append(_change(f"deck:{deck['id']}", "deck", "added", style, deck=label))
            continue
        old = partner[id(deck)]
        key = f"deck:{old['id']}"
        old_label = old["label"].strip()
        if old["style"] != style:
            changes.append(_change(
                f"{key}:style", "deck", "moved", style, deck=old_label, from_style=old["style"], to_style=style,
            ))
        if not _same(old_label, label):
            changes.append(_change(f"{key}:label", "deck", "renamed", style, **{"from": old_label, "to": label}))
        changes += _slot_changes(old, deck)
    changes += [
        _change(f"deck:{deck['id']}", "deck", "removed", deck["style"], deck=deck["label"].strip()) for deck in gone
    ]
    return _by_style(changes, [])


def _slot_rows(deck, flat):
    """A deck's rows as (cards, texts). `place` is where a swap is looked for.

    An ordinary deck has six slots, each with a main card (order 0) and its
    alternatives. A swap-ins deck (Honorable Mentions) is a flat row of cards:
    the site draws every row alike, so there each row is a main card and its
    place is the slot and the order together.
    """
    cards, texts = [], []
    for slot in deck["slots"]:
        row = {
            "card": slot["support_card"],
            "slot": slot["slot"],
            "main": flat or slot["order"] == 0,
            "place": (slot["slot"], slot["order"]) if flat else slot["slot"],
            "note": slot["note"],
        }
        (texts if row["card"] is None else cards).append(row)
    return cards, texts


def _slot_changes(old, deck):  # pylint: disable=too-many-locals
    """The lines of one deck that is in both documents."""
    # Flat if EITHER side is, so ticking "Swap-ins" itself says nothing.
    flat = old["is_highlighted"] or deck["is_highlighted"]
    cards_before, texts_before = _slot_rows(old, flat)
    cards, texts = _slot_rows(deck, flat)

    # A card stays itself wherever it is dragged, as long as it keeps its role
    # (main or alternative). The stricter identities only settle which row is
    # which when a deck holds one card twice.
    kept, gone, new = _match(
        cards_before, cards,
        lambda row: (row["card"], row["main"], row["place"], _squash(row["note"])),
        lambda row: (row["card"], row["main"], _squash(row["note"])),
        lambda row: (row["card"], row["main"], row["place"]),
        lambda row: (row["card"], row["main"]),
    )
    # A slot whose card changed has its line: the text beside it adds none.
    touched = {row["place"] for row in [*gone, *new]}

    style, label = deck["style"], deck["label"].strip()
    changes = _card_changes(f"card:{old['id']}", gone, new, cards, flat)

    noted = []
    for row_before, row in kept:
        if not _same(row_before["note"], row["note"]) and row["card"] not in noted:
            noted.append(row["card"])
    changes += [_change(f"note:card:{old['id']}:{card}", "note", "card", card=card) for card in noted]

    _, texts_gone, texts_new = _match(texts_before, texts, lambda row: _squash(row["note"]))
    own_text = any(row["place"] not in touched for row in [*texts_gone, *texts_new])
    if own_text or not _same(old["note"], deck["note"]):
        changes.append(_change(f"note:deck:{old['id']}", "note", "deck"))
    return [{**change, "style": style, "deck": label} for change in changes]


def _take(rows, wanted):
    """Remove and return the first row `wanted` accepts, or None."""
    for index, row in enumerate(rows):
        if wanted(row):
            return rows.pop(index)
    return None


def _card_changes(key, gone, new, cards, flat):  # pylint: disable=too-many-locals,too-many-branches
    """What happened to the cards that left a role and the ones that took one.

    `gone` and `new` hold rows (card, main or alternative, place); `cards` is
    the deck as it is now. A card in both lists changed role, so it is looked
    at first; what is left pairs up as swaps, and the rest came or went.
    """
    found = []  # (where in the deck, change)

    def say(row, what, card, facts):
        # Keyed by the card that was there before the sitting, if any.
        found.append(((row["place"], not row["main"]), _change(f"{key}:{card}", "card", what, **facts)))

    mains_gone = [row for row in gone if row["main"]]
    others_gone = [row for row in gone if not row["main"]]
    mains_new = [row for row in new if row["main"]]
    others_new = [row for row in new if not row["main"]]

    def same_card(row, place):
        """Accepts the row's card, at one place or (None) anywhere."""
        return lambda other: other["card"] == row["card"] and place in (None, other["place"])

    # A main card that is now an alternative.
    for old in list(mains_gone):
        demoted = _take(others_new, same_card(old, old["place"])) or _take(others_new, same_card(old, None))
        if demoted is None:
            continue
        mains_gone.remove(old)
        main = next((row for row in cards if row["main"] and row["place"] == demoted["place"]), None)
        if main in mains_new:
            mains_new.remove(main)
            if _take(others_gone, same_card(main, main["place"])) is None:
                _take(others_gone, same_card(main, None))
            say(main, "main_over", old["card"], {"from_card": old["card"], "to_card": main["card"]})
        else:
            say(demoted, "now_alternative", old["card"], {"card": old["card"]})

    # An alternative that is now a main card, where the old main is not an
    # alternative: it took the old one's place, or a place of its own.
    for row in list(mains_new):
        promoted = _take(others_gone, same_card(row, row["place"])) or _take(others_gone, same_card(row, None))
        if promoted is None:
            continue
        mains_new.remove(row)
        old = _take(mains_gone, lambda other, places=(row["place"], promoted["place"]): other["place"] in places)
        if old is not None:
            say(row, "swapped", old["card"], {"from_card": old["card"], "to_card": row["card"]})
        else:
            say(row, "now_main", f"other:{row['card']}", {"card": row["card"]})

    # One card for another in the same place. In an ordinary deck, also one for
    # another anywhere: six slots, so a card out and a card in is a change of
    # card however the rest were dragged. A swap-ins row has no such count.
    swaps, mains_gone, mains_new = _match(
        mains_gone, mains_new, lambda row: row["place"], lambda row: None if flat else "any",
    )
    for old, row in swaps:
        say(row, "swapped", old["card"], {"from_card": old["card"], "to_card": row["card"]})

    for row in mains_new:
        say(row, "added", f"new:{row['card']}", {"card": row["card"]})
    for row in mains_gone:
        say(row, "removed", row["card"], {"card": row["card"]})
    for row in others_new:
        say(row, "alternative_added", f"other:new:{row['card']}", {"card": row["card"]})
    for row in others_gone:
        say(row, "alternative_removed", f"other:{row['card']}", {"card": row["card"]})
    return [change for _, change in sorted(found, key=lambda item: item[0])]


# ── Stats, comps and the guide's own fields ──────────────────────────────────

def _stat_changes(before, after):  # pylint: disable=too-many-locals
    changes, notes = [], []

    def identity(row):
        return (row["style"], _squash(row["label"]))

    pairs, gone, new = _match(
        before, after,
        # A row that didn't change is itself, so two rows of one name can be
        # dragged past each other.
        lambda row: (*identity(row), *(_squash(row[stat]) for stat in STATS), _squash(row["footnote"])),
        identity,
    )
    for old, row in pairs:
        facts = {"label": row["label"].strip()}
        key = f"stats:{row['style']}:{old['label'].strip()}"
        values = [
            [stat, old[stat].strip(), row[stat].strip()] for stat in STATS if not _same(old[stat], row[stat])
        ]
        if values:
            changes.append(_change(key, "stats", "changed", row["style"], values=values, **facts))
        if not _same(old["footnote"], row["footnote"]):
            notes.append(_change(f"note:{key}", "note", "stats", row["style"], **facts))
    for what, rows in (("added", new), ("removed", gone)):
        for row in rows:
            label = row["label"].strip()
            changes.append(_change(f"stats:{row['style']}:{label}", "stats", what, row["style"], label=label))
    return _by_style(changes, notes)


def _comp_changes(before, after):
    changes, notes = [], []
    pairs, gone, new = _match(
        before, after,
        lambda row: (_squash(row["text"]), _squash(row["note"])),
        lambda row: _squash(row["text"]),
    )
    for old, row in pairs:
        if not _same(old["note"], row["note"]):
            text = row["text"].strip()
            notes.append(_change(f"note:comp:{old['text'].strip()}", "note", "comp", comp=text))
    for what, rows in (("added", new), ("removed", gone)):
        for row in rows:
            text = row["text"].strip()
            changes.append(_change(f"comp:{text}", "comp", what, comp=text))
    return [*changes, *notes]


def _ranking_changes(before, after):
    if _same(before, after):
        return []
    return [_change("style_ranking", "ranking", "changed", **{"from": before.strip(), "to": after.strip()})]


def _scenario_changes(before, after):
    if before == after:
        return []
    return [_change("scenario", "scenario", "changed", from_scenario=before, to_scenario=after)]


def _text_changes(before, after):
    """The text boxes: that one was rewritten, never what it says."""
    changes = [
        _change(f"text:{box}", "text", box)
        for box in ("meta_analysis", "short_description") if not _same(before[box], after[box])
    ]
    old = {row["style"]: row["body"] for row in before["style_notes"]}
    new = {row["style"]: row["body"] for row in after["style_notes"]}
    for style in sorted({*old, *new}, key=lambda style: STYLE_RANK.get(style, len(STYLE_RANK))):
        if not _same(old.get(style), new.get(style)):
            changes.append(_change(f"text:advice:{style}", "text", "advice", style))
    return changes


# ── Names ────────────────────────────────────────────────────────────────────

class Names:  # pylint: disable=too-few-public-methods
    """The umas, skills, cards and scenarios a list of changes is about, one
    query per table. Give it the changes of every entry of a guide at once and
    pass it to lines() for each, so ten entries cost what one does."""

    def __init__(self, changes):
        wanted = defaultdict(set)
        for change in changes:
            for table, row_id in _things(change):
                wanted[table].add(row_id)
        tables = {
            "uma": Uma.objects.only("id", "name"),
            "skill": Skill.objects.only(
                "id", "game_id", "name", "translated_name", "jp_name", "availability", "rarity",
            ),
            "card": SupportCard.objects.only("id", "name", "title", "card_type", "rarity", "is_placeholder"),
            "scenario": Scenario.objects.only("id", "name"),
        }
        self._rows = {table: tables[table].in_bulk(ids) for table, ids in wanted.items()}

    def get(self, table, row_id):
        """The row, or None for one that has since been deleted."""
        return self._rows.get(table, {}).get(row_id)


def _things(change):
    """(table, id) for everything a change is about."""
    return [
        (table, change[field]) for field, table in ID_FIELDS.items() if change.get(field) is not None
    ]


def _skill_name(skill):
    """The name that finds this skill again inside [[ ]]: a unique's inherited
    copy shares the unique's name, and is written "Name (inherited)"
    (SkillQuerySet.resolve_names)."""
    name = skill.shown_name
    if name and 900000 <= skill.game_id < 1000000:
        return name + INHERITED_SUFFIX
    return name


def _card_name(card):
    """"Super Creek (Stamina)", with the rarity when it isn't an SSR: many
    cards share a name, and the type is what players tell them apart by. A
    stand-in card ("SSR Speed") says all of it in its name."""
    if card.is_placeholder:
        return card.name
    details = []
    if card.card_type:
        details.append(SupportCardType(card.card_type).label)
    if card.rarity is not None and card.rarity != SupportCardRarity.SSR:
        details.append(SupportCardRarity(card.rarity).label)
    return f"{card.name} ({' '.join(details)})" if details else card.name


def with_names(changes):
    """The changes, each with the names of what it is about ("names"), for a
    line that has to outlive its uma, skill or card. Call it before storing.

    UmaTL's text is never saved: it is only ever shown beside its credit. So a
    skill is saved under Global's name or not at all, and only while every
    reader may see it, because nothing can check that once the row is gone."""
    names = Names(changes)
    stored = []
    for change in changes:
        saved = {}
        for table, row_id in _things(change):
            row = names.get(table, row_id)
            if row is None:
                name = (change.get("names") or {}).get(f"{table}:{row_id}")
            elif table == "skill":
                name = _skill_name(row) if row.name and row.is_on_global else None
            elif table == "card":
                name = _card_name(row)
            else:
                name = row.name
            if name:
                saved[f"{table}:{row_id}"] = name
        stored.append({**change, "names": saved})
    return stored


# ── The sentences ────────────────────────────────────────────────────────────

def lines(changes, edits=None, *, preview, names=None):
    """The sentences of one entry that this reader sees, in order.

    `edits` is what an editor did to it, by key:
        {"<key>": {"text": "their wording"}}   or   {"<key>": {"hidden": true}}
    A key is a change's own, or a rolled-up line's ("many:skill:front"). Other
    fields in an edit are ignored. `preview` is whether the reader sees skills
    only out in Japan (pvp_guide_editing.sees_skills_preview). `names` is a
    Names shared between entries.
    """
    return [line["text"] for line in every_line(changes, edits, preview=preview, names=names) if not line["hidden"]]


def every_line(changes, edits=None, *, preview, names=None):
    """What lines() is made from, for the editors' own list: [{key, text,
    automatic, hidden, members}], the deleted lines and the wording an editor
    replaced included. NEVER for a reader.

    `members` is the keys of the changes under the line: its own, or for a
    rolled-up line each one it stands for. Deleting a rolled-up line has to
    hide those and never the "many:" key itself, because a reader who can't
    see some of them may be under the limit and be shown the single lines."""
    # An edit put back to nothing (no wording, not deleted) is no edit.
    edits = {key: edit for key, edit in (edits or {}).items() if edit.get("text") or edit.get("hidden")}
    wording = _Wording(changes, names or Names(changes))
    said = []
    for change in changes:
        if change["kind"] == "note" and not NOTE_LINES:
            continue
        # Before anything is counted or reworded: a rolled-up count must not
        # tell a reader about a skill they can't see, nor may an editor's words.
        if not preview and wording.only_in_japan(change):
            continue
        sentence = wording.sentence(change)
        if sentence is not None:
            said.append((change["key"], change, sentence))

    result = []
    for key, automatic, members in _rolled_up(said, edits):
        edit = edits.get(key, {})
        result.append({
            "key": key,
            "text": edit.get("text") or automatic,
            "automatic": automatic,
            "hidden": bool(edit.get("hidden")),
            "members": members,
        })
    return result


def _rolled_up(said, edits):
    """(key, sentence, the keys under it) with each long run of one kind on one
    style made one line, where the last of them stood.

    A line an editor touched stays by itself: their words are kept, and one
    they deleted isn't counted back in."""
    groups = defaultdict(list)
    for key, change, _ in said:
        if key not in edits:
            groups[(change["kind"], change["style"])].append(change)
    last = {
        group[-1]["key"]: group
        for (kind, _), group in groups.items() if len(group) > ROLL_UP_ABOVE and kind in _MANY
    }
    swallowed = {change["key"] for group in last.values() for change in group}
    for key, change, sentence in said:
        if key in last:
            kind, style = change["kind"], change["style"]
            yield (
                f"many:{kind}:{style or 'guide'}", _MANY[kind](_count(kind, last[key]), style),
                [member["key"] for member in last[key]],
            )
        elif key not in swallowed:
            yield key, sentence, [key]


def _count(kind, group):
    """How many things a rolled-up line is about. An uma can have two lines
    (stars and role) and a skill can be in two categories: each is one."""
    if kind in ("uma", "skill"):
        return len({change[kind] for change in group})
    return len(group)


def _style(style):
    return PvpStyle(style).label


def _on(style):
    """Where an uma or a skill sits: "on Front", "in General skills"."""
    return "in General skills" if style == EVERYONE else f"on {_style(style)}"


def _decks(style):
    return "general decks" if style == EVERYONE else f"{_style(style)} decks"


def _styled(style, name):
    """"Front Standard", and plain "Xoguri Front" when the name says its style
    already (or there is no style to say)."""
    if style == EVERYONE or re.search(rf"\b{re.escape(_style(style))}\b", name, re.IGNORECASE):
        return name
    return f"{_style(style)} {name}".strip()


def _stats(style, label):
    """"Front stats", "recommended stats", "\"Trackblazer\" stats"."""
    if label:
        return f"{_styled(style, chr(34) + label + chr(34))} stats"
    return "recommended stats" if style == EVERYONE else f"{_style(style)} stats"


def _many_notes(count, style):
    if style is None:
        return f"Updated {count} notes on the team comps."
    return f"Updated {count} general notes." if style == EVERYONE else f"Updated {count} notes on {_style(style)}."


# The rolled-up line of each kind that can have many on one style.
_MANY = {
    "uma": lambda count, style: f"Changed {count} umas on {_style(style)}.",
    "skill": lambda count, style: (
        f"Changed {count} General skills." if style == EVERYONE else f"Changed {count} skills on {_style(style)}."
    ),
    "card": lambda count, style: f"Changed {count} cards on the {_decks(style)}.",
    "deck": lambda count, style: f"Changed {count} of the {_decks(style)}.",
    "stats": lambda count, style: f"Changed {count} rows of {_stats(style, '')}.",
    "comp": lambda count, _style_: f"Changed {count} team comps.",
    "note": _many_notes,
}


def _ended(sentence):
    """With its full stop, unless an editor's own text ended it with one."""
    return sentence if sentence.endswith((".", "!", "?")) else f"{sentence}."


def _plural_stars(stars):
    return "1 star" if stars == 1 else f"{stars} stars"


class _Wording:
    """One entry's sentences: a method per kind, reached through sentence()."""

    def __init__(self, changes, names):
        self.names = names
        # Cards of this entry that would read the same get Global's title.
        cards = {row_id for change in changes for table, row_id in _things(change) if table == "card"}
        readings = defaultdict(list)
        for row_id in cards:
            card = names.get("card", row_id)
            if card is not None:
                readings[_card_name(card)].append(row_id)
        self.titled = {row_id for ids in readings.values() if len(ids) > 1 for row_id in ids}

    def only_in_japan(self, change):
        """Is this about a skill a reader without the preview may not see?"""
        skill = self.names.get("skill", change.get("skill"))
        return skill is not None and not skill.is_on_global

    def sentence(self, change):
        """The automatic wording, or None when what it is about was deleted
        and no name was saved for it."""
        for table, row_id in _things(change):
            if not self._name(change, table, row_id):
                return None
        return _ended(getattr(self, f"_{change['kind']}")(change))

    def _name(self, change, table, row_id):
        """How a sentence names something. A deleted one keeps the name saved
        for it, as plain words: nothing is left for a mention to open."""
        row = self.names.get(table, row_id)
        if row is None:
            return (change.get("names") or {}).get(f"{table}:{row_id}")
        if table == "uma":
            return f"(({row.name}))"
        if table == "skill":
            name = _skill_name(row)
            return f"[[{name}]]" if name else None
        if table == "card":
            # Only Global's own title. UmaTL's would need its credit beside it.
            title = row.title.strip().removeprefix("[").removesuffix("]") if row_id in self.titled else ""
            return f"{_card_name(row)} [{title}]" if title else _card_name(row)
        return row.name

    def _uma(self, change):
        uma, style = self._name(change, "uma", change["uma"]), _style(change["style"])
        what = change["what"]
        if what == "added":
            stars = f" with {_plural_stars(change['stars'])}" if change["stars"] else ""
            return f"Added {uma} to {style}{stars}"
        if what == "removed":
            return f"Removed {uma} from {style}"
        if what == "role":
            if not change["to"]:
                return f"Removed {uma}'s role on {style}"
            return f"Changed {uma}'s role on {style} to \"{change['to']}\""
        verb = "Raised" if change["to"] > change["from"] else "Lowered"
        return f"{verb} {uma} from {change['from']} to {_plural_stars(change['to'])} on {style}"

    def _skill(self, change):
        skill, style, what = self._name(change, "skill", change["skill"]), change["style"], change["what"]
        place = "General skills" if style == EVERYONE else _style(style)
        if what == "added":
            return f"Added {skill} to {place}" + ("" if change["tier"] is None else f" in Tier {change['tier']}")
        if what == "removed":
            return f"Removed {skill} from {place}"
        old, new = change["from"], change["to"]
        if what == "moved":
            categories = [PvpSkillCategory(change[side]).label for side in ("from_category", "to_category")]
            now = "" if old == new else f", now {'without a tier' if new is None else f'Tier {new}'}"
            return f"Moved {skill} from {categories[0]} to {categories[1]} {_on(style)}{now}"
        if old is None:
            return f"Put {skill} in Tier {new} {_on(style)}"
        if new is None:
            return f"Took {skill} out of the tiers {_on(style)}"
        # Tier 0 is the top, so a smaller number is a raise.
        return f"{'Raised' if new < old else 'Lowered'} {skill} from Tier {old} to Tier {new} {_on(style)}"

    def _card(self, change):
        what, on_deck = change["what"], f"the {_styled(change['style'], change['deck'])}"
        if what in ("swapped", "main_over"):
            old = self._name(change, "card", change["from_card"])
            new = self._name(change, "card", change["to_card"])
            if what == "swapped":
                # Two cards that can't be told apart even by title.
                return f"Changed {old} to {'another ' if old == new else ''}{new} on {on_deck}"
            return f"Made {new} the main pick over {'another ' if old == new else ''}{old} on {on_deck}"
        card = self._name(change, "card", change["card"])
        return {
            "added": f"Added {card} to {on_deck}",
            "removed": f"Removed {card} from {on_deck}",
            "alternative_added": f"Added {card} as an alternative on {on_deck}",
            "alternative_removed": f"Removed {card} as an alternative on {on_deck}",
            "now_main": f"Made {card} a main pick on {on_deck}",
            "now_alternative": f"Made {card} an alternative on {on_deck}",
        }[what]

    def _deck(self, change):
        what, decks = change["what"], _decks(change["style"])
        if what == "renamed":
            # Quoted: a deck can be called "Fully upgraded", which reads as part of the sentence.
            return f"Renamed \"{change['from']}\" to \"{change['to']}\" in the {decks}"
        if what == "moved":
            ends = [
                "every style" if change[side] == EVERYONE else _style(change[side])
                for side in ("from_style", "to_style")
            ]
            return f"Moved {change['deck']} from {ends[0]} to {ends[1]}"
        if what == "added":
            return f"Added {change['deck']} to the {decks}"
        return f"Removed {change['deck']} from the {decks}"

    def _stats(self, change):
        what, style, label = change["what"], change["style"], change["label"]
        if what == "changed":
            values = ", ".join(
                f"{stat.capitalize()} {f'{old} to ' if old else 'to '}{new or 'none'}"
                for stat, old, new in change["values"]
            )
            return f"Changed the {_stats(style, label)}: {values}"
        named = f"\"{label}\" stats" if label else "recommended stats"
        whose = "" if style == EVERYONE else f" for {_style(style)}"
        if what == "added":
            return f"Added {'the ' if label else ''}{named}{whose}"
        return f"Removed the {named}{whose}"

    def _ranking(self, change):
        if not change["to"]:
            return "Removed the style ranking"
        return f"{'Changed' if change['from'] else 'Set'} the style ranking to {change['to']}"

    def _comp(self, change):
        return f"{'Added' if change['what'] == 'added' else 'Removed'} the team comp {change['comp']}"

    def _scenario(self, change):
        old, new = (
            change[side] and self._name(change, "scenario", change[side]) for side in ("from_scenario", "to_scenario")
        )
        if not new:
            return f"Removed the scenario {old}"
        return f"Changed the scenario from {old} to {new}" if old else f"Set the scenario to {new}"

    def _text(self, change):
        if change["what"] == "advice":
            style = "general" if change["style"] == EVERYONE else _style(change["style"])
            return f"Updated the {style} advice"
        return f"Updated the {change['what'].replace('_', ' ')}"

    def _note(self, change):
        what, style = change["what"], change["style"]
        if what == "deck":
            return f"Updated the notes on the {_styled(style, change['deck'])}"
        if what == "stats":
            return f"Updated the note on the {_stats(style, change['label'])}"
        if what == "comp":
            return f"Updated the note on the team comp {change['comp']}"
        name = self._name(change, what, change[what])
        where = f"on the {_styled(style, change['deck'])}" if what == "card" else _on(style)
        return f"Updated the note for {name} {where}"


__all__ = [
    "NOTE_LINES", "ROLL_UP_ABOVE", "Names", "compared", "known", "diff", "with_names", "lines", "every_line",
]
