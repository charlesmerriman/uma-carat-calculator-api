"""
Global-server date prediction for JP-first content (banner timelines,
Champions Meetings, League of Heroes events).

The site plans pulls on the GLOBAL server, but global dates are only confirmed
~1 month out. Beyond that horizon we predict global dates from the
(always-known) JP schedule.

This module is pure query logic — the math lives in `compute_effective_dates`
(DB-free, unit-tested directly), with a thin ORM wrapper `build_effective_date_map`
that feeds it — mirroring the split in the `analytics` package. `compute_effective_dates`
is model-agnostic (duck-typed, id-keyed), so any content type with the same
jp_*/global_* date fields can reuse it; each model is resolved into its OWN map
(its own anchor set) — rows are never mixed across models.

Prediction model (fixed anchor):
- The "anchor" is the row with the greatest jp_start_date among rows that have
  BOTH a confirmed global_start_date AND a jp_start_date.
- For a row awaiting confirmation (global_start_date is null) with a jp_start_date:
      predicted_global_start = anchor.global_start_date
                               + (target.jp_start_date - anchor.jp_start_date) * FACTOR
      predicted_global_end   = predicted_global_start
                               + (target.jp_end_date - target.jp_start_date)
  The factor reflects global historically running content faster than JP. It is
  admin-editable (CalculationConstants.prediction_factor; 0.64 on the live site
  as of 2026-10-06), and PREDICTION_FACTOR below is only the fallback.
- Both predicted instants are then SNAPPED to the daily reset: the start to
  22:00:00 UTC and the end to 21:59:59 UTC on the UTC calendar day each raw
  instant falls on (`snap_to_reset`). Raw results carry a fractional time of
  day (0.64 x a whole number of days), which no real banner has, and which made
  the displayed day flip per viewer timezone on a random subset of rows. The
  source sheet does the same: datetime -> date -> fixed time. The raw instants
  are kept beside the snapped ones (`raw_start`, `raw_end`): the offset pass
  adds its offsets to those and snaps again, last.
- Confirmed rows pass through unchanged with is_predicted=False.
- Rows with no usable dates (or when no anchor exists) resolve to
  (None, None, False).

Schedule offsets (a second, separate layer on top of the above):
- The 0.664 factor assumes global keeps a steady pace. When it doesn't (a delayed
  banner, an inserted break week), every prediction after the slip is wrong by
  the same number of days. `schedule_offset_days` on a row is the manual fix.
- `apply_schedule_offsets` pushes each offset-carrying row AND every dated row
  after it forward by that many days; offsets stack. Unlike anchors, this pass
  spans ALL content types at once — one shared calendar — so an offset set on a
  banner also moves later Champions Meetings and League of Heroes events.
- Only predicted rows take part, as source or target. See that function for why
  that is what stops an offset double-counting once its row is confirmed.
- Offsets at or before a model's OWN anchor are skipped: the prediction was
  measured from that anchor's confirmed date, which already embodies every slip
  up to itself. Again, see that function.

Events with dates of their own (notes/carat-data-sheet-plan.md, "Dates"):
- A story event runs with its banner and borrows the banner's dates
  (`story_event_dates`). A login gift or a race mission does not: it has its
  own JP dates. Those are predicted with THE BANNER CALENDAR'S anchor and
  factor, through the same `compute_effective_dates` (its `anchor` argument),
  so an event that shares a banner's JP day lands on that banner's day. An
  event kind has no anchor of its own (most kinds have no confirmed event to
  be one), except a kind whose `prediction_anchor` says so: race missions are
  measured from the last confirmed race mission.
- Events join the offset pass as TARGETS only (`event_own_dates`): a slip on
  the banner calendar moves a predicted event, and an event never carries an
  offset, because one would push every later banner.
- `resolve_event_dates` is the one call that does all of it for a list of
  events.
"""

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from .models import (
    BannerTimeline,
    CalculationConstants,
    ChampionsMeeting,
    EventKind,
    EventKindAnchor,
    EventKindDateSource,
    LeagueOfHeroes,
    StoryEvent,
    StoryEventKind,
)
# The daily-reset snap and the offset pass live in schedule_offsets.py; they
# are imported here, so a caller keeps one place to import dates from.
from .schedule_offsets import (
    RESET_END_OF_DAY,
    RESET_START_OF_DAY,
    apply_schedule_offsets,
    snap_to_reset,
)

# Sentinel used only to order rows that have no resolved start date; it never
# gets compared against a real datetime (the leading bool flag separates the
# two groups), so a naive value is safe here.
_NO_DATE_SENTINEL = datetime.max

# Global covers JP's back-catalogue faster than real time; each day of JP gap
# maps to ~0.664 days of global gap.
#
# DEFAULT only, same as the buffer above: the live value is admin-editable via
# CalculationConstants.prediction_factor, so retuning the cadence no longer needs
# a deploy. This constant is what the pure functions fall back to when called
# without one.
PREDICTION_FACTOR = 0.664


