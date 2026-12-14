"""
Team Trials' rule tables, as the game's own files give them.

scripts/data/master_snapshot/team_trials.json holds six small lists (about 210
rows): what each line of a race's score pays, the bonuses, how much of a
runner's evaluation counts toward Team Rank at each aptitude letter, the Team
Rank steps and the classes. scripts/extract_master_snapshot.py writes it
(extract_team_trials, which documents every field) and the daily masterdata
check refreshes it with the rest of the snapshot.

WHY A FILE AND NOT FIVE MODELS. Every other game table goes master.mdb ->
snapshot JSON -> import_game_data -> a model. These are only ever read whole,
by one page (the Team Trials planner), and never joined to anything, so a
model each would be five models, five admin decisions and a migration for no
query anyone runs. The cost is a second way for game data to reach the site,
so the file sits beside the other snapshots and is written by the same
extractor. If a later feature needs to query a row, promote that table then
(notes/team-trials-plan.md, "Choices worth the owner's attention").

The planner takes these from GET /team-trials/rules as a parameter, never as a
frontend constant: a game update changes them without a web build.
"""

import json
from functools import lru_cache

from calculatorapi.game_data_sources import SNAPSHOT_DIR

RULES_FILE = "team_trials.json"
# Every list the page reads. A file missing one is refused whole, so a
# half-written snapshot fails a deploy's first request loudly, not as a page
# that scores every skill at nothing.
SECTIONS = ("scores", "bonuses", "support_bonus", "evaluation_rates", "rank_steps", "classes")


@lru_cache(maxsize=1)
def rules():
    """The whole file as one dict. Read once per process: it changes only with
    a deploy, which starts a new process."""
    payload = json.loads((SNAPSHOT_DIR / RULES_FILE).read_text(encoding="utf-8"))
    missing = [section for section in SECTIONS if not payload.get(section)]
    if missing:
        raise ValueError(f"{RULES_FILE}: missing or empty: {', '.join(missing)}")
    return payload
