"""
The Rankings page for everyone (notes/rankings-public-plan.md, owner
2026-12-02). Early access gets each /rankings/* payload whole, as before. Anyone
else, signed-out guests included, gets the SAME page cut where its "Show all"
button sits, and the page puts "Become a supporter to see more" there. This
module makes those cut answers, tagged `"limited": true`.

THE SERVER ENFORCES THE CUT. Nothing past a list's cut leaves the server for a
free reader: hiding a button in the browser would leave the rest in the
network tab.

EACH CUT IS THE CLIENT'S OWN "SHOW ALL" POINT, one constant per list, each
naming the client constant it mirrors. Change them together.

DROPPED FIRST, THEN CUT. The client drops a row it can't draw (an uma outside
the team builder's catalogue, a card with no picture: GET /pvp-catalogue,
views/pvp_catalogue.py) before it shows the top ten. The cut drops the same
rows first, or a free reader's ten would differ from a supporter's.

AN ALLOW-LIST. Every limited answer is built from named keys, never by copying
a payload and deleting from it, so a list added to a payload later reaches a
free reader only when it is named here. tests/test_rankings_public.py fails
when a full payload gains a key this module names neither as sent (`SENT`) nor
as left out (`LEFT_OUT`).

MOVEMENT. `previous` keeps its lists' shape, but holds only the rows the
answer sends, each at its old index, and null everywhere else (`sparse`). The
client's movement() reads an index, so it works unchanged, and no other row's
old place leaves the server.

LOOKUPS. An opened row reads beyond its own list: a built uma's CM Runs rows,
a What wins row's build share. `lookup` carries exactly those rows for the rows
sent, and the client never draws them as list rows.

Guides is counted, not cut: rankings_guides.py counts it under the reader's
filters, because its payload is raw rows (most of them Supporters-only decks).
"""

from datetime import UTC, date, datetime, time

from django.core.cache import caches

from calculatorapi.models import SupportCard, Uma
from calculatorapi.rankings_cache import CACHE_ALIAS

# kit/RankedList.tsx `start`: every ranked list's "Show all" point.
TOP = 10
# PullPlans.tsx's RankedList `start={20}`.
PULL_PLANS_TOP = 20
# kit/Wall.tsx `start`: the Players tab's favourites wall.
FAVOURITES_TOP = 20
# TeamLists.tsx TrioList: the five trios it draws (no "Show all").
TRIOS_SHOWN = 5

# The Pull plans tab's filters (PullPlans.tsx TYPES and SORTS); anything else
# falls back to the page's default.
PULL_PLAN_TYPES = ("uma", "support", "step_up")
PULL_PLAN_SORTS = ("date", "planners")

# What each limited answer sends, and what it leaves out on purpose, by the
# full payload's keys (the allow-list's test reads both).
SENT = {
    "pvp": {"generated_at", "built", "runs", "beaten_by", "previous"},
    "gallery": {"generated_at", "posts", "decks", "umas", "cards", "trios", "previous"},
    "players": {"generated_at", "favourites", "ranks", "income", "budget", "selectors", "previous"},
    "pull-plans": {"generated_at", "banners", "demand", "previous"},
    # Counted on the server (rankings_guides.py); `previous` is counted too.
    "guides": {"generated_at", "scenarios", "previous"},
    "team-trials": {
        "generated_at", "floor", "needs", "umas", "by_race", "skills", "cards", "parents", "by_uma", "previous",
    },
}
LEFT_OUT = {
    # The raw rows: each guide's decks, most of them Supporters only.
    "guides": {"guides"},
    "pvp": set(),
    # Most copied posts: no reader since web #446.
    "gallery": {"copied"},
    "players": set(),
    "pull-plans": set(),
    "team-trials": set(),
}

KNOWN_KEY = "rankings:known-ids:v1"
KNOWN_TTL_SECONDS = 60 * 60


def known_ids():
    """(uma ids, card ids) the client can draw: the team builder's catalogue
    (views/pvp_catalogue.py), cached for an hour in the rankings cache."""
    cache = caches[CACHE_ALIAS]
    known = cache.get(KNOWN_KEY)
    if known is None:
        known = (
            frozenset(Uma.trainees().values_list("id", flat=True)),
            frozenset(SupportCard.objects.exclude(image="").exclude(image__isnull=True).values_list("id", flat=True)),
        )
        cache.set(KNOWN_KEY, known, KNOWN_TTL_SECONDS)
    return known


def sparse(previous, shown):
    """`previous` (ids in last week's order) with only the ids in `shown` kept,
    each at its old index, null elsewhere, and nothing after the last kept."""
    keep = set(shown)
    out = [item if item in keep else None for item in previous or []]
    while out and out[-1] is None:
        out.pop()
    return out