def _get(row, key):
    """Read `key` from either a .values() dict or a model instance (duck-typed
    so the pure function works in DB-free unit tests)."""
    if isinstance(row, dict):
        return row.get(key)
    return getattr(row, key)


def _get_optional(row, key):
    """`_get` for a key only some rows carry (an event row's `start_hour`)."""
    if isinstance(row, dict):
        return row.get(key)
    return getattr(row, key, None)


def _rule(row):
    """A row's relative offset as {reference_id, reference_point, own_point,
    days}, or None. Only banners carry the columns
    (BannerTimeline.offset_relative_to): a Champions Meeting or League of
    Heroes row, and an event, has none."""
    reference_id = _get_optional(row, "offset_relative_to_id")
    if reference_id is None:
        return None
    return {
        "reference_id": reference_id,
        "reference_point": _get_optional(row, "offset_reference_point") or "end",
        "own_point": _get_optional(row, "offset_own_point") or "end",
        "days": _get_optional(row, "offset_relative_days") or 0,
    }


def find_anchor(rows):
    """The anchor among `rows`: the one with the greatest jp_start_date of
    those that have BOTH a confirmed global_start_date and a jp_start_date, or
    None."""
    anchor = None
    for row in rows:
        jp_start = _get(row, "jp_start_date")
        global_start = _get(row, "global_start_date")
        if jp_start is None or global_start is None:
            continue
        if anchor is None or jp_start > _get(anchor, "jp_start_date"):
            anchor = row
    return anchor


# compute_effective_dates' default for `anchor`: look for one among the rows.
# A sentinel, not None, because None is a real answer ("there is no anchor").
_FIND_ANCHOR = object()


def compute_effective_dates(  # pylint: disable=too-many-locals
        rows, *, prediction_factor=PREDICTION_FACTOR, anchor=_FIND_ANCHOR, steps=None):
    """
    Resolve each timeline's effective global dates.

    rows: iterable of dicts or objects exposing `id`, `jp_start_date`,
          `jp_end_date`, `global_start_date`, `global_end_date` and
          (optionally) `schedule_offset_days` and `start_hour`.

    `anchor` is the row every prediction is measured from. Left out, it is
    found among `rows` (`find_anchor`), which is how each content type keeps
    its own. Events pass the BANNER calendar's anchor instead, because an
    event kind has none of its own (see the module docstring); None means
    there is no anchor, and nothing is predicted.

    `prediction_factor` defaults to the module constant so this stays pure and
    DB-free for direct unit tests; the ORM wrappers below pass the admin-editable
    value from CalculationConstants instead.

    Returns: { id: {"start_date": dt|None, "end_date": dt|None,
                    "is_predicted": bool, "offset_days": int,
                    "applied_offset_days": int, "anchor_start": dt|None} }

    These are the BASE dates — `offset_days` is carried through untouched and
    `applied_offset_days` starts at 0. Run `apply_schedule_offsets` over the
    finished maps to actually shift anything (see the module docstring).

    `anchor_start` is this model's anchor's confirmed global start, stamped on
    every entry so the (model-blind) offset pass can tell where each row's
    prediction was measured from. Diagnostic to callers; load-bearing to
    `apply_schedule_offsets`.

    `steps` (the Lab's "why this date", notes/data-lab-plan.md PR 2) is a dict
    this function writes each PREDICTED row's working into, {row id: {...}}:
    the anchor it was measured from, the JP gap, the factor and the raw
    instants, each the very value the prediction used. Left out, nothing is
    recorded. The returned map is the same either way.
    """
    rows = list(rows)

    # Anchor = latest-JP banner that is BOTH confirmed on global AND has a JP date.
    if anchor is _FIND_ANCHOR:
        anchor = find_anchor(rows)

    # The anchor's global date is a fact, so it already reflects every schedule
    # slip that had happened by then — and every prediction below is measured
    # from it. Recorded on each entry so apply_schedule_offsets can skip those
    # slips instead of applying them a second time.
    anchor_start = _get(anchor, "global_start_date") if anchor is not None else None

    result = {}
    for row in rows:
        row_id = _get(row, "id")
        global_start = _get(row, "global_start_date")
        jp_start = _get(row, "jp_start_date")
        # `or 0` rather than a plain read: DB-free test rows may omit the key,
        # and the column itself is non-null so this only ever normalises None.
        offset_days = _get(row, "schedule_offset_days") or 0

        if global_start is not None:
            # Confirmed: use the real global dates as-is.
            result[row_id] = {
                "start_date": global_start,
                "end_date": _get(row, "global_end_date"),
                "is_predicted": False,
            }
        elif jp_start is not None and anchor is not None:
            # Predicted from the JP schedule, anchored to the last confirmed banner.
            jp_gap = jp_start - _get(anchor, "jp_start_date")
            pred_start = _get(anchor, "global_start_date") + jp_gap * float(prediction_factor)
            jp_end = _get(row, "jp_end_date")
            pred_end = pred_start + (jp_end - jp_start) if jp_end is not None else None
            # Snap AFTER the end is derived from the raw start, so the window
            # keeps its JP run length; snapping the start first and then
            # adding the run length would leave the end at 21:59:59 only by
            # luck of the JP row's own time of day.
            start_hour = _get_optional(row, "start_hour")
            result[row_id] = {
                "start_date": snap_to_reset(pred_start, hour=start_hour),
                "end_date": snap_to_reset(pred_end, end=True) if pred_end is not None else None,
                "is_predicted": True,
                # The unsnapped instants, kept beside the snapped ones. The
                # offset pass adds its offsets HERE and snaps once, last, so a
                # fractional offset (a relative rule's worked-out number) stacks
                # with the others before the date is rounded, as the sheet's
                # owner asked (notes/relative-offsets-plan.md, decision 1).
                # Whole-day offsets land on the same day either way.
                "raw_start": pred_start,
                "raw_end": pred_end,
                "start_hour": start_hour,
            }
            if steps is not None:
                steps[row_id] = {
                    "anchor_id": _get(anchor, "id"),
                    "anchor_jp_start": _get(anchor, "jp_start_date"),
                    "anchor_global_start": _get(anchor, "global_start_date"),
                    "jp_start": jp_start,
                    "jp_gap": jp_gap,
                    "factor": float(prediction_factor),
                    "raw_start": pred_start,
                    "raw_end": pred_end,
                    "base_start": result[row_id]["start_date"],
                    "base_end": result[row_id]["end_date"],
                }
        else:
            # No confirmed dates and no way to predict (no JP date or no anchor).
            result[row_id] = {
                "start_date": None,
                "end_date": None,
                "is_predicted": False,
            }

        # Every entry carries the same keys regardless of branch, so callers
        # never have to guard on shape.
        result[row_id]["offset_days"] = offset_days
        result[row_id]["applied_offset_days"] = 0
        result[row_id]["anchor_start"] = anchor_start
        # A banner's relative offset (notes/relative-offsets-plan.md), read by
        # apply_schedule_offsets. Only a predicted row's rule does anything,
        # exactly like the plain number.
        result[row_id]["rule"] = _rule(row) if result[row_id]["is_predicted"] else None
        result[row_id]["rule_offset_days"] = None
        result[row_id]["rule_met"] = None

    return result


