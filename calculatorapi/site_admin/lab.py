"""
The Lab's snapshot (notes/data-lab-plan.md, PR 1): every content table the
caller may open, as ONE read, so the Lab's sheet, checks and scripts work on
the whole of the data in the editor's browser and ask the server nothing more.

    GET /site-admin/lab/snapshot[?tables=skill,uma]
      -> {as_of, tables: [{resource, label, label_plural, group, count,
                           fields, computed, rows}], left_out}
    GET /site-admin/lab/as-of  -> {as_of}

WHAT A ROW HOLDS. Its id, its label (what the record is called, `str()` of
it), its picture's address when it has one (`picture`, the picker's rule:
the row's own `image`), and every stored column in the change trail's format
(trail.py, codec.py):
a foreign key is its id, a picture its storage key, a decimal a string. So a
value read here can be sent straight back through a save.

Beside the stored columns, a dated row (a banner window, a Champions Meeting,
a League of Heroes, an event) carries what the site WORKS OUT from them, under
`computed`: the dates players see, and whether they are confirmed. They come
from the one function /calculator-data reads
(`predictions.build_effective_date_maps`), never from a second sum here.

TIER A ONLY, AND ONLY WHAT THE CALLER MAY VIEW. A table is in the answer when
`access.can(request, model, "view")` says so: the one gate. Tier B (accounts,
plans, supporters, the constants) is never in it, unlocked or not: a script
works on this snapshot, and a script never reads a person (plan, Design 7).

NOT CACHED, ON PURPOSE. The plan had it cached under the "site-admin" alias.
Measured on 2026-12-03 against a copy of the content: 24 tables, 4.8 MB as
JSON and about 100 ms to read, of which Skill alone is 3.2 MB. That cache has
eight slots in a 0.5 GB container; a cached copy would hold megabytes there to
save a tenth of a second for the few people who open the Lab. So it is read
fresh, and the three big tables (HEAVY) are left out unless asked for by name.

`as_of` is the newest change-trail row's id. Every admin write leaves one, so
the Lab asks the small route for it and reads the snapshot again when it moves.
"""

from django.db import models

from .. import predictions
from ..models import AdminChange, BannerTimeline, ChampionsMeeting, EventKind, LeagueOfHeroes, StoryEvent
from . import access, codec, engine, registry, tiers

# Left out of the snapshot unless named in `?tables=`: together they are nine
# tenths of its size (module docstring), and the dates, the ledger and the
# checks need none of them.
HEAVY = frozenset({"skill", "supportcard", "uma"})

# The three calendars one offset pass resolves together.
DATED = (BannerTimeline, ChampionsMeeting, LeagueOfHeroes)

# What a dated row carries under `computed`, and how the Lab names each.
COMPUTED_FIELDS = (
    {"name": "starts", "label": "Starts", "type": "datetime"},
    {"name": "ends", "label": "Ends", "type": "datetime"},
    {"name": "predicted", "label": "Predicted", "type": "boolean"},
    {"name": "applied_offset_days", "label": "Offset applied (days)", "type": "number"},
)
# A banner window's rule, as the offset pass left it (schedule_offsets.py).
RULE_COMPUTED_FIELDS = (
    {"name": "rule_offset_days", "label": "Rule works out to (days)", "type": "number"},
    {"name": "rule_met", "label": "Rule met", "type": "boolean"},
)

# What a row holds beside its columns.
ROW_KEYS = frozenset({"id", "label", "picture", "computed"})

# UmaTL's English, wherever it is stored: the brief a script hands to an AI
# tool must never hold it (the owner's rule), so each such column is marked
# here, once, for the web to leave out. A test pins this to the models.
TRANSLATED_PREFIX = "translated_"


def as_of():
    """The newest change-trail row's id (0 before the first)."""
    return AdminChange.objects.order_by("-id").values_list("id", flat=True).first() or 0


def models_for(request):
    """Every tier A table with an admin page the caller may view, in the
    Library's order, then any content table the Library does not list."""
    ordered = list(registry.library_models())
    for section in registry.SECTIONS:
        ordered.extend(model for model in section.models() if model not in ordered)
    return [
        model for model in ordered
        if registry.is_resource(model)
        and tiers.tier_for(model) == tiers.CONTENT
        and model is not AdminChange
        and access.can(request, model, access.VIEW)
    ]


def _plain_many(model):
    """Many-to-many fields with no table of their own between: the ones a
    form sets as a list of ids (trail.editable_field_names draws the same line)."""
    return [
        field for field in model._meta.many_to_many  # pylint: disable=protected-access
        if field.remote_field.through._meta.auto_created  # pylint: disable=protected-access
    ]


def _field_type(field):  # pylint: disable=too-many-return-statements
    """One word for a model field's kind, in codec.field_type's vocabulary."""
    if field.many_to_many:
        return "many"
    if field.many_to_one or field.one_to_one:
        return "one"
    if field.choices:
        return "choice"
    checks = (
        (models.BooleanField, "boolean"),
        (models.DateTimeField, "datetime"),
        (models.DateField, "date"),
        (models.TimeField, "time"),
        (models.ImageField, "image"),
        (models.FileField, "file"),
        (models.IntegerField, "integer"),
        (models.DecimalField, "number"),
        (models.FloatField, "number"),
        (models.JSONField, "json"),
        (models.TextField, "textarea"),
    )
    for field_class, name in checks:
        if isinstance(field, field_class):
            return name
    return "text"


