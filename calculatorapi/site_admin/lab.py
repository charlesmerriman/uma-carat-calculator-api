"""
The Lab's snapshot (notes/data-lab-plan.md, PR 1): every content table the
caller may open, as ONE read, so the Lab's sheet, checks and scripts work on
the whole of the data in the editor's browser and ask the server nothing more.

    GET /site-admin/lab/snapshot[?tables=skill,uma]
      -> {as_of, tables: [{resource, label, label_plural, group, count,
                           fields, computed, rows}], left_out}
    GET /site-admin/lab/as-of  -> {as_of}
    GET /site-admin/lab/dates  -> {as_of, factor, rows}  every dated row with
                                  the working behind its date (`dates`, below)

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

from datetime import timedelta

from django.db import models

from .. import free_card_event_import, gacha_import, game_data_values, predictions, story_event_import
from ..models import (
    AdminChange, BannerTimeline, CalculationConstants, ChampionsMeeting, EventKind, GameGacha,
    LeagueOfHeroes, Skill, StoryEvent, SupportCard, Uma,
)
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


def _form_fields(request, model, sample):
    """The names the table's admin form takes from this caller, or an empty
    set when they may not change the table. Asked of ONE record (the first
    row; the add form for an empty table): a page whose form differs record
    by record still has the dry run as its judge, field by field."""
    if not access.can(request, model, access.CHANGE):
        return frozenset()
    form_class = engine._form_class(  # pylint: disable=protected-access
        request, engine.model_admin(model), sample, sample is None)
    return frozenset(form_class.base_fields)


def _field_schema(field, form_fields):
    """What the Lab needs to draw, sort and describe one column."""
    schema = {
        "name": field.name,
        "label": str(field.verbose_name).capitalize() if str(field.verbose_name).islower() else str(field.verbose_name),
        "type": _field_type(field),
        # True only for a column the table's own admin form takes from this
        # caller (the engine refuses any other: "Can't be changed here"). An
        # import's column, a timestamp, a field the page keeps read-only: the
        # sheet shows it and never lets it be typed in.
        "editable": bool(field.editable) and not field.primary_key and field.name in form_fields,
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


def _date_entries(objects_by_model, overlay=None):
    """{model: {id: entry}} for the dated tables in the answer: the three
    calendars from one offset pass, and events from the same pass (their
    dates hang off the banner calendar). `overlay` is a past day's rows laid
    over the calendars (lab_replay.py); the events are then that day's too."""
    wanted = [model for model in (*DATED, StoryEvent) if model in objects_by_model]
    if not wanted:
        return {}
    if StoryEvent in objects_by_model:
        events = objects_by_model[StoryEvent]
        kinds = {kind.slug: kind for kind in EventKind.objects.all()}
        maps = predictions.build_effective_date_maps(events=events, event_kinds=kinds, overlay=overlay)
        maps[StoryEvent] = predictions.build_story_event_date_map(
            events, maps[BannerTimeline], maps[StoryEvent], kinds)
        return maps
    return predictions.build_effective_date_maps(overlay=overlay)


def _table(request, model, objects, entries):
    meta = model._meta  # pylint: disable=protected-access
    columns = _columns(model)
    computed = []
    if entries is not None:
        computed = [*COMPUTED_FIELDS, *(RULE_COMPUTED_FIELDS if model is BannerTimeline else ())]
    rows = []
    form_fields = _form_fields(request, model, next(iter(objects), None))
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
        "fields": [_field_schema(field, form_fields) for field in columns],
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
        "tables": [_table(request, model, objects[model], entries.get(model)) for model in chosen],
        "left_out": [name for name in by_name if name not in chosen_names],
    }


# ── Why this date (notes/data-lab-plan.md, PR 2 and Design 5) ────────────────
#
# The working is written by the two functions that compute the dates
# (`steps` on predictions.compute_effective_dates and apply_schedule_offsets),
# as they go. Nothing below works a date out: it reads the working and turns
# it into JSON, so the explanation cannot drift from the answer.