def build_effective_date_map(model=BannerTimeline, *, prediction_factor=None):
    """Fetch every row's raw dates for `model` in one query and resolve them.
    Covers all ids so any serialization path can look up any row. `model` must
    expose the jp_*/global_* date fields; each model gets its own anchor set, so
    pass one model at a time (never merge rows across content types).

    `prediction_factor` is loaded from CalculationConstants when not given.
    Callers resolving several models should read it once and pass it down rather
    than paying a query per model."""
    if prediction_factor is None:
        prediction_factor = CalculationConstants.load().prediction_factor
    return compute_effective_dates(_date_rows(model), prediction_factor=prediction_factor)


DATE_FIELDS = (
    "id",
    "jp_start_date",
    "jp_end_date",
    "global_start_date",
    "global_end_date",
    "schedule_offset_days",
)
# A banner's relative offset (BannerTimeline.offset_relative_to). Banners only:
# a Champions Meeting or League of Heroes keeps the plain number.
RULE_FIELDS = (
    "offset_relative_to_id",
    "offset_reference_point",
    "offset_own_point",
    "offset_relative_days",
)


def date_fields(model):
    """The columns the prediction reads for `model`, its rule's included."""
    return DATE_FIELDS + RULE_FIELDS if model is BannerTimeline else DATE_FIELDS


def _date_rows(model):
    """One model's raw dates, in one query."""
    return model.objects.values(*date_fields(model))


def _overlaid(rows, overlay):
    """`rows` (one model's date rows) with a change set laid over them:
    `overlay` is {"change": {id: values}, "add": [row], "remove": {id}}. Only
    the columns the prediction reads are taken; a new row brings its own
    (placeholder) id. `remove` leaves a row out: the Lab's past day, for a
    record added since (site_admin/lab_replay.py)."""
    change = overlay.get("change") or {}
    remove = overlay.get("remove") or ()
    out = []
    for row in rows:
        if row["id"] in remove:
            continue
        values = change.get(row["id"])
        out.append(row if values is None else {**row, **{key: values[key] for key in row if key in values}})
    columns = rows[0].keys() if rows else ()
    for row in overlay.get("add") or ():
        out.append({key: row.get(key) for key in columns} if columns else dict(row))
    return out


