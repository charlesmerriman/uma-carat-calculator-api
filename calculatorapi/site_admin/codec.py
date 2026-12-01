"""
Between a Django admin form field and the JSON the site's admin sends.

Three jobs, one per direction plus the description:

  `wire_value`   a field's current value as JSON, for a read
  `raw_value`    a JSON value as the Python value the field's `clean()` takes,
                 for a write (the engine's pass-through widget hands it over)
  `field_schema` what the field is, for the site to draw an input for it

The wire format is the change trail's (trail.py), on purpose, so an Undo can
send a trail row's `before` straight back through a save:

    a foreign key     its id               many-to-many  a sorted list of ids
    a picture         its storage key      a date        "2026-12-01"
    a date and time   ISO 8601, UTC        a decimal     a string ("1.50")
    anything else     as the field holds it

WHY DATES AND TIMES NEED CARE
-----------------------------
The Django admin draws a date-and-time field as two inputs (a date and a time,
`SplitDateTimeField`), and cleans the pair. The site sends one ISO string, so
`raw_value` splits it in the site's time zone (UTC) and `wire_value` joins it
back. A plain `DateTimeField` form field takes the string as it is.
"""

import datetime
import decimal

from django import forms
from django.core.exceptions import FieldDoesNotExist
from django.db.models.fields.files import FieldFile
from django.db import models
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.html import strip_tags

from ..models.source_notes import validate_extra_links

# A foreign key's choices are listed in the schema when the other table is this
# small and has no search; past it, the site searches through a picker.
INLINE_CHOICES_MAX = 200


def _iso(value):
    if isinstance(value, datetime.datetime):
        if timezone.is_aware(value):
            value = value.astimezone(datetime.timezone.utc)
        return value.isoformat().replace("+00:00", "Z")
    return value.isoformat()


def plain(value):  # pylint: disable=too-many-return-statements
    """A Python value as JSON, by type: what `wire_value` falls back to."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return _iso(value)
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, models.Model):
        return value.pk
    if isinstance(value, FieldFile):
        return value.name or None
    if isinstance(value, (list, tuple, set, models.QuerySet)):
        return [plain(item) for item in value]
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    return str(value)


def wire_value(field, value):
    """The field's current value (a form's `initial`) as JSON."""
    if isinstance(field, forms.ModelMultipleChoiceField):
        return sorted(plain(item) for item in (value or []))
    if isinstance(field, forms.MultiValueField):
        # Initial is the joined value (a datetime); a list means a form that
        # was bound already. Either way, one ISO string out.
        if isinstance(value, (list, tuple)):
            value = field.compress(list(value)) if any(value) else None
        return plain(value)
    if isinstance(field, forms.JSONField):
        return value
    return plain(value)


def raw_value(field, wire, original_widget=None):  # pylint: disable=too-many-return-statements
    """A JSON value as what the field's clean() expects from its widget."""
    if isinstance(field, forms.SplitDateTimeField):
        if wire in (None, ""):
            return [None, None]
        moment = parse_datetime(wire) if isinstance(wire, str) else wire
        if moment is None:
            return [wire, ""]  # Not a date: let the field say so.
        if timezone.is_aware(moment):
            moment = timezone.localtime(moment)
        if original_widget is not None and hasattr(original_widget, "decompress"):
            return original_widget.decompress(moment)
        return [moment.date(), moment.time()]
    if isinstance(field, forms.ModelMultipleChoiceField):
        return [str(item) for item in (wire or [])]
    if isinstance(field, forms.ModelChoiceField):
        return "" if wire is None else str(wire)
    if isinstance(field, forms.BooleanField) and not isinstance(field, forms.NullBooleanField):
        return bool(wire)
    if isinstance(field, forms.JSONField):
        # As text, the way the admin's textarea posts it: the field treats an
        # empty list or object as "no value" unless it arrives as "[]".
        return field.prepare_value(wire)
    return wire


