"""
The Guides tab counted on the server, for a reader without early access
(notes/rankings-public-plan.md, PR 2). Early access gets the raw rows and
counts them in the browser (utils/guideRankings.ts); a free reader can't have
those rows, because most guides are Supporters only and the rows ARE their
decks. So the server counts under the reader's filters and sends the top ten.

THE SAME RULES AS utils/guideRankings.ts, line for line (its header has them).
Two copies of one rule set must agree, or a free reader's ten differs from a
supporter's under the same filters, so both repos run one fixture:
tests/fixtures/guide_rankings_parity.json here, and the identical
src/__tests__/fixtures/guideRankingsParity.json in the web repo. Change a rule
on both sides and both copies together.

THE EVENT ORDER IS THE CLIENT'S. The browser orders events by the dates
/calculator-data sends (raceEventsInOrder) and sends that order as `events`;
the window counts by position in it. Taking the order from the reader adds no
reach: every guide is counted under the floor and the cut whatever the order.

THE FLOOR (owner, 2026-12-02). Each guide holds ONE deck per strategy and tier,
so one strategy, one tier and one guide would make a Supporters-only deck's
cards the free "top ten". Under FREE_MIN_DECKS counted decks the answer has
no rows (`too_narrow`), and the page shows the supporter link instead.

AGGREGATES, NEVER APPEARANCES. An opened row draws how a pick splits by event,
strategy and tier, and its use per event. The browser builds those from each
deck's (event, strategy, tier) rows; a free reader gets the totals only.
"""

from django.core.cache import caches

from calculatorapi.models import SupportCard
from calculatorapi.rankings_cache import CACHE_ALIAS
from calculatorapi.rankings_public import TOP, known_ids, sparse

# Decks a free reader's count must cover (owner, 2026-12-02): about two guides
# with every box ticked.
FREE_MIN_DECKS = 30

KINDS = ("cm", "loh")
# The window's sizes after "All guides" (utils/guideRankings.ts WINDOW_SIZES).
WINDOW_SIZES = (3, 5, 10)
UMAS = "umas"
OVERALL = "overall"
NO_SCENARIO = "none"

TYPES_KEY = "rankings:card-types:v1"
TYPES_TTL_SECONDS = 60 * 60


def card_types():
    """{card id: card type} for the cards the page can draw (the team
    builder's catalogue: a picture, and a type to place it under)."""
    cache = caches[CACHE_ALIAS]
    types = cache.get(TYPES_KEY)
    if types is None:
        types = dict(
            SupportCard.objects.exclude(image="").exclude(image__isnull=True)
            .exclude(card_type__isnull=True).exclude(card_type="")
            .values_list("id", "card_type")
        )
        cache.set(TYPES_KEY, types, TYPES_TTL_SECONDS)
    return types


def ref(kind, event):
    """"cm-21", the client's formatPvpEvent."""
    return f"{kind}-{event}"


def _set(params, name):
    """A tick box set from `name`: absent means every box (None), present means
    exactly the listed values ("" is none ticked)."""
    if name not in params:
        return None
    return {value for value in params[name].split(",") if value}


def parse(params):
    """The reader's filters, window and lens from the query string; anything
    absent or unknown means every box ticked, every guide, Overall. (The page
    opens on narrower filters, Next 5 without Beginner, and sends them.)"""
    scenarios = _set(params, "scenarios")
    size = params.get("window")
    size = int(size) if size and size.isdigit() and int(size) in WINDOW_SIZES else None
    kinds = _set(params, "kinds")
    return {
        "kinds": None if kinds is None else kinds & set(KINDS),
        "scenarios": None if scenarios is None else {
            None if value == NO_SCENARIO else int(value) for value in scenarios
            if value == NO_SCENARIO or value.isdigit()
        },
        "styles": _set(params, "styles"),
        "tiers": _set(params, "tiers"),
        "types": _set(params, "types"),
        "events": [value for value in params.get("events", "").split(",") if value],
        "size": size,
        "from": params.get("from"),
        "lens": params.get("lens") or OVERALL,
    }


def _passes(allowed, value):
    return allowed is None or value in allowed


