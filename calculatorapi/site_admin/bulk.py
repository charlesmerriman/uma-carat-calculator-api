"""
Edit many at once (notes/admin-mode-plan.md, PR 12, extra h): one field set
on up to MAX_ROWS rows of one table, from the Library's ticked rows or the
Encyclopedia's ticked tiles.

    POST /site-admin/<resource>/actions/set-field  {ids, field, value, preview}

EACH ROW IS A REAL SAVE, through the engine (the page's form, its hooks and
its trail row), all in one batch and one transaction: History shows the lot
as one entry with one Undo (`undo.revert_batch`), and the public payload's
save signals fire for each row. A row already holding the value is skipped,
so it leaves no trail row.

ONLY THE FIELDS LISTED HERE, per table, and never a column the import
overwrites (an uma's stars, a card's rarity): a bulk write the next deploy
quietly undoes would teach the team the tool lies. A guide's visibility is
already a list action of its own and runs as one.

`preview` counts the rows whose value would change, with one query, and
writes nothing.
"""

import uuid

from django.db import transaction

from . import engine, registry

MAX_ROWS = 200

# resource -> {field: what the Library calls it} that set-field may set there.
# Named here: a column's own label reads "Is time limited".
FIELDS = {
    "bannertimeline": {"banner_category": "Banner category"},
    "banneruma": {"is_recommended": "Recommended"},
    "bannersupport": {"is_recommended": "Recommended"},
    "uma": {"is_time_limited": "Time-limited"},
    "supportcard": {"is_placeholder": "Placeholder"},
    # Whole kinds at once (notes/carat-data-sheet-plan.md, PR 8): Automatic,
    # Show or Hide, the switch's three values.
    "storyevent": {"show_on_timeline": "On the Timeline"},
}

# A field whose third value, null, is a choice of its own: offered and
# accepted beside true and false.
TRISTATE = {("storyevent", "show_on_timeline"): [[None, "Automatic"], [True, "Show"], [False, "Hide"]]}


def _model_field(model, name):
    return model._meta.get_field(name)  # pylint: disable=protected-access


def fields_for(model):
    """What the Library offers to set on many rows: [{name, label, type, choices?}]."""
    out = []
    for name, label in FIELDS.get(registry.resource_name(model), {}).items():
        field = _model_field(model, name)
        entry = {"name": name, "label": label}
        tristate = TRISTATE.get((registry.resource_name(model), name))
        if tristate:
            entry.update(type="choice", choices=tristate)
        elif field.choices:
            entry.update(type="choice", choices=[[value, str(label)] for value, label in field.choices])
        else:
            entry["type"] = "boolean"
        out.append(entry)
    return out


def _value(model, name, value):
    """The value as the column holds it, or the refusal."""
    field = _model_field(model, name)
    if (registry.resource_name(model), name) in TRISTATE:
        if value is not None and not isinstance(value, bool):
            raise engine.EngineError(400, "Send true, false or null.")
        return value
    if field.choices:
        if value not in {choice for choice, _label in field.choices}:
            raise engine.EngineError(400, "That isn't one of the choices.")
        return value
    if not isinstance(value, bool):
        raise engine.EngineError(400, "Send true or false.")
    return value


def set_field(request, model, body):
    name = body.get("field")
    if name not in FIELDS.get(registry.resource_name(model), {}):
        raise engine.EngineError(400, "That field can't be set on many rows here.")
    ids = body.get("ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(pk, int) for pk in ids):
        raise engine.EngineError(400, "Pick at least one row.")
    if len(ids) > MAX_ROWS:
        raise engine.EngineError(400, f"At most {MAX_ROWS} rows at once.")
    value = _value(model, name, body.get("value"))
    queryset = engine.model_admin(model).get_queryset(request).filter(pk__in=ids)
    changing = queryset.exclude(**{name: value})
    if body.get("preview"):
        return {"rows": queryset.count(), "changing": changing.count()}
    batch = uuid.uuid4()
    saved = []
    with transaction.atomic():
        # The admin's queryset picks the rows (it may scope them); the lock is
        # taken through the plain manager, since Postgres refuses FOR UPDATE on
        # a query with joins on a nullable side, a DISTINCT or an aggregate.
        ids = list(changing.values_list("pk", flat=True))
        for obj in model._default_manager.select_for_update().filter(pk__in=ids).order_by("pk"):  # pylint: disable=protected-access
            saved.append(engine.save(request, model, obj, {"fields": {name: value}}, batch=batch, bulk=True))
    return {"batch": str(batch) if saved else None, "changed": len(saved)}
