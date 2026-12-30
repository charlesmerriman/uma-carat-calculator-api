"""
The engine: the site's admin reads and writes any table through the Django
admin's own classes (notes/admin-mode-plan.md, Design 4).

WHY IT DRIVES THE DJANGO ADMIN INSTEAD OF HAVING SERIALIZERS OF ITS OWN
-----------------------------------------------------------------------
Every rule an editor's save must keep already lives in the Django admin's
classes: each page's form (its fields, `clean()`, which fields are read-only
because an import owns them), its inline rows, its permissions, and its save
hooks (a story event's `rewards_edited`, the guide's revision, the picture
picker). A serializer per table would be a second copy of all of it, and the
first rule changed in one copy and not the other would let content go wrong
with nobody noticing. So for a table, the engine asks its registered
ModelAdmin for the very objects the Django admin builds for its own page and
runs them, in the order the Django admin's change view runs them:

    get_form / get_formsets_with_inlines    the page's form and inline rows
    form.is_valid() and all_valid(...)      the page's validation
    save_form, save_model, save_related     the page's save, hooks included
    construct_change_message, log_change    Django's history, and the trail

THE ONE TRICK: A WIDGET THAT READS JSON
---------------------------------------
A Django form reads its values out of an HTML form post, through each field's
widget (a date and a time arrive as two inputs, a tick box as "on" or
absent). The site sends JSON instead. So every widget on the form is swapped
for `_JsonWidget`, which hands the field the value the engine put in the
form's data, as it is, and the field's own `clean()` does the rest. The
values themselves are converted in codec.py. A save sends every field: the
record's current values, with the edit laid over them.

WHAT A REQUEST CAN TOUCH
------------------------
Only fields on the page's form: a field the admin shows read-only, or does not
show at all, is refused by name. Inline rows only through the page's own
inlines, with their own add / change / delete permissions. Removing a row
that other records hang off (a banner in its window: players' planned rows
cascade with it) deletes nothing until the request carries the count the
delete preview showed (`confirm_removals`); the history row then says it
cannot be undone, and why.

Two people on one record: every read carries a `version` (a hash of the
values and rows); a save with an old one gets 409 and the current record.
"""

import datetime
import hashlib
import json
import re
import uuid
from html import unescape

from django import forms
from django.contrib import admin
from django.contrib.admin.utils import NestedObjects, flatten_fieldsets, label_for_field, lookup_field
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import NON_FIELD_ERRORS, FieldDoesNotExist, ObjectDoesNotExist
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models, router, transaction
from django.forms.formsets import all_valid
from django.forms.models import BaseInlineFormSet
from django.utils.html import strip_tags
from django.utils.text import capfirst

from ..models import AdminChange, Plan, UserPlannedBanner
from ..models.source_notes import SourceNotes
from . import access, codec, registry
from .django_admin import clear_site_context, recorded_change, set_site_context
from .trail import model_field as trail_model_field

ROW_REMOVAL_IS_FINAL = (
    "Removing that row also removed records that hang off it, so this cannot be undone."
)
_IMG_SRC = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']")
# Formset bookkeeping fields the site never edits as values.
_FORMSET_FIELDS = {"DELETE", "ORDER"}


class EngineError(Exception):
    """A refusal, with the HTTP status and the body the route answers with.
    The body always has `error` (one sentence) and `errors` ([{path, message}]),
    the guide editor's shape, so the client reads one shape."""

    def __init__(self, status, error, errors=None, **extra):
        super().__init__(error)
        self.status = status
        self.payload = {"error": error, "errors": errors or [{"path": "", "message": error}], **extra}


def not_found():
    return EngineError(404, "Not found.")


# ── The widget ───────────────────────────────────────────────────────────────

class _JsonWidget(forms.Widget):
    """Hands a form field the value the engine put in the form's data, as it
    is. Keeps the original widget for the two things a field asks its widget
    for outside of reading a post: splitting a date-and-time, and whether it
    keeps microseconds."""

    def __init__(self, original):
        super().__init__()
        self.original = original
        self.supports_microseconds = getattr(original, "supports_microseconds", True)

    def value_from_datadict(self, data, files, name):
        return data.get(name)

    def value_omitted_from_data(self, data, files, name):
        return name not in data

    def decompress(self, value):
        return self.original.decompress(value)


def _use_json_widgets(form):
    for field in form.fields.values():
        if not isinstance(field.widget, _JsonWidget):
            field.widget = _JsonWidget(field.widget)


def _original_widget(field):
    return field.widget.original if isinstance(field.widget, _JsonWidget) else field.widget


