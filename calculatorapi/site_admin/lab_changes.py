"""
The Lab's change sets (notes/data-lab-plan.md, Design 3 "Review is the one
door"): what an editor staged in the Lab (cells typed or pasted into the
Sheet, or worked out by a script in their own browser) is CHECKED here,
writing nothing, and then PUBLISHED here, through the engine.

    POST /site-admin/lab/dry-run   {writes, as_of?}
      -> {as_of, cap, writes: [...], dates, bot, warnings}
    POST /site-admin/lab/publish   {writes, note?}
      -> {batch, results}          engine.run_batch's answer

A write is the batch route's own shape (engine.run_batch):

    {"op": "create" | "update", "resource": name, "id": ..., "body": {"fields": {...}}}

THE GUARD, ONE FOR BOTH ROUTES (`guard`). The Lab changes and adds; it never
removes. So a set is refused whole when any write in it is not a create or an
update, names a table outside the Lab's snapshot (tier A, viewable: the test
`lab.models_for` applies, so tier B is closed here whatever unlock the caller
holds), removes an inline row, or when the set is over `CAP`. CLAUDE.md's
"into prod" exception for the Lab says "nothing is removed"; this function is what
makes that sentence true of the server and not only of the screen.

THE DRY RUN WRITES NOTHING, AND NEVER SAVES AND ROLLS BACK. A rolled-back save
still drops the public payload, the skills, the PvP catalogue and the course
caches (site_admin/impact.py says why). Each write goes through the engine's
own `_Save` up to and including `validate()`: the page's form and formsets,
bound to the record with the edit laid over it, `is_valid()` run, the record
built in memory. `persist()` is never called. A form's refusal is collected
with its index, and the rest of the set is still checked.

WHAT MOVES comes from each VALIDATED form's record (what the form's own
`clean()` made of the edit, never the raw input), laid over the three
calendars' rows, and resolved by the one function that dates the site
(`lab.dated`, which is `GET /site-admin/lab/dates`'s). So the answer carries
the whole calendar as it would be, in that route's row shape, and the Lab's
checks run on it unchanged. A write whose form failed moves nothing.

VERSIONS. A snapshot row has no `version`, and the engine refuses an update
without the current one. So the dry run answers each update's current
`version`, and Publish sends it: a record changed between the two is refused
by the engine as it always is. `stale` says a record changed since the
snapshot the edit was made on (`as_of`), so Review can show it before then.

A `{"$ref": n}` (a record the same set adds) cannot be resolved while nothing
is created: such a write is marked `deferred` and is checked at Publish,
inside the transaction.
"""

from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from .. import predictions
from ..models import AdminChange
from . import access, engine, impact, lab, registry

# The most records one set may hold. Measured on 2026-12-03 against a copy of
# the content (local SQLite, one process, banner windows with one date move):
#
#     records   dry run   publish
#        25      1.3 s     1.7 s
#       100      3.8 s     6.6 s
#       133      4.9 s     9.3 s
#
# so about 37 ms a record to check and 70 ms to save, and it grows in a
# straight line. Production is ONE gunicorn process with four threads
# (gunicorn.conf.py) on a database a network hop away, so each of a save's
# queries costs more there, and a publish holds one of the four threads and
# one transaction for its whole length. 100 keeps that to a few seconds; a
# bigger set is published in parts, each with its own Undo.
CAP = 100

# The daily peak (15:00 UTC, the banner reset's traffic): a publish drops the
# public payload, which every visitor then rebuilds.
PEAK_HOURS = (14, 15)

_WRITE_OPS = {"create": access.ADD, "update": access.CHANGE}
REFUSED_OP = "The Lab changes and adds records. It never removes one or runs an action."
REFUSED_TABLE = "Not a table the Lab can change."
REFUSED_ROWS = "The Lab never removes a row."


