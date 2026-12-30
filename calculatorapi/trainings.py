"""
What each training gives in each scenario at facility levels 1 to 5, before
any card or mood: the Training table on Compare (GET /encyclopedia/card-effects,
`trainings`; notes/card-compare-plan-2.md). The sum with a card on it is the
web's (utils/trainingGains.ts).

TWO FILES, because the game's own holds only the ends:

  scripts/data/master_snapshot/trainings.json  levels 1 and 5, and when each
      scenario came out, as the game's file has them (extract_trainings).
      Refreshed by the daily masterdata check.
  calculatorapi/data/training_levels.json      all five levels, checked in by
      hand (2026-12-30), with the short name the page shows. Only levels 2 to 4
      are read from it. Its own 1 and 5 are there to be checked: a test holds
      them to the file above, so a game update that moves a number fails it
      and somebody looks at the levels between.

A scenario or a training with no levels checked in is left out of the answer:
the numbers between the ends can't be worked out from them (URA's Guts gains 5
from level 1 to 5 where every other training's own stat gains 4). A new scenario on
Global needs its levels added here, and a test names it until they are.
"""

import json
from functools import lru_cache
from pathlib import Path

from calculatorapi.game_data_sources import SNAPSHOT_DIR

ENDS_FILE = "trainings.json"
LEVELS_FILE = Path(__file__).resolve().parent / "data" / "training_levels.json"


def read_files():
    """(the game's scenarios, the levels checked in by scenario id). A missing
    file reads as empty: Compare then has no Training table, and the card
    list's sort, which shares the route, goes on working."""
    ends, levels = SNAPSHOT_DIR / ENDS_FILE, LEVELS_FILE
    return (
        json.loads(ends.read_text(encoding="utf-8"))["scenarios"] if ends.is_file() else [],
        json.loads(levels.read_text(encoding="utf-8")) if levels.is_file() else {},
    )


def _by_level(ends, between):
    """One training's gains as five values each: the ends from the game's file, 2 to 4 from ours."""
    return {
        gain: [ends["1"].get(gain, 0), *values[1:4], ends["5"].get(gain, 0)]
        for gain, values in between.items()
    }


def joined(scenarios, levels):
    """
    The scenarios in the order they came out, each {"id", "name", "start",
    "trainings": {training: {gain: [level 1 .. 5]}}}. `start` is None for the
    one there from launch.
    """
    found = []
    for scenario in scenarios:
        known = levels.get(str(scenario["id"]))
        if known is None:
            continue
        trainings = {
            training: _by_level(ends, known["trainings"][training])
            for training, ends in scenario["trainings"].items() if training in known["trainings"]
        }
        if trainings:
            found.append({"id": scenario["id"], "name": known["name"], "start": scenario["start"],
                          "trainings": trainings})
    # "" sorts before any date, so the launch scenario is first.
    return sorted(found, key=lambda scenario: scenario["start"] or "")


@lru_cache(maxsize=1)
def by_scenario():
    """`joined` over the two files, read once per process: they change only with a deploy."""
    return joined(*read_files())
