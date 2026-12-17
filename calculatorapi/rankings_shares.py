"""
What the Rankings page's payloads SEND: shares, never a count of people
(owner, 2026-10-28). A count of players, planners, saved teams, races or
buyers lets a reader estimate how many people use the site, so none leaves
the server; the page shows percentages, and so does its API.

THE COUNTS STAY HERE. views/rankings.py still builds every payload with
counts, because the week's snapshot (rankings_snapshots.py) ranks by them
and the Monday post compares them. cached_payload() hands that counted
payload (with its `previous`, ids only) to one of the functions below, and
caches and serves only what comes back. So a snapshot row holds counts and
never reaches a browser.

WHOLE PERCENTS (share()). The page draws whole percents, so a share is
rounded to one: a finer one would give a small total away (1 of 300 is
0.0033; the smallest share in a list would say "about 300"). A share above
zero but under half a percent is sent as SMALL, so the page can still say
"<1%" without rounding it to nothing.

PUBLIC COUNTS. A gallery post and its copies are on the public post page,
so the gallery payload keeps `posts`, `decks` and `copies`.

FAVOURITE UMAS SEND COUNTS (owner, 2026-11-13, on Daptrius's board post
"Rankings -> Players -> Favorite Uma"): nearly every share was "<1%", which
said nothing. The owner chose raw counts knowing their sum is a floor on how
many people set a favourite. Only this list: everything else stays a share.
"""

from calculatorapi.rankings_snapshots import RANKED_RACES, TEAM_TRIALS_RANKINGS_FLOOR

# Above zero but under half a percent: the client's "<1%".
SMALL = 0.001
# Races for a win rate's third confidence mark (the second is RANKED_RACES,
# the first the payload's `min_races`).
SOLID_RACES = 300
# Runs an uma's Team Trials average needs to be ranked (above the thinner
# rows), and to earn its third trust mark. Not a floor: every row is sent.
TRIALS_RANKED_RUNS = 10
TRIALS_SOLID_RUNS = 50
# Named losses an uma needs to be a row of "What beats players"; the list
# itself waits for `min_races` named losses (notes/cm-runs-plan-2.md, decision 11).
BEATEN_BY_MIN = 5


def share(part, whole):
    """`part` of `whole`, 0 to 1, to the whole percent (SMALL for a sliver)."""
    if not whole or not part:
        return 0
    value = part / whole
    return round(value, 2) if value >= 0.005 else SMALL


def team_shares(counted):
    """A count_teams() result as shares: an uma (and each strategy she runs)
    of every team, a card of every full deck, a borrow of the card's own
    decks, a trio of every team."""
    teams, decks = counted["teams"], counted["decks"]
    return {
        "umas": [
            {
                "uma": row["uma"],
                "share": share(row["teams"], teams),
                "styles": {style: share(members, teams) for style, members in row["styles"].items()},
            }
            for row in counted["umas"]
        ],
        "cards": [
            {"card": row["card"], "share": share(row["decks"], decks), "borrowed": share(row["borrows"], row["decks"])}
            for row in counted["cards"]
        ],
        "trios": [{"umas": row["umas"], "share": share(row["teams"], teams)} for row in counted.get("trios", [])],
    }


def gallery_shares(payload):
    """The PvP page's Rankings tab: the posts' lists as shares, the public
    counts kept (module docstring)."""
    return {
        "generated_at": payload["generated_at"],
        "posts": payload["posts"],
        "decks": payload["decks"],
        **team_shares({**payload, "teams": payload["posts"]}),
        "copied": payload["copied"],
        "previous": payload["previous"],
    }


def run_shares(runs):
    """CM Runs as win rates, never races: each row from `min_races` with its
    `rate`, its confidence `marks` (1 from min_races, 2 from RANKED_RACES, 3
    from SOLID_RACES) and whether it is `ranked` (RANKED_RACES or more). In
    order: the ranked rows best rate first (more races breaking a tie), then
    the rest most races first. The client draws them as sent."""
    shown = [row for row in runs["rows"] if row["races"] >= max(runs["min_races"], 1)]
    ranked = sorted(
        (row for row in shown if row["races"] >= RANKED_RACES),
        key=lambda row: (-row["wins"] / row["races"], -row["races"], row["uma"], row["style"]),
    )
    rest = sorted(
        (row for row in shown if row["races"] < RANKED_RACES),
        key=lambda row: (-row["races"], -row["wins"] / row["races"], row["uma"], row["style"]),
    )

    def marks(races):
        return 3 if races >= SOLID_RACES else 2 if races >= RANKED_RACES else 1

    def placed(row):
        """`avg_place` (to one decimal) and `top3` (a rate) over the races she
        has a place in, from the same floor as a win rate (min_races placed
        races), else null for both. An average and a rate, never the count."""
        enough = row.get("placed", 0) >= max(runs["min_races"], 1)
        return {
            "avg_place": round(row["place_total"] / row["placed"], 1) if enough else None,
            "top3": share(row["top3"], row["placed"]) if enough else None,
        }

    return [
        {
            "uma": row["uma"], "style": row["style"], "rate": share(row["wins"], row["races"]),
            "marks": marks(row["races"]), "ranked": row["races"] >= RANKED_RACES, **placed(row),
        }
        for row in ranked + rest
    ]


