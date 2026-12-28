"""
Admin mode's API: staff reading and writing the site's content from the site
(notes/admin-mode-plan.md, Design 4). The work is in calculatorapi/site_admin/;
these views only gate, parse and answer.

POST   /site-admin/unlock                        {code} the authenticator code, for {unlock, expires_at}
GET    /site-admin/schema                        what this account can open
GET    /site-admin/<resource>                    the list (q, o, p, filters)
GET    /site-admin/<resource>/new                the add form
POST   /site-admin/<resource>                    create          400 {error, errors}
GET    /site-admin/<resource>/<id>               one record, its rows, version, changes
PATCH  /site-admin/<resource>/<id>               save            409 {error, current}
GET    /site-admin/<resource>/<id>/delete        what a delete takes with it
POST   /site-admin/<resource>/<id>/impact        {fields, inlines?} what a save would change
DELETE /site-admin/<resource>/<id>               {confirm: total}  409 {code, preview}
POST   /site-admin/<resource>/actions/<name>     {ids} a list action
GET    /site-admin/pick/<resource>?q=&ids=       picker search, with pictures
GET    /site-admin/images?prefix=                the picture library
POST   /site-admin/images                        multipart {prefix, file}
POST   /site-admin/batch                         {writes: [...]} all or nothing
GET    /site-admin/changes?resource=&id=&p=      the change trail
POST   /site-admin/changes/<id>/revert           Undo one change
POST   /site-admin/changes/batch/<uuid>/revert   Undo a whole batch, as one
GET    /site-admin/search?q=                     the command bar's record search
GET    /site-admin/game-files/gachas             support gachas the site has no banner for
GET    /site-admin/game-files/race/<resource>/<n> a CM's or LoH's course and conditions
POST   /site-admin/<resource>/actions/set-field  {ids, field, value, preview} one field on many rows
GET    /site-admin/attention[?dismissed=1]       what needs attention (or what was marked fine)
POST   /site-admin/attention/<check>/<id>        Mark as fine
DELETE /site-admin/attention/<check>/<id>        its Undo
GET    /site-admin/bot-preview                   the Discord bot's posts, the next 14 days
GET    /site-admin/<resource>?attention=<check>  a check's rows, as the list
GET    /site-admin/lab/snapshot[?tables=a,b]     every content table the caller may view, in one read
GET    /site-admin/lab/as-of                     the newest change's id: has the snapshot gone stale
GET    /site-admin/lab/dates                     every dated row, with the working behind its date
POST   /site-admin/lab/dry-run                   {writes, as_of?} what a change set would do; writes nothing
POST   /site-admin/lab/publish                   {writes, note?} the set as one batch; never removes

All IsAuthenticated, then the gate: Admin mode switched on and an active
staff account (site_admin.access). Anyone else, and any resource the caller
may not open, gets the same 404 as a path that does not exist, so nobody
learns which tables or ids are there. Then the authenticator code: every
route but the one that takes it answers `403 {code: "code_required"}` without
proof of one in X-Admin-Unlock, reads included (site_admin/unlock.py). Tier A
resources only: the people and settings tables (tier B) are still closed.
"""

from functools import wraps

from django.contrib.contenttypes.models import ContentType
from django.core.paginator import Paginator
from django.utils.dateparse import parse_date
from rest_framework import permissions, status
from rest_framework.decorators import api_view, parser_classes, permission_classes, throttle_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from calculatorapi import announcements, discord_messages
from calculatorapi.models import AdminChange, BannerTimeline
from calculatorapi.site_admin import (
    access, attention, bulk, engine, game_files, images, impact, lab, lab_changes, lab_replay, lab_scripts, lists,
    pickers, registry, search, tiers, undo, unlock,
)

NOT_FOUND = {"error": "Not found."}
CHANGES_PER_PAGE = 50


