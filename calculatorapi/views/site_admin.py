"""
Admin mode's API: staff reading and writing the site's content from the site
(notes/admin-mode-plan.md, Design 4). The work is in calculatorapi/site_admin/;
these views only gate, parse and answer.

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

All IsAuthenticated, then the gate: Admin mode switched on and an active
staff account (site_admin.access). Anyone else, and any resource the caller
may not open, gets the same 404 as a path that does not exist, so nobody
learns which tables or ids are there. Tier A resources only until the
authenticator unlock (release 3).
"""

from functools import wraps

from django.contrib.contenttypes.models import ContentType
from django.core.paginator import Paginator
from rest_framework import permissions, status
from rest_framework.decorators import api_view, parser_classes, permission_classes, throttle_classes
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from calculatorapi.models import AdminChange
from calculatorapi.site_admin import access, engine, images, impact, pickers, registry, tiers, undo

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


class SiteAdminWriteThrottle(_WritesOnlyThrottle):
    """Saves, deletes and batches. Each save drops the public payload, so a
    runaway client is capped well above what a person can click."""
    scope = "site_admin"


class SiteAdminActionThrottle(_WritesOnlyThrottle):
    """List actions and uploads: heavier, rarer."""
    scope = "site_admin_action"


def _gate(view):
    """Admin mode on, and an active staff account; else the 404 every other
    refusal looks like. Engine refusals come back as their own answers."""

    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not access.is_site_admin(request.user):
            return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
        try:
            return view(request, *args, **kwargs)
        except engine.EngineError as exc:
            return Response(exc.payload, status=exc.status)

    return wrapped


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
            "tier": tiers.tier_for(model),
            "can": {action: access.can(request, model, action)
                    for action in (access.VIEW, access.ADD, access.CHANGE, access.DELETE)},
            "actions": engine.actions_for(request, model) if access.can(request, model, access.CHANGE) else [],
        })
    return Response({"sections": access.sections_for(request), "resources": resources})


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
    return Response(engine.list_rows(request, model))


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
    ids = request.data.get("ids") or []
    if not isinstance(ids, list) or not ids:
        raise engine.EngineError(400, "Pick at least one row.")
    return Response(engine.run_action(request, model, name, ids))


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
