"""
Give the Carat Data Sheet's Missions and Race Missions rows the game's campaign
id, so their mission logos can be linked (notes/carat-data-sheet-plan.md, PR 10).

The sheet names a mission event but carries no id, and its logo
(`tex_campaign_mission_logo_<campaign id>`) is named by the game's campaign.
The game's campaign table (scripts/data/*/campaigns.json, extract_campaigns)
says when each campaign starts, so a row takes the one campaign WITH A LOGO
that starts on its day:

  - Global's day once Global has dated the row (the UTC day of its start),
    else JP's (the JST day, read through predictions.jp_day_instant, since the
    sheet import stores a JP day at 22:00 UTC). The two regions use the same
    id for one campaign (63 of the 64 rows both date, checked 2026-12-02).
  - "With a logo" is a campaign whose picture is in the art list
    (scripts/data/event_art.csv, `story_events/campaign-<id>.webp`).
  - ONE TO ONE, per kind: an id two rows of a kind would claim goes to
    neither, and an id a row of that kind already holds is never given again.
    (`kind, game_id` is unique, and this runs on every deploy: a clash would
    fail the deploy.) Several campaigns on a day, or none, leave the row for an
    editor.

ADD-ONLY: a row that has a game id keeps it, an editor's included. Nothing
else on the row is touched. Measured on production's 219 rows (2026-12-02):
187 matched, 13 with no campaign that day, 10 with several, 9 sharing an id.
"""

import csv
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import StoryEvent
from .models.event_kind import MISSION_KINDS
from .predictions import jp_day_instant

ART_LIST = Path(__file__).resolve().parents[1] / "scripts" / "data" / "event_art.csv"
LOGO_NAME = re.compile(r"story_events/campaign-(\d+)\.webp")
JST = timezone(timedelta(hours=9))


def logo_campaign_ids(path=ART_LIST):
    """The campaign ids the art list has a mission logo for."""
    if not Path(path).is_file():
        return set()
    with open(path, newline="", encoding="utf-8") as handle:
        return {int(m.group(1)) for row in csv.DictReader(handle) if (m := LOGO_NAME.fullmatch(row["name"]))}


def _starts_by_day(campaigns, logos, zone):
    """{day: [campaign ids with a logo starting that day]} in a region's zone."""
    days = defaultdict(list)
    for campaign in campaigns:
        if campaign["id"] in logos and campaign.get("start"):
            days[datetime.fromisoformat(campaign["start"]).astimezone(zone).date()].append(campaign["id"])
    return days


def _day(event):
    """("global" or "jp", the day a row is matched on), or (None, None)."""
    if event.global_start_at:
        return "global", event.global_start_at.astimezone(timezone.utc).date()
    jp = jp_day_instant(event.jp_start_at)
    return ("jp", jp.date()) if jp else (None, None)


def plan_campaign_ids(global_campaigns, jp_campaigns, logos=None):
    """The import's plan for the mission rows' campaign ids."""
    logos = logo_campaign_ids() if logos is None else logos
    days = {"global": _starts_by_day(global_campaigns, logos, timezone.utc),
            "jp": _starts_by_day(jp_campaigns, logos, JST)}
    rows = list(StoryEvent.objects.filter(kind__in=MISSION_KINDS))
    held = {(row.kind, row.game_id) for row in rows if row.game_id is not None}
    claims, left = {}, Counter()
    for row in rows:
        if row.game_id is not None:
            continue
        region, day = _day(row)
        found = days[region].get(day, []) if region else []
        if len(found) == 1 and (row.kind, found[0]) not in held:
            claims[row] = found[0]
        elif len(found) == 1:
            left["its campaign is another row's"] += 1
        else:
            left["no date" if not region else "several campaigns that day" if found else "no campaign that day"] += 1
    taken = Counter((row.kind, campaign_id) for row, campaign_id in claims.items())
    changed = []
    for row, campaign_id in sorted(claims.items(), key=lambda item: item[0].pk):
        if taken[(row.kind, campaign_id)] == 1:
            changed.append((row, {"game_id": campaign_id}))
        else:
            left["two rows on one campaign"] += 1
    return {
        "label": "mission logo campaign", "campaigns": True, "changed": changed,
        "unchanged": len(held), "left": dict(left), "missing": [], "mismatched": [],
    }


def report_lines(plan, dry_run):
    """The import's report for this plan, as (text, is_warning) pairs."""
    lines = [(f"\nmission logo campaigns: {'would set' if dry_run else 'setting'} {len(plan['changed'])}, "
              f"already set {plan['unchanged']}", False)]
    lines += [(f"    {row.kind} pk={row.pk} {str(row)[:40]:<40} campaign {diff['game_id']}", False)
              for row, diff in plan["changed"]]
    if plan["left"]:
        lines.append(("    left for an editor: " + ", ".join(
            f"{count} {why}" for why, count in sorted(plan["left"].items())), True))
    return lines


def write_campaign_ids(plan):
    """Apply a plan from plan_campaign_ids. Runs inside the import's transaction."""
    for row, diff in plan["changed"]:
        row.game_id = diff["game_id"]
        row.save(update_fields=["game_id"])
    return len(plan["changed"])
