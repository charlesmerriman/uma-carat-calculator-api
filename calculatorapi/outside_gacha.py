"""
The umas and support cards no gacha has: the ones story events, main story
chapters and the like give away.

scripts/data/jp_snapshot/outside_gacha.json lists their game ids, written by
extract_outside_gacha in scripts/extract_master_snapshot.py and refreshed by the
daily masterdata check. Read from the file, not a column, for the reason in
team_trials_rules.py: it is only ever read whole, for one yes or no a card.
"""

import json
from functools import lru_cache

from calculatorapi.game_data_sources import SNAPSHOT_DIR

FILE = SNAPSHOT_DIR.parent / "jp_snapshot" / "outside_gacha.json"


@lru_cache(maxsize=1)
def game_ids():
    """The ids as a set. Read once per process: it changes only with a deploy.
    No file means nothing is held back, never an error: the catalogue feeds
    every picker, and this only shortens one of them."""
    if not FILE.is_file():
        return frozenset()
    return frozenset(json.loads(FILE.read_text(encoding="utf-8")))