def build_effective_date_maps(models=(BannerTimeline, ChampionsMeeting, LeagueOfHeroes), *,
                              events=None, event_kinds=None, steps=None, overlay=None):
    """Resolve every content type at once: one base map per model (each with
    its OWN anchor, exactly as before), then the shared cross-model offset pass
    over all of them together. Returns {model: emap}.

    Use this rather than calling build_effective_date_map per model — offsets
    are only correct when the maps are resolved as one calendar.

    `events` (StoryEvent rows) adds one more map under the key `StoryEvent`:
    each event's dates from ITS OWN JP dates (`event_own_dates`), resolved
    inside the same offset pass so a slip on the calendar moves it too.
    `event_kinds` is {slug: EventKind}. Without `events` the answer is exactly
    what it was before events had dates of their own.

    `steps` is a dict this fills with each calendar's working, {model: {row
    id: {...}}} (`compute_effective_dates` and `apply_schedule_offsets` say
    what a row's holds; a point's `map` index is replaced by its `model`).
    Events get no working: theirs is their banner's.

    `overlay` is {model: {"change": {id: values}, "add": [row], "remove":
    {id}}}: values laid over the rows read, so the Lab can say how the
    calendar WOULD be dated, from this function, writing nothing. Two callers:
    the dry run of a change set (site_admin/lab_changes.py) and a past day
    replayed from the change trail (site_admin/lab_replay.py). Nobody else."""
    # Read once and pass down: otherwise each model costs its own query for a
    # value that cannot change mid-request.
    prediction_factor = CalculationConstants.load().prediction_factor
    rows = {model: list(_date_rows(model)) for model in models}
    if overlay:
        rows = {model: _overlaid(model_rows, overlay[model]) if model in overlay else model_rows
                for model, model_rows in rows.items()}
    if steps is not None:
        for model in rows:
            steps[model] = {}
    maps = {
        model: compute_effective_dates(
            model_rows, prediction_factor=prediction_factor,
            steps=None if steps is None else steps[model],
        )
        for model, model_rows in rows.items()
    }
    if events is not None:
        event_kinds = event_kinds or {}
        banner_rows = rows[BannerTimeline] if BannerTimeline in rows else list(_date_rows(BannerTimeline))
        maps[StoryEvent] = event_own_dates(
            events, event_kinds, find_anchor(banner_rows), prediction_factor=prediction_factor,
            kind_anchors=own_kind_anchors(event_kinds),
        )
    if steps is None:
        apply_schedule_offsets(maps.values())
        return maps
    # One dict per map, in the maps' order; a throwaway one for the events.
    in_order = [steps.get(model, {}) for model in maps]
    apply_schedule_offsets(maps.values(), steps=in_order)
    by_index = list(maps)
    for model in rows:
        for row in steps[model].values():
            for point in row.get("offsets", ()):
                point["model"] = by_index[point.pop("map")]
    return maps


def effective_sort_key(entry):
    """Sort key for an effective-date map entry (or None). Timelines with no
    resolved start date sort last (via the leading flag), then by start date
    ascending. The sentinel keeps null entries comparable to each other without
    ever being compared against a real datetime."""
    start = entry["start_date"] if entry else None
    return (start is None, start if start is not None else _NO_DATE_SENTINEL)


def paid_banner_dates(step_up, emap):
    """A paid banner's effective dates: its window's entry in `emap`, with the
    end replaced when the banner has one of its own. None when the window has no
    entry. THE one place `BannerStepUp.jp_end_date` and `global_end_date` are
    applied, so every reader of a paid banner's dates asks here.

      neither filled in   the window's own entry, untouched
      JP end              the window's end, moved by the days between the two JP ends
      Global end          that date, whatever else is filled in

    A window that ended 2025-11-19 in JP beside a banner that ended 2025-12-26 is
    37 days, so a window predicted to end 2028-11-09 gives the banner 2028-12-16.
    The difference is added to the FINISHED end, after the offsets, so a delay on
    the window moves both alike.

    `own_end` is on the entry, and True, only when the end isn't the window's.
    An end worked out from JP is an estimate even beside a confirmed window, so
    it makes the entry predicted. The start is always the window's.

    Reads `step_up.banner_timeline`, only on a banner with a JP end of its own: a
    caller with many of them needs select_related("banner_timeline"). Never
    changes `emap`, which signed-in requests share (views/calculator.user_context).
    """
    entry = emap.get(step_up.banner_timeline_id)
    if entry is None:
        return None
    if step_up.global_end_date is not None:
        end, is_predicted = step_up.global_end_date, entry["is_predicted"]
    elif step_up.jp_end_date is not None:
        window_jp_end = step_up.banner_timeline.jp_end_date
        # A window that lost its JP end, or has no end at all, gives nothing to measure from.
        if window_jp_end is None or entry["end_date"] is None:
            return entry
        # Whole days, so the end keeps the window's time of day (21:59:59) however
        # an editor typed the hour. A JP date is stored as the JP day in UTC.
        days = _utc_day(step_up.jp_end_date) - _utc_day(window_jp_end)
        end, is_predicted = entry["end_date"] + days, True
    else:
        return entry
    if end == entry["end_date"]:
        return entry
    return {**entry, "end_date": end, "is_predicted": is_predicted, "own_end": True}


def _utc_day(instant):
    return instant.astimezone(timezone.utc).date()