def beaten_by_shares(runs):
    """What beats players (notes/cm-runs-plan-2.md, decision 11): each uma's
    share of the event's named losses (a loss that says which uma won it),
    most first. Nothing until the event has `min_races` named losses, and a
    row only from BEATEN_BY_MIN of them, so a small list can't be read back
    into counts. Shares only: neither the losses nor their total is sent."""
    named = runs.get("named_losses", 0)
    if named < max(runs["min_races"], 1):
        return []
    return [
        {"uma": row["uma"], "share": share(row["losses"], named)}
        for row in runs.get("beaten_by", [])
        if row["losses"] >= BEATEN_BY_MIN
    ]


def pvp_shares(payload):
    """The Rankings page's PvP tab: what players build, as shares of every
    saved team, what wins, as rates (with average place where enough races
    have one), and what beats players, as shares of named losses."""
    return {
        "generated_at": payload["generated_at"],
        "built": team_shares(payload["built"]),
        "runs": run_shares(payload["runs"]),
        "beaten_by": beaten_by_shares(payload["runs"]),
        "previous": payload["previous"],
    }


def pull_plan_shares(payload):
    """The Pull plans tab: a banner's planners as a share of everyone with a
    plan, its spread as shares of the planners with a sane figure, "also
    planning" as a share of its own planners, and each month's share of
    every planned pull. Medians and averages are per planner, so they stay;
    a banner's total pulls goes (total over median is roughly its planners)."""
    everyone = payload["planners"]
    window = ("type", "unit", "id", "name", "start_date", "end_date", "predicted", "status")

    def banner(row):
        spread = row["spread"]
        sane = sum(spread["planners"]) if spread else 0
        return {
            **{key: row[key] for key in window},
            "share": share(row["planners"], everyone),
            "average": row["average"],
            "median": row["median"],
            "spread": (
                {"edges": spread["edges"], "shares": [share(people, sane) for people in spread["planners"]]}
                if spread else None
            ),
            "also": [
                {
                    "type": other["type"], "id": other["id"], "name": other["name"],
                    "share": share(other["planners"], row["planners"]),
                }
                for other in row["also"]
            ],
        }

    pulls = sum(month["total_pulls"] for month in payload["demand"])
    return {
        "generated_at": payload["generated_at"],
        "banners": [banner(row) for row in payload["banners"]],
        "demand": [
            {"month": month["month"], "share": share(month["total_pulls"], pulls)} for month in payload["demand"]
        ],
        "previous": payload["previous"],
    }


def player_shares(payload):
    """The Players tab: everything out of the players who use the calculator
    (`engaged`, never sent), a rank's rows out of the people who set it, a
    selector's pickers out of its buyers and a pick out of its pickers."""
    engaged = payload["engaged"]
    return {
        "generated_at": payload["generated_at"],
        # Counts, not shares, by the owner's call (module docstring, FAVOURITE UMAS).
        "favourites": [{"uma": row["uma"], "people": row["people"]} for row in payload["favourites"]],
        "ranks": [
            {
                "label": rank["label"],
                "share": share(rank["people"], engaged),
                "rows": [{"name": row["name"], "share": share(row["people"], rank["people"])} for row in rank["rows"]],
            }
            for rank in payload["ranks"]
        ],
        "income": [
            {
                "key": row["key"], "label": row["label"],
                "share": share(row["people"], engaged), "default_on": row["default_on"],
            }
            for row in payload["income"]
        ],
        "budget": [{"name": row["name"], "carats": row["carats"], "pulls": row["pulls"]} for row in payload["budget"]],
        "selectors": [
            {
                "campaign": row["campaign"], "label": row["label"],
                "buyers": share(row["buyers"], engaged), "picked": share(row["picked"], row["buyers"]),
                # A pick is {"uma": id} or {"card": id}, with how many picked it.
                "top": [
                    {**{key: value for key, value in pick.items() if key != "people"},
                     "share": share(pick["people"], row["picked"])}
                    for pick in row["top"]
                ],
                "status": row["status"], "end_date": row["end_date"],
            }
            for row in payload["selectors"]
        ],
        "previous": payload["previous"],
    }


