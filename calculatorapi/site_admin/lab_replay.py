"""
The Lab's time machine (notes/data-lab-plan.md, PR 14): the snapshot and the
dates as they stood at the end of a past day, worked out by playing the change
trail backwards over today's data. Read-only: nothing here saves.

    GET /site-admin/lab/snapshot?as_of=2026-12-02
    GET /site-admin/lab/dates?as_of=2026-12-02
      -> the usual answer, with `as_of: 0` and a `replay` block

HOW A DAY IS REBUILT
--------------------
Today's snapshot is read as usual (lab.py). Then every trail row written at or
after the END of the asked day (00:00 UTC of the next) is undone, newest first:

    a change       its `before` values are put back
    an add         the record is taken out: it was not there yet
    a delete       the record is put back with what the row held
    inline rows    the same three, on the inline's own table

The dates are then worked out by the functions the live snapshot uses, with
that day's rows laid over the calendars (`build_effective_date_maps(overlay=)`).
Nothing here works a date out.

IT IS WHAT THE TRAIL KNOWS, NOT A BACKUP
----------------------------------------
Some writes leave no trail row, or one without values (checked in the code,
2026-12-03): each deploy's game import and art linkers, a data migration, a
fix run on the server, a list action in the Django admin, rows a delete's
cascade took with it. A delete's row holds the editable columns only. The
constants are tier B, so the trail holds no value of theirs and the dates use
today's prediction factor. So the answer says where it cannot vouch for itself
(`replay.gaps`), and finds what it can from evidence rather than from a list:

    mismatch       when a change is undone, the value held should be the one
                   that change set (`after`). If it is not, something wrote
                   the field without a trail row, at some point since. This is
                   Undo's own test (undo.py `moved`), read the other way.
    no_values      a list action since the day: it changed something, and its
                   row does not say what.
    partial        a deleted record put back without some of its columns.
    constants      the constants were changed since the day.
    import_columns the columns each deploy's import sets again (lab.py
                   IMPORT_OWNED): a past value of one is the import's, and
                   only as old as the last deploy.

ONLY WHAT THE CALLER MAY VIEW. The tables come from lab.snapshot, which asks
`access.can`; a trail row, or an inline entry, about any other table is
skipped. Tier B never enters (its trail rows are redacted anyway).

`as_of` IS 0 ON A REPLAYED ANSWER. It is not the live data, so it must never
pass for it: a dry run of anything staged from it would mark every record
changed since as stale. The server cannot tell an edit typed while looking at
the past from any other edit; the web refuses to stage on a past day.
"""

import datetime
import decimal

from django.apps import apps
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .. import free_card_event_import, predictions, story_event_import
from ..models import AdminChange, CalculationConstants, BannerTimeline, StoryEvent
from . import codec, engine, lab, registry, trail

# The most trail rows one replay undoes. Far above a season of editing; past
# it the day is refused rather than built.
REPLAY_CAP = 20_000
# The most records `replay.changed` and each gap list name; the totals are
# sent beside them.
LISTED = 500
UTC = datetime.timezone.utc


def earliest_day():
    """The first day that can be shown: the UTC day of the oldest trail row,
    as an ISO date, or None while the trail is empty. Read from the table, so
    it is right on any database."""
    first = AdminChange.objects.order_by("id").values_list("created_at", flat=True).first()
    return None if first is None else first.astimezone(UTC).date().isoformat()


def _cutoff(text):
    """(the day, the instant it ended) for `?as_of=`, or the refusal."""
    try:
        day = datetime.date.fromisoformat(str(text))
    except ValueError as exc:
        raise engine.EngineError(400, "Give the day as YYYY-MM-DD.") from exc
    end = datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time.min, tzinfo=UTC)
    if end > timezone.now():
        raise engine.EngineError(400, "That day is not over yet. Today's data is the Lab as it is.")
    earliest = earliest_day()
    if earliest is None:
        raise engine.EngineError(400, "No change has been recorded yet, so no past day can be shown.")
    if day.isoformat() < earliest:
        raise engine.EngineError(
            400, f"The history starts on {earliest}. No earlier day can be shown.", earliest_day=earliest)
    return day, end