def limited(name, payload, params=None, related=None):
    """`payload` (the cached, shares-only answer for the rankings cache name
    `name`) as a reader without early access gets it.

    `params` are the request's query parameters (Pull plans' filters).
    `related` is what a cut needs from another tab's payload: the gallery's
    opened-row lookups need the PvP answer's shown umas."""
    params = params or {}
    if name.startswith("pvp:"):
        return pvp(payload)
    if name.startswith("gallery:"):
        return gallery(payload, related)
    if name == "players":
        return players(payload)
    if name == "pull-plans":
        return pull_plans(payload, params)
    if name == "team-trials":
        return team_trials(payload)
    raise ValueError(f"No limited cut for {name}")


def _base(payload):
    return {"generated_at": payload["generated_at"], "limited": True}


def pvp(payload):
    """The PvP tab: what players build (umas, cards, trios), What wins and
    What beats players, each cut to its top ten after the rows the client
    can't draw. What wins shares its ten between ranked and thin rows, ranked
    first (RankedList's `after`)."""
    umas_ok, cards_ok = known_ids()
    built = payload["built"]
    umas = [row for row in built["umas"] if row["uma"] in umas_ok][:TOP]
    cards = [row for row in built["cards"] if row["card"] in cards_ok][:TOP]
    trios = [trio for trio in built.get("trios", []) if all(uma in umas_ok for uma in trio["umas"])][:TRIOS_SHOWN]

    runs = [row for row in payload["runs"] if row["uma"] in umas_ok]
    ranked = [row for row in runs if row["ranked"]][:TOP]
    thin = [row for row in runs if not row["ranked"]][: max(0, TOP - len(ranked))]
    shown_runs = ranked + thin
    beaten_by = [row for row in payload.get("beaten_by", []) if row["uma"] in umas_ok][:TOP]

    shown_uma_ids = {row["uma"] for row in umas}
    previous = payload.get("previous")
    return {
        **_base(payload),
        "built": {"umas": umas, "cards": cards, "trios": trios},
        "runs": shown_runs,
        "beaten_by": beaten_by,
        "lookup": _pvp_lookup(payload, shown_uma_ids, shown_runs),
        "previous": previous and {
            "generated_at": previous["generated_at"],
            "umas": sparse(previous.get("umas"), shown_uma_ids),
            "cards": sparse(previous.get("cards"), [row["card"] for row in cards]),
            "runs": sparse(previous.get("runs"), [f"{row['uma']}-{row['style']}" for row in ranked]),
        },
    }


def _pvp_lookup(payload, shown_uma_ids, shown_runs):
    """What the PvP tab's shown rows open, beyond their own lists."""
    run_keys = {(row["uma"], row["style"]) for row in shown_runs}
    run_umas = {row["uma"] for row in shown_runs}
    return {
        # A built uma opened: her win rate per strategy.
        "runs": [
            row for row in payload["runs"]
            if row["uma"] in shown_uma_ids and (row["uma"], row["style"]) not in run_keys
        ],
        # A What wins row: the uma's build share by strategy.
        "umas": [
            row for row in payload["built"]["umas"]
            if row["uma"] in run_umas and row["uma"] not in shown_uma_ids
        ],
    }


def gallery(payload, shown_umas):
    """The gallery's figures on the PvP tab: the band's post count, and each
    shown built uma's share of the posts for her opened row. The page draws
    no gallery list (the PvP page's Rankings tab is gone), so none is sent."""
    shown = set(shown_umas or ())
    return {
        **_base(payload),
        "posts": payload["posts"],
        "decks": payload["decks"],
        "umas": [row for row in payload["umas"] if row["uma"] in shown],
        "cards": [],
        "trios": [],
        "previous": None,
    }


def players(payload):
    """The Players tab: the favourites wall cut to twenty after the umas the
    client can't draw; ranks, income options, budgets and selectors whole
    (no "Show all" there)."""
    umas_ok, _ = known_ids()
    favourites = [row for row in payload["favourites"] if row["uma"] in umas_ok][:FAVOURITES_TOP]
    previous = payload.get("previous")
    return {
        **_base(payload),
        "favourites": favourites,
        "ranks": payload["ranks"],
        "income": payload["income"],
        "budget": payload["budget"],
        "selectors": payload["selectors"],
        "previous": previous and {
            "generated_at": previous["generated_at"],
            "favourites": sparse(previous.get("favourites"), [row["uma"] for row in favourites]),
        },
    }


