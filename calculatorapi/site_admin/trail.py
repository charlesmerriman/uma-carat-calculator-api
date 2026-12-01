"""
The change trail: one AdminChange row for every write an admin makes,
whichever admin made it (models/admin_change.py says what a row holds).

`record` writes a row. The helpers turn a record's fields into JSON the same
way on every path, so a value read from a form before a save and a value read
from the saved row compare as equals:

    a foreign key   its id            a many-to-many   its ids, sorted
    a picture/file  its storage path  anything else    as the field holds it
                                                       (dates and decimals are
                                                       written by Django's JSON
                                                       encoder)

WHAT IS LEFT OUT, AND WHY
-------------------------
Only this app's tables are recorded (`is_trailed`). Other apps' are the gate
itself (tier C), and one of them, the sign-in token, has the token AS its
primary key: an id copied into a history row would be the secret.

For a record that is not content (tier B), `_redact` keeps every changed
field's NAME and only the on/off values: "early_access: off, on", never an
email, a handle or a display name. Its label is neutral ("User #93"). So the
trail never holds a copy of anything personal, and `forget_accounts` (called
by gallery.erase_users, which account deletion and purge_user_pii both run)
only has the record id left to blank.
"""

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import FieldDoesNotExist
from django.db import models
from django.db.models.fields.files import FieldFile
from django.utils.text import capfirst

from ..models import AdminChange, CustomUser
from . import tiers

ADD = "add"
CHANGE = "change"
DELETE = "delete"
REVERT = "revert"

LABEL_MAX = 200
DELETE_IS_FINAL = "A delete cannot be undone."
ADD_IS_A_DELETE = "An added record is taken away with Delete, not Undo."


def is_trailed(model):
    """Whether writes to `model` leave a trail row: this app's tables, bar
    the trail itself."""
    meta = model._meta  # pylint: disable=protected-access
    return meta.app_label == "calculatorapi" and meta.concrete_model is not AdminChange


def model_field(model, name):
    """The field called `name` if it holds a value on the record (a column or
    a many-to-many declared on the model), else None: a reverse relation, or
    a form field that is not a model field at all (an image picker's hidden
    input)."""
    try:
        field = model._meta.get_field(name)  # pylint: disable=protected-access
    except FieldDoesNotExist:
        return None
    if field.concrete or (field.many_to_many and not field.auto_created):
        return field
    return None


def field_names(model, names):
    """The names in `names` that are model fields, in order. Not the primary
    key: a trail row names its record's id once, beside the values."""
    kept = []
    for name in names:
        field = model_field(model, name)
        if field is not None and not field.primary_key:
            kept.append(name)
    return kept


def editable_field_names(model):
    """Every field an admin form could set: the whole record on an add or a
    delete. Not the primary key, not auto timestamps, and not a many-to-many
    with a table of its own between (an uma's skills): those rows are edited
    as inline rows, and the trail records them there."""
    meta = model._meta  # pylint: disable=protected-access
    plain_m2m = [
        field for field in meta.many_to_many
        if field.remote_field.through._meta.auto_created  # pylint: disable=protected-access
    ]
    fields = [*meta.concrete_fields, *plain_m2m]
    return [field.name for field in fields if field.editable and not field.primary_key]


def to_json(field, value):
    """One field's value as the trail stores it (see the module docstring)."""
    if value is None:
        return None
    if field.many_to_many:
        return sorted(item.pk if isinstance(item, models.Model) else item for item in value)
    if isinstance(value, FieldFile):
        return value.name or None
    if isinstance(value, models.Model):
        return value.pk
    return value


def snapshot(obj, names=None):
    """{name: value} read off a saved record, for `names` (default: every
    editable field)."""
    model = type(obj)
    names = editable_field_names(model) if names is None else field_names(model, names)
    values = {}
    for name in names:
        field = model_field(model, name)
        if field.many_to_many and obj.pk is None:
            values[name] = []
        else:
            values[name] = to_json(field, field.value_from_object(obj))
    return values


def from_initial(model, initial, names):
    """{name: value} from a form's `initial`: what the record held when the
    form was built, before the save changed it."""
    return {
        name: to_json(model_field(model, name), initial.get(name))
        for name in field_names(model, names)
    }


def _redact(model, values):
    """Content keeps its values. Anything else keeps the field names and the
    on/off values only (module docstring)."""
    if tiers.tier_for(model) == tiers.CONTENT:
        return values
    return {
        name: value if isinstance(model_field(model, name), models.BooleanField) else None
        for name, value in values.items()
    }


def label_for(obj):
    """What the record was called. Neutral for anything that is not content,
    so no handle or name is ever copied in."""
    model = type(obj)
    if tiers.tier_for(model) == tiers.CONTENT:
        return str(obj)[:LABEL_MAX]
    return f"{capfirst(model._meta.verbose_name)} #{obj.pk}"  # pylint: disable=protected-access


def row(op, obj, *, before=None, after=None):
    """One inline row a save added, changed or removed, for `record(rows=)`.
    Built while the row still has its id (a removed row: before the delete).
    None for a row of a table the trail leaves out."""
    model = type(obj)
    if not is_trailed(model):
        return None
    return {
        "model": model._meta.label_lower,  # pylint: disable=protected-access
        "id": str(obj.pk),
        "op": op,
        "label": label_for(obj),
        "before": _redact(model, before or {}),
        "after": _redact(model, after or {}),
    }


def record(*, actor, source, obj, action, before=None, after=None, rows=(), note="",  # pylint: disable=too-many-arguments
           batch=None, reverts=None, undo_blocked=""):
    """Write one trail row about `obj` and return it, or None for a table the
    trail leaves out. Call it inside the write's own transaction, so a write
    that rolls back takes its row with it, and a row that fails to write
    fails the write: every write leaves a row."""
    model = type(obj)
    if not is_trailed(model):
        return None
    if action == DELETE and not undo_blocked:
        undo_blocked = DELETE_IS_FINAL
    if action == ADD and not undo_blocked:
        undo_blocked = ADD_IS_A_DELETE
    # Every admin write can change what needs attention: drop that answer.
    # Imported here: the checks read models and the date maps, which the
    # admin's own import of this module must not pull in at load.
    from . import attention  # pylint: disable=import-outside-toplevel
    attention.forget()
    return AdminChange.objects.create(
        actor=actor if getattr(actor, "is_authenticated", False) else None,
        source=source,
        content_type=ContentType.objects.get_for_model(model),
        object_id=str(obj.pk),
        object_label=label_for(obj),
        action=action[:64],
        before=_redact(model, before or {}),
        after=_redact(model, after or {}),
        rows=[entry for entry in rows if entry],
        note=note[:LABEL_MAX],
        batch=batch,
        reverts=reverts,
        undo_blocked=undo_blocked[:LABEL_MAX],
    )


def forget_accounts(user_ids):
    """Blank what the trail holds about these accounts' own records: their
    label, values, rows and note. The rows stay (who changed something about
    account #93, and when), with nothing about the person in them. Rows these
    people WROTE keep their actor until the account row is deleted, which
    clears it (SET_NULL)."""
    ids = [str(user_id) for user_id in user_ids]
    if not ids:
        return
    AdminChange.objects.filter(
        content_type=ContentType.objects.get_for_model(CustomUser), object_id__in=ids,
    ).update(object_label="", before={}, after={}, rows=[], note="")
