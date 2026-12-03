"""
The schedule-offset pass: the second layer of date prediction, on top of the
JP-based anchor math in predictions.py, and the daily-reset snap both share.

Split out of predictions.py when relative offsets arrived
(notes/relative-offsets-plan.md). Everything here is DB-free: it reads and
rewrites effective-date map entries that predictions.compute_effective_dates
built. predictions.py re-exports `snap_to_reset`, `apply_schedule_offsets` and
the reset constants, so callers keep importing them from there.
"""

from datetime import timedelta


# The global server's daily reset, UTC. Every confirmed window runs
# 22:00:00 -> 21:59:59, so a predicted one is made to as well.
RESET_START_OF_DAY = timedelta(hours=22)
RESET_END_OF_DAY = timedelta(hours=21, minutes=59, seconds=59)


def snap_to_reset(instant, *, end=False, hour=None):
    """Move a predicted instant onto the daily reset of the UTC calendar day
    it falls on: 22:00:00 for a start, 21:59:59 for an end.

    The rule is the source sheet's (take the date, add a fixed time), chosen
    over rounding to the nearest reset so the two schedules agree row for row.
    The rule is applied to each end of a window independently; because JP
    windows are themselves reset-aligned, the predicted window keeps the JP
    run length in game days.

    `hour` moves a START to another hour of that day: some login gifts open
    at 15:00:00 (StoryEvent.start_hour). An end is always 21:59:59.
    """
    day = instant.replace(hour=0, minute=0, second=0, microsecond=0)
    if end:
        return day + RESET_END_OF_DAY
    return day + (RESET_START_OF_DAY if hour is None else timedelta(hours=hour))


def apply_schedule_offsets(emaps, steps=None):
    """
    Apply cumulative schedule offsets to already-resolved date maps, in place.

    `steps` (the Lab's "why this date", notes/data-lab-plan.md PR 2) is a list
    of dicts, one per map and in the maps' order, that this pass WRITES ITS
    WORKING into: for each predicted row, the offset points that reached it
    and, for a rule, the two instants its number was worked out from
    (`_Working`). Left out, nothing is recorded and nothing is paid for. Given
    or not, the maps come out the same to the second: the working is read off
    the values the pass computes anyway, never computed a second time.

    `emaps` is an iterable of {id: entry} maps (one per content type) that
    together form ONE shared calendar — unlike anchors, which are strictly
    per-model. A row's applied offset is the sum of `offset_days` from every
    offset-carrying row whose base start_date is at or before this row's,
    wherever that row lives. So an offset set on a banner also pushes every
    later Champions Meeting and League of Heroes event.

    "At or before" is measured in DAYS, not instants. Every predicted banner,
    CM and LoH starts at 22:00:00, so for them the two are the same thing. An
    event can open at 15:00:00 (a login gift), seven hours before the banner
    that slips on the same day, and it is delayed with that banner all the
    same: the source sheet sums the offsets "up to that date".

    Only PREDICTED rows take part, as either source or target:
    - a confirmed date is a fact from the game, so it is never shifted;
    - and because a confirmed row stops *contributing* too, an offset goes
      inert by itself once its row is confirmed. That second half is the
      important one: a newly confirmed row becomes the anchor, so its real
      date already carries the slip, and a still-live offset would count it
      twice. Nothing has to be cleaned up by hand.

    An offset is also skipped when it lands at or before the TARGET's own
    anchor (`entry["anchor_start"]`, stamped by compute_effective_dates). A
    prediction is measured forward from that anchor's confirmed global date, so
    every slip up to that date is already inside the number this pass is
    shifting; adding it again double-counts. The "goes inert once confirmed"
    rule above only covers the case where the slip and the row that absorbed it
    are the same row — it cannot see a *different* model's anchor sitting after
    the offset. That is exactly the League of Heroes shape: its anchor is the
    single row carrying a global date, and because that date was filled in from
    the already-slip-corrected calendar rather than confirmed by the game, every
    later LoH row inherited the accumulated offset and then had it applied a
    second time (~7 days late across the board, against the source spreadsheet).

    Note the per-model catch: when a banner confirms, its offset also stops
    reaching later Champions Meeting / League of Heroes rows, whose own anchors
    have not moved — so those can snap back. Set an offset on the CM/LoH row
    itself if that matters.

    Every entry gains `applied_offset_days`; it stays 0 for confirmed rows,
    unresolved (null-date) rows, and predicted rows with nothing before them.

    HOW IT RUNS: a walk, then a sum. The offset points are walked in date
    order, each one's number settled before the next (`_walk_offsets`), and
    then each predicted row takes the sum of the points that reach it
    (`_reaches`), added to its RAW instants and snapped to the reset once, last
    (`_shift`). Every comparison is made on the snapped BASE dates, so which
    point reaches which row is exactly what it was when the offsets were whole
    days added to snapped dates.

    RELATIVE OFFSETS (notes/relative-offsets-plan.md). A banner's `rule` says
    "this banner's end (or start) lands N days after that banner's end (or
    start)". Its offset is worked out during the walk, from where the two
    banners stand once every earlier point has moved them, so it is exactly the
    number that makes the rule true: usually a fraction of a day, added to the
    raw instants like any offset and cascading to every later row. Each rule
    entry gets `rule_offset_days` (that number, or None when the rule can't
    apply) and `rule_met` (whether the final dates obey it).
    """
    emaps = list(emaps)
    # Each target with the map it lives in: a rule's reference is a banner, so
    # it is looked up in its own banner's map.
    targets = [
        (emap, entry)
        for emap in emaps
        for entry in emap.values()
        if entry["is_predicted"] and entry["start_date"] is not None
    ]
    working = None if steps is None else _Working(emaps, steps)
    points = _walk_offsets(targets, working)
    if not points:
        return

    # Totals first, shifts after: every `_reaches` test reads a BASE
    # start_date, which `_shift` overwrites.
    totals = [(entry, _moved_by(points, entry)) for _, entry in targets]
    if working is not None:
        for _, entry in targets:
            working.reached(entry, points)
    for entry, total in totals:
        if total:
            _shift(entry, total)
    for emap, entry in targets:
        if entry.get("rule") is not None:
            entry["rule_met"] = _rule_met(entry, emap)


