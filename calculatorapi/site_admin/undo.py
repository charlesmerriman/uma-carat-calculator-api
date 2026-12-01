"""
Undo: put one change back, through the same save as any edit, so the values
are validated again and the Undo leaves its own trail row (`action: revert`,
`reverts` pointing at the change it undid).

WHAT CAN BE UNDONE
------------------
A change to a content record (tier A), made on the site or in the Django
admin, whose trail row recorded its fields: not a delete (a deleted banner took
players' planned rows with it), not an add (that is a Delete), not a list
action (it never said which fields it changed), and not a save whose removed
rows took other records with them. Those rows carry `undo_blocked`, and its
words are the refusal.

Only if nothing has changed since: every field the change set must still hold
what it set, and every row it changed must still be there as it left it.
Otherwise 409, because putting the old values back would overwrite someone's
later edit without them seeing it.

Rows the change added are removed, rows it removed are added back with what
they held, rows it changed get their old values. A field the change touched
that the page's form does not let anyone edit (set by a save hook, like a
story event's `rewards_edited`) is left to the hook, and listed as `skipped`.
"""

import uuid

from django.db import transaction

from ..models import AdminChange
from . import access, engine, tiers, trail

UNDOABLE = (trail.CHANGE, trail.REVERT)


def _undoable(request, change_id):
    """The change and its model, or the refusal that says why not."""
    change = AdminChange.objects.select_related("content_type").filter(pk=change_id).first()
    if change is None or change.content_type is None:
        raise engine.not_found()
    model = change.content_type.model_class()
    if model is None or tiers.tier_for(model) != tiers.CONTENT or not access.can(request, model, access.CHANGE):
        raise engine.not_found()
    if change.undo_blocked:
        raise engine.EngineError(400, change.undo_blocked)
    if change.action not in UNDOABLE:
        raise engine.EngineError(400, "Only a change can be undone.")
    if change.reverted_by.exists():
        raise engine.EngineError(409, "This change was already undone.")
    return change, model


def _row_edits(change, current):
    """The inline edits that put the change's rows back, and the rows that
    moved since (each of which blocks the Undo)."""
    prefix_of = {inline["model"]: inline["prefix"] for inline in current["inlines"]}
    inlines, moved = {}, []
    for entry in change.rows:
        prefix = prefix_of.get(entry["model"])
        if prefix is None:
            raise engine.EngineError(400, "Those rows are no longer on this page, so this can't be undone.")
        edits = inlines.setdefault(prefix, {"change": [], "add": [], "delete": []})
        held = {str(row["id"]): row["values"] for row in current["rows"].get(prefix, [])}
        if entry["op"] == trail.ADD:
            if entry["id"] in held:
                edits["delete"].append(entry["id"])
        elif entry["op"] == trail.DELETE:
            edits["add"].append({"fields": dict(entry["before"])})
        else:
            values = held.get(entry["id"])
            if values is None or any(values.get(name) != value for name, value in entry["after"].items()):
                moved.append(f"{prefix}.{entry['id']}")
            edits["change"].append({"id": entry["id"], "fields": entry["before"]})
    return {prefix: edits for prefix, edits in inlines.items() if any(edits.values())}, moved


def revert(request, change_id, confirm_removals=None, *, batch=None):
    change, model = _undoable(request, change_id)
    obj = engine.get_object(request, model, change.object_id)
    current = engine.read(request, model, obj)
    held = current["values"]
    moved = [name for name, value in change.after.items() if name in held and held[name] != value]
    inlines, moved_rows = _row_edits(change, current)
    if moved or moved_rows:
        raise engine.EngineError(
            409, "This was changed again since, so undoing it would overwrite that.",
            moved=moved + moved_rows, current=current,
        )
    body = {
        "version": current["version"],
        "fields": {name: value for name, value in change.before.items() if name in held},
        "inlines": inlines,
        "confirm_removals": confirm_removals,
    }
    record = engine.save(request, model, obj, body, action=trail.REVERT, reverts=change, batch=batch)
    return {"record": record, "skipped": [name for name in change.before if name not in held]}


def revert_batch(request, batch_id):
    """Undo every change of one batch (a bulk set-field, a tool's batch) as ONE
    action: all in one transaction, under a batch of its own, newest first.
    Any change that can't be undone refuses the lot, with its reason and the
    record it is about, so nothing is half undone."""
    changes = list(AdminChange.objects.filter(batch=batch_id).order_by("-id").values_list("pk", "object_label"))
    if not changes:
        raise engine.not_found()
    undo_batch = uuid.uuid4()
    results = []
    with transaction.atomic():
        for change_id, label in changes:
            try:
                results.append(revert(request, change_id, batch=undo_batch))
            except engine.EngineError as exc:
                exc.payload["error"] = f"{label}: {exc.payload.get('error', '')}"
                raise
    return {"batch": str(undo_batch), "undone": len(results)}
