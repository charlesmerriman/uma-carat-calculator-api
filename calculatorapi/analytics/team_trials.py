"""
Team Trials lineups, counted (notes/team-trials-plan.md, PR 5). One set of
figures with two readers: the staff dashboard's section (team_trials(), below)
and the Rankings page's tab (views/rankings.py reads tally()).

WHO RUNS WHAT READS `current` LINEUPS AND LINKED SLOTS ONLY
-----------------------------------------------------------
A slot with a veteran is a runner the player fields. A slot without one is a
plan, a wish: it says what people mean to train, never what they run, so it
is counted apart (`planned`) and in nothing else. A `goal` lineup is where the
player is heading, so it adds to `planned` and to its own total and to no
"who runs what" figure. Staff are left out, as everywhere in this package.

A LINEUP "HOLDS" A RACE with one linked runner in it. Every per-race share is
out of the lineups holding that race, so a player still building Dirt does
not pull Sprint's shares down.

NO TEAM RANK HERE. The rating sum lives in TypeScript
(utils/teamTrialsRating.ts). A second copy in Python would be a second place
for the formula to be wrong, so a Team Rank spread waits until something needs
it, and then the Python twin is pinned to the same fixture (the owner's team
and the game's figure for it).

AGGREGATES ONLY: no function here returns a lineup or anything of its owner.
"""

from collections import Counter, defaultdict

from ..models import (
    TEAM_TRIALS_RACE_SIZE, TeamTrialsLineupKind, TeamTrialsRace, TeamTrialsSlot, TeamTrialsStyle, Uma,
)
from .common import pct

RACES = tuple(TeamTrialsRace.values)
STYLES = tuple(TeamTrialsStyle.values)
# A whole team: three runners in each of the five races.
FULL_TEAM = TEAM_TRIALS_RACE_SIZE * len(RACES)
# Rows listed per race on the dashboard, and umas under "planned".
DASHBOARD_TOP = 10
PLANNED_TOP = 20


def _most_first(counter):
    """(id, count), most first, ties to the lower id so the order is stable."""
    return sorted(counter.items(), key=lambda item: (-item[1], item[0]))


def tally():
    """Every non-staff lineup, counted. One query.

    {
      "lineups":  current lineups with any linked runner
      "full":     of those, the ones with all fifteen linked
      "goals":    goal lineups holding anything at all
      "umas":     [{"uma", "lineups"}] in any race, most first
      "by_race":  [{"race", "lineups", "umas": [{"uma", "lineups"}],
                    "aces": [{"uma", "lineups"}], "styles": {style: runners},
                    "runners", "three", "spread"}] in the game's race order
      "planned":  [{"uma", "people"}] slots with no veteran, either lineup
    }

    `three` is the lineups with three linked runners in the race, and `spread`
    how many of those run three different strategies (two runners on one
    strategy contest the same Good Positioning line).
    """
    fielded = defaultdict(lambda: defaultdict(list))
    planners = defaultdict(set)
    goals = set()
    for lineup_id, user_id, kind, race, position, uma_id, style, veteran_id in (
        TeamTrialsSlot.objects.filter(lineup__user__is_staff=False).values_list(
            "lineup_id", "lineup__user_id", "lineup__kind", "race", "position", "uma_id", "style", "trained_uma_id",
        )
    ):
        if kind == TeamTrialsLineupKind.GOAL:
            goals.add(lineup_id)
        if veteran_id is None:
            planners[uma_id].add(user_id)
        elif kind == TeamTrialsLineupKind.CURRENT:
            fielded[lineup_id][race].append((position, uma_id, style))

    planned = Counter({uma: len(people) for uma, people in planners.items()})
    anywhere = Counter()
    for races in fielded.values():
        # One character runs once on a team, so an uma is in a lineup once.
        anywhere.update({uma_id for runners in races.values() for _, uma_id, _ in runners})
    return {
        "lineups": len(fielded),
        "full": sum(1 for races in fielded.values() if sum(len(runners) for runners in races.values()) == FULL_TEAM),
        "goals": len(goals),
        "umas": [{"uma": uma, "lineups": count} for uma, count in _most_first(anywhere)],
        "by_race": [_race_tally(race, fielded) for race in RACES],
        "planned": [{"uma": uma, "people": people} for uma, people in _most_first(planned)],
    }


def _race_tally(race, fielded):
    umas, aces, styles = Counter(), Counter(), Counter()
    holding = three = spread = 0
    for races in fielded.values():
        runners = races.get(race)
        if not runners:
            continue
        holding += 1
        for position, uma_id, style in runners:
            umas[uma_id] += 1
            styles[style] += 1
            if position == 1:
                aces[uma_id] += 1
        if len(runners) == TEAM_TRIALS_RACE_SIZE:
            three += 1
            spread += len({style for _, _, style in runners}) == TEAM_TRIALS_RACE_SIZE
    return {
        "race": race,
        "lineups": holding,
        "umas": [{"uma": uma, "lineups": count} for uma, count in _most_first(umas)],
        "aces": [{"uma": uma, "lineups": count} for uma, count in _most_first(aces)],
        "styles": {style: styles[style] for style in STYLES},
        "runners": sum(styles.values()),
        "three": three,
        "spread": spread,
    }


def team_trials():
    """The dashboard's section, from tally(): four tables' rows, with names.

      summary     lineups saved, how many are full, goal lineups
      fielded     per race, the DASHBOARD_TOP umas fielded most: lineups, the
                  share of the race's lineups, and how often she is its Ace
      strategies  per race: runners on each strategy, and how many of the
                  lineups with three runners spread three strategies
      planned     the PLANNED_TOP umas most often placed with no veteran
    """
    counted = tally()
    names = dict(Uma.objects.filter(id__in={
        row["uma"] for race in counted["by_race"] for row in race["umas"][:DASHBOARD_TOP]
    } | {row["uma"] for row in counted["planned"][:PLANNED_TOP]}).values_list("id", "name"))
    race_names = dict(TeamTrialsRace.choices)

    fielded, strategies = [], []
    for race in counted["by_race"]:
        aces = {row["uma"]: row["lineups"] for row in race["aces"]}
        for row in race["umas"][:DASHBOARD_TOP]:
            fielded.append({
                "race": race_names[race["race"]], "uma": names.get(row["uma"], "?"), "lineups": row["lineups"],
                "share": pct(row["lineups"], race["lineups"]), "as_ace": aces.get(row["uma"], 0),
            })
        strategies.append({
            "race": race_names[race["race"]], "lineups": race["lineups"], "runners": race["runners"],
            **race["styles"], "three": race["three"], "spread": race["spread"],
            "spread_pct": pct(race["spread"], race["three"]),
        })
    return {
        "lineups": counted["lineups"],
        "summary": [
            {"measure": "Current lineups with a runner", "lineups": counted["lineups"]},
            {"measure": "Of those, all fifteen placed", "lineups": counted["full"]},
            {"measure": "Goal lineups", "lineups": counted["goals"]},
        ],
        "fielded": fielded,
        "strategies": strategies,
        "planned": [
            {"uma": names.get(row["uma"], "?"), "people": row["people"]} for row in counted["planned"][:PLANNED_TOP]
        ],
    }