_DAY = timedelta(days=1)


def _days(delta):
    """A timedelta as days, to two places: what the Schedule board shows."""
    return None if delta is None else round(delta / _DAY, 2)


def _named(model, row_id, labels):
    """A row another row's working points at. Its name only when the caller
    may view its table (`labels` holds viewable tables only)."""
    return {
        "resource": registry.resource_name(model),
        "id": row_id,
        "label": labels.get(model, {}).get(row_id),
    }


def _steps_json(model, row, labels):
    """One predicted row's working as JSON, in the order the site works in:
    the anchor, the JP gap times the factor, the raw instant, the offsets on
    the way (its own number or rule among them), the snap."""
    offsets = row.get("offsets", [])
    total = sum((point["shift"] for point in offsets), timedelta())
    rule = row.get("rule")
    return {
        "anchor": {
            **_named(model, row["anchor_id"], labels),
            "jp_start": codec.plain(row["anchor_jp_start"]),
            "global_start": codec.plain(row["anchor_global_start"]),
        },
        "jp_days": _days(row["jp_gap"]),
        "factor": row["factor"],
        "factor_days": _days(row["jp_gap"] * row["factor"]),
        "raw_start": codec.plain(row["raw_start"]),
        "raw_end": codec.plain(row["raw_end"]),
        # The date before any offset, snapped: what every "at or before"
        # test in the walk reads.
        "base_start": codec.plain(row["base_start"]),
        "base_end": codec.plain(row["base_end"]),
        "offsets": [
            {**_named(point["model"], point["id"], labels), "days": _days(point["shift"]), "rule": point["rule"]}
            for point in offsets
        ],
        "offset_days": _days(total),
        "shifted_start": codec.plain(row["raw_start"] + total),
        "shifted_end": codec.plain(row["raw_end"] + total) if row["raw_end"] is not None else None,
        "rule": None if rule is None else {
            "target": codec.plain(rule["target"]),
            "own": codec.plain(rule["own"]),
            "days": _days(rule["shift"]),
        },
    }


def dates(request):
    """The answer of GET /site-admin/lab/dates (`dated`, without its maps)."""
    return dated(request)[0]