def team_trials_shares(payload):
    """The Team Trials tab (analytics/team_trials.tally): who runs where, as
    shares of the lineups holding the race, each race's Aces the same way, its
    strategies as shares of its runners, and how many of its three-runner
    lineups spread three strategies.

    THE FLOOR. A list drawn from fewer than TEAM_TRIALS_RANKINGS_FLOOR lineups
    is a handful of players' own teams, so it is not sent; `needs` says how
    many more lineups it waits for (the plan's "count to go" line), the one
    figure here that is not a share.

    ACROSS EVERY PLAYER (matches and veterans, sitewide_shares below) have no
    floor (owner, 2026-12-17), so each race sends them under the floor too.
    """
    floor = TEAM_TRIALS_RANKINGS_FLOOR
    matches, training = payload.get("matches") or {}, payload.get("training") or {}

    def sitewide(race):
        return sitewide_shares(
            (matches.get("by_race") or {}).get(race) or {}, (training.get("by_race") or {}).get(race) or {},
        )

    def rows(items, whole):
        return [{"uma": row["uma"], "share": share(row["lineups"], whole)} for row in items]

    def race(row):
        short = max(0, floor - row["lineups"])
        if short:
            return {
                "race": row["race"], "needs": short, "umas": [], "aces": [], "styles": {}, "spread": None,
                **sitewide(row["race"]),
            }
        return {
            "race": row["race"],
            "needs": 0,
            "umas": rows(row["umas"], row["lineups"]),
            "aces": rows(row["aces"], row["lineups"]),
            "styles": {style: share(runners, row["runners"]) for style, runners in row["styles"].items()},
            # Out of the lineups with three runners here, which has its own floor.
            "spread": share(row["spread"], row["three"]) if row["three"] >= floor else None,
            **sitewide(row["race"]),
        }

    short = max(0, floor - payload["lineups"])
    return {
        "generated_at": payload["generated_at"],
        "floor": floor,
        "needs": short,
        "umas": [] if short else rows(payload["umas"], payload["lineups"]),
        "by_race": [race(row) for row in payload["by_race"]],
        **{key: value for key, value in sitewide_shares(matches, training).items() if key != "scores"},
        # Each uma's own veterans: what an opened row of hers shows.
        "by_uma": [{"uma": row["uma"], **training_shares(row)} for row in training.get("by_uma", [])],
        "previous": payload["previous"],
    }


def sitewide_shares(matches, training):
    """One race's (or every race's) figures across every player, from
    analytics/team_trials_sitewide.py's counts:

      scores   each uma's average score, whole points, ordered as CM Runs'
               win rates are (scored_rows); never the runs themselves
      skills   each skill's fire rate (fires of carriers) and the share of
               runners carrying it, most carried first
      cards    a card's share of the veterans' decks
      parents  an uma's share of the veterans' lineages
    """
    replayed = matches.get("replayed", 0)
    return {
        "scores": scored_rows(matches.get("umas", [])),
        "skills": [
            {
                "skill": row["skill"],
                "rate": share(row["fired"], row["carried"]),
                "carried": share(row["carried"], replayed),
            }
            for row in matches.get("skills", [])
        ],
        **training_shares(training),
    }


def training_shares(training):
    """Veterans' decks and lineages as shares: a card of the veterans with a
    deck, a parent of those with a lineage."""
    decks, lineages = training.get("decks", 0), training.get("lineages", 0)
    return {
        "cards": [{"card": row["card"], "share": share(row["veterans"], decks)} for row in training.get("cards", [])],
        "parents": [
            {"uma": row["uma"], "share": share(row["veterans"], lineages)} for row in training.get("parents", [])
        ],
    }


def scored_rows(umas):
    """Each uma's average score in a race, never her runs: from
    TRIALS_RANKED_RUNS runs she is `ranked` and ranked first, best average
    first; under that she follows, most runs first, so one lucky match never
    tops the list. `marks` is how much to trust the average (1, 2 from
    TRIALS_RANKED_RUNS, 3 from TRIALS_SOLID_RUNS), as What wins draws it."""
    def average(row):
        return row["total"] / row["runs"]

    ranked = sorted(
        (row for row in umas if row["runs"] >= TRIALS_RANKED_RUNS),
        key=lambda row: (-average(row), -row["runs"], row["uma"]),
    )
    rest = sorted(
        (row for row in umas if 0 < row["runs"] < TRIALS_RANKED_RUNS),
        key=lambda row: (-row["runs"], -average(row), row["uma"]),
    )
    return [
        {
            "uma": row["uma"],
            "average": round(average(row)),
            "marks": 3 if row["runs"] >= TRIALS_SOLID_RUNS else 2 if row["runs"] >= TRIALS_RANKED_RUNS else 1,
            "ranked": row["runs"] >= TRIALS_RANKED_RUNS,
        }
        for row in ranked + rest
    ]