def counted_guides(guides, filters):
    """(event ref, guide) in the reader's event order: the guides that pass the
    event-level boxes (CM / LoH, scenario), cut to the window. The window
    counts events that pass; a guide for an event the reader's calendar
    doesn't list can't be placed and is left out (countedGuides)."""
    by_event = {ref(guide["kind"], guide["event"]): guide for guide in guides}
    events = filters["events"]
    start = 0
    if filters["size"] is not None:
        if filters["from"] not in events:
            return []
        start = events.index(filters["from"])
    out = []
    for event in events[start:]:
        guide = by_event.get(event)
        if guide is None or not _passes(filters["kinds"], guide["kind"]):
            continue
        if not _passes(filters["scenarios"], guide["scenario"]):
            continue
        out.append((event, guide))
    return out if filters["size"] is None else out[: filters["size"]]


def counted_decks(counted, filters):
    """Decks whose strategy and tier pass, whatever their cards (countedDecks)."""
    return len({
        row["deck"] for _, guide in counted for row in guide["cards"]
        if _passes(filters["styles"], row["style"]) and _passes(filters["tiers"], row["tier"])
    })


def _appear(rank, event, row, count):
    """One appearance, folded into the totals an opened row draws: `count` is
    what it adds, 1 for a card's deck and her stars for an uma (the
    appearance's `count` in guideRankings.ts)."""
    if row.get("role") == "alt":
        return
    rank["by_event"][event] = rank["by_event"].get(event, 0) + count
    rank["by_style"][row["style"]] = rank["by_style"].get(row["style"], 0) + count
    if "tier" in row:
        rank["by_tier"][row["tier"]] = rank["by_tier"].get(row["tier"], 0) + count


def rank_cards(counted, filters, types):
    """Support cards, most decks first, then more events (rankCards)."""
    ranks = {}
    for event, guide in counted:
        for row in guide["cards"]:
            if not _passes(filters["styles"], row["style"]) or not _passes(filters["tiers"], row["tier"]):
                continue
            kind = types.get(row["card"])
            if kind is None or not _passes(filters["types"], kind):
                continue
            rank = ranks.setdefault(row["card"], {
                "card": row["card"], "decks": 0, "borrows": 0, "alternatives": 0, "events": [],
                "by_event": {}, "by_style": {}, "by_tier": {},
            })
            if row["role"] == "alt":
                rank["alternatives"] += 1
            else:
                rank["decks"] += 1
                if row["role"] == "borrow":
                    rank["borrows"] += 1
                if event not in rank["events"]:
                    rank["events"].append(event)
            _appear(rank, event, row, 1)
    decks = counted_decks(counted, filters)
    out = [{**rank, "share": rank["decks"] / decks} for rank in ranks.values() if rank["decks"] > 0]
    out.sort(key=lambda rank: (-rank["decks"], -len(rank["events"])))
    return out


def rank_umas(counted, filters, known):
    """Umas, most stars first, then more events, then first seen (rankUmas).
    Her stars are the sum of what each guide gave her per strategy (1 to 5 each,
    a check constraint, so a listed uma always has some); the share is out of
    every star counted, her unknown neighbours' included.

    `picks` (how many guides and strategies named her) was the score until
    2026-12-27. Nothing ranks by it: it is sent for a page loaded before the
    switch, which reads no `stars`."""
    ranks = {}
    given = 0
    for event, guide in counted:
        for row in guide["umas"]:
            if not _passes(filters["styles"], row["style"]):
                continue
            given += row["stars"]
            if row["uma"] not in known:
                continue
            rank = ranks.setdefault(row["uma"], {
                "uma": row["uma"], "stars": 0, "picks": 0, "events": [],
                "by_event": {}, "by_style": {}, "by_tier": {},
            })
            rank["stars"] += row["stars"]
            rank["picks"] += 1
            if event not in rank["events"]:
                rank["events"].append(event)
            _appear(rank, event, row, row["stars"])
    out = [{**rank, "share": rank["stars"] / given} for rank in ranks.values()]
    out.sort(key=lambda rank: (-rank["stars"], -len(rank["events"])))
    return out


def _sent(rank, events):
    """A rank as sent: its totals as [key, count] pairs in the order first
    seen (breakdown), and its use per counted event, a 0 where unused
    (usageByEvent)."""
    return {
        **{key: value for key, value in rank.items() if not key.startswith("by_")},
        "by_event": list(rank["by_event"].items()),
        "by_style": list(rank["by_style"].items()),
        "by_tier": list(rank["by_tier"].items()),
        "usage": [rank["by_event"].get(event, 0) for event in events],
    }