def planned_effective_start(planned_banner, emap):
    """Resolve the effective-date entry for a UserPlannedBanner via whichever of
    its three banner FKs is set.

    All three kinds carry the same banner_timeline FK, which is what lets one
    lookup serve them all; a paid banner may end on a day of its own
    (paid_banner_dates). Miss a branch here and rows of that kind resolve to
    None and sort to the front of the user's sheet — silently, since None is a
    legal "no dates yet" answer for a genuinely undated row.
    """
    timeline_id = None
    if planned_banner.banner_uma_id is not None:
        timeline_id = planned_banner.banner_uma.banner_timeline_id
    elif planned_banner.banner_support_id is not None:
        timeline_id = planned_banner.banner_support.banner_timeline_id
    elif planned_banner.banner_step_up_id is not None:
        return paid_banner_dates(planned_banner.banner_step_up, emap)
    return emap.get(timeline_id)


# A story event's rewards can be claimed for this long after it ends. Every one
# of the 22 Global has run so far ends with its banner and closes its claims
# exactly three days later (the game's story_event_data, checked 2026-11-17), so
# a predicted event gets the same. A fixed constant: it describes the game, not
# a modelling choice.
STORY_EVENT_CLAIM_DAYS = timedelta(days=3)


# Japan Standard Time: what an event's JP instant from the game files is in.
JST = timezone(timedelta(hours=9))


def jp_day_instant(instant, *, end=False):
    """An event's JP instant in the banner calendar's convention, or None.

    A banner's JP dates are stored as the JP CALENDAR DAY at 22:00:00 UTC (its
    end at 21:59:59), not as the real JP instant. The game files give an
    event's real one (a story event opens at 12:00 JST, 03:00 UTC), and the
    Carat Data Sheet import stores the day the banner way. A prediction is a
    whole number of JP days times the factor, so both kinds are put on the
    banner's convention first: a real instant becomes its JST day at 22:00:00
    (or 21:59:59), and one already written that way is left alone. Without
    this an event sharing a banner's JP day would be measured 19 hours short
    and could land a day before its banner.
    """
    if instant is None:
        return None
    utc = instant.astimezone(timezone.utc) if instant.tzinfo is not None else instant
    if (utc.hour, utc.minute, utc.second) in ((22, 0, 0), (21, 59, 59)):
        return instant
    local = instant.astimezone(JST) if instant.tzinfo is not None else instant
    day = utc.replace(year=local.year, month=local.month, day=local.day,
                      hour=0, minute=0, second=0, microsecond=0)
    return day + (RESET_END_OF_DAY if end else RESET_START_OF_DAY)


def _event_row(event):
    """A StoryEvent as a row `compute_effective_dates` reads."""
    return {
        "id": event.id,
        "jp_start_date": jp_day_instant(event.jp_start_at),
        "jp_end_date": jp_day_instant(event.jp_end_at, end=True),
        "global_start_date": event.global_start_at,
        "global_end_date": event.global_end_at,
        "start_hour": event.start_hour,
        # An event never carries an offset: one would push every later banner
        # on the shared calendar. It is moved by offsets, as a target only.
        "schedule_offset_days": 0,
    }


def own_kind_anchors(kinds):
    """{slug: anchor row} for each kind measured from its own last confirmed
    event: the event of that kind with the latest JP start among those Global
    has run. One query, and none when no kind asks for it.

    Read from the DATABASE, never from the list of events being resolved: a
    race mission's date must be the same whether the caller is dating one page
    of the admin's list, the events in the planner or the ones on the
    Timeline."""
    slugs = [slug for slug, kind in kinds.items() if kind.prediction_anchor == EventKindAnchor.OWN_KIND]
    if not slugs:
        return {}
    confirmed = StoryEvent.objects.filter(
        kind__in=slugs, global_start_at__isnull=False, jp_start_at__isnull=False,
    ).only(
        "kind", "jp_start_at", "jp_end_at", "global_start_at", "global_end_at", "start_hour",
    ).order_by("kind", "-jp_start_at")
    anchors = {}
    for event in confirmed:
        anchors.setdefault(event.kind, _event_row(event))
    return anchors


def event_own_dates(events, kinds, banner_anchor, *, prediction_factor=PREDICTION_FACTOR, kind_anchors=None):
    """
    Each event's dates from its OWN JP dates: {event.id: entry}, in the shape
    `compute_effective_dates` returns, BEFORE the offset pass (pass the map to
    `apply_schedule_offsets` with the calendar's, as build_effective_date_maps
    does).

    `banner_anchor` is the banner calendar's anchor row (`find_anchor` over
    the banner rows), the one every event is measured from. `kinds` is
    {slug: EventKind}: a kind whose `prediction_anchor` is `own_kind` is
    measured from the last confirmed event of that kind instead (race
    missions, so none is predicted before the last one that ran), falling
    back to the banner anchor while the kind has no confirmed event.

    `kind_anchors` is {slug: anchor row} from `own_kind_anchors`, so that
    anchor is the same whichever events are passed. Left out (a pure, DB-free
    call), it is looked for among `events` themselves.

    An event with neither a JP start nor a Global one has no entry.
    """
    groups = defaultdict(list)
    for event in events:
        if event.jp_start_at is None and event.global_start_at is None:
            continue
        kind = kinds.get(event.kind)
        own_anchor = kind is not None and kind.prediction_anchor == EventKindAnchor.OWN_KIND
        groups[event.kind if own_anchor else None].append(_event_row(event))
    result = {}
    for own_kind, rows in groups.items():
        if own_kind is None:
            anchor = banner_anchor
        elif kind_anchors is None:
            anchor = find_anchor(rows) or banner_anchor
        else:
            anchor = kind_anchors.get(own_kind) or banner_anchor
        result.update(compute_effective_dates(rows, prediction_factor=prediction_factor, anchor=anchor))
    return result


