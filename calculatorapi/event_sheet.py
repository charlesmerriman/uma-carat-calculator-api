"""
The Carat Data Sheet's event tabs, read into event rows (StoryEvent and its
Legend Race entries). notes/carat-data-sheet-plan.md, PR 3.

WHO RUNS IT
-----------
Claude, by hand, through `manage.py import_event_sheet` on production, one
tab at a time: a dry run first, the owner's go for that tab, then the apply
with the dry run's fingerprint (owner, 2026-12-01: "An admin import is fine,
but I want you to do it"). It never runs on a deploy, and `--all` (every tab
at once) refuses any database that is not SQLite.

WHAT IT WRITES, AND WHAT IT NEVER TOUCHES
-----------------------------------------
After an import the SITE is the source. A row the import finds already
there (matched by its sheet key, or a story event or an anniversary row
matched by its JP day) only has its BLANKS filled: an empty link, an empty
note, the payout columns still at their defaults, rewards that are all zero
and not set by hand. Anything an editor set stays, and the dry run lists
where the sheet and the site disagree so a person can settle it. It never
deletes, never changes a picture, a banner link, a kind or free cards, and
never adds a story event (those come from the game files).

HOW A TAB IS READ
-----------------
Three column layouts, told apart by their headers (`Layout`):

  redemption  Story Events, Agnes Tachyon, Trainer Skill Test, Aim for the
              Strongest Team, Racing Carnival: predicted, JP and Global
              Start/End/Redemption triples.
  predicted   Missions, Race Missions, Uma Stories, Masters Challenge, Legend
              Races: "Predicted Start Date", then JP and Global Start/End.
  login       Login Gifts: per-day columns, then JP and Global Start/End and
              Total Carats / First Day / Throughout / Length / Per Day.

In all three the JP dates are the second-to-last "Start Date"/"End Date"
pair and Global's the last. Dates are written in the banner calendar's
convention (the day at 22:00:00 UTC, an end at 21:59:59), which is what
predictions.jp_day_instant expects. "Award Schedule" is not stored: First Day
pays everything at the start (payout_days 1), Throughout spreads it over
"Length" days. A login gift is a first-day lump plus equal daily shares
(every one of the 154 rows fits: checked 2026-12-01).

A row the reader cannot use (no name and no date, a date it cannot parse) is
reported, never guessed.
"""

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, time, timezone

import requests
from django.db import transaction

from . import event_art, public_payload_cache
from .models import (
    EventKind, EventKindAnchor, EventKindDateSource, EventKindSchedule, LaterDaysAt, LegendRaceEntry,
    StartHour, StoryEvent, StoryEventKind, Uma,
)
from .models.admin_change import AdminChangeSource
from .site_admin import trail

SHEET_ID = "1VZq92s6vQWiQ4VP6e9K6jJzi-lDc_evmetyTSmMjH3Y"
SHEET_VIEW = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/htmlview"
SHEET_CSV = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export"
TIMEOUT = 60

# Engine rewards and the columns that are not rewards at all. Every other
# numeric column after the carats is kept in `other_rewards`.
ENGINE_REWARDS = {
    "Uma Ticket": ("uma_ticket_amount",),
    "Support Ticket": ("support_ticket_amount",),
    # Masters Challenge's one column means both kinds (Daptrius, 2026-12-01).
    "Tickets": ("uma_ticket_amount", "support_ticket_amount"),
    "SSR Shards": ("ssr_shard_amount",),
    "SR Shards": ("sr_shard_amount",),
}
REWARD_FIELDS = ("carat_amount", "uma_ticket_amount", "support_ticket_amount", "ssr_shard_amount", "sr_shard_amount")


@dataclass(frozen=True)
class Tab:  # pylint: disable=too-many-instance-attributes
    """One event tab: the sheet's tab name, and the kind its rows become."""
    name: str
    kind: str
    label: str = ""
    order: int = 100
    date_source: str = EventKindDateSource.OWN
    prediction_anchor: str = EventKindAnchor.BANNERS
    schedule: str = EventKindSchedule.STANDARD
    later_days_at: str = LaterDaysAt.START_TIME
    # EventKind.pictures_show when the import makes the kind (a fresh database).
    pictures_show: bool = True

    @property
    def built_in(self):
        return self.kind in StoryEventKind.values