def _field_schema(field):
    """What the Lab needs to draw, sort and describe one column."""
    schema = {
        "name": field.name,
        "label": str(field.verbose_name).capitalize() if str(field.verbose_name).islower() else str(field.verbose_name),
        "type": _field_type(field),
        # False for a column no admin form sets (an import's, a timestamp):
        # the sheet shows it and never lets it be typed in.
        "editable": bool(field.editable) and not field.primary_key,
    }
    if schema["type"] in ("one", "many"):
        related = field.related_model
        schema["resource"] = registry.resource_name(related) if registry.is_resource(related) else None
    if schema["type"] == "choice":
        schema["choices"] = [[codec.plain(value), str(label)] for value, label in field.flatchoices]
    if field.name.startswith(TRANSLATED_PREFIX):
        schema["translated"] = True
    return schema


def _columns(model):
    """The stored columns of a table, the primary key left out (a row names
    its id once), then its plain many-to-many fields."""
    meta = model._meta  # pylint: disable=protected-access
    return [field for field in meta.concrete_fields if not field.primary_key] + _plain_many(model)


def _value(field, obj):
    """One stored value in the trail's format."""
    if field.many_to_many:
        # Read from the prefetch (`_rows`), so this is no query per row.
        return sorted(item.pk for item in getattr(obj, field.name).all())
    if field.many_to_one or field.one_to_one:
        return getattr(obj, field.attname)
    return codec.plain(field.value_from_object(obj))


def _computed(entry, with_rule):
    """A dated row's worked-out values, from its effective-date entry."""
    if entry is None:
        return None
    values = {
        "starts": codec.plain(entry.get("start_date")),
        "ends": codec.plain(entry.get("end_date")),
        "predicted": bool(entry.get("is_predicted")),
        "applied_offset_days": codec.plain(entry.get("applied_offset_days", 0)),
    }
    if with_rule:
        has_rule = entry.get("rule") is not None
        values["rule_offset_days"] = codec.plain(entry.get("rule_offset_days")) if has_rule else None
        values["rule_met"] = entry.get("rule_met") if has_rule else None
    return values


def _objects(request, model):
    """The table's records as its Django admin page lists them, with each
    foreign key joined (a record's label often reads one) and each plain
    many-to-many prefetched."""
    queryset = engine.model_admin(model).get_queryset(request)
    # Nullable or not: select_related() with no names skips nullable keys.
    joins = [
        field.name for field in model._meta.concrete_fields  # pylint: disable=protected-access
        if field.many_to_one or field.one_to_one
    ]
    if joins:
        queryset = queryset.select_related(*joins)
    many = [field.name for field in _plain_many(model)]
    if many:
        queryset = queryset.prefetch_related(*many)
    return list(queryset)


def _date_entries(objects_by_model):
    """{model: {id: entry}} for the dated tables in the answer: the three
    calendars from one offset pass, and events from the same pass (their
    dates hang off the banner calendar)."""
    wanted = [model for model in (*DATED, StoryEvent) if model in objects_by_model]
    if not wanted:
        return {}
    if StoryEvent in objects_by_model:
        events = objects_by_model[StoryEvent]
        kinds = {kind.slug: kind for kind in EventKind.objects.all()}
        maps = predictions.build_effective_date_maps(events=events, event_kinds=kinds)
        maps[StoryEvent] = predictions.build_story_event_date_map(
            events, maps[BannerTimeline], maps[StoryEvent], kinds)
        return maps
    return predictions.build_effective_date_maps()


def _table(model, objects, entries):
    meta = model._meta  # pylint: disable=protected-access
    columns = _columns(model)
    computed = []
    if entries is not None:
        computed = [*COMPUTED_FIELDS, *(RULE_COMPUTED_FIELDS if model is BannerTimeline else ())]
    rows = []
    for obj in objects:
        # ROW_KEYS: no column may be called one of these (a test checks).
        row = {"id": obj.pk, "label": str(obj), "picture": engine._image_url(obj)}  # pylint: disable=protected-access
        for field in columns:
            row[field.name] = _value(field, obj)
        if entries is not None:
            row["computed"] = _computed(entries.get(obj.pk), model is BannerTimeline)
        rows.append(row)
    return {
        "resource": registry.resource_name(model),
        "label": str(meta.verbose_name),
        "label_plural": str(meta.verbose_name_plural),
        "group": registry.group_of(model),
        "count": len(rows),
        "fields": [_field_schema(field) for field in columns],
        "computed": computed,
        "rows": rows,
    }


def snapshot(request, names=None):
    """The answer of GET /site-admin/lab/snapshot. `names` is the `?tables=`
    list: given, only those tables (a heavy one included when named); left
    out, every table but the heavy ones, which are listed under `left_out`."""
    allowed = models_for(request)
    by_name = {registry.resource_name(model): model for model in allowed}
    if names is None:
        chosen = [model for name, model in by_name.items() if name not in HEAVY]
    else:
        # A name the caller may not view is as absent as one that does not
        # exist: nothing says which.
        chosen = [by_name[name] for name in names if name in by_name]
    chosen_names = {registry.resource_name(model) for model in chosen}
    # Read before the rows: a write landing in between then shows as a newer
    # `as_of` on the next ask, and the snapshot is read again.
    stamp = as_of()
    objects = {model: _objects(request, model) for model in chosen}
    entries = _date_entries(objects)
    return {
        "as_of": stamp,
        "tables": [_table(model, objects[model], entries.get(model)) for model in chosen],
        "left_out": [name for name in by_name if name not in chosen_names],
    }