def event_date_source(kind, kinds):
    """Where an event of `kind` gets its dates first: the four built-in kinds
    run with their banner; a kind from the table says for itself."""
    if kind in StoryEventKind.values or kind not in kinds:
        return EventKindDateSource.BANNER
    return kinds[kind].date_source


_NO_EVENT_DATES = {"start_date": None, "end_date": None, "claim_end_date": None,
                   "is_predicted": False, "applied_offset_days": 0}


def story_event_dates(story_event, banner_timeline_emap, own_entry=None,
                      date_source=EventKindDateSource.BANNER):
    """
    Resolve an event's dates by its kind: the game's own once Global has run
    it, else from the banner it is placed under or from its own JP dates.

    Three sources, in this order:

    1. `global_start_at` is set: the import copied the game's own instants
       (Global has scheduled the event), or an editor typed them. Those are
       the truth, never predicted.
    2. The kind's `date_source` (`event_date_source`):
       - `banner`: the linked banner's resolved window from the shared map, and
         is_predicted / applied_offset_days with it, which is how an upcoming
         event picks up the banner's schedule offset for free. The four
         built-in kinds, always.
       - `own`: `own_entry`, the event's entry from `event_own_dates` after
         the offset pass (its own JP dates, the banner calendar's anchor).
    3. Whichever of the two is missing falls back to the other.

    Called with two arguments it is exactly what it was before events had
    dates of their own.

    What each kind keeps (notes/story-events-plan-2.md, "What each kind's row
    says"):

      story        start and end with its banner; `claim_end_date`, the last
                   moment to claim rewards, a few days after
      main_story   a start only: a chapter never closes, so `end_date` is None
                   on every path, the way a Scenario's is
      anniversary  its own end. From a banner: the banner's start plus the
      special      event's own length on JP (`jp_end_at - jp_start_at`), since
      (any other)  the missions outlast the banner; with no JP length, the
                   banner's end. No claim deadline: the missions' rewards are
                   paid as they are earned.

    An event with no source resolves to all-None and sorts last.
    """
    kind = story_event.kind
    claims = kind == "story"
    if story_event.global_start_at is not None:
        end = None if kind == "main_story" else story_event.global_end_at
        claim_end = None
        if claims:
            claim_end = story_event.global_claim_end_at or (
                end + STORY_EVENT_CLAIM_DAYS if end is not None else None
            )
        return {
            "start_date": story_event.global_start_at,
            "end_date": end,
            "claim_end_date": claim_end,
            "is_predicted": False,
            "applied_offset_days": 0,
        }
    banner_entry = banner_timeline_emap.get(story_event.banner_timeline_id)
    if banner_entry is not None and banner_entry["start_date"] is None:
        banner_entry = None
    if own_entry is not None and own_entry["start_date"] is None:
        own_entry = None
    if date_source == EventKindDateSource.OWN:
        entry, from_banner = (own_entry, False) if own_entry is not None else (banner_entry, True)
    else:
        entry, from_banner = (banner_entry, True) if banner_entry is not None else (own_entry, False)
    if entry is None:
        return dict(_NO_EVENT_DATES)
    start = entry["start_date"]
    end = entry["end_date"]
    if kind == "main_story":
        end = None
    elif from_banner and kind != "story":
        # An own entry's end is already its start plus the JP run length.
        if story_event.jp_start_at is not None and story_event.jp_end_at is not None:
            end = start + (story_event.jp_end_at - story_event.jp_start_at)
    return {
        "start_date": start,
        "end_date": end,
        "claim_end_date": end + STORY_EVENT_CLAIM_DAYS if claims and end is not None else None,
        "is_predicted": entry["is_predicted"],
        "applied_offset_days": entry["applied_offset_days"],
    }


def build_story_event_date_map(story_events, banner_timeline_emap, own_emap=None, kinds=None):
    """Wraps story_event_dates over StoryEvent rows, resolving each via the
    shared BannerTimeline map (/calculator-data's). `own_emap` and `kinds` are
    the events' own dates and {slug: EventKind} (build_effective_date_maps with
    `events=`); without them every event resolves from its banner, as before."""
    own_emap = own_emap or {}
    kinds = kinds or {}
    return {
        story_event.id: story_event_dates(
            story_event, banner_timeline_emap, own_emap.get(story_event.id),
            event_date_source(story_event.kind, kinds),
        )
        for story_event in story_events
    }