TABS = {tab.name: tab for tab in (
    Tab("Login Gifts", "login_gift", "Login gift", 10, later_days_at=LaterDaysAt.RESET),
    Tab("Uma Stories", "uma_story", "Uma story", 20),
    Tab("Missions", "missions", "Missions", 30, pictures_show=False),
    Tab("Race Missions", "race_missions", "Race missions", 40, prediction_anchor=EventKindAnchor.OWN_KIND,
        pictures_show=False),
    Tab("Story Events", StoryEventKind.STORY),
    Tab("Legend Races", "legend_race", "Legend Race", 50, schedule=EventKindSchedule.LEGEND_RACE),
    Tab("Agnes Tachyon", "agnes_tachyon", "Agnes Tachyon", 60),
    Tab("Masters Challenge", "masters_challenge", "Masters Challenge", 70),
    Tab("Trainer Skill Test", "trainer_skill_test", "Trainer Skill Test", 80),
    Tab("Aim for the Strongest Team", "aim_for_the_strongest_team", "Aim for the Strongest Team", 90),
    Tab("Racing Carnival", "racing_carnival", "Racing Carnival", 100),
)}


class SheetError(Exception):
    """The tab could not be read at all."""


# ── Fetching ──────────────────────────────────────────────────────────────────

def fetch_tab(name):
    """The CSV of one tab, fetched from the public sheet by the tab's name."""
    page = requests.get(SHEET_VIEW, timeout=TIMEOUT)
    page.raise_for_status()
    tabs = dict(re.findall(r'name:\s*"([^"]+)",\s*pageUrl:[^,]+,\s*gid:\s*"(\d+)"', page.text))
    if name not in tabs:
        raise SheetError(f'The sheet has no tab called "{name}". Its tabs: {", ".join(sorted(tabs))}.')
    response = requests.get(SHEET_CSV, params={"format": "csv", "gid": tabs[name]}, timeout=TIMEOUT)
    response.raise_for_status()
    return response.content.decode("utf-8")


def fingerprint(text):
    """A short stamp of a tab's content: the apply refuses a tab that changed
    since the dry run the owner read."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


# ── Reading ───────────────────────────────────────────────────────────────────

@dataclass
class SheetRow:  # pylint: disable=too-many-instance-attributes
    """One event as the sheet states it, in the event row's terms."""
    line: int
    name: str
    sheet_key: str = ""
    notes: str = ""
    jp_link: str = ""
    global_link: str = ""
    jp_start: datetime | None = None
    jp_end: datetime | None = None
    global_start: datetime | None = None
    global_end: datetime | None = None
    start_hour: int = StartHour.RELEASE
    payout_days: int = 1
    first_day_carats: int = 0
    rewards: dict = field(default_factory=dict)
    other_rewards: list = field(default_factory=list)
    character_id: int | None = None
    races: list = field(default_factory=list)


def _int(value):
    value = (value or "").strip().replace(",", "")
    if not value:
        return 0
    return int(float(value))


def _day(value, *, end=False, hour=22):
    """A sheet date ("2026-12-01", or with a time) as the banner calendar
    stores a day: 22:00:00 UTC (or `hour`), an end at 21:59:59. A value with
    its own time keeps it. None for an empty cell."""
    value = (value or "").strip()
    if not value:
        return None
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(value, pattern)
        except ValueError:
            continue
        if pattern == "%Y-%m-%d":
            parsed = datetime.combine(parsed.date(), time(21, 59, 59) if end else time(hour))
        return parsed.replace(tzinfo=timezone.utc)
    raise ValueError(f'"{value}" is not a date')


def _url(value):
    value = (value or "").strip()
    return value if value.startswith(("http://", "https://")) else ""


def _positions(header, name):
    return [index for index, column in enumerate(header) if column.strip() == name]