def _json_formset_class(formset_class):
    """The inline's formset class, whose row forms read JSON. `add_fields`
    is the hook: it runs after each row form is built and after the formset
    adds its id, parent link and Delete fields to it."""

    class JsonFormSet(formset_class):  # pylint: disable=too-few-public-methods
        def add_fields(self, form, index):
            super().add_fields(form, index)
            _use_json_widgets(form)

    JsonFormSet.__name__ = formset_class.__name__
    return JsonFormSet


# ── Looking things up ────────────────────────────────────────────────────────

def model_admin(model):
    return admin.site.get_model_admin(model)


def resource(request, name, action):
    """The model behind `name` if the caller may `action` it, else 404: a
    resource the caller may not open looks like one that does not exist."""
    model = registry.resource_model(name)
    if model is None or not access.can(request, model, action):
        raise not_found()
    return model


def get_object(request, model, object_id):
    """The record through its admin's own queryset (annotations included),
    or 404."""
    obj = model_admin(model).get_object(request, str(object_id))
    if obj is None:
        raise not_found()
    return obj


def _image_url(obj):
    image = getattr(obj, "image", None)
    if image and isinstance(image, models.fields.files.FieldFile):
        try:
            return image.url
        except ValueError:
            return None
    return None


def _resource_for(related):
    """The resource a foreign key's picker searches, when the other table has
    a Django admin page with search (the same rule as the admin's own
    autocomplete), else None and its choices are listed."""
    if not registry.is_resource(related):
        return None
    return registry.resource_name(related) if model_admin(related).get_search_fields(None) else None


# ── Forms ────────────────────────────────────────────────────────────────────

def _fieldsets(request, model_admin_, obj):
    return model_admin_.get_fieldsets(request, obj)


def _form_class(request, model_admin_, obj, add):
    fieldsets = _fieldsets(request, model_admin_, obj)
    return model_admin_.get_form(request, obj, change=not add, fields=flatten_fieldsets(fieldsets))


def _formset_specs(request, model_admin_, obj, add):
    """[(FormSet class, inline, prefix)] as the Django admin's change view
    makes them (ModelAdmin._create_formsets), prefixes de-duplicated alike."""
    args = [request] if add else [request, obj]
    specs, seen = [], {}
    for formset_class, inline in model_admin_.get_formsets_with_inlines(*args):
        prefix = formset_class.get_default_prefix()
        seen[prefix] = seen.get(prefix, 0) + 1
        if seen[prefix] != 1 or not prefix:
            prefix = f"{prefix}-{seen[prefix]}"
        specs.append((formset_class, inline, prefix))
    return specs


def _value_fields(formset, form):
    """The row form's fields the site edits: not its id, its parent link or
    the formset's Delete and Order boxes."""
    skip = set(_FORMSET_FIELDS)
    skip.add(formset.model._meta.pk.name)  # pylint: disable=protected-access
    if isinstance(formset, BaseInlineFormSet):
        skip.add(formset.fk.name)
    return [name for name in form.fields if name not in skip]


# ── Reading ──────────────────────────────────────────────────────────────────

def _cell(name, obj, model_admin_):  # pylint: disable=too-many-return-statements
    """One read-only value as the site shows it: a model field's value, or
    what an admin column method returns, with HTML taken out (a picture
    column becomes {"image": url})."""
    try:
        field, attr, value = lookup_field(name, obj, model_admin_)
    except (AttributeError, ObjectDoesNotExist, FieldDoesNotExist):
        return None
    if field is None:
        if getattr(attr, "boolean", False):
            return bool(value)
        if isinstance(value, (datetime.datetime, datetime.date)):
            # A column method that answers a date (the list's Starts and Ends)
            # crosses as a date field does, so the site formats both alike.
            return codec.plain(value)
        text = "" if value is None else str(value)
        image = _IMG_SRC.search(text)
        if image:
            return {"image": unescape(image.group(1))}
        return unescape(strip_tags(text)).strip() or None
    if getattr(field, "is_relation", False):
        return None if value is None else str(value)
    if isinstance(value, models.fields.files.FieldFile):
        if not value:
            return None
        try:
            return {"image": value.url}
        except ValueError:
            return value.name
    if getattr(field, "flatchoices", None):
        return str(dict(field.flatchoices).get(value, value))
    return codec.plain(value)


def _display_schema(name, model, model_admin_):
    return {
        "name": name,
        "type": "display",
        "label": capfirst(str(label_for_field(name, model, model_admin_))),
        "help": "",
        "required": False,
        "locked": True,
    }