def resolve_event_dates(events):
    """Every event's dates in one call: {event.id: entry}, each entry what
    `story_event_dates` returns. Reads the kinds, the three calendars, the
    constants and, when a kind has its own anchor, that kind's confirmed
    events: six queries at most, whatever the number of events."""
    events = list(events)
    kinds = {kind.slug: kind for kind in EventKind.objects.all()}
    maps = build_effective_date_maps(events=events, event_kinds=kinds)
    return build_story_event_date_map(events, maps[BannerTimeline], maps[StoryEvent], kinds)


# A Legend Race event's races follow a fixed step, whatever the dates: race 1
# opens with the event, each later race three days on at the daily reset, and
# each closes a second before the next would open. All 132 races of the Carat
# Data Sheet fit it, the 44 Global has run included.
LEGEND_RACE_DAYS = 3
DAILY_RESET = timedelta(hours=15)


def legend_race_dates(event_start, count):
    """The (start, end) of each of a Legend Race event's `count` races, in
    order, from the event's resolved start. (None, None) each while the event
    has no date."""
    if event_start is None:
        return [(None, None)] * count
    first_day = event_start.replace(hour=0, minute=0, second=0, microsecond=0)
    races = []
    for index in range(count):
        day = first_day + timedelta(days=LEGEND_RACE_DAYS * index)
        start = event_start if index == 0 else day + DAILY_RESET
        end = day + timedelta(days=LEGEND_RACE_DAYS) + DAILY_RESET - timedelta(seconds=1)
        races.append((start, end))
    return races


def scenario_effective_dates(scenario, banner_timeline_emap):
    """
    Resolve a Scenario's START from its launch banner, by following its
    banner_timeline FK into an already-built BannerTimeline effective-date map.
    No prediction of its own.

    There is NO end date and there must not be one. A scenario is released and
    then stays available permanently — a newer scenario doesn't retire an older
    one — so borrowing the launch banner's end would invent an expiry the
    scenario does not have. See the Scenario model docstring.

    end_date stays in the returned dict as a permanent None so this entry has
    the same shape as every other effective-date entry: _ResolvedDateMixin._entry
    and effective_sort_key both index these blindly. It is simply never emitted
    on the wire — see StartInstantDateMixin.

    is_predicted and applied_offset_days propagate from the banner's own entry,
    which is how a scenario picks up a schedule offset for free: the banner's
    dates are already shifted by the time this reads them.

    An unlinked scenario (or one whose banner has no resolved start) resolves to
    a null start and sorts last.
    """
    entry = banner_timeline_emap.get(scenario.banner_timeline_id)
    if entry is None or entry["start_date"] is None:
        return {"start_date": None, "end_date": None, "is_predicted": False,
                "applied_offset_days": 0}
    return {
        "start_date": entry["start_date"],
        "end_date": None,
        "is_predicted": entry["is_predicted"],
        "applied_offset_days": entry["applied_offset_days"],
    }


def build_scenario_date_map(scenarios, banner_timeline_emap):
    """Wraps scenario_effective_dates over a queryset/iterable of Scenario rows,
    resolving each via the shared BannerTimeline map."""
    return {
        scenario.id: scenario_effective_dates(scenario, banner_timeline_emap)
        for scenario in scenarios
    }


def daily_legend_race_effective_dates(release, banner_timeline_emap):
    """
    Resolve a DailyLegendRaceRelease's START: its banner's resolved start plus
    the release's own signed `offset_days`.

    The same start-only shape as scenario_effective_dates, with one addition.
    A batch of daily legend races often lands a day or three after the banner
    it arrives with, and `offset_days` is the editor's record of that. It is a
    per-release nudge, NOT a schedule offset: it moves this release and nothing
    after it, so it is added here, after apply_schedule_offsets has run, and is
    not counted in `applied_offset_days`. That field keeps meaning what it means
    everywhere else (cascading schedule offset baked into the banner's date).

    No end date, ever: once a batch joins the daily races it stays. See
    scenario_effective_dates for why the key is kept as a permanent None.

    An unlinked release (or one whose banner has no resolved start) resolves to
    a null start. The client drops it, which is how an editor enters a future
    batch before the timeline has a banner to link it to.
    """
    entry = banner_timeline_emap.get(release.banner_timeline_id)
    if entry is None or entry["start_date"] is None:
        return {"start_date": None, "end_date": None, "is_predicted": False,
                "applied_offset_days": 0}
    return {
        "start_date": entry["start_date"] + timedelta(days=release.offset_days),
        "end_date": None,
        "is_predicted": entry["is_predicted"],
        "applied_offset_days": entry["applied_offset_days"],
    }