def read_tab(tab, text):  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    """(rows, problems): every usable row of a tab's CSV, and what could not be
    read, each problem a line of text."""
    reader = list(csv.reader(io.StringIO(text)))
    if not reader:
        raise SheetError("The tab is empty.")
    header = [column.strip() for column in reader[0]]
    starts, ends = _positions(header, "Start Date"), _positions(header, "End Date")
    if len(starts) < 2 or len(ends) < 2 or "Name" not in header:
        raise SheetError(f'"{tab.name}" does not look like an event tab: no JP and Global dates.')
    col = {
        "name": header.index("Name"),
        "jp_start": starts[-2], "jp_end": ends[-2], "global_start": starts[-1], "global_end": ends[-1],
    }
    for optional in ("Notes", "JP Link", "Global Link", "Award Schedule", "Length", "Character ID",
                     "Predicted Start Date", "Total Carats", "First Day"):
        if optional in header:
            col[optional] = header.index(optional)
    carats = _positions(header, "Total Carats") or _positions(header, "Carats")
    if not carats:
        raise SheetError(f'"{tab.name}" has no carats column.')
    col["carats"] = carats[-1]
    # Reward columns: everything after the carats (after "Per Day" on the
    # login tab, which has none after it).
    reward_columns = [
        (index, column) for index, column in enumerate(header)
        if index > col["carats"] and column and column not in ("First Day", "Throughout", "Length", "Per Day")
    ]

    def cell(row, key):
        index = col.get(key)
        return row[index].strip() if index is not None and index < len(row) else ""

    rows, problems, seen = [], [], {}
    event = None
    for line, raw in enumerate(reader[1:], start=2):
        if not any(value.strip() for value in raw):
            continue
        name = cell(raw, "name")
        try:
            hour = StartHour.RELEASE
            predicted = cell(raw, "Predicted Start Date")
            if predicted.endswith("15:00:00"):
                hour = StartHour.RESET
            row = SheetRow(
                line=line, name=name, notes=cell(raw, "Notes"),
                jp_link=_url(cell(raw, "JP Link")), global_link=_url(cell(raw, "Global Link")),
                jp_start=_day(cell(raw, "jp_start")), jp_end=_day(cell(raw, "jp_end"), end=True),
                global_start=_day(cell(raw, "global_start"), hour=hour),
                global_end=_day(cell(raw, "global_end"), end=True),
                start_hour=hour,
            )
            total = _int(cell(raw, "carats"))
            row.rewards = {"carat_amount": total}
            for index, column in reward_columns:
                amount = _int(raw[index]) if index < len(raw) else 0
                if column in ENGINE_REWARDS:
                    for target in ENGINE_REWARDS[column]:
                        row.rewards[target] = row.rewards.get(target, 0) + amount
                elif amount:
                    row.other_rewards.append({"label": column, "amount": amount})
            length = max(1, _int(cell(raw, "Length")) or 1)
            if "First Day" in col:                      # a login gift
                row.first_day_carats = min(_int(cell(raw, "First Day")), total)
                row.payout_days = length
            elif cell(raw, "Award Schedule") == "Throughout":
                row.payout_days = length
            character = cell(raw, "Character ID")
            row.character_id = int(character) if character else None
        except ValueError as exc:
            problems.append(f"line {line} ({name or 'no name'}): {exc}")
            continue
        if tab.schedule == EventKindSchedule.LEGEND_RACE:
            if row.character_id is None:
                event = row
            elif event is None:
                problems.append(f"line {line} ({name}): a race before any Legend Race event")
                continue
            else:
                event.races.append(row)
                continue
        if not name and row.jp_start is None and row.global_start is None:
            problems.append(f"line {line}: no name and no date, skipped (a reward template)")
            continue
        if row.jp_start is None and row.global_start is None:
            problems.append(f"line {line} ({name}): no date, skipped")
            continue
        identity = f"{tab.name}|{(row.jp_start or row.global_start).date().isoformat()}|{name}"
        seen[identity] = seen.get(identity, 0) + 1
        row.sheet_key = identity if seen[identity] == 1 else f"{identity}|{seen[identity]}"
        rows.append(row)
    if tab.schedule == EventKindSchedule.LEGEND_RACE:
        for row in rows:
            row.rewards = {
                "carat_amount": sum(race.rewards.get("carat_amount", 0) for race in row.races),
                "ssr_shard_amount": sum(race.rewards.get("ssr_shard_amount", 0) for race in row.races),
                "sr_shard_amount": sum(race.rewards.get("sr_shard_amount", 0) for race in row.races),
            }
            row.payout_days = 1
    return rows, problems


# ── Planning ──────────────────────────────────────────────────────────────────

def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _jp_day(instant):
    """The JP calendar day of a stored JP instant, whichever convention."""
    if instant is None:
        return None
    from .predictions import jp_day_instant  # pylint: disable=import-outside-toplevel
    return jp_day_instant(instant).date()


def _is_anniversary_missions(name):
    return "anniversary celebration missions" in _norm(name)


@dataclass
class Plan:  # pylint: disable=too-many-instance-attributes
    tab: Tab
    fingerprint: str
    create_kind: bool = False
    created: list = field(default_factory=list)       # SheetRow
    filled: list = field(default_factory=list)        # (StoryEvent, {field: value}, SheetRow)
    unchanged: int = 0
    differences: list = field(default_factory=list)   # text
    problems: list = field(default_factory=list)      # text