def _form_schema(form, model, model_admin_, fieldsets):
    picker_fields = getattr(form, "picker_fields", ())
    fields = {}
    for name, field in form.fields.items():
        fields[name] = codec.field_schema(
            name, field, _original_widget(field), resource_for=_resource_for,
            picker_fields=picker_fields, model=model,
        )
        if fields[name]["type"] in ("one", "many"):
            fields[name]["model"] = field.queryset.model._meta.label_lower  # pylint: disable=protected-access
    for name in flatten_fieldsets(fieldsets):
        if name not in fields:
            fields[name] = _display_schema(name, model, model_admin_)
    layout = [
        {
            "title": str(title) if title else "",
            "description": unescape(strip_tags(str(options.get("description") or ""))).strip(),
            "fields": flatten_fieldsets([(title, options)]),
            # The fields that open a row: a tuple in the fieldset's fields is
            # one row in the Django admin, and the site's editor, which packs
            # fields two to a line, starts a new line at its first field. A
            # bare field still packs.
            "row_starts": [
                entry[0] for entry in options.get("fields", ()) if isinstance(entry, (list, tuple)) and entry
            ],
            # Its own tab in the site's editor: the Django admin's fieldset says
            # so with a class (registry.SITE_TAB_CLASS).
            "tab": registry.SITE_TAB_CLASS in (options.get("classes") or ()),
        }
        for title, options in fieldsets
    ]
    return layout, fields


def _refs(collected):
    """{"app.model": {id: {label, image}}} for every record a foreign key in
    the read points at, one query per table."""
    refs = {}
    for label, ids in collected.items():
        ids = {item for item in ids if item not in (None, "")}
        if not ids:
            continue
        model = ContentType.objects.get_by_natural_key(*label.split(".")).model_class()
        refs[label] = {
            str(row.pk): {"label": str(row), "image": _image_url(row)}
            for row in model._base_manager.filter(pk__in=ids)  # pylint: disable=protected-access
        }
    return refs


def _collect_refs(collected, form, values):
    for name, field in form.fields.items():
        if isinstance(field, forms.ModelChoiceField) and name in values:
            label = field.queryset.model._meta.label_lower  # pylint: disable=protected-access
            value = values[name]
            collected.setdefault(label, set()).update(value if isinstance(value, list) else [value])


def version_of(values, inlines):
    blob = json.dumps({"values": values, "inlines": inlines}, sort_keys=True, cls=DjangoJSONEncoder)
    return hashlib.sha1(blob.encode()).hexdigest()[:12]


def recent_changes(model, obj, limit=5):
    content_type = ContentType.objects.get_for_model(model)
    rows = AdminChange.objects.filter(content_type=content_type, object_id=str(obj.pk)).select_related("actor")
    return [serialize_change(row) for row in rows[:limit]]


def _change_labels(content_type, changed):
    """{field key: its label} for a trail row's fields. A key the table no
    longer has (a column dropped since) is left out, and the site falls back
    to the key."""
    model = content_type.model_class() if content_type else None
    if model is None or not changed:
        return {}
    model_admin_ = admin.site._registry.get(model)  # pylint: disable=protected-access
    labels = {}
    for name in changed:
        try:
            labels[name] = capfirst(str(label_for_field(name, model, model_admin_)))
        except AttributeError:
            continue
    return labels


def serialize_change(row, viewer=None):
    content_type = row.content_type
    return {
        "id": row.id,
        "at": codec.plain(row.created_at),
        "by": row.actor.username if row.actor else None,
        "is_you": bool(viewer and row.actor_id == viewer.pk),
        "source": row.source,
        "action": row.action,
        "resource": content_type.model if content_type else None,
        "object_id": row.object_id,
        "label": row.object_label,
        "note": row.note,
        "before": row.before,
        "after": row.after,
        # Each changed field's name as the Django admin words it ("Global
        # start"), so History reads like the form and a rename there reaches
        # here. The trail stores the field's own key, which never changes.
        "labels": _change_labels(content_type, {**(row.before or {}), **(row.after or {})}),
        "rows": row.rows,
        "batch": str(row.batch) if row.batch else None,
        "reverts": row.reverts_id,
        "undo_blocked": row.undo_blocked,
    }


def _row_field_schema(name, form, child):
    field = form.fields[name]
    schema = codec.field_schema(name, field, field.widget, resource_for=_resource_for, model=child,
                                picker_fields=getattr(form, "picker_fields", ()))
    if isinstance(field, forms.ModelChoiceField):
        schema["model"] = field.queryset.model._meta.label_lower  # pylint: disable=protected-access
    return schema