def _same(kind, held, expected):  # pylint: disable=too-many-return-statements
    """Whether two values of one column are the same value. The trail and the
    snapshot write a value the same way but for a decimal's trailing zeros
    and a list's order, so those are compared as what they are."""
    if held == expected:
        return True
    if held is None or expected is None:
        return False
    if kind == "datetime" and isinstance(held, str) and isinstance(expected, str):
        first, second = parse_datetime(held), parse_datetime(expected)
        return first is not None and first == second
    if kind == "number":
        try:
            return decimal.Decimal(str(held)) == decimal.Decimal(str(expected))
        except decimal.InvalidOperation:
            return False
    if kind == "many" and isinstance(held, list) and isinstance(expected, list):
        return sorted(held, key=str) == sorted(expected, key=str)
    return False


def _wire(kind, value):
    """A trail value as the snapshot writes that column."""
    if kind == "datetime" and isinstance(value, str):
        parsed = parse_datetime(value)
        return value if parsed is None else codec.plain(parsed)
    if kind == "many" and isinstance(value, list):
        return sorted(value, key=str)
    return value


def _row_id(text):
    """A trail row's record id as the snapshot holds it."""
    try:
        return int(text)
    except (TypeError, ValueError):
        return text


class _Report:
    """What the replay could not vouch for, and what it moved."""

    def __init__(self):
        self.undone = 0
        self.constants = False
        self._mismatch = {}
        self._no_values = []
        self._partial = {}

    def mismatch(self, resource, row_id, label, field):
        self._mismatch.setdefault((resource, row_id, field), {
            "resource": resource, "id": row_id, "label": label, "field": field})

    def no_values(self, resource, row_id, change):
        self._no_values.append({
            "resource": resource, "id": row_id, "label": change.object_label,
            "action": change.action, "at": codec.plain(change.created_at)})

    def partial(self, resource, row_id, label, missing):
        self._partial[(resource, row_id)] = {
            "resource": resource, "id": row_id, "label": label, "missing": missing}

    def gaps(self, tables):
        mismatch, partial = list(self._mismatch.values()), list(self._partial.values())
        owned = {
            registry.resource_name(model): list(columns)
            for model, columns in lab.IMPORT_OWNED.items() if model in tables
        }
        if StoryEvent in tables:
            owned[registry.resource_name(StoryEvent)] = sorted(
                {*story_event_import.GAME_COLUMNS, *free_card_event_import.GAME_COLUMNS})
        return {
            "mismatch": mismatch[:LISTED], "mismatch_total": len(mismatch),
            "no_values": self._no_values[:LISTED], "no_values_total": len(self._no_values),
            "partial": partial[:LISTED], "partial_total": len(partial),
            "constants": self.constants,
            "import_columns": owned,
        }


