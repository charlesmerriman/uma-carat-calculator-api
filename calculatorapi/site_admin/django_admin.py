"""
The Django admin's half of the change trail: every save and delete made in
the Django admin writes an AdminChange row, so History is one list whichever
admin was used.

HOW IT REACHES EVERY PAGE
-------------------------
CalculatorAdminSite.register (admin_site.py) passes every admin class through
`with_change_trail`, which mixes ChangeTrailMixin in front of it for this
app's tables. Nothing per page: a new admin page cannot forget it, and
test_site_admin_gate pins that every registered page has it.

WHERE THE VALUES COME FROM
--------------------------
Django calls these hooks in this order on a save, inside one transaction:

    save_model                 the record is saved
    save_related               its many-to-manys and inline rows are saved
    construct_change_message   Django's own summary of the save
    log_addition / log_change  Django's LogEntry, and here, the trail row

`save_model` reads the record from the database just before it is saved: the
honest "before". The form's own list of changed fields is not enough, since
some writes never show up in it: a picture picked from the library arrives
through a hidden input, and a hook can set a field no form shows (a story
event's `rewards_edited`). So after the save the whole record is read again
and every field that differs is kept. Inline rows are compared the same way,
from each row form's starting values, and a removed row is noted in
`save_related` before it is deleted, while it still has its id. The notes
live on the request for the length of one save.

A list action that saves rows itself calls `log_change` with a short message
(grant_early_access, the moderation actions, the guide visibility actions,
Mark live). No form, so no field values: its row names the action and the
message, and Undo is not offered for it.

Deletes go through `log_deletions`, which Django calls BEFORE deleting, so
each record is read whole while it still exists.

NOT RECORDED YET: the import tools (the Patreon sync and CSV, Import courses,
Link courses) write through their own functions; they get rows of their own
(source "import") when they move to the site (notes/admin-mode-plan.md,
release 4). Unfold's nested inlines (the PvP guide's deck slots) are not
compared either; guides keep their own history (pvp_guide_revisions.py).
"""

from django.forms.models import BaseInlineFormSet, BaseModelForm

from ..models import AdminChangeSource
from . import trail

# The request attribute the notes travel in, for one save.
_NOTES = "_site_admin_trail"
# The request attribute the site's engine sets around its writes (site_context).
_CONTEXT = "_site_admin_context"
NO_FIELDS_RECORDED = "Made by a list action, which does not say which fields it changed."


def set_site_context(request, **context):
    """Called by the site's engine before it drives a save through the admin's
    hooks: the trail rows that save writes say `source: site`, and carry the
    batch, an Undo's `reverts` and action name, and why Undo is blocked. Set
    on the underlying Django request, which the API's request object hands
    every attribute it does not have itself."""
    target = getattr(request, "_request", request)
    setattr(target, _CONTEXT, {"source": AdminChangeSource.SITE, **context})


def clear_site_context(request):
    target = getattr(request, "_request", request)
    if hasattr(target, _CONTEXT):
        delattr(target, _CONTEXT)


def _context(request):
    return getattr(request, _CONTEXT, None) or {"source": AdminChangeSource.DJANGO}


def recorded_change(request):
    """The id of the trail row the site's save just wrote, or None (a save
    that changed nothing writes none). Read by the engine before it clears
    the context, so the site's Ctrl+Z undoes exactly that row."""
    target = getattr(request, "_request", request)
    return (getattr(target, _CONTEXT, None) or {}).get("recorded")


def with_change_trail(model, admin_class):
    """`admin_class`, with ChangeTrailMixin in front of it when `model` is
    one the trail records. The subclass keeps the class's name and module so
    nothing that prints it changes."""
    if not trail.is_trailed(model) or issubclass(admin_class, ChangeTrailMixin):
        return admin_class
    return type(admin_class.__name__, (ChangeTrailMixin, admin_class), {
        "__module__": admin_class.__module__,
        "__qualname__": admin_class.__qualname__,
        "__doc__": admin_class.__doc__,
    })


def _notes(request):
    notes = getattr(request, _NOTES, None)
    if notes is None:
        notes = {}
        setattr(request, _NOTES, notes)
    return notes


def _differences(before, after):
    """(before, after), cut down to the fields whose values differ."""
    names = [name for name in after if before.get(name) != after[name]]
    return {name: before.get(name) for name in names}, {name: after[name] for name in names}