def _read_inlines(request, model_admin_, obj, instance, collected):  # pylint: disable=too-many-locals
    """Each inline on the page: what its rows hold and what the caller may
    do with them, and the rows themselves."""
    schemas, rows_by_prefix = [], {}
    for formset_class, inline, prefix in _formset_specs(request, model_admin_, obj, obj is None):
        formset = formset_class(instance=instance, prefix=prefix, queryset=inline.get_queryset(request))
        empty = formset.empty_form
        names = _value_fields(formset, empty)
        readonly = [
            name for name in flatten_fieldsets(inline.get_fieldsets(request, obj))
            if name not in empty.fields
        ]
        child = formset.model
        meta = child._meta  # pylint: disable=protected-access
        schemas.append({
            "prefix": prefix,
            "label": capfirst(str(inline.verbose_name_plural or meta.verbose_name_plural)),
            "model": meta.label_lower,
            "resource": registry.resource_name(child) if registry.is_resource(child) else None,
            "fields": [_row_field_schema(name, empty, child) for name in names]
            + [_display_schema(name, child, inline) for name in readonly],
            "can_add": bool(inline.has_add_permission(request, obj)),
            "can_change": bool(inline.has_change_permission(request, obj)),
            "can_delete": bool(formset.can_delete and inline.has_delete_permission(request, obj)),
            "min_num": formset.min_num,
            "max_num": formset.max_num,
        })
        rows = []
        for row_form in formset.initial_forms:
            row_values = {name: codec.wire_value(row_form.fields[name], row_form[name].initial) for name in names}
            _collect_refs(collected, row_form, row_values)
            rows.append({
                "id": row_form.instance.pk,
                "label": str(row_form.instance),
                "values": row_values,
                "display": {name: _cell(name, row_form.instance, inline) for name in readonly},
            })
        rows_by_prefix[prefix] = rows
    return schemas, rows_by_prefix


def read(request, model, obj=None):  # pylint: disable=too-many-locals
    """A record as the site's editor needs it: the page's layout and fields,
    the values, the inline rows, a version, what the caller may do, and the
    last few changes. `obj=None` describes a new record (the add form)."""
    add = obj is None
    model_admin_ = model_admin(model)
    fieldsets = _fieldsets(request, model_admin_, obj)
    form_class = _form_class(request, model_admin_, obj, add)
    if add:
        form = form_class(initial=model_admin_.get_changeform_initial_data(request))
    else:
        form = form_class(instance=obj)
    layout, fields = _form_schema(form, model, model_admin_, fieldsets)

    values = {name: codec.wire_value(field, form[name].initial) for name, field in form.fields.items()}
    display = {}
    if not add:
        for name, spec in fields.items():
            # Read-only fields, and each picture's URL beside its storage key
            # (the site draws the picture; the key alone names no address).
            if spec["type"] == "display" or (spec["type"] in ("image", "file") and values.get(name)):
                display[name] = _cell(name, obj, model_admin_)
    collected = {}
    _collect_refs(collected, form, values)
    inline_schemas, inline_rows = _read_inlines(request, model_admin_, obj, form.instance, collected)

    answer = {
        "resource": registry.resource_name(model),
        "id": None if add else obj.pk,
        "label": "" if add else str(obj),
        "layout": layout,
        "fields": fields,
        "values": values,
        "display": display,
        "inlines": inline_schemas,
        "rows": inline_rows,
        "refs": _refs(collected),
        "can": {
            "change": bool(model_admin_.has_change_permission(request, obj)) if not add
            else bool(model_admin_.has_add_permission(request)),
            "delete": False if add else bool(
                access.can(request, model, access.DELETE) and model_admin_.has_delete_permission(request, obj)),
        },
    }
    if not add:
        answer["version"] = version_of(values, {
            prefix: [[row["id"], row["values"]] for row in rows] for prefix, rows in inline_rows.items()
        })
        answer["changes"] = recent_changes(model, obj)
        if isinstance(obj, SourceNotes):
            # The saved links, as buttons above the form (not part of the
            # version: they are read from the same values).
            answer["sources"] = obj.source_list()
    return answer


# ── Writing ──────────────────────────────────────────────────────────────────

def _field_error(path, message):
    return {"path": path, "message": str(message)}


def _set_value(data, form, name, wire, path):
    """Lay one edited value into the form's data, refusing a field the page
    does not let anyone edit."""
    field = form.fields.get(name)
    if field is None:
        raise EngineError(400, f"{name} can't be changed here.", [_field_error(path, "Can't be changed here.")])
    html_name = form.add_prefix(name)
    if isinstance(field, forms.FileField):
        if wire is None:
            data[html_name] = False  # Clear it (refused by the field if required).
            return
        if name not in getattr(form, "picker_fields", ()):
            raise EngineError(400, "This picture can only be changed in the Django admin.",
                              [_field_error(path, "Not pickable here.")])
        data[html_name] = None
        data[f"{html_name}-library-key"] = str(wire)
        return
    data[html_name] = codec.raw_value(field, wire, _original_widget(field))


def _current_data(form):
    """Every field's current value as the raw value its clean() reads back."""
    return {
        form.add_prefix(name): codec.initial_raw(field, form[name].initial, _original_widget(field))
        for name, field in form.fields.items()
    }