class _Table:  # pylint: disable=too-many-instance-attributes
    """One snapshot table while it is played backwards."""

    def __init__(self, model, table):
        self.model = model
        self.table = table
        self.resource = table["resource"]
        self.kinds = {field["name"]: field["type"] for field in table["fields"]}
        self.rows = {row["id"]: row for row in table["rows"]}
        # {id: the fields put back} for records that are there on both days.
        self.touched = {}
        # {id: today's name} for records added since: not there on the day.
        self.added = {}
        # Ids of records removed since: there on the day, gone today.
        self.restored = set()

    def set_back(self, row_id, label, before, after, report):  # pylint: disable=too-many-arguments,too-many-positional-arguments
        """Undo a change: put `before` back, and say so when a field does not
        hold what that change left in it."""
        row = self.rows.get(row_id)
        if row is None:
            # A trail row about a record that is not there, with no delete
            # row between: it went without one (a cascade, a fix on the server).
            report.mismatch(self.resource, row_id, label, None)
            return
        for name, old in before.items():
            kind = self.kinds.get(name)
            if kind is None:
                continue
            if name in after and not _same(kind, row.get(name), after[name]):
                report.mismatch(self.resource, row_id, row["label"], name)
            # A record is called by `str()` of it today. Where that IS the
            # column being put back (a name), the day's name is known too;
            # any other label stays today's.
            if isinstance(old, str) and old and row["label"] == row.get(name):
                row["label"] = old
            row[name] = _wire(kind, old)
            self.touched.setdefault(row_id, set()).add(name)

    def take_out(self, row_id):
        """Undo an add: the record was not there yet."""
        row = self.rows.pop(row_id, None)
        self.touched.pop(row_id, None)
        if row_id in self.restored:
            # Added and removed again since the day: on neither side.
            self.restored.discard(row_id)
        elif row is not None:
            self.added[row_id] = row["label"]

    def put_back(self, row_id, label, before, report):
        """Undo a delete: the record as its trail row held it. The row holds
        the editable columns only, so the rest come back empty and are named."""
        row = {"id": row_id, "label": label, "picture": None}
        missing = []
        for name, kind in self.kinds.items():
            if name in before:
                row[name] = _wire(kind, before[name])
            else:
                row[name] = [] if kind == "many" else None
                missing.append(name)
        if missing:
            report.partial(self.resource, row_id, label, missing)
        self.rows[row_id] = row
        self.restored.add(row_id)
        self.touched.pop(row_id, None)

    def changed(self):
        """What differs between the day and now, one entry per record."""
        out = [
            {"resource": self.resource, "id": row_id, "label": self.rows[row_id]["label"], "op": "changed",
             "fields": sorted(fields)}
            for row_id, fields in self.touched.items() if row_id in self.rows
        ]
        out += [{"resource": self.resource, "id": row_id, "label": label, "op": "added", "fields": []}
                for row_id, label in self.added.items()]
        out += [{"resource": self.resource, "id": row_id, "label": self.rows[row_id]["label"], "op": "removed",
                 "fields": []} for row_id in self.restored if row_id in self.rows]
        return out


def _undo(target, change, report):
    """Undo one trail row on its own record's table."""
    row_id = _row_id(change.object_id)
    if change.action == trail.ADD:
        target.take_out(row_id)
    elif change.action == trail.DELETE:
        target.put_back(row_id, change.object_label, change.before or {}, report)
    elif not change.before and not change.after:
        if not change.rows:
            # A list action: it wrote something and did not say what.
            report.no_values(target.resource, row_id, change)
    else:
        target.set_back(row_id, change.object_label, change.before or {}, change.after or {}, report)


def _undo_inline(tables, entry, report):
    """Undo one inline row of a save, on the inline's own table when the
    caller may view it."""
    try:
        model = apps.get_model(entry.get("model", ""))
    except (LookupError, ValueError):
        return
    target = tables.get(model)
    if target is None:
        return
    row_id = _row_id(entry.get("id"))
    if entry.get("op") == trail.ADD:
        target.take_out(row_id)
    elif entry.get("op") == trail.DELETE:
        target.put_back(row_id, entry.get("label", ""), entry.get("before") or {}, report)
    else:
        target.set_back(row_id, entry.get("label", ""), entry.get("before") or {}, entry.get("after") or {}, report)


def _date_row(model, row):
    """A replayed row as the prediction reads one: its name and date columns,
    as Python values (lab_changes._date_row's shape)."""
    out = {"name": row.get("name")}
    for key in predictions.date_fields(model):
        if key == "id":
            continue
        field = model._meta.get_field(key)  # pylint: disable=protected-access
        value = row.get(field.name)
        out[key] = value if value is None or field.is_relation else field.to_python(value)
    return out


def _overlay(tables):
    """The day's rows laid over the three calendars, for the date functions."""
    overlay = {}
    for model in lab.DATED:
        target = tables.get(model)
        if target is None:
            continue
        slot = {
            "change": {row_id: _date_row(model, target.rows[row_id])
                       for row_id in target.touched if row_id in target.rows},
            "add": [{"id": row_id, **_date_row(model, target.rows[row_id])}
                    for row_id in target.restored if row_id in target.rows],
            "remove": set(target.added),
        }
        if any(slot.values()):
            overlay[model] = slot
    return overlay


