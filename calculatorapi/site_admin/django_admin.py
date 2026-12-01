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

The record's old values are on the form (`form.initial`, built from the record
before the post changed it), and so are each inline row's, but a removed
row is gone once `save_related` has run. So `save_related` notes the inline
rows before and after it saves them, `construct_change_message` notes the
record's fields, and the log hook writes the row from both notes. The notes
live on the request for the length of one save.

A bulk list action that calls `log_change` itself (grant_early_access) never
builds a form, so there are no field values to note: its row names the action
and the action's own message, and Undo is not offered for it.

Deletes go through `log_deletions`, which Django calls BEFORE deleting, so
each record is read whole while it still exists.

Known gap: unfold's nested inlines (rows inside an inline row, the PvP
guide's decks) are not noted. Guides keep their own history
(pvp_guide_revisions.py), which the admin page writes too.
"""

from django.forms.models import BaseModelForm

from ..models import AdminChangeSource
from . import trail

# The request attribute the notes travel in, for one save.
_NOTES = "_site_admin_trail"
NO_FIELDS_RECORDED = "Made by a list action, which does not say which fields it changed."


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


def _watch_formset(formset):
    """Read one inline formset before it saves, and return a function that
    lists its trail rows after it has. A removed row's entry is built here,
    while the row still has its id; an added row's id exists only after."""
    model = formset.model
    deleting = {id(form) for form in formset.deleted_forms} if formset.can_delete else set()
    entries, changed, added = [], [], []
    for form in formset.initial_forms:
        if id(form) in deleting:
            entries.append(trail.row(
                trail.DELETE, form.instance,
                before=trail.from_initial(model, form.initial, list(form.fields)),
            ))
        elif form.has_changed():
            names = trail.field_names(model, form.changed_data)
            changed.append((form, names, trail.from_initial(model, form.initial, names)))
    for form in formset.extra_forms:
        if id(form) not in deleting and form.has_changed():
            added.append(form)

    def finish():
        for form, names, before in changed:
            entries.append(trail.row(
                trail.CHANGE, form.instance, before=before, after=trail.snapshot(form.instance, names),
            ))
        for form in added:
            if form.instance.pk is not None:
                entries.append(trail.row(
                    trail.ADD, form.instance, after=trail.snapshot(form.instance, list(form.fields)),
                ))
        return entries

    return finish


class ChangeTrailMixin:
    """Writes an AdminChange row beside each LogEntry the Django admin writes.
    Mixed in by `with_change_trail`; see the module docstring."""

    def save_related(self, request, form, formsets, change):
        finishes = [_watch_formset(formset) for formset in formsets or ()]
        super().save_related(request, form, formsets, change)
        _notes(request)["rows"] = [entry for finish in finishes for entry in finish()]

    def construct_change_message(self, request, form, formsets, add=False):
        message = super().construct_change_message(request, form, formsets, add)
        # Not every form here is a model form: the password page's is not, and
        # it names no model field anyway.
        if isinstance(form, BaseModelForm):
            obj = form.instance
            if add:
                fields = ({}, trail.snapshot(obj, list(form.fields)))
            else:
                names = trail.field_names(type(obj), form.changed_data)
                fields = (trail.from_initial(type(obj), form.initial, names), trail.snapshot(obj, names))
            _notes(request)["fields"] = fields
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
        for obj in queryset:
            trail.record(
                actor=request.user, source=AdminChangeSource.DJANGO, obj=obj,
                action=trail.DELETE, before=trail.snapshot(obj),
            )
        return entries

    def _record(self, request, obj, action, message):
        notes = getattr(request, _NOTES, None) or {}
        if hasattr(request, _NOTES):
            delattr(request, _NOTES)
        if "fields" not in notes:
            # A list action logging for itself: no form, so no values. The
            # admin's POST names the action.
            name = request.POST.get("action", "") if request.method == "POST" else ""
            trail.record(
                actor=request.user, source=AdminChangeSource.DJANGO, obj=obj,
                action=name or action, note=message if isinstance(message, str) else "",
                undo_blocked=NO_FIELDS_RECORDED,
            )
            return
        before, after = notes["fields"]
        rows = notes.get("rows", [])
        if action == trail.CHANGE and not after and not rows:
            return  # Saved with nothing changed: Django logs it, History needn't.
        trail.record(
            actor=request.user, source=AdminChangeSource.DJANGO, obj=obj,
            action=action, before=before, after=after, rows=rows,
        )