def initial_raw(field, value, original_widget):  # pylint: disable=too-many-return-statements
    """A field's current value (its `initial`) as the raw value a bound form
    reads back unchanged: what a save sends for every field the edit leaves
    alone."""
    if isinstance(field, forms.FileField):
        return None  # No new upload: the field keeps its file.
    if isinstance(field, forms.MultiValueField):
        if isinstance(value, (list, tuple)):
            return list(value)
        return original_widget.decompress(value) if value is not None else [None, None]
    if isinstance(field, forms.ModelMultipleChoiceField):
        return [str(plain(item)) for item in (value or [])]
    if isinstance(field, forms.ModelChoiceField):
        return "" if value is None else str(plain(value))
    if isinstance(field, forms.JSONField):
        return field.prepare_value(value)
    return value


def _choices(field):
    out = []
    for value, label in field.choices:
        if isinstance(label, (list, tuple)):  # an optgroup
            out.extend([plain(sub_value), str(sub_label)] for sub_value, sub_label in label)
        else:
            value = getattr(value, "value", value)  # ModelChoiceIteratorValue
            out.append([plain(value), str(label)])
    return out


def field_type(field, original_widget):
    """One word for the kind of input the site draws."""
    checks = (
        (forms.NullBooleanField, "boolean"),
        (forms.BooleanField, "boolean"),
        (forms.SplitDateTimeField, "datetime"),
        (forms.DateTimeField, "datetime"),
        (forms.DateField, "date"),
        (forms.TimeField, "time"),
        (forms.ImageField, "image"),
        (forms.FileField, "file"),
        (forms.ModelMultipleChoiceField, "many"),
        (forms.ModelChoiceField, "one"),
        (forms.TypedChoiceField, "choice"),
        (forms.ChoiceField, "choice"),
        (forms.IntegerField, "integer"),
        (forms.DecimalField, "number"),
        (forms.FloatField, "number"),
        (forms.JSONField, "json"),
        (forms.URLField, "url"),
        (forms.EmailField, "email"),
        (forms.SlugField, "slug"),
    )
    for form_class, name in checks:
        if isinstance(field, form_class):
            return name
    if isinstance(original_widget, forms.Textarea):
        return "textarea"
    return "text"


def _is_link_list(model, name):
    """A JSON field whose model validator holds it to a list of {label, url}
    (SourceNotes.extra_links): the site draws label and address rows for it
    instead of a JSON box. Keyed on the validator, so the input's shape is
    the shape the save enforces."""
    try:
        model_field = model._meta.get_field(name)  # pylint: disable=protected-access
    except FieldDoesNotExist:
        return False
    return validate_extra_links in getattr(model_field, "validators", ())


def field_schema(name, field, original_widget, *, resource_for=None, picker_fields=(), model=None):  # pylint: disable=too-many-arguments
    """What the site needs to draw an input for one form field.

    `resource_for(model)` names the admin resource a foreign key points at
    when that table can be searched (so the site opens a picker), or None.
    """
    kind = field_type(field, original_widget)
    if kind == "json" and model is not None and _is_link_list(model, name):
        kind = "links"
    schema = {
        "name": name,
        "type": kind,
        "label": str(field.label or name.replace("_", " ").capitalize()),
        "help": strip_tags(str(field.help_text or "")),
        "required": bool(field.required),
        "locked": False,
    }
    if getattr(field, "max_length", None):
        schema["max_length"] = field.max_length
    for bound in ("min_value", "max_value"):
        if getattr(field, bound, None) is not None:
            schema[bound] = plain(getattr(field, bound))
    if kind == "choice":
        schema["choices"] = _choices(field)
    elif kind in ("one", "many"):
        related = field.queryset.model
        resource = resource_for(related) if resource_for else None
        if resource:
            schema["resource"] = resource
        else:
            choices = _choices(field)
            schema["choices"] = [choice for choice in choices if choice[0] not in ("", None)][:INLINE_CHOICES_MAX]
    elif kind in ("image", "file") and model is not None:
        model_field = model._meta.get_field(name)  # pylint: disable=protected-access
        upload_to = getattr(model_field, "upload_to", "")
        schema["folder"] = upload_to if isinstance(upload_to, str) else ""
        schema["pickable"] = name in picker_fields
    return schema