class _WritesOnlyThrottle(UserRateThrottle):
    """DRF throttles every method a view takes, and the list, record and
    picture routes answer reads too. The budget is for writes: browsing the
    tables and opening records never spends it, or an editor clicking through
    the library would be refused at Save."""

    def allow_request(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        return super().allow_request(request, view)


class LabDryRunThrottle(UserRateThrottle):
    """The Lab's dry run: it writes nothing, so it does not spend the write
    budget, but each one validates up to a whole change set's forms."""
    scope = "site_admin_lab_check"


class SiteAdminWriteThrottle(_WritesOnlyThrottle):
    """Saves, deletes and batches. Each save drops the public payload, so a
    runaway client is capped well above what a person can click."""
    scope = "site_admin"


class SiteAdminActionThrottle(_WritesOnlyThrottle):
    """List actions and uploads: heavier, rarer."""
    scope = "site_admin_action"


def _staff_gate(view):
    """Admin mode on, and an active staff account; else the 404 every other
    refusal looks like. Engine refusals come back as their own answers. Used
    alone only by the route that takes the code: every other is `_gate`d."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not access.is_site_admin(request.user):
            return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
        try:
            return view(request, *args, **kwargs)
        except engine.EngineError as exc:
            return Response(exc.payload, status=exc.status)

    return wrapped


def _gate(view):
    """`_staff_gate`, then the authenticator code (site_admin/unlock.py).
    Refused before the view runs, so the same request can be sent again after
    the code with nothing done twice."""

    @_staff_gate
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not unlock.is_open(request):
            return Response(unlock.CODE_REQUIRED, status=status.HTTP_403_FORBIDDEN)
        return view(request, *args, **kwargs)

    return wrapped


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@_staff_gate
def site_admin_unlock(request):
    """The authenticator code for this browser. No throttle of its own: the
    authenticator's wait doubles after each wrong code, per account, and is
    stored (site_admin/unlock.py)."""
    code = request.data.get("code") if isinstance(request.data, dict) else None
    answer_status, body = unlock.issue(request, code)
    return Response(body, status=answer_status, headers={"Cache-Control": "no-store"})


# ── What this account can open ───────────────────────────────────────────────

@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
def site_admin_schema(request):
    resources = []
    for model in admin_models():
        if not access.can(request, model, access.VIEW):
            continue
        meta = model._meta  # pylint: disable=protected-access
        resources.append({
            "name": registry.resource_name(model),
            "label": str(meta.verbose_name),
            "label_plural": str(meta.verbose_name_plural),
            "section": registry.section_of(model),
            # The overhaul's shape, beside the old one (registry.py): the page
            # the table is listed on, its group in the Library, and how many
            # rows it holds (the Django admin's own queryset for it).
            "page": registry.page_of(model),
            "group": registry.group_of(model),
            "count": engine.model_admin(model).get_queryset(request).count(),
            "tier": tiers.tier_for(model),
            "can": {action: access.can(request, model, action)
                    for action in (access.VIEW, access.ADD, access.CHANGE, access.DELETE)},
            "actions": engine.actions_for(request, model) if access.can(request, model, access.CHANGE) else [],
            "bulk": bulk.fields_for(model) if access.can(request, model, access.CHANGE) else [],
        })
    return Response({
        "sections": access.sections_for(request),
        "pages": access.pages_for(request),
        "groups": _groups(resources),
        "resources": resources,
    })


def _groups(resources):
    """The Library's groups in the order they are drawn, each with its tables'
    names in its own order (registry.GROUPS). A table this account cannot
    open is left out, and so is a group left empty."""
    viewable = {item["name"] for item in resources}
    groups = []
    for group in registry.GROUPS:
        names = [name.lower() for name in group.model_names if name.lower() in viewable]
        if names:
            groups.append({"key": group.key, "label": group.label, "resources": names})
    return groups


def admin_models():
    """Every resource, in the panel's section order."""
    models = []
    for section in registry.SECTIONS:
        models.extend(section.models())
    return [model for model in models if registry.is_resource(model)]


# ── One resource ─────────────────────────────────────────────────────────────

@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([SiteAdminWriteThrottle])
@_gate
def site_admin_list(request, resource):
    if request.method == "POST":
        model = engine.resource(request, resource, access.ADD)
        return Response(engine.save(request, model, None, request.data), status=status.HTTP_201_CREATED)
    model = engine.resource(request, resource, access.VIEW)
    key = request.query_params.get("attention")
    if key:
        ids = attention.ids_for(key, model)
        if ids is None:
            raise engine.EngineError(400, "That check isn't one of this table's.")
        return Response(lists.list_rows(request, model, attention=(key, ids)))
    return Response(lists.list_rows(request, model))


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
def site_admin_new(request, resource):
    model = engine.resource(request, resource, access.ADD)
    return Response(engine.read(request, model))


@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([SiteAdminWriteThrottle])
@_gate
def site_admin_record(request, resource, object_id):
    if request.method == "PATCH":
        model = engine.resource(request, resource, access.CHANGE)
        obj = engine.get_object(request, model, object_id)
        return Response(engine.save(request, model, obj, request.data))
    if request.method == "DELETE":
        model = engine.resource(request, resource, access.DELETE)
        obj = engine.get_object(request, model, object_id)
        return Response(engine.delete(request, model, obj, request.data.get("confirm")))
    model = engine.resource(request, resource, access.VIEW)
    return Response(engine.read(request, model, engine.get_object(request, model, object_id)))


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
def site_admin_timeline_events(request):
    """The events the Timeline does NOT show, for Admin view to draw beside
    the shown ones (notes/carat-data-sheet-plan.md, PR 8): each in the public
    row's shape, with its resolved dates and the banner it would sit under,
    and every event's stored switch (null: automatic). Never cached and never
    public: only a site admin who may view events gets an answer."""
    from ..models import EventKind, StoryEvent  # pylint: disable=import-outside-toplevel
    from .. import predictions, timeline_visibility  # pylint: disable=import-outside-toplevel
    from .story_event import StoryEventSerializer  # pylint: disable=import-outside-toplevel

    if not access.can(request, StoryEvent, access.VIEW):
        return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    hidden = list(timeline_visibility.hidden_events().prefetch_related("cards__support_card", "cards__uma"))
    dates = predictions.resolve_event_dates(hidden)
    banners = predictions.build_effective_date_maps()[predictions.BannerTimeline]
    placements = timeline_visibility.banner_placements(hidden, dates, banners)
    placed = [event for event in hidden if event.id in placements]
    kinds = {kind.slug: kind for kind in EventKind.objects.all()}
    rows = StoryEventSerializer(
        placed, many=True,
        context={"effective_dates": dates, "placements": placements, "kinds": kinds, "request": request},
    ).data
    switches = dict(StoryEvent.objects.values_list("id", "show_on_timeline"))
    return Response({"hidden": rows, "switches": {str(key): value for key, value in switches.items()}})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
def site_admin_delete_preview(request, resource, object_id):
    model = engine.resource(request, resource, access.DELETE)
    obj = engine.get_object(request, model, object_id)
    return Response(engine.delete_preview(request, [obj]))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@_gate
def site_admin_impact(request, resource, object_id):
    """What saving these values would change, worked out in memory: writes
    nothing (site_admin/impact.py). Not throttled as a write, since it is
    not one; the editor asks it as the editor types."""
    model = engine.resource(request, resource, access.CHANGE)
    obj = engine.get_object(request, model, object_id)
    return Response(impact.preview(request, model, obj, request.data or {}))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([SiteAdminActionThrottle])
@_gate
def site_admin_action(request, resource, name):
    model = engine.resource(request, resource, access.CHANGE)
    if name == "set-field":
        return Response(bulk.set_field(request, model, request.data or {}))
    ids = request.data.get("ids") or []
    if not isinstance(ids, list) or not ids:
        raise engine.EngineError(400, "Pick at least one row.")
    return Response(engine.run_action(request, model, name, ids))


# ── Needs attention ──────────────────────────────────────────────────────────

@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
def site_admin_attention(request):
    """Every check this account may see (site_admin/attention.py), each with
    whether it may mark rows fine; `?dismissed=1`, the rows marked fine."""
    if request.query_params.get("dismissed"):
        visible = {check.key for check in attention.CHECKS if access.can(request, check.model, access.VIEW)}
        return Response({"dismissed": [row for row in attention.dismissed() if row["check"] in visible]})
    answer = attention.answer()
    checks = []
    for entry in answer["checks"]:
        model = attention.BY_KEY[entry["key"]].model
        if access.can(request, model, access.VIEW):
            checks.append({**entry, "can_dismiss": access.can(request, model, access.CHANGE)})
    return Response({"checks": checks, "built_at": answer["built_at"]})


@api_view(["POST", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([SiteAdminWriteThrottle])
@_gate
def site_admin_attention_dismiss(request, check_key, object_id):
    """Mark one row of one check as fine, or (DELETE) take that back."""
    check = attention.BY_KEY.get(check_key)
    if check is None or not access.can(request, check.model, access.CHANGE):
        return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    object_id = str(object_id)
    if request.method == "DELETE":
        attention.undismiss(check, object_id)
        return Response(status=status.HTTP_204_NO_CONTENT)
    entry = next(entry for entry in attention.answer()["checks"] if entry["key"] == check.key)
    item = next((item for item in entry["items"] if attention.item_key(check, item) == object_id), None)
    label = (item.get("label") or item.get("name") or "") if item else ""
    attention.dismiss(request, check, object_id, label)
    return Response({"dismissed": True}, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
def site_admin_bot_preview(request):
    """The Discord bot's moments for the next 14 days, from the function its
    own route serves (announcements.upcoming), each with whether its post is
    already claimed. Read for Today; the bot's own keys stay the bot's."""
    moments = announcements.upcoming(request, attention.SOON.days)
    claimed = discord_messages.recorded_keys(f"announce:{moment['key']}" for moment in moments)
    return Response({"moments": [
        {
            "key": moment["key"],
            "kind": moment["kind"],
            "milestone": moment["milestone"],
            "name": moment.get("name", ""),
            "at": moment["at"].isoformat(),
            "predicted": moment["predicted"],
            "claimed": f"announce:{moment['key']}" in claimed,
        }
        for moment in moments
    ]})


# ── Pickers and pictures ─────────────────────────────────────────────────────

@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
def site_admin_pick(request, resource):
    model = engine.resource(request, resource, access.VIEW)
    ids = [item for item in (request.query_params.get("ids") or "").split(",") if item]
    return Response({"results": pickers.pick(request, model, request.query_params.get("q", ""), ids)})


@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated])
@parser_classes([MultiPartParser, FormParser, JSONParser])
@throttle_classes([SiteAdminActionThrottle])
@_gate
def site_admin_images(request):
    if request.method == "POST":
        return Response(
            images.upload(request, request.data.get("prefix"), request.data.get("file")),
            status=status.HTTP_201_CREATED,
        )
    return Response(images.listing(
        request, request.query_params.get("prefix"), refresh=request.query_params.get("refresh") == "1"))


# ── Batches and the trail ────────────────────────────────────────────────────

@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([SiteAdminWriteThrottle])
@_gate
def site_admin_batch(request):
    return Response(engine.run_batch(request, request.data.get("writes")))


def _filter_changes(rows, params):
    """History's own filters (notes/admin-overhaul-plan.md): who (`by`, a
    handle), where it was made (`source`), how far back (`since`, a date) and
    a word in the record's name (`q`). Each narrows the rows the caller may
    already see; none can widen them, and a value that means nothing matches
    nothing instead of being ignored."""
    by = (params.get("by") or "").strip()
    if by:
        rows = rows.filter(actor__username=by)
    source = (params.get("source") or "").strip()
    if source:
        rows = rows.filter(source=source)
    since = parse_date((params.get("since") or "").strip())
    if since:
        rows = rows.filter(created_at__date__gte=since)
    elif params.get("since"):
        rows = rows.none()
    query = (params.get("q") or "").strip()
    if query:
        rows = rows.filter(object_label__icontains=query)
    return rows


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
def site_admin_changes(request):
    """The change trail, newest first, for the records this account may view
    (tier A only until the unlock: a row about an account, a supporter or a
    plan is not listed)."""
    visible = [
        ContentType.objects.get_for_model(model)
        for model in admin_models()
        if tiers.tier_for(model) == tiers.CONTENT and access.can(request, model, access.VIEW)
    ]
    rows = AdminChange.objects.filter(content_type__in=visible).select_related("actor", "content_type")
    resource = request.query_params.get("resource")
    if resource:
        model = engine.resource(request, resource, access.VIEW)
        rows = rows.filter(content_type=ContentType.objects.get_for_model(model))
        if request.query_params.get("id"):
            rows = rows.filter(object_id=request.query_params["id"])
    if request.query_params.get("batch"):
        rows = rows.filter(batch=request.query_params["batch"])
    rows = _filter_changes(rows, request.query_params)
    page = Paginator(rows, CHANGES_PER_PAGE).get_page(request.query_params.get("p"))
    return Response({
        "results": [engine.serialize_change(row, request.user) for row in page],
        "page": page.number,
        "pages": page.paginator.num_pages,
        "count": page.paginator.count,
    })


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([SiteAdminWriteThrottle])
@_gate
def site_admin_revert(request, change_id):
    return Response(undo.revert(request, change_id, request.data.get("confirm_removals")))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([SiteAdminWriteThrottle])
@_gate
def site_admin_revert_batch(request, batch_id):
    return Response(undo.revert_batch(request, batch_id))


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
def site_admin_game_gachas(request):
    """Support gachas in the game's files the site has no banner for, each a
    draft for an editor to review (site_admin/game_files.py). Reads the
    committed snapshots; writes nothing."""
    if not access.can(request, BannerTimeline, access.ADD):
        return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    return Response({"gachas": game_files.support_gachas_not_on_site()})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
def site_admin_game_race(request, resource, number):
    """A CM's or LoH's course and conditions by its number, from the race links."""
    model = engine.resource(request, resource, access.VIEW)
    values = game_files.race_draft(registry.resource_name(model), number)
    if values is None:
        return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    return Response({"values": values})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
def site_admin_search(request):
    return Response({"groups": search.search(request, request.query_params.get("q", ""))})


# ── The Lab (notes/data-lab-plan.md) ─────────────────────────────────────────

def _lab_gate(view):
    """The Lab's page is open to this account (registry.PAGES), on top of the
    gate every route has; each table in an answer is still asked for one by
    one (`access.can`), so this only spares a caller with no content at all
    an empty answer."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if "lab" not in access.pages_for(request):
            return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
        return view(request, *args, **kwargs)

    return wrapped


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
@_lab_gate
def site_admin_lab_snapshot(request):
    tables = request.query_params.get("tables")
    names = None if tables is None else [name for name in tables.split(",") if name]
    day = request.query_params.get("as_of")
    if day is not None:
        # A past day, rebuilt from the change trail (site_admin/lab_replay.py). Read-only.
        return Response(lab_replay.snapshot(request, names, day))
    return Response(lab.snapshot(request, names))


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
@_lab_gate
def site_admin_lab_as_of(request):
    # `earliest_day`: the first past day the time machine can show (None: none yet).
    return Response({"as_of": lab.as_of(), "earliest_day": lab_replay.earliest_day()})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@_gate
@_lab_gate
def site_admin_lab_dates(request):
    day = request.query_params.get("as_of")
    if day is not None:
        return Response(lab_replay.dates(request, day))
    return Response(lab.dates(request))


@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([SiteAdminWriteThrottle])
@_gate
@_lab_gate
def site_admin_lab_scripts(request):
    """The team's saved scripts (site_admin/lab_scripts.py): everyone's, or
    (POST) one more. The text is stored, never run here."""
    if request.method == "POST":
        return Response(lab_scripts.create(request, request.data), status=status.HTTP_201_CREATED)
    return Response(lab_scripts.listing(request))


@api_view(["PATCH", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([SiteAdminWriteThrottle])
@_gate
@_lab_gate
def site_admin_lab_script(request, script_id):
    """Change or remove one saved script: its saver's or a superuser's to do."""
    script = lab_scripts.get(script_id)
    if request.method == "DELETE":
        lab_scripts.remove(request, script)
        return Response(status=status.HTTP_204_NO_CONTENT)
    return Response(lab_scripts.update(request, script, request.data))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([LabDryRunThrottle])
@_gate
@_lab_gate
def site_admin_lab_dry_run(request):
    """What a change set would do, checked by the forms and saved nowhere
    (site_admin/lab_changes.py)."""
    return Response(lab_changes.dry_run(request, request.data.get("writes"), request.data.get("as_of")))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([SiteAdminWriteThrottle])
@_gate
@_lab_gate
def site_admin_lab_publish(request):
    """A change set, saved as one batch. Creates and updates only: the guard
    in lab_changes refuses a set that removes anything."""
    return Response(lab_changes.publish(request, request.data.get("writes"), request.data.get("note") or ""))