def _errors(form, formsets, row_refs):
    errors = []
    for name, messages in form.errors.items():
        path = "fields" if name == NON_FIELD_ERRORS else f"fields.{name}"
        errors.extend(_field_error(path, message) for message in messages)
    for formset in formsets:
        for message in formset.non_form_errors():
            errors.append(_field_error(f"inlines.{formset.prefix}", message))
        for index, form_errors in enumerate(formset.errors):
            ref = row_refs[formset.prefix].get(index, index)
            for name, messages in form_errors.items():
                path = f"inlines.{formset.prefix}.{ref}" + ("" if name == NON_FIELD_ERRORS else f".{name}")
                errors.extend(_field_error(path, message) for message in messages)
    if not errors:
        errors.append(_field_error("", "The save was refused."))
    return errors


def delete_preview(request, objs):
    """What deleting `objs` would take with it, as the Django admin's delete
    page works it out (its collector), plus how many players' rows go.
    `others` counts everything but `objs` themselves."""
    if not objs:
        return {"counts": [], "total": 0, "others": 0, "players": 0, "protected": [], "blocked": []}
    collector = NestedObjects(using=router.db_for_write(type(objs[0])))
    collector.collect(objs)
    own = {(type(obj), obj.pk) for obj in objs}
    counts, blocked, players, plan_ids, total, others = [], [], set(), set(), 0, 0
    for model, found in collector.model_objs.items():
        meta = model._meta  # pylint: disable=protected-access
        counts.append({"label": str(meta.verbose_name_plural), "count": len(found)})
        total += len(found)
        others += sum(1 for obj in found if (model, obj.pk) not in own)
        if model is UserPlannedBanner:
            # Its plan says whose it is. Asked for all of them at once below: a
            # popular banner has thousands of these rows.
            plan_ids.update(obj.plan_id for obj in found)
        else:
            players.update(getattr(obj, "user_id", None) for obj in found)
        if admin.site.is_registered(model) and not model_admin(model).has_delete_permission(request):
            blocked.append(str(meta.verbose_name_plural))
    players.update(Plan.objects.filter(pk__in=plan_ids).values_list("user_id", flat=True))
    players.discard(None)
    return {
        "counts": counts,
        "total": total,
        "others": others,
        "players": len(players),
        "protected": [str(obj) for obj in list(collector.protected)[:20]],
        "blocked": blocked,
    }


def _apply_inline(formset_unbound, inline, request, obj, prefix, data, edits, path):  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    """Lay one inline's edits into the data: the current rows first, then
    each change, delete and add. Returns ({index: row ref}, rows being
    removed)."""
    initial = formset_unbound.initial_forms
    index_of, row_refs, removing = {}, {}, []
    for index, form in enumerate(initial):
        data.update(_current_data(form))
        index_of[str(form.instance.pk)] = index
        row_refs[index] = form.instance.pk
    adds = edits.get("add") or []
    data[f"{prefix}-TOTAL_FORMS"] = len(initial) + len(adds)
    data[f"{prefix}-INITIAL_FORMS"] = len(initial)
    data[f"{prefix}-MIN_NUM_FORMS"] = 0
    data[f"{prefix}-MAX_NUM_FORMS"] = 1000

    def row_index(row_id):
        if str(row_id) not in index_of:
            raise EngineError(400, "That row is not on this record any more.",
                              [_field_error(f"{path}.{row_id}", "Not found.")])
        return index_of[str(row_id)]

    if edits.get("change") and not inline.has_change_permission(request, obj):
        raise EngineError(403, "You can't change these rows.")
    for change in edits.get("change") or []:
        index = row_index(change.get("id"))
        form = initial[index]
        for name, wire in (change.get("fields") or {}).items():
            if name not in _value_fields(formset_unbound, form):
                raise EngineError(400, f"{name} can't be changed here.",
                                  [_field_error(f"{path}.{change.get('id')}.{name}", "Can't be changed here.")])
            _set_value(data, form, name, wire, f"{path}.{change.get('id')}.{name}")
    for row_id in edits.get("delete") or []:
        if not (formset_unbound.can_delete and inline.has_delete_permission(request, obj)):
            raise EngineError(403, "You can't remove these rows.")
        index = row_index(row_id)
        data[f"{prefix}-{index}-DELETE"] = True
        removing.append(initial[index].instance)
    if adds and not inline.has_add_permission(request, obj):
        raise EngineError(403, "You can't add these rows.")
    empty = formset_unbound.empty_form
    names = _value_fields(formset_unbound, empty)
    for offset, add in enumerate(adds):
        index = len(initial) + offset
        row_refs[index] = f"new.{offset}"
        for name in names:
            field = empty.fields[name]
            data[f"{prefix}-{index}-{name}"] = codec.initial_raw(field, empty[name].initial, field.widget)
        form_stub = _PrefixedForm(empty, f"{prefix}-{index}")
        for name, wire in (add.get("fields") or {}).items():
            if name not in names:
                raise EngineError(400, f"{name} can't be set here.",
                                  [_field_error(f"{path}.new.{offset}.{name}", "Can't be set here.")])
            _set_value(data, form_stub, name, wire, f"{path}.new.{offset}.{name}")
    return row_refs, removing