def _moved_by(points, entry):
    """The sum of the walked points that reach `entry`, as a timedelta."""
    return sum((days for start, days in points if _reaches(start, entry)), timedelta())


def _point_now(entry, point, walked):
    """Where `entry`'s start or end (`point`) stands once the points walked so
    far have moved it: the raw instant for a predicted row (the snapped date
    for a hand-built one), the real date for a confirmed row, which nothing
    moves. None when that date is missing."""
    if entry["is_predicted"] and "raw_start" in entry:
        base = entry["raw_start"] if point == "start" else entry["raw_end"]
    else:
        base = entry["start_date"] if point == "start" else entry["end_date"]
    if base is None or not entry["is_predicted"]:
        return base
    return base + _moved_by(walked, entry)


def _rule_instants(entry, emap, walked):
    """The two instants a rule's offset is the difference of, as (target,
    own): where the reference's chosen date stands plus N days, and where this
    banner's chosen date stands, both after the points walked so far. None
    when the rule can't apply: the reference is gone or has no date, or it
    does not START on an earlier day than this banner. A rule must point
    backwards: a later reference would be moved by this banner's own offset
    (BannerTimeline.clean refuses it at save; this catches dates that drift
    afterwards)."""
    rule = entry["rule"]
    reference = emap.get(rule["reference_id"])
    if reference is None or reference["start_date"] is None:
        return None
    if reference["start_date"].date() >= entry["start_date"].date():
        return None
    target = _point_now(reference, rule["reference_point"], walked)
    own = _point_now(entry, rule["own_point"], walked)
    if target is None or own is None:
        return None
    return target + timedelta(days=rule["days"]), own


def _rule_offset(instants):
    """A rule's offset from `_rule_instants`' answer: target - own, a
    timedelta, or None when the rule can't apply."""
    if instants is None:
        return None
    target, own = instants
    return target - own


def _rule_met(entry, emap):
    """Whether a rule holds on the FINAL dates: this banner's chosen date falls
    on the reference's chosen day + N. False for a rule that could not apply,
    and for two rules on one day that each moved the other."""
    rule = entry["rule"]
    if entry["rule_offset_days"] is None:
        return False
    reference = emap[rule["reference_id"]]
    own = entry["start_date"] if rule["own_point"] == "start" else entry["end_date"]
    target = reference["start_date"] if rule["reference_point"] == "start" else reference["end_date"]
    return own.date() == (target + timedelta(days=rule["days"])).date()


def _in_days(delta):
    """A timedelta as days for the wire: a whole number stays an int, anything
    else is rounded to two places (5.04)."""
    days = round(delta / timedelta(days=1), 2)
    return int(days) if days == int(days) else days