def _fill(event, row, tab):  # pylint: disable=too-many-branches
    """{field: value} for the blanks the sheet can fill on an existing event,
    and the differences it leaves alone (text)."""
    changes, differences = {}, []
    label = event.shown_name or row.name or f"event {event.pk}"
    for name, value in (("jp_link", row.jp_link), ("global_link", row.global_link), ("editor_notes", row.notes)):
        if value and not getattr(event, name):
            changes[name] = value
    if row.jp_start and event.jp_start_at is None:
        changes["jp_start_at"] = row.jp_start
    if row.jp_end and event.jp_end_at is None:
        changes["jp_end_at"] = row.jp_end
    if not event.name and not event.working_name and row.name:
        changes["working_name"] = row.name[:255]
    if event.payout_days == 1 and event.first_day_carats == 0:
        if row.payout_days != 1:
            changes["payout_days"] = row.payout_days
        if row.first_day_carats:
            changes["first_day_carats"] = row.first_day_carats
    elif (event.payout_days, event.first_day_carats) != (row.payout_days, row.first_day_carats):
        differences.append(f"{label}: pays over {event.payout_days} days here, {row.payout_days} in the sheet")
    if tab.later_days_at != LaterDaysAt.START_TIME and event.later_days_at == LaterDaysAt.START_TIME:
        changes["later_days_at"] = tab.later_days_at
    if not event.other_rewards and row.other_rewards:
        changes["other_rewards"] = row.other_rewards
    if not event.sheet_key:
        changes["sheet_key"] = row.sheet_key
    if not event.in_income:
        changes["in_income"] = True
    site = {name: getattr(event, name) for name in REWARD_FIELDS}
    sheet = {name: row.rewards.get(name, 0) for name in REWARD_FIELDS}
    if not any(site.values()) and not event.rewards_edited:
        changes.update({name: value for name, value in sheet.items() if value})
    elif site != sheet:
        shown = ", ".join(f"{name.split('_', maxsplit=1)[0]} {site[name]} here, {sheet[name]} in the sheet"
                          for name in REWARD_FIELDS if site[name] != sheet[name])
        differences.append(f"{label}: {shown}")
    return changes, differences


def plan_tab(tab, text):  # pylint: disable=too-many-branches
    rows, problems = read_tab(tab, text)
    plan = Plan(tab=tab, fingerprint=fingerprint(text), problems=problems)
    plan.create_kind = not tab.built_in and not EventKind.objects.filter(slug=tab.kind).exists()
    by_key = {event.sheet_key: event for event in StoryEvent.objects.exclude(sheet_key="")}
    stories = list(StoryEvent.objects.filter(kind=StoryEventKind.STORY))
    anniversaries = list(StoryEvent.objects.filter(kind=StoryEventKind.ANNIVERSARY))
    umas = dict(Uma.objects.exclude(game_id=None).values_list("game_id", "pk"))
    for row in rows:
        event = by_key.get(row.sheet_key)
        if event is None and tab.kind == StoryEventKind.STORY:
            matches = [story for story in stories if _jp_day(story.jp_start_at) == row.jp_start.date()] \
                if row.jp_start else []
            if len(matches) != 1:
                plan.problems.append(
                    f"line {row.line} ({row.name}): {'no' if not matches else 'more than one'} story event on "
                    f"the site starts on JP {row.jp_start.date() if row.jp_start else 'no date'}; left alone "
                    "(story events come from the game files)")
                continue
            event = matches[0]
        if event is None and tab.name == "Missions" and row.jp_start and _is_anniversary_missions(row.name):
            # The site's anniversary rows are an anniversary's Part 2 missions
            # (story-events-plan-2). Paired by JP day: an anniversary's day has
            # one such row, and the site's names differ from the sheet's
            # ("1.5-Year ..., Part 2") or are blank until Global names them.
            event = next((anniversary for anniversary in anniversaries
                          if _jp_day(anniversary.jp_start_at) == row.jp_start.date()), None)
        if event is None:
            unknown = [race.character_id for race in row.races if race.character_id not in umas]
            if unknown:
                plan.problems.append(
                    f"line {row.line} ({row.name}): no uma on the site with the character id "
                    f"{', '.join(map(str, unknown))}; the event is left out")
                continue
            plan.created.append(row)
            continue
        changes, differences = _fill(event, row, tab)
        plan.differences.extend(differences)
        if changes:
            plan.filled.append((event, changes, row))
        else:
            plan.unchanged += 1
    return plan


