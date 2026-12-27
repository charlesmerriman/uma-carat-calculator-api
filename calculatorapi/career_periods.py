"""
The stretches of days when a training career costs half the TP, or its races
pay two or three times the carats: what `career_periods` in /calculator-data
holds, and what the Calculator's Careers setting reads.

NOBODY TYPES THESE. The game's own campaign table lists every one, for both
regions (scripts/data/*/campaigns.json; scripts/extract_master_snapshot.py,
`career_effects`, says which rows count), and the daily game-file check already
refreshes it. Global's file only looks a few weeks ahead, so a later period is
dated from Japan's.

HOW ONE IS DATED, in this order:

  1. Global's file has the campaign: its own start and end.
  2. A banner opened in Japan on the same day: that banner's Global start,
     confirmed or predicted, plus the days the period ran in Japan. The two
     opened together there, and every coming half-TP and doubled period has
     such a banner.
  3. Neither (New Year's triple, which starts on January 1): the ordinary
     prediction from the banner calendar's anchor, moved by the editors'
     schedule offsets, exactly like an event with dates of its own.

A period moves nothing. It takes part in the offset pass as an event does, as
a target only, so no banner's date depends on it.

NEW YEAR'S TRIPLE lasts 72 hours from the moment a player draws the fortune.
Everybody is taken to draw on the first day, so three daily resets are tripled.

This module reads no database: the caller hands it the calendar it resolved.
No amounts either. What a player spends and wins is worked out on their own
numbers in the website (utils/careerExpenses.ts).
"""

import json
from datetime import datetime, timedelta
from functools import lru_cache
from types import SimpleNamespace

from calculatorapi.game_data_sources import SNAPSHOT_DIR
from calculatorapi.predictions import jp_day_instant

CAMPAIGNS_FILE = "campaigns.json"
JP_SNAPSHOT_DIR = SNAPSHOT_DIR.parent / "jp_snapshot"

# `campaign_data`'s effect numbers, and what this module calls them.
TP = "tp"            # value: what starting a career costs, 15 (half) or 10 (a third)
REWARDS = "rewards"  # value: a percentage of the usual race carats, 200 or 300
KINDS = {1: REWARDS, 4: TP}

# What Japan's players saw and its file doesn't say: (campaign id, kind,
# value), an effect to add for the very days of that campaign, whichever way
# they are dated. Empty: the one difference anybody found, races paying double
# in the 2023 Gal Week, was a mistake in our own table and the file was right
# (the team, 2026-12-27). A line here needs a link to the words that confirm it.
JP_ONLY_CORRECTIONS = ()


@lru_cache(maxsize=2)
def _campaign_file(folder):
    """One region's career campaigns, {id: row}. Read once per process: the
    file changes only with a deploy, which starts a new process."""
    rows = json.loads((folder / CAMPAIGNS_FILE).read_text(encoding="utf-8"))
    return {
        row["id"]: {
            "start": datetime.fromisoformat(row["start"]),
            "end": datetime.fromisoformat(row["end"]),
            "window": timedelta(seconds=row["window_seconds"]) if row.get("window_seconds") else None,
            "effects": [(KINDS[row["effect"]], row["value"])],
        }
        for row in rows if row.get("effect") in KINDS
    }


def _campaigns(folder):
    """`_campaign_file` with the corrections added."""
    campaigns = {campaign_id: {**row, "effects": list(row["effects"])}
                 for campaign_id, row in _campaign_file(folder).items()}
    for campaign_id, kind, value in JP_ONLY_CORRECTIONS:
        if campaign_id in campaigns:
            campaigns[campaign_id]["effects"].append((kind, value))
    return campaigns


def awaiting_global():
    """The campaigns Global's file doesn't have yet, as rows
    `build_effective_date_maps(events=...)` can predict (rule 3 above). Handed
    to the calendar's own call, so they cost no query and sit in the same
    offset pass."""
    in_global = _campaigns(SNAPSHOT_DIR)
    return [
        SimpleNamespace(
            id=campaign_id, kind="career_period", start_hour=None,
            jp_start_at=row["start"], jp_end_at=row["end"],
            global_start_at=None, global_end_at=None,
        )
        for campaign_id, row in sorted(_campaigns(JP_SNAPSHOT_DIR).items())
        if campaign_id not in in_global
    ]


def _banner_starts(timelines, banner_dates):
    """{the JP day a banner opened: its Global start}, the earliest when
    several opened that day."""
    starts = {}
    for timeline in timelines:
        entry = banner_dates.get(timeline.id)
        if timeline.jp_start_date is None or entry is None or entry["start_date"] is None:
            continue
        day = jp_day_instant(timeline.jp_start_date).date()
        starts[day] = min(starts.get(day, entry["start_date"]), entry["start_date"])
    return starts


def _span(start, length):
    """A period's two instants. It ends a second before the next day would
    begin, as every window on the calendar does."""
    return start, start + length - timedelta(seconds=1)


def dated_campaigns(timelines, banner_dates, predicted):
    """Every career campaign with its Global dates, oldest first:
    [{"id", "effects", "start", "end", "source"}].

    `timelines` are the BannerTimeline rows, `banner_dates` their resolved
    dates, and `predicted` the dates of `awaiting_global()`, both from one
    build_effective_date_maps call. `source` says which of the three rules
    dated it ("global", "banner" or "predicted"). A campaign with no date at
    all (an empty calendar) is left out.
    """
    dated = []
    for campaign_id, row in _campaigns(SNAPSHOT_DIR).items():
        start, end = _span(row["start"], row["window"]) if row["window"] else (row["start"], row["end"])
        dated.append({"id": campaign_id, "effects": row["effects"], "start": start, "end": end, "source": "global"})
    banner_starts = _banner_starts(timelines, banner_dates)
    japan = _campaigns(JP_SNAPSHOT_DIR)
    for campaign in awaiting_global():
        row = japan[campaign.id]
        first_day = jp_day_instant(row["start"]).date()
        start, source = banner_starts.get(first_day), "banner"
        if start is None:
            start, source = (predicted.get(campaign.id) or {}).get("start_date"), "predicted"
        if start is None:
            continue
        # Whole JP days, the way a banner's run is counted.
        length = row["window"] or jp_day_instant(row["end"]).date() - first_day
        start, end = _span(start, length)
        dated.append({"id": campaign.id, "effects": row["effects"], "start": start, "end": end, "source": source})
    return sorted(dated, key=lambda period: (period["start"], period["id"]))


def career_periods(timelines, banner_dates, predicted):
    """The payload's list: {"kind", "value", "start", "end"}, oldest first.
    Past ones too, for a player whose balances are from an earlier date."""
    return [
        {"kind": kind, "value": value, "start": period["start"], "end": period["end"]}
        for period in dated_campaigns(timelines, banner_dates, predicted)
        for kind, value in period["effects"]
    ]