def build_daily_legend_race_date_map(releases, banner_timeline_emap):
    """Wraps daily_legend_race_effective_dates over a queryset/iterable of
    DailyLegendRaceRelease rows, resolving each via the shared BannerTimeline
    map."""
    return {
        release.id: daily_legend_race_effective_dates(release, banner_timeline_emap)
        for release in releases
    }


#: The part number carrying an anniversary's headline banner. Every anniversary
#: opens with a Part 1 lead-up campaign — "the anniversary is coming, here are
#: some rewards" — and the anniversary proper starts one part later, on JP 02-24
#: or 08-24, the game's own launch date. True of all ten anniversaries in
#: seed_anniversary_campaigns.CAMPAIGNS, and corroborated by the source sheet's
#: "Anniversary" column, which marks exactly that one banner per campaign.
MAIN_ANNIVERSARY_PART = 2


def _opening_part(parts):
    """The earliest-starting resolved part — when the campaign first opens."""
    return min(parts, key=lambda part: part[1]["start_date"])[1]


def _main_part(anniversary_event, parts):
    """The resolved part that IS the event, given [(part_number, entry)].

    `start_date` says when a campaign opens; this says when the thing it is named
    after actually happens. For an anniversary those differ by roughly ten days,
    because Part 1 is a run-up of login rewards rather than the anniversary
    itself. Calendar landmarks (the planner's section bands, the timeline's
    campaign card) and the instant a purchase's paid carats are credited all
    belong at the event, not at the run-up.

    Selected on part_number, never on date order: the 5th Anniversary's Part 4
    opens BEFORE its Part 3 — concurrent banners, which is how the sheet records
    them — so "the second part by date" would not be Part 2.

    Falling back to the opening covers two real shapes. The 0.5th Anniversary has
    no Part 2 in the timeline data at all (that banner has no BannerTimeline row,
    so only its Part 3 link resolves), and a campaign an editor has linked only a
    Part 1 to has no later part to point at. Both are better served by the
    opening date than by no date.

    Only `anniversary` campaigns have a run-up. A New Year campaign's Part 1 IS
    the New Year banner (New Years 2025 = Katsuragi Ace + Mr. C.B.), and the
    `campaign` catch-all is a single-part promotion, so for both the main part is
    the opening one and this returns exactly what it always did.
    """
    if anniversary_event.event_type == "anniversary":
        main = [part for part in parts if part[0] >= MAIN_ANNIVERSARY_PART]
        if main:
            return min(main, key=lambda part: part[0])[1]
    return _opening_part(parts)


def anniversary_event_effective_dates(anniversary_event, banner_timeline_emap):
    """
    Resolve an AnniversaryEvent's date range by spanning every BannerTimeline
    "Part" it is linked to — start = the earliest resolved part start, end = the
    latest resolved part end. It does no
    prediction of its own; it reads an already-built BannerTimeline map, which is
    what keeps campaigns on the one shared calendar and gives them schedule
    offsets for free.

    `main_start_date` is a THIRD date alongside those two: the start of the part
    that is the event itself rather than its run-up — see _main_part. It always
    falls inside [start_date, end_date] and is never null when start_date isn't,
    so a consumer can prefer it unconditionally.

    is_predicted is True if ANY contributing part is predicted: the range is only
    as certain as its least certain edge, so a campaign whose Part 1 is confirmed
    but whose Part 4 is still predicted must show as predicted.

    A campaign with no links (or whose links have no resolved dates) resolves to
    all-null dates and sorts last. Callers
    must not assume a campaign is dated.
    """
    parts, ends = [], []
    for link in anniversary_event.banner_links.all():
        entry = banner_timeline_emap.get(link.banner_timeline_id)
        if entry is None or entry["start_date"] is None:
            continue
        parts.append((link.part_number, entry))
        if entry["end_date"] is not None:
            ends.append(entry["end_date"])

    if not parts:
        return {"start_date": None, "main_start_date": None, "end_date": None,
                "is_predicted": False, "applied_offset_days": 0, "part_starts": {}}

    main = _main_part(anniversary_event, parts)
    return {
        "start_date": _opening_part(parts)["start_date"],
        "main_start_date": main["start_date"],
        "end_date": max(ends) if ends else None,
        "is_predicted": any(entry["is_predicted"] for _, entry in parts),
        # The offset that moved the MAIN part, which is the instant purchases are
        # credited at. It tracks main_start_date rather than start_date for that
        # reason; reporting max() across the parts would describe some other
        # part's shift, not the one the projection actually uses.
        "applied_offset_days": main["applied_offset_days"],
        # {part_number: start}, so a product that opens with a later part
        # (AnniversaryEventProduct.opens_with_part) can be dated without a
        # second pass over the links.
        "part_starts": {number: entry["start_date"] for number, entry in parts},
    }


def build_anniversary_event_date_map(anniversary_events, banner_timeline_emap):
    """Wraps anniversary_event_effective_dates over a queryset/iterable of
    AnniversaryEvent rows, resolving each via the shared BannerTimeline map."""
    return {
        event.id: anniversary_event_effective_dates(event, banner_timeline_emap)
        for event in anniversary_events
    }