def _column_values(instance):
    """The record's own column values, read before its form cleans anything."""
    return {
        field.attname: getattr(instance, field.attname)
        for field in instance._meta.concrete_fields  # pylint: disable=protected-access
    }


def _keep_untouched(form, originals, edited):
    """Put back, exactly, every field of an EXISTING record or row this save
    did not edit. A form cleans every field it shows, and cleaning is not
    always the identity: a text field turns NULL into "" and strips a
    trailing newline, and a date-and-time input drops microseconds. The
    Django admin writes those back on every save; the site writes only what
    the editor changed, so a save of one field moves one field (and History
    says one field).

    Only fields ON the form are put back. A form whose clean() sets columns
    that are not its fields (the guide form's "event" sets champions_meeting
    or league_of_heroes) keeps those. A clean() that rewrote another field of
    its own form from an edited one is undone here, so that rule has to live
    in the model's save() as well. One does: turning a content creator off
    clears their channel (CustomUser.save)."""
    instance = form.instance
    model = type(instance)
    for name in form.fields:
        if name in edited:
            continue
        field = trail_model_field(model, name)
        if field is None or field.many_to_many or field.attname not in originals:
            continue
        setattr(instance, field.attname, originals[field.attname])


class _PrefixedForm:  # pylint: disable=too-few-public-methods
    """The empty row form, answering `add_prefix` for one new row's index, so
    `_set_value` writes the new row's keys."""

    def __init__(self, form, prefix):
        self.fields = form.fields
        self.picker_fields = getattr(form, "picker_fields", ())
        self._prefix = prefix

    def add_prefix(self, name):
        return f"{self._prefix}-{name}"