def describe(plan):
    """The dry run's report, as lines of text."""
    tab = plan.tab
    lines = [f'"{tab.name}" (fingerprint {plan.fingerprint})']
    if plan.create_kind:
        lines.append(f'  creates the kind "{tab.label}" ({tab.kind})')
    lines.append(f"  adds {len(plan.created)} events, fills blanks on {len(plan.filled)}, "
                 f"leaves {plan.unchanged} as they are")
    for row in plan.created[:15]:
        when = (row.global_start or row.jp_start).date()
        extra = f", {len(row.races)} races" if row.races else ""
        lines.append(f"    + {row.name or '(no name)'} ({'Global' if row.global_start else 'JP'} {when}, "
                     f"{row.rewards.get('carat_amount', 0)} carats{extra})")
    if len(plan.created) > 15:
        lines.append(f"    + and {len(plan.created) - 15} more")
    for event, changes, _row in plan.filled[:15]:
        lines.append(f"    ~ {event.shown_name or event.pk}: {', '.join(sorted(changes))}")
    if plan.differences:
        lines.append(f"  where the site and the sheet disagree (the site's value is kept): {len(plan.differences)}")
        lines.extend(f"    ! {line}" for line in plan.differences)
    if plan.problems:
        lines.append(f"  not read: {len(plan.problems)}")
        lines.extend(f"    ? {line}" for line in plan.problems)
    return lines


# ── Applying ──────────────────────────────────────────────────────────────────

def _ensure_kind(tab):
    if tab.built_in:
        return
    EventKind.objects.get_or_create(slug=tab.kind, defaults={
        "name": tab.label, "order": tab.order, "date_source": tab.date_source,
        "prediction_anchor": tab.prediction_anchor, "schedule": tab.schedule,
        "pictures_show": tab.pictures_show,
    })


@transaction.atomic
def apply_plan(plan, *, batch=None):
    """Write a plan. Every row written leaves a trail row (source "import"):
    a filled row its before and after, so History can undo it; an added row is
    taken back with Delete. Returns (created, filled)."""
    tab = plan.tab
    _ensure_kind(tab)
    umas = dict(Uma.objects.exclude(game_id=None).values_list("game_id", "pk"))
    for row in plan.created:
        event = StoryEvent(
            kind=tab.kind, working_name=row.name[:255], editor_notes=row.notes,
            jp_link=row.jp_link, global_link=row.global_link,
            jp_start_at=row.jp_start, jp_end_at=row.jp_end,
            global_start_at=row.global_start, global_end_at=row.global_end,
            start_hour=row.start_hour, payout_days=row.payout_days, first_day_carats=row.first_day_carats,
            later_days_at=tab.later_days_at, other_rewards=row.other_rewards,
            sheet_key=row.sheet_key, in_income=True, rewards_edited=True,
            **{name: row.rewards.get(name, 0) for name in REWARD_FIELDS},
        )
        event.full_clean(exclude=["kind"] if not tab.built_in else None)
        event.save()
        for order, race in enumerate(row.races):
            LegendRaceEntry.objects.create(
                event=event, uma_id=umas[race.character_id], order=order,
                carat_amount=race.rewards.get("carat_amount", 0),
                ssr_shard_amount=race.rewards.get("ssr_shard_amount", 0),
                sr_shard_amount=race.rewards.get("sr_shard_amount", 0),
                other_rewards=race.other_rewards,
            )
        trail.record(actor=None, source=AdminChangeSource.IMPORT, obj=event, action=trail.ADD,
                     after=trail.snapshot(event), note=f"From the Carat Data Sheet ({tab.name}).", batch=batch)
    for event, changes, _row in plan.filled:
        names = [name for name in changes if name != "sheet_key"]
        before = trail.snapshot(event, names)
        for name, value in changes.items():
            setattr(event, name, value)
        event.save(update_fields=list(changes))
        trail.record(actor=None, source=AdminChangeSource.IMPORT, obj=event, action=trail.CHANGE,
                     before=before, after=trail.snapshot(event, names),
                     note=f"Blanks filled from the Carat Data Sheet ({tab.name}).", batch=batch)
    # Rows just made may have pictures waiting in the Space (PR 9's upload):
    # link them now rather than at the next deploy. Never fails the import.
    try:
        event_art.link(event_art.plan())
    except Exception:  # pylint: disable=broad-except
        pass
    public_payload_cache.invalidate()
    return len(plan.created), len(plan.filled)