def _reaches(point_start, entry):
    """Whether an offset point at `point_start` (its row's snapped base start)
    moves `entry`, a predicted row, judged on that row's base start.

    <= so a row's own offset applies to itself, not only to the rows behind it:
    a slip starting here delays this row too. Compared in DAYS (see
    apply_schedule_offsets). The anchor clause drops anything already baked
    into the anchor this row was predicted from. `.get`, not `[...]`: hand-built
    maps (tests, and any caller not going through compute_effective_dates)
    simply get no anchor filtering, which is the behaviour they had before.
    """
    anchor_start = entry.get("anchor_start")
    return point_start.date() <= entry["start_date"].date() and (
        anchor_start is None or point_start > anchor_start
    )


class _Working:
    """The offset pass's working, written into the caller's `steps` (one dict
    per map, {row id: {...}}), for the Lab's "why this date".

    A row's entry gains:
      "offsets"  the points that reached it, in the order they were walked:
                 [{"map": index of the source row's map, "id": its row id,
                   "shift": timedelta, "rule": bool}]. A plain number of 0 is
                 never a point; a rule that works out to 0 still is.
      "rule"     for a row with a rule: {"target": the reference's chosen
                 instant plus N days, "own": this row's chosen instant, both
                 as they stood when the rule was walked, "shift": target - own}
                 or {"target": None, ...} for a rule that can't apply.

    Everything here is a value the pass has already computed; this class only
    files it under the right row."""

    def __init__(self, emaps, steps):
        self._steps = steps
        # Entries are found again by identity: the pass is model-blind and an
        # entry does not know its own id.
        self._where = {
            id(entry): (index, row_id)
            for index, emap in enumerate(emaps)
            for row_id, entry in emap.items()
        }
        # One per walked point, in the points' order.
        self._sources = []

    def _row(self, entry):
        index, row_id = self._where[id(entry)]
        return self._steps[index].setdefault(row_id, {})

    def point(self, entry, shift, instants=None):
        """A point was walked: `entry`'s plain number, or its rule (then
        `instants` is `_rule_instants`' answer, None for one that can't apply)."""
        index, row_id = self._where[id(entry)]
        is_rule = entry.get("rule") is not None
        self._sources.append({"map": index, "id": row_id, "shift": shift, "rule": is_rule})
        if is_rule:
            target, own = instants if instants is not None else (None, None)
            self._row(entry)["rule"] = {
                "target": target, "own": own, "shift": None if instants is None else shift,
            }

    def reached(self, entry, points):
        """File the points that reach `entry` (the same `_reaches` the sum uses)."""
        self._row(entry)["offsets"] = [
            dict(source)
            for (start, _days), source in zip(points, self._sources)
            if _reaches(start, entry)
        ]


def _walk_offsets(targets, working=None):
    """The offset points, in date order, as [(base start, timedelta)].

    A point is a predicted row carrying an offset: a plain number of days, or
    a relative rule, whose number is worked out here (`_rule_offset`) from the
    points already walked. Walked by base start day, plain numbers before rules
    on the same day (a rule then sees that day's slips), and otherwise in the
    maps' order (the sort is stable). A rule that can't apply is a point of 0
    days, kept so its entry is still checked and flagged. A row with both a
    rule and a number uses the rule (the admin refuses both)."""
    candidates = sorted(
        (
            (emap, entry)
            for emap, entry in targets
            if entry.get("rule") is not None or entry["offset_days"]
        ),
        key=lambda pair: (pair[1]["start_date"].date(), pair[1].get("rule") is not None),
    )
    points = []
    for emap, entry in candidates:
        instants = None
        if entry.get("rule") is None:
            days = timedelta(days=entry["offset_days"])
        else:
            instants = _rule_instants(entry, emap, points)
            days = _rule_offset(instants)
            entry["rule_offset_days"] = None if days is None else _in_days(days)
            days = days or timedelta()
        points.append((entry["start_date"], days))
        if working is not None:
            working.point(entry, days, instants)
    return points


def _shift(entry, shift):
    """Move a predicted row by `shift` (a timedelta), in place, both ends alike
    (the run length is preserved).

    A row from compute_effective_dates carries its raw instants: the offset is
    added there and the result snapped to the reset, so offsets with a
    fraction stack before the date is rounded. A hand-built entry with no raw
    instants (tests, a caller's own map) is already snapped and is moved as it
    is."""
    entry["applied_offset_days"] = _in_days(shift)
    if "raw_start" in entry:
        entry["start_date"] = snap_to_reset(entry["raw_start"] + shift, hour=entry["start_hour"])
        if entry["raw_end"] is not None:
            entry["end_date"] = snap_to_reset(entry["raw_end"] + shift, end=True)
        return
    entry["start_date"] = entry["start_date"] + shift
    if entry["end_date"] is not None:
        entry["end_date"] = entry["end_date"] + shift
