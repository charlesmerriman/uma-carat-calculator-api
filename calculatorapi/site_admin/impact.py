"""
"What this save changes" (notes/admin-mode-plan.md, PR 9, extra f): the
answer to an editor's unsaved values, worked out IN MEMORY. Nothing is
written, and nothing is saved and rolled back either: a rolled-back save
still drops the public payload, the skills, the PvP catalogue and the course
caches (each clears at once as well as on commit), and this runs every time
an editor pauses typing.

    POST /site-admin/<resource>/<id>/impact  {fields, inlines?}
      -> {dates, bot, removes, notes}

DATES. For a banner window, a Champions Meeting or a League of Heroes, when
the edit touches a date or the schedule offset: the three tables' date rows
are read once, the one row's values are swapped in a copy, and the same two
functions /calculator-data uses run before and after
(`predictions.compute_effective_dates` takes rows, `apply_schedule_offsets`
takes the maps; neither reads the database). The answer is every row whose
effective dates or Confirmed/Predicted state differ. One offset on one row
moves every later predicted row on all three calendars, which is why this
lists them all.

THE BOT. The same before and after maps go through the function the Discord
bot reads (`announcements.upcoming`), and each moment whose time moves is
listed, with whether the bot already claimed its post
(`discord_messages.has_message("announce:<key>")`): a claimed moment is not
posted again, which the editor needs to know before moving it. A yes or no
about the site's own post, never about a person: the second narrow answer
tier A reads from a private table (Design 2).

REMOVALS. Inline rows the edit removes: the delete preview's counts (the
players' planned rows that go with a banner).

NOTES. Fixed sentences where this version gives no count: rewards ("changes
players' projections"), the calculation constants (tier B, not reachable on
the site yet).
"""

from django.utils.dateparse import parse_datetime

from .. import announcements, discord_messages, predictions
from ..models import BannerTimeline, CalculationConstants, ChampionsMeeting, LeagueOfHeroes, StoryEvent
from . import codec, engine

DATED = {BannerTimeline: "bannertimeline", ChampionsMeeting: "championsmeeting", LeagueOfHeroes: "leagueofheroes"}
DATE_FIELDS = ("jp_start_date", "jp_end_date", "global_start_date", "global_end_date", "schedule_offset_days")
# A banner's relative offset: the form field's name -> the row key the
# prediction reads (a foreign key arrives as its id, under the field's name).
RULE_FIELDS = {
    "offset_relative_to": "offset_relative_to_id",
    "offset_reference_point": "offset_reference_point",
    "offset_own_point": "offset_own_point",
    "offset_relative_days": "offset_relative_days",
}
# How far ahead the bot's moments are compared: its own longest look-ahead.
BOT_DAYS = announcements.MAX_DAYS
REWARD_HINTS = ("carat", "ticket", "shard", "book", "payout", "in_income", "later_days_at")


def _counts_in_income(model):
    """Whether a reward edit to this record moves players' projections: the
    planner's event income is the event rows."""
    return model is StoryEvent


def _parse(fields):
    """The edit's date values as the rows hold them."""
    parsed = {}
    for name in DATE_FIELDS:
        if name not in fields:
            continue
        value = fields[name]
        if name == "schedule_offset_days":
            parsed[name] = int(value or 0)
        else:
            parsed[name] = parse_datetime(value) if isinstance(value, str) and value else None
    for name, key in RULE_FIELDS.items():
        if name not in fields:
            continue
        value = fields[name]
        if name == "offset_relative_to":
            parsed[key] = int(value) if value not in (None, "") else None
        elif name == "offset_relative_days":
            parsed[key] = int(value or 0)
        else:
            parsed[key] = value
    return parsed


def _maps(swap=None):
    """{model: effective-date map} for the three calendars, with `swap`
    ((model, id, values)) laid over one row of the copy."""
    factor = CalculationConstants.load().prediction_factor
    maps = {}
    for model in DATED:
        # The prediction's own column list, so a banner's rule is read too.
        rows = list(model.objects.values(*predictions.date_fields(model)))
        if swap and swap[0] is model:
            for row in rows:
                if row["id"] == swap[1]:
                    row.update(swap[2])
        maps[model] = predictions.compute_effective_dates(rows, prediction_factor=factor)
    predictions.apply_schedule_offsets(maps.values())
    return maps


def _dates(entry):
    return {
        "start": codec.plain(entry["start_date"]),
        "end": codec.plain(entry["end_date"]),
        "predicted": entry["is_predicted"],
    }


def _date_moves(before, after):
    names = {model: dict(model.objects.values_list("id", "name")) for model in DATED}
    moved = []
    for model, resource in DATED.items():
        for row_id, entry in after[model].items():
            old = before[model].get(row_id)
            if old is None:
                continue
            if _dates(old) != _dates(entry):
                moved.append({
                    "resource": resource,
                    "id": row_id,
                    "label": names[model].get(row_id, ""),
                    "before": _dates(old),
                    "after": _dates(entry),
                })
    moved.sort(key=lambda row: (row["after"]["start"] or "", row["resource"], row["id"]))
    return moved


def _bot_moves(request, before, after):
    old = {moment["key"]: moment for moment in announcements.upcoming(request, BOT_DAYS, maps=before)}
    new = {moment["key"]: moment for moment in announcements.upcoming(request, BOT_DAYS, maps=after)}
    moves = []
    for key in sorted(set(old) | set(new)):
        was, will = old.get(key), new.get(key)
        if was and will and was["at"] == will["at"]:
            continue
        moves.append({
            "key": key,
            "kind": (was or will)["kind"],
            "milestone": (was or will)["milestone"],
            "name": (was or will).get("name", ""),
            "before": codec.plain(was["at"]) if was else None,
            "after": codec.plain(will["at"]) if will else None,
            "claimed": discord_messages.has_message(f"announce:{key}"),
        })
    return moves


def _removed_rows(request, model, obj, body):
    """The saved rows the edit removes, through the page's own inlines."""
    edits = body.get("inlines") or {}
    removing = []
    model_admin = engine.model_admin(model)
    for formset_class, inline, prefix in engine._formset_specs(request, model_admin, obj, False):  # pylint: disable=protected-access
        ids = (edits.get(prefix) or {}).get("delete") or []
        if ids:
            # Only rows of THIS record: an id from elsewhere counts nothing.
            removing.extend(inline.model._base_manager.filter(  # pylint: disable=protected-access
                pk__in=ids, **{formset_class.fk.name: obj},
            ))
    return removing


def preview(request, model, obj, body):
    """What saving `body` over `obj` would change, writing nothing."""
    fields = body.get("fields") or {}
    answer = {"dates": [], "bot": [], "removes": None, "notes": []}
    parsed = _parse(fields) if model in DATED else {}
    if parsed:
        before = _maps()
        after = _maps((model, obj.pk, parsed))
        answer["dates"] = _date_moves(before, after)
        answer["bot"] = _bot_moves(request, before, after)
    removing = _removed_rows(request, model, obj, body)
    if removing:
        answer["removes"] = engine.delete_preview(request, removing)
    if _counts_in_income(model) and any(hint in name for name in fields for hint in REWARD_HINTS):
        answer["notes"].append("Changes players' projections from this event on.")
    if model is CalculationConstants:
        answer["notes"].append("Changes every player's projection.")
    return answer