def _has_ref(value):
    if isinstance(value, dict):
        return set(value) == {"$ref"} or any(_has_ref(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_ref(item) for item in value)
    return False


def _refusal(write, allowed):  # pylint: disable=too-many-return-statements
    """Why one write is not the Lab's to make, or None."""
    if not isinstance(write, dict):
        return "Not a write."
    if write.get("op") not in _WRITE_OPS:
        return REFUSED_OP
    if write.get("resource") not in allowed:
        return REFUSED_TABLE
    body = write.get("body")
    if body is None:
        return None
    if not isinstance(body, dict):
        return "Not a write."
    inlines = body.get("inlines") or {}
    if not isinstance(inlines, dict):
        return "Not a write."
    if body.get("confirm_removals") is not None:
        return REFUSED_ROWS
    if any(isinstance(rows, dict) and rows.get("delete") for rows in inlines.values()):
        return REFUSED_ROWS
    return None


def guard(request, writes):
    """Refuse the whole set unless every write is the Lab's to make."""
    if not isinstance(writes, list) or not writes:
        raise engine.EngineError(400, "Send a list of writes.")
    if len(writes) > CAP:
        raise engine.EngineError(
            400, f"A change set holds {CAP} records at most. Publish this one in parts.", code="cap", cap=CAP)
    allowed = {registry.resource_name(model) for model in lab.models_for(request)}
    errors = [
        {"path": f"writes.{index}", "message": message}
        for index, write in enumerate(writes)
        if (message := _refusal(write, allowed)) is not None
    ]
    if errors:
        raise engine.EngineError(400, "The Lab can't make every change in this set.", errors)


def _date_row(model, record):
    """A validated record's date columns, as the prediction reads a row."""
    return {
        "name": record.name,
        **{name: getattr(record, name) for name in predictions.date_fields(model) if name != "id"},
    }


def _owned_by_import(model, record, fields):
    """The edited columns the next deploy's import puts back (lab.IMPORT_OWNED)."""
    owned = lab.import_owned(model, record)
    if owned is None:
        return []
    return sorted(set(fields) & set(owned))


def _check(request, index, write):
    """One write, validated as a save would validate it and not saved.
    Returns (the answer's entry, the validated record or None)."""
    op, name = write["op"], write["resource"]
    body = write.get("body") or {}
    fields = body.get("fields") or {}
    entry = {
        "index": index, "op": op, "resource": name, "id": write.get("id") if op == "update" else None,
        "label": "", "ok": False, "deferred": False, "version": None, "stale": False,
        "errors": [], "changes": [], "import_owned": [],
    }
    try:
        model = engine.resource(request, name, _WRITE_OPS[op])
        obj = engine.get_object(request, model, write.get("id")) if op == "update" else None
        current = {}
        if obj is not None:
            # Before the form touches the record: what it holds now.
            read = engine.read(request, model, obj)
            entry["version"], entry["label"], current = read["version"], read["label"], read["values"]
        if _has_ref(write):
            entry["deferred"] = True
            return entry, None
        job = engine._Save(request, model, obj, body)  # pylint: disable=protected-access
        job.check(fresh=True)  # Allowed at all; the version is Publish's to check.
        job.build_form()
        job.build_formsets()
        job.note_originals()
        record = job.validate()
    except engine.EngineError as exc:
        entry["errors"] = exc.payload["errors"]
        return entry, None
    entry["ok"] = True
    entry["label"] = entry["label"] or str(record)
    entry["changes"] = [
        {"field": field, "before": current.get(field), "after": value}
        for field, value in fields.items()
        if obj is None or current.get(field) != value
    ]
    entry["import_owned"] = _owned_by_import(model, record, [change["field"] for change in entry["changes"]])
    return entry, (model, record)


def _mark_stale(entries, as_of):
    """Flag each update whose record has a trail row newer than the snapshot
    the edit was made on."""
    if not isinstance(as_of, int):
        return
    wanted = {}
    for entry in entries:
        if entry["op"] == "update" and entry["id"] is not None:
            wanted.setdefault(entry["resource"], []).append(entry)
    for name, group in wanted.items():
        model = registry.resource_model(name)
        if model is None:
            continue
        changed = set(AdminChange.objects.filter(
            id__gt=as_of, content_type=ContentType.objects.get_for_model(model),
            object_id__in=[str(entry["id"]) for entry in group],
        ).values_list("object_id", flat=True))
        for entry in group:
            entry["stale"] = str(entry["id"]) in changed


def _overlay(validated):
    """{model: {"change": {id: row}, "add": [row]}} for the dated tables in
    the set. A new row gets a placeholder id below zero, minus its place in
    the set, so the answer can name it."""
    overlay = {}
    for index, (model, record) in validated:
        if model not in lab.DATED:
            continue
        slot = overlay.setdefault(model, {"change": {}, "add": []})
        row = _date_row(model, record)
        if record.pk is None:
            slot["add"].append({"id": -(index + 1), **row})
        else:
            slot["change"][record.pk] = row
    return overlay


def _when(row):
    return {"start": row["starts"], "end": row["ends"], "predicted": row["predicted"]}


def _moves(before, after):
    """Every dated row whose worked-out dates differ between two `lab.dated`
    answers, a row the set adds included (its `before` is None)."""
    was = {(row["resource"], row["id"]): row for row in before["rows"]}
    moved = []
    for row in after["rows"]:
        old = was.get((row["resource"], row["id"]))
        if old is not None and _when(old) == _when(row):
            continue
        moved.append({
            "resource": row["resource"], "id": row["id"], "label": row["label"],
            "before": None if old is None else _when(old), "after": _when(row),
        })
    return moved


def _warnings(entries, now):
    warnings = []
    for entry in entries:
        if entry["stale"]:
            warnings.append({"kind": "stale", "index": entry["index"],
                             "message": "Someone changed this record after the Lab read it."})
        if entry["import_owned"]:
            warnings.append({"kind": "import", "index": entry["index"], "fields": entry["import_owned"],
                             "message": "The next deploy's import of the game files sets this again."})
    if now.hour in PEAK_HOURS:
        warnings.append({"kind": "peak", "index": None,
                         "message": "This is the busiest hour of the day (15:00 UTC). A publish makes every "
                                    "visitor's next page rebuild the site's data."})
    return warnings


def dry_run(request, writes, as_of=None):  # pylint: disable=too-many-locals
    """The answer of POST /site-admin/lab/dry-run. Writes nothing."""
    guard(request, writes)
    entries, validated = [], []
    for index, write in enumerate(writes):
        entry, record = _check(request, index, write)
        entries.append(entry)
        if record is not None:
            validated.append((index, record))
    _mark_stale(entries, as_of)
    overlay = _overlay(validated)
    dates = {"moved": [], "rows": None}
    bot = []
    if overlay:
        before, before_maps = lab.dated(request)
        after, after_maps = lab.dated(request, overlay)
        dates = {"moved": _moves(before, after), "rows": after["rows"]}
        bot = impact._bot_moves(request, before_maps, after_maps)  # pylint: disable=protected-access
    return {
        "as_of": lab.as_of(),
        "cap": CAP,
        "ok": all(entry["ok"] or entry["deferred"] for entry in entries),
        "writes": entries,
        "dates": dates,
        "bot": bot,
        "warnings": _warnings(entries, timezone.now()),
    }


def publish(request, writes, note=""):
    """The answer of POST /site-admin/lab/publish: the set, saved by the
    engine as one batch (all or nothing, one History entry, one Undo), each
    trail row saying where it came from."""
    guard(request, writes)
    label = f"Lab: {note}".strip() if isinstance(note, str) and note.strip() else "Lab"
    return engine.run_batch(request, writes, note=label)