class _Save:  # pylint: disable=too-many-instance-attributes
    """One save, in the steps the Django admin's change view takes (see the
    module docstring), with its state (the form, the formsets, the rows being
    removed) kept here so each step reads like the part of the view it copies."""

    def __init__(self, request, model, obj, body):
        self.request = request
        self.model = model
        self.obj = obj
        self.add = obj is None
        self.body = body or {}
        self.model_admin = model_admin(model)
        self.data = {}
        self.form = None
        self.formsets = []
        self.row_refs = {}
        self.removing = []
        self.originals = {}
        self.edited = {}
        self.recorded = None

    def edits_for(self, prefix):
        return (self.body.get("inlines") or {}).get(prefix) or {}

    def check(self, fresh=False):
        """Allowed at all, and nobody changed the record since it was read.
        `fresh`: the edit was built on the server from the row as it is, in
        this transaction (a bulk set-field), so there is no read to compare."""
        if self.add and not self.model_admin.has_add_permission(self.request):
            raise not_found()
        if not self.add and not self.model_admin.has_change_permission(self.request, self.obj):
            raise not_found()
        if not self.add and not fresh:
            current = read(self.request, self.model, self.obj)
            if self.body.get("version") != current["version"]:
                raise EngineError(409, "Someone changed this since you opened it.", current=current)

    def build_form(self):
        """The page's form, bound to the record's current values with the
        edit laid over them."""
        form_class = _form_class(self.request, self.model_admin, self.obj, self.add)
        unbound = form_class(
            initial=self.model_admin.get_changeform_initial_data(self.request) if self.add else None,
            instance=self.obj,
        )
        self.data = _current_data(unbound)
        for name, wire in (self.body.get("fields") or {}).items():
            _set_value(self.data, unbound, name, wire, f"fields.{name}")
        self.form = form_class(data=self.data, files={}, instance=self.obj)
        _use_json_widgets(self.form)

    def build_formsets(self):
        """The page's inline rows, each with its edits laid in."""
        specs = _formset_specs(self.request, self.model_admin, self.obj, self.add)
        unknown = set(self.body.get("inlines") or {}) - {prefix for _, _, prefix in specs}
        if unknown:
            raise EngineError(400, "Those rows are not on this page.",
                              [_field_error(f"inlines.{name}", "Not on this page.") for name in sorted(unknown)])
        instance = self.form.instance
        for formset_class, inline, prefix in specs:
            queryset = inline.get_queryset(self.request)
            refs, removed = _apply_inline(
                formset_class(instance=instance, prefix=prefix, queryset=queryset),
                inline, self.request, self.obj, prefix, self.data, self.edits_for(prefix), f"inlines.{prefix}",
            )
            self.row_refs[prefix] = refs
            self.removing.extend(removed)
            formset = _json_formset_class(formset_class)(
                data=self.data, files={}, instance=instance, prefix=prefix, queryset=queryset,
            )
            if not inline.has_change_permission(self.request, self.obj):
                # As the Django admin does: rows this account may only view
                # are not validated, unless being deleted.
                for index, row_form in enumerate(formset.initial_forms):
                    if not self.data.get(f"{prefix}-{index}-DELETE"):
                        row_form._errors = {}  # pylint: disable=protected-access
                        row_form.cleaned_data = row_form.initial
            self.formsets.append(formset)

    def confirm_removals(self):
        """Rows being removed that take other records with them need the
        count the preview showed. Returns why Undo will be refused, or ""."""
        if not self.removing:
            return ""
        preview = delete_preview(self.request, self.removing)
        if preview["protected"] or preview["blocked"]:
            raise EngineError(400, "Those rows can't be removed: other records need them.", preview=preview)
        if not preview["others"]:
            return ""
        if self.body.get("confirm_removals") != preview["others"]:
            raise EngineError(409, "Removing those rows removes other records too.",
                              code="confirm_removals", preview=preview)
        return ROW_REMOVAL_IS_FINAL

    def note_originals(self):
        """Each record's and row's columns as they are, before any form
        cleans them, and which fields the editor sent (_keep_untouched)."""
        self.originals[id(self.form)] = _column_values(self.form.instance)
        self.edited[id(self.form)] = set(self.body.get("fields") or {})
        for formset in self.formsets:
            edits = self.edits_for(formset.prefix)
            by_id = {str(change.get("id")): set(change.get("fields") or {}) for change in edits.get("change") or []}
            for row_form in formset.initial_forms:
                self.originals[id(row_form)] = _column_values(row_form.instance)
                self.edited[id(row_form)] = by_id.get(str(row_form.instance.pk), set())

    def validate(self):
        """The page's validation. Returns the record, built but not saved."""
        form_valid = self.form.is_valid()
        new_object = (
            self.model_admin.save_form(self.request, self.form, change=not self.add)
            if form_valid else self.form.instance
        )
        if not (all_valid(self.formsets) and form_valid):
            raise EngineError(400, "Some fields need another look.", _errors(self.form, self.formsets, self.row_refs))
        if not self.add:
            _keep_untouched(self.form, self.originals[id(self.form)], self.edited[id(self.form)])
        for formset in self.formsets:
            for row_form in formset.initial_forms:
                if row_form.has_changed():
                    _keep_untouched(row_form, self.originals[id(row_form)], self.edited[id(row_form)])
        return new_object

    def persist(self, new_object, **context):
        """The page's save, hooks included, and its history: Django's and
        the trail's (which says the site made it, through `context`)."""
        set_site_context(self.request, **context)
        try:
            with transaction.atomic(using=router.db_for_write(self.model)):
                self.model_admin.save_model(self.request, new_object, self.form, not self.add)
                self.model_admin.save_related(self.request, self.form, self.formsets, not self.add)
                message = self.model_admin.construct_change_message(
                    self.request, self.form, self.formsets, self.add)
                if self.add:
                    self.model_admin.log_addition(self.request, new_object, message)
                else:
                    self.model_admin.log_change(self.request, new_object, message)
            self.recorded = recorded_change(self.request)
        finally:
            clear_site_context(self.request)


def save(request, model, obj, body, *, batch=None, action=None, reverts=None, bulk=False, note=""):  # pylint: disable=too-many-arguments
    """Create (`obj=None`) or change a record from the site's JSON:

        {"version": "...", "fields": {name: value},
         "inlines": {prefix: {"change": [{"id", "fields"}], "add": [{"fields"}],
                              "delete": [id]}},
         "confirm_removals": n}

    Returns the saved record, read again, with `saved_change`: the trail row
    this save wrote (None when it changed nothing), which the site's Ctrl+Z
    undoes. Runs inside the caller's transaction when there is one (a batch),
    else its own.

    `bulk` (site_admin/bulk.py): one row of a set-field over many, built on
    the server from the row as it is. The same form, formsets, hooks and
    trail row, without the version read before or the record read after:
    answers only {"id", "saved_change"}."""
    job = _Save(request, model, obj, body)
    job.check(fresh=bulk)
    job.build_form()
    job.build_formsets()
    undo_blocked = job.confirm_removals()
    job.note_originals()
    new_object = job.validate()
    job.persist(new_object, batch=batch, action=action, reverts=reverts, undo_blocked=undo_blocked, note=note)
    if bulk:
        return {"id": new_object.pk, "saved_change": job.recorded}
    answer = read(request, model, get_object(request, model, new_object.pk))
    answer["saved_change"] = job.recorded
    return answer