def dated(request, overlay=None):  # pylint: disable=too-many-locals
    """(the answer of GET /site-admin/lab/dates, the effective-date maps it
    was read from): every banner window, Champions
    Meeting and League of Heroes the caller may view, in calendar order, with
    its stored dates, the dates the site works out and, for a predicted row,
    the working behind them.

    All three calendars are always resolved (one offset pass spans them); a
    table the caller may not view is left out of the rows, and a row of it
    that another row's working points at is named by id only.

    `overlay` ({model: {"change": {id: row}, "add": [row], "remove": {id}}},
    each row holding `name` and the prediction's date columns) is rows laid
    over the stored ones: the answer is the calendar as it WOULD be, from the
    same functions. The Lab's dry run passes a change set not saved yet
    (lab_changes.py; a row it adds has an id below zero), and a past day
    passes that day's rows (lab_replay.py)."""
    overlay = overlay or {}
    viewable = [model for model in DATED if access.can(request, model, access.VIEW)]
    stamp = as_of()
    steps = {}
    maps = predictions.build_effective_date_maps(steps=steps, overlay=overlay)
    stored = {}
    for model in viewable:
        rows = {row["id"]: row for row in model.objects.values("name", *predictions.date_fields(model))}
        laid = overlay.get(model) or {}
        for row_id, values in (laid.get("change") or {}).items():
            if row_id in rows:
                rows[row_id] = {**rows[row_id], **values}
        for row in laid.get("add") or ():
            rows[row["id"]] = row
        # A past day (lab_replay.py): a record added since is not on it.
        for row_id in laid.get("remove") or ():
            rows.pop(row_id, None)
        stored[model] = rows
    labels = {model: {row_id: row["name"] for row_id, row in rows.items()} for model, rows in stored.items()}
    rows = []
    for model in viewable:
        resource = registry.resource_name(model)
        for row_id, row in stored[model].items():
            entry = maps[model][row_id]
            rule = entry.get("rule")
            working = steps[model].get(row_id)
            rows.append({
                "resource": resource,
                "id": row_id,
                "label": row["name"],
                "jp_start": codec.plain(row["jp_start_date"]),
                "jp_end": codec.plain(row["jp_end_date"]),
                "global_start": codec.plain(row["global_start_date"]),
                "global_end": codec.plain(row["global_end_date"]),
                "offset": row["schedule_offset_days"],
                # The rule as stored; whether it does anything is in
                # rule_offset_days (None: it can't apply, or the row is confirmed).
                "rule": None if row.get("offset_relative_to_id") is None else {
                    **_named(BannerTimeline, row["offset_relative_to_id"], labels),
                    "reference_point": row["offset_reference_point"],
                    "own_point": row["offset_own_point"],
                    "days": row["offset_relative_days"],
                },
                "starts": codec.plain(entry["start_date"]),
                "ends": codec.plain(entry["end_date"]),
                "predicted": entry["is_predicted"],
                "applied_offset_days": entry["applied_offset_days"],
                "rule_offset_days": entry["rule_offset_days"] if rule is not None else None,
                "rule_met": entry["rule_met"] if rule is not None else None,
                "steps": None if working is None else _steps_json(model, working, labels),
            })
    # Calendar order; a row with no date last, by name.
    rows.sort(key=lambda row: (row["starts"] is None, row["starts"] or "", row["resource"], row["label"]))
    return {
        "as_of": stamp,
        # Already public (GET /calculation-constants): the one constant the
        # working needs, so tier B stays closed.
        "factor": float(CalculationConstants.load().prediction_factor),
        "rows": rows,
    }, maps


# ── What the next deploy's import puts back ──────────────────────────────────
#
# Every deploy runs `import_game_data` (backend/.do/app.yaml), which sets a
# record's game columns to the game files' values again. An edit to one of
# them, on a record the import matches (it has a `game_id`), lasts until the
# next deploy; the dry run says so (lab_changes.py). Each list below is the
# set of keys the import's own function returns, and
# `test_site_admin_lab_changes` runs those functions on the committed
# snapshot to hold the lists to them.
#
# Not listed, because the import fills them only while empty or adds rows and
# never rewrites an editor's value: a story event's rewards once
# `rewards_edited` is set (the site's save sets it), `evolves_from`, links.
UMA_IMPORT_COLUMNS = (*game_data_values.UMA_GAME_COLUMNS, "global_release_at")
CARD_IMPORT_COLUMNS = ("title", "card_type", "rarity", "character_id", "group_members",
                       "effects", "unique_effect", "global_release_at")
SKILL_IMPORT_COLUMNS = ("name", "description", "description_detailed", "rarity", "group_id", "tier", "icon_id",
                        "cost", "precondition", "condition", "effects", "activate_lot", "availability",
                        "global_since_version", "jp_name", "jp_description",
                        "translated_name", "translated_description", "evolution_scenario")
IMPORT_OWNED = {Uma: UMA_IMPORT_COLUMNS, SupportCard: CARD_IMPORT_COLUMNS, Skill: SKILL_IMPORT_COLUMNS}


def import_owned(model, record):
    """The columns of `record` the deploy's import rewrites, or None when it
    leaves the record alone (no game id: the import matches on it)."""
    if model is GameGacha:  # its key IS the game's id
        return gacha_import.GAME_COLUMNS
    if getattr(record, "game_id", None) is None:
        return None
    if model is StoryEvent:
        if record.kind == story_event_import.STORY:
            return story_event_import.GAME_COLUMNS
        if record.kind in free_card_event_import.KINDS:
            return free_card_event_import.GAME_COLUMNS
        return None
    return IMPORT_OWNED.get(model)