def _of_lens(cards, lens, types):
    if lens in (OVERALL, UMAS):
        return cards
    return [rank for rank in cards if types.get(rank["card"]) == lens]


def limited(payload, params):
    """The Guides tab for a reader without early access."""
    filters = parse(params)
    types = card_types()
    known = known_ids()[0]
    guides = payload["guides"]
    counted = counted_guides(guides, filters)
    events = [event for event, _ in counted]
    decks = counted_decks(counted, filters)
    base = {
        "generated_at": payload["generated_at"],
        "limited": True,
        "scenarios": payload["scenarios"],
        # Which events have a guide, and which of those name no scenario: the
        # page's event picker and its "no scenario" note.
        "guided": sorted({ref(guide["kind"], guide["event"]) for guide in guides}),
        "unset": sorted({ref(guide["kind"], guide["event"]) for guide in guides if guide["scenario"] is None}),
        # Each guided event's scenario (None when unset): the page's opening
        # scenario boxes leave out a scenario whose every guide's event has
        # ended (GuideRankings.tsx, startingFilters). Data only: the rule is
        # the client's, so there's no second copy of it here.
        "guide_scenarios": {ref(guide["kind"], guide["event"]): guide["scenario"] for guide in guides},
        "menu_counts": menu_counts(guides),
        "counted_events": events,
        "decks": decks,
        "scenario_count": len({guide["scenario"] for _, guide in counted} - {None}),
        "too_narrow": decks < FREE_MIN_DECKS,
    }
    if base["too_narrow"]:
        return {**base, "lens_counts": {}, "cards": [], "lens_cards": [], "umas": [], "previous": None}

    cards = rank_cards(counted, filters, types)
    umas = rank_umas(counted, filters, known)
    # The lens's ten is the list; the overall ten is what the search places "overall".
    lens_cards = _of_lens(cards, filters["lens"], types)[:TOP] if filters["lens"] != UMAS else []
    shown_umas = umas[:TOP]
    return {
        **base,
        "lens_counts": _lens_counts(cards, umas, types),
        "cards": [_sent(rank, events) for rank in cards[:TOP]],
        "lens_cards": [_sent(rank, events) for rank in lens_cards],
        "umas": [_sent(rank, events) for rank in shown_umas],
        "previous": _previous(payload.get("previous"), filters, (types, known), lens_cards, shown_umas),
    }


def menu_counts(guides):
    """The counts each filter menu shows beside its boxes, over every published
    guide (GuideRankings.tsx countOptions): guides per kind and per scenario
    ("none" for no scenario), decks per tier and per strategy. Totals over
    everything, whatever the filters."""
    kinds, scenarios = {}, {}
    tiers, styles = {}, {}
    for guide in guides:
        kinds[guide["kind"]] = kinds.get(guide["kind"], 0) + 1
        key = NO_SCENARIO if guide["scenario"] is None else str(guide["scenario"])
        scenarios[key] = scenarios.get(key, 0) + 1
        for row in guide["cards"]:
            tiers.setdefault(row["tier"], set()).add(row["deck"])
            styles.setdefault(row["style"], set()).add(row["deck"])
    return {
        "kinds": kinds,
        "scenarios": scenarios,
        "tiers": {tier: len(decks) for tier, decks in tiers.items()},
        "styles": {style: len(decks) for style, decks in styles.items()},
    }


def _lens_counts(cards, umas, types):
    """How many picks each lens holds: the lens buttons' counts."""
    counts = {OVERALL: len(cards), UMAS: len(umas)}
    for rank in cards:
        kind = types[rank["card"]]
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def _previous(previous, filters, catalogue, shown_cards, shown_umas):
    """Last week's rows counted under the same filters and lens, kept only for
    the rows sent (rankings_public.sparse), or None before a first snapshot.
    `catalogue` is (card types, known umas)."""
    if not previous:
        return None
    types, known = catalogue
    before = counted_guides(previous["guides"], filters)
    cards = _of_lens(rank_cards(before, filters, types), filters["lens"], types)
    return {
        "generated_at": previous["generated_at"],
        "cards": sparse([rank["card"] for rank in cards], [rank["card"] for rank in shown_cards]),
        "umas": sparse(
            [rank["uma"] for rank in rank_umas(before, filters, known)], [rank["uma"] for rank in shown_umas],
        ),
    }