def _row_field_names(formset, form):
    """The model fields a row form shows, bar the link to the parent record
    (the row's place, which the trail row already says)."""
    names = trail.field_names(formset.model, list(form.fields))
    if isinstance(formset, BaseInlineFormSet):
        names = [name for name in names if name != formset.fk.name]
    return names


def _watch_formset(formset):
    """Read one inline formset before it saves, and return a function that
    lists its trail rows after it has."""
    model = formset.model
    deleting = {id(form) for form in formset.deleted_forms} if formset.can_delete else set()
    entries, changed, added = [], [], []
    for form in formset.initial_forms:
        if id(form) in deleting:
            entries.append(trail.row(
                trail.DELETE, form.instance,
                before=trail.from_initial(model, form.initial, _row_field_names(formset, form)),
            ))
        elif form.has_changed():
            names = _row_field_names(formset, form)
            changed.append((form, names, trail.from_initial(model, form.initial, names)))
    for form in formset.extra_forms:
        if id(form) not in deleting and form.has_changed():
            added.append(form)

    def finish():
        for form, names, before in changed:
            before, after = _differences(before, trail.snapshot(form.instance, names))
            if after:
                entries.append(trail.row(trail.CHANGE, form.instance, before=before, after=after))
        for form in added:
            if form.instance.pk is not None:
                entries.append(trail.row(
                    trail.ADD, form.instance,
                    after=trail.snapshot(form.instance, _row_field_names(formset, form)),
                ))
        return entries

    return finish


class ChangeTrailMixin:
    """Writes an AdminChange row beside each LogEntry the Django admin writes.
    Mixed in by `with_change_trail`; see the module docstring."""

    def save_model(self, request, obj, form, change):
        if change and obj.pk is not None:
            saved = type(obj)._base_manager.filter(pk=obj.pk).first()  # pylint: disable=protected-access
            if saved is not None:
                _notes(request)["before"] = trail.snapshot(saved)
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        finishes = [_watch_formset(formset) for formset in formsets or ()]
        super().save_related(request, form, formsets, change)
        _notes(request)["rows"] = [entry for finish in finishes for entry in finish()]

    def construct_change_message(self, request, form, formsets, add=False):
        message = super().construct_change_message(request, form, formsets, add)
        notes = _notes(request)
        if not isinstance(form, BaseModelForm):
            # The password page: not a model form, and a gate field anyway
            # (tier C). Django's own history has it; the trail leaves it out.
            notes["fields"] = ({}, {})
        elif add:
            notes["fields"] = ({}, trail.snapshot(form.instance))
        else:
            notes["fields"] = _differences(notes.pop("before", {}), trail.snapshot(form.instance))
        return message

    def log_addition(self, request, obj, message):
        entry = super().log_addition(request, obj, message)
        self._record(request, obj, trail.ADD, message)
        return entry

    def log_change(self, request, obj, message):
        entry = super().log_change(request, obj, message)
        self._record(request, obj, trail.CHANGE, message)
        return entry

    def log_deletions(self, request, queryset):
        entries = super().log_deletions(request, queryset)
        context = _context(request)
        for obj in queryset:
            trail.record(
                actor=request.user, source=context["source"], obj=obj,
                action=trail.DELETE, before=trail.snapshot(obj), batch=context.get("batch"),
            )
        return entries

    def _record(self, request, obj, action, message):
        notes = getattr(request, _NOTES, None) or {}
        if hasattr(request, _NOTES):
            delattr(request, _NOTES)
        context = _context(request)
        common = {"actor": request.user, "source": context["source"], "obj": obj,
                  "batch": context.get("batch")}
        if "fields" not in notes:
            # A list action logging for itself: no form, so no values. The
            # list's POST names the action; a page button's does not; the
            # site's engine names it in the context.
            name = context.get("action") or (
                request.POST.get("action", "") if request.method == "POST" else "")
            context["recorded"] = trail.record(
                **common, action=name or action,
                note=message if isinstance(message, str) else "",
                undo_blocked=NO_FIELDS_RECORDED,
            ).pk
            return
        before, after = notes["fields"]
        rows = notes.get("rows", [])
        if action == trail.CHANGE and not after and not rows:
            return  # Saved with nothing changed: Django logs it, History needn't.
        context["recorded"] = trail.record(
            **common, action=context.get("action") or action, before=before, after=after,
            rows=rows, reverts=context.get("reverts"),
            undo_blocked=context.get("undo_blocked", ""),
            # Where a batch came from (the Lab's publish), when it says.
            note=context.get("note") or "",
        ).pk