def team_trials(payload):
    """The Team Trials tab: the most-run wall cut to twenty, and each race's
    umas and Aces to their top ten, after the umas the client can't draw. A
    race's strategy split and spread are whole (four bars and a figure).

    Across every player (rankings_shares.sitewide_shares): each list, overall
    and per race, to its top ten after what the client can't draw (every
    skill sent is drawable: the build maps them through the catalogue's own
    query). An uma's own deck and parents (`by_uma`) only for the umas a race
    list sends, the rows that open."""
    umas_ok, cards_ok = known_ids()

    def cut(rows, top, key="uma", known=umas_ok):
        return [row for row in rows if row[key] in known][:top]

    def sitewide(entry):
        return {
            "skills": entry.get("skills", [])[:TOP],
            "cards": cut(entry.get("cards", []), TOP, "card", cards_ok),
            "parents": cut(entry.get("parents", []), TOP),
        }

    umas = cut(payload["umas"], FAVOURITES_TOP)
    by_race = [
        {
            "race": race["race"], "needs": race["needs"], "umas": cut(race["umas"], TOP),
            "aces": cut(race["aces"], TOP), "styles": race["styles"], "spread": race["spread"],
            "scores": cut(race.get("scores", []), TOP), **sitewide(race),
        }
        for race in payload["by_race"]
    ]
    opened = {row["uma"] for race in by_race for row in race["umas"] + race["scores"]}
    previous = payload.get("previous")
    return {
        **_base(payload),
        "floor": payload["floor"],
        "needs": payload["needs"],
        "umas": umas,
        "by_race": by_race,
        **sitewide(payload),
        "by_uma": [row for row in payload.get("by_uma", []) if row["uma"] in opened],
        "previous": previous and {
            "generated_at": previous["generated_at"],
            "umas": sparse(previous.get("umas"), [row["uma"] for row in umas]),
            **{
                race["race"]: sparse(previous.get(race["race"]), [row["uma"] for row in race["umas"]])
                for race in by_race
            },
        },
    }


def pull_plan_filters(params):
    """(type or None, sort, show ended) from the query string, the page's
    defaults for anything missing or unknown."""
    kind = params.get("type")
    sort = params.get("sort")
    return (
        kind if kind in PULL_PLAN_TYPES else None,
        sort if sort in PULL_PLAN_SORTS else "date",
        params.get("ended") == "1",
    )


def _start(row):
    """A banner's start for the "By date" order, undated last (the client's
    startTime: parseApiDate, else +infinity). The cached payload holds a
    date or a datetime (DRF writes the string on the way out); a string is
    read too. Naive values are UTC."""
    value = row.get("start_date")
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            value = None
    if isinstance(value, date) and not isinstance(value, datetime):
        value = datetime.combine(value, time.min)
    if not isinstance(value, datetime):
        return datetime.max.replace(tzinfo=UTC)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def pull_plan_rows(banners, kind, sort, show_ended):
    """The port of utils/pullPlanRankings.ts pullPlanRows: the type filter, the
    ended toggle, then most planners first or by start date. Python's sort is
    stable, like the client's, so ties keep the server's order. Kept in step
    by the parity fixture (tests/fixtures/pull_plan_rows_parity.json, copied
    in the web repo's src/__tests__/fixtures)."""
    shown = [
        row for row in banners
        if (kind is None or row["type"] == kind) and (show_ended or row["status"] != "ended")
    ]
    if sort == "planners":
        return sorted(shown, key=lambda row: -row["share"])
    return sorted(shown, key=_start)


def pull_plans(payload, params):
    """The Pull plans tab under the reader's filters, cut to twenty (by date
    that is the next twenty banners), with the band's figures the page reads
    from every banner: how many are ahead, the one planned most, and the
    largest share under these filters (the bars' scale)."""
    kind, sort, show_ended = pull_plan_filters(params)
    rows = pull_plan_rows(payload["banners"], kind, sort, show_ended)
    shown = rows[:PULL_PLANS_TOP]
    ahead = [row for row in payload["banners"] if row["status"] != "ended"]
    # max() keeps the first of equals, as the client does (PullPlans.tsx mostPlanned).
    most_planned = max(ahead, key=lambda row: row["share"], default=None)
    previous = payload.get("previous")
    keys = {f"{row['type']}-{row['id']}" for row in rows}
    return {
        **_base(payload),
        "banners": shown,
        "band": {
            "ahead": len(ahead),
            "most_planned": most_planned,
            "leader": max([0, *(row["share"] for row in rows)]),
        },
        "demand": payload["demand"],
        # Last week's order of the banners under these filters (what the page
        # filters it to), kept for the twenty shown.
        "previous": previous and {
            "generated_at": previous["generated_at"],
            "banners": sparse(
                [key for key in previous.get("banners", []) if key in keys],
                [f"{row['type']}-{row['id']}" for row in shown],
            ),
        },
    }