class _Replay:  # pylint: disable=too-few-public-methods,too-many-instance-attributes
    """Today's tables played back to the end of a day."""

    def __init__(self, request, names, text):
        self.day, self.until = _cutoff(text)
        changes = AdminChange.objects.filter(created_at__gte=self.until)
        if changes.count() > REPLAY_CAP:
            raise engine.EngineError(400, "Too much has changed since that day to rebuild it. Pick a later day.")
        self.viewable = {registry.resource_name(model): model for model in lab.models_for(request)}
        # The calendars are always read: an event's dates hang off them, and
        # the dates must be that day's whatever tables were asked for.
        dated = [registry.resource_name(model) for model in lab.DATED if model in self.viewable.values()]
        read = None if names is None else list(dict.fromkeys([*names, *dated]))
        answer = lab.snapshot(request, read)
        self.tables = {
            self.viewable[table["resource"]]: _Table(self.viewable[table["resource"]], table)
            for table in answer["tables"]
        }
        # What the caller asked for: the calendars read for the dates' sake
        # are not sent unless they were.
        asked = {table["resource"] for table in answer["tables"]} if names is None else set(names)
        self.sent = [model for model, target in self.tables.items() if target.resource in asked]
        self.report = _Report()
        for change in changes.select_related("content_type").order_by("-id").iterator():
            self.report.undone += 1
            model = change.content_type.model_class() if change.content_type else None
            if model is CalculationConstants:
                self.report.constants = True
                continue
            target = self.tables.get(model)
            if target is not None:
                _undo(target, change, self.report)
            for entry in change.rows or ():
                _undo_inline(self.tables, entry, self.report)
        self.overlay = _overlay(self.tables)

    def block(self, models):
        """The `replay` part of an answer about these tables."""
        changed = [entry for model in models for entry in self.tables[model].changed()]
        return {
            "day": self.day.isoformat(),
            "until": codec.plain(self.until),
            "undone": self.report.undone,
            "changed": changed[:LISTED],
            "changed_total": len(changed),
            "gaps": self.report.gaps(models),
        }


def _events(request, target):
    """The day's events as the date functions read them: today's records with
    that day's columns set on them (never saved), in the day's order."""
    held = {event.pk: event for event in lab._objects(request, StoryEvent)}  # pylint: disable=protected-access
    fields = [field for field in StoryEvent._meta.concrete_fields if not field.primary_key]  # pylint: disable=protected-access
    events = []
    for row_id, row in target.rows.items():
        event = held.get(row_id) or StoryEvent(pk=row_id)
        if row_id in target.touched or row_id in target.restored:
            for field in fields:
                value = row.get(field.name)
                setattr(event, field.attname,
                        value if value is None or field.is_relation else field.to_python(value))
        events.append(event)
    return events


def snapshot(request, names, text):
    """The answer of GET /site-admin/lab/snapshot?as_of=<day>: lab.snapshot's
    shape for the end of that day, with `as_of: 0` and the `replay` block."""
    replay = _Replay(request, names, text)
    objects = {model: [] for model in lab.DATED if model in replay.tables}
    if StoryEvent in replay.sent:
        objects[StoryEvent] = _events(request, replay.tables[StoryEvent])
    entries = lab._date_entries(objects, replay.overlay)  # pylint: disable=protected-access
    tables = []
    for model in replay.sent:
        target = replay.tables[model]
        table = target.table
        table["rows"] = list(target.rows.values())
        table["count"] = len(table["rows"])
        if table["computed"]:
            dated = entries.get(model, {})
            for row in table["rows"]:
                row["computed"] = lab._computed(dated.get(row["id"]), model is BannerTimeline)  # pylint: disable=protected-access
        tables.append(table)
    sent = {target["resource"] for target in tables}
    return {
        "as_of": 0,
        "tables": tables,
        "left_out": [name for name in replay.viewable if name not in sent],
        "replay": replay.block(replay.sent),
    }


def dates(request, text):
    """The answer of GET /site-admin/lab/dates?as_of=<day>: lab.dates' shape,
    worked out from that day's rows."""
    replay = _Replay(request, [], text)
    answer, _ = lab.dated(request, replay.overlay)
    return {**answer, "as_of": 0, "replay": replay.block(list(replay.tables))}