def delete(request, model, obj, confirm, *, batch=None):
    """Delete a record once the caller has seen what it takes with it:
    `confirm` must equal the preview's `total`."""
    model_admin_ = model_admin(model)
    if not model_admin_.has_delete_permission(request, obj):
        raise not_found()
    preview = delete_preview(request, [obj])
    if preview["protected"] or preview["blocked"]:
        raise EngineError(400, "This can't be deleted: other records need it.", preview=preview)
    if confirm != preview["total"]:
        raise EngineError(409, "Check what this deletes first.", code="confirm_delete", preview=preview)
    set_site_context(request, batch=batch)
    try:
        with transaction.atomic(using=router.db_for_write(model)):
            model_admin_.log_deletions(request, [obj])
            model_admin_.delete_model(request, obj)
    finally:
        clear_site_context(request)
    return {"deleted": True}


# ── Actions ──────────────────────────────────────────────────────────────────

# Not on the site: a delete goes through the delete route and its preview.
_HIDDEN_ACTIONS = {"delete_selected"}


def actions_for(request, model):
    return [
        {"name": name, "label": str(description)}
        for name, (_func, _name, description) in model_admin(model).get_actions(request).items()
        if name not in _HIDDEN_ACTIONS
    ]


class _CollectedMessages:  # pylint: disable=too-few-public-methods
    """Stands in for the messages framework while an admin action runs, so
    what the action tells the editor comes back in the answer instead of
    being stored for a page that will never be drawn."""

    def __init__(self):
        self.messages = []

    def add(self, level, message, extra_tags=""):  # pylint: disable=unused-argument
        self.messages.append(str(message))


def run_action(request, model, name, ids, *, batch=None):
    """Run one of the page's list actions on the given rows, as its Django
    admin list would, and return what it said."""
    model_admin_ = model_admin(model)
    actions = model_admin_.get_actions(request)
    if name in _HIDDEN_ACTIONS or name not in actions:
        raise not_found()
    func = actions[name][0]
    queryset = model_admin_.get_queryset(request).filter(pk__in=ids)
    target = getattr(request, "_request", request)
    previous = getattr(target, "_messages", None)
    collected = _CollectedMessages()
    target._messages = collected  # pylint: disable=protected-access
    set_site_context(request, batch=batch, action=name)
    try:
        with transaction.atomic(using=router.db_for_write(model)):
            response = func(model_admin_, request, queryset)
    finally:
        clear_site_context(request)
        if previous is None:
            del target._messages  # pylint: disable=protected-access
        else:
            target._messages = previous  # pylint: disable=protected-access
    if response is not None:
        raise EngineError(400, "That action needs the Django admin's own page.")
    return {"messages": collected.messages}


# ── Batches ──────────────────────────────────────────────────────────────────

def _resolve(value, created):
    """Swap {"$ref": n} for the id write n created."""
    if isinstance(value, dict):
        if set(value) == {"$ref"}:
            try:
                return created[value["$ref"]]
            except (KeyError, TypeError) as exc:
                raise EngineError(400, "A write points at one that has not run.") from exc
        return {key: _resolve(item, created) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve(item, created) for item in value]
    return value


def run_batch(request, writes, *, note=""):
    """Several writes in ONE transaction, all or nothing, sharing one batch
    id (History shows them as one entry with one Undo). A later write may
    name a record an earlier one created as {"$ref": index}.

    `note` goes on each save's trail row: where the set came from ("Lab:
    <script name>", site_admin/lab_changes.py).

        [{"op": "create" | "update" | "delete" | "action", "resource": name,
          "id": ..., "body": {...}, "confirm": n, "name": action, "ids": [...]}]
    """
    if not isinstance(writes, list) or not writes:
        raise EngineError(400, "Send a list of writes.")
    batch = uuid.uuid4()
    created, results = {}, []
    with transaction.atomic():
        for index, write in enumerate(writes):
            try:
                write = _resolve(write, created)
                results.append(_run_write(request, write, batch, note))
                if write.get("op") == "create":
                    created[index] = results[-1]["id"]
            except EngineError as exc:
                exc.payload["index"] = index
                raise
    return {"batch": str(batch), "results": results}


def _run_write(request, write, batch, note=""):
    op = write.get("op")
    action = {"create": access.ADD, "update": access.CHANGE, "delete": access.DELETE,
              "action": access.CHANGE}.get(op)
    if action is None:
        raise EngineError(400, "Each write needs an op: create, update, delete or action.")
    model = resource(request, write.get("resource"), action)
    if op == "create":
        return save(request, model, None, write.get("body"), batch=batch, note=note)
    if op == "action":
        return run_action(request, model, write.get("name"), write.get("ids") or [], batch=batch)
    obj = get_object(request, model, write.get("id"))
    if op == "update":
        return save(request, model, obj, write.get("body"), batch=batch, note=note)
    return delete(request, model, obj, write.get("confirm"), batch=batch)
