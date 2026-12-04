"""
The Lab's shared scripts (notes/data-lab-plan.md, PR 12): list, save, change
and remove `LabScript` rows. The routes are in views/site_admin.py, behind the
gate every site admin route has and the Lab's own (`_lab_gate`).

WHAT THIS MODULE DECIDES

  * WHO SAVED IT is the caller, set here on every write and never read from
    the request body. So the name beside a script is always whoever wrote the
    text that is stored, and nobody can save a script under another's name.
  * WHO MAY CHANGE OR REMOVE ONE: the person who saved it, or a superuser.
    A `check` runs in every editor's browser when Checks opens, without
    anyone pressing Run; if any editor could rewrite any script, one account
    could change what runs in everyone else's Lab. Another editor reads it,
    runs it, and saves a copy of their own.
  * THE BOUNDS: the model's own caps through `full_clean()`, and CAP rows.

WHAT IT DOES NOT DO

  * Run anything. The text is stored and handed back. It only ever runs in a
    browser, in the Lab's cage, and what it proposes goes through Review.
  * Leave a trail row. A script is the editors' tooling, not site content,
    like a "Mark as fine" (attention.py). A trail row per save would also
    move the Lab's `as_of` and make every open Lab read its snapshot again.
    So the row is the only record: an overwritten or removed script is gone.
"""

from django.core.exceptions import ValidationError

from ..models import LabScript
from . import engine

# How many scripts the team can keep. A person fills this by hand in years;
# a runaway client cannot fill the table.
CAP = 200

NOT_YOURS = "Only the person who saved this script, or an owner, can change it. Save a copy of your own instead."
WRITABLE = ("name", "kind", "source")


def may_change(user, script):
    """Whether `user` may change or remove `script`: its saver, or a superuser.
    A script whose saver's account is gone is a superuser's."""
    return bool(user.is_superuser or (script.saved_by_id is not None and script.saved_by_id == user.pk))


def _row(script, user):
    return {
        "id": script.pk,
        "name": script.name,
        "kind": script.kind,
        "source": script.source,
        # By handle, read now, like "Show dismissed": never a copy kept beside the row.
        "by": script.saved_by.username if script.saved_by else None,
        "mine": script.saved_by_id is not None and script.saved_by_id == user.pk,
        "can_change": may_change(user, script),
        "updated_at": script.updated_at.isoformat(),
    }


def listing(request):
    """Everyone's scripts, the newest save first."""
    scripts = LabScript.objects.select_related("saved_by")
    return {"scripts": [_row(script, request.user) for script in scripts], "cap": CAP}


def get(script_id):
    script = LabScript.objects.select_related("saved_by").filter(pk=script_id).first()
    if script is None:
        raise engine.not_found()
    return script


def _apply(request, script, data):
    """Put the body's fields on `script`, name the caller as its saver, check
    it against the model's own limits and save it."""
    if not isinstance(data, dict):
        raise engine.EngineError(400, "Send the script as an object.")
    for name in WRITABLE:
        if name in data:
            value = data[name]
            if not isinstance(value, str):
                message = "This must be text."
                raise engine.EngineError(400, f"{name}: {message}", [{"path": name, "message": message}])
            setattr(script, name, value.strip() if name == "name" else value)
    script.saved_by = request.user
    try:
        script.full_clean()
    except ValidationError as exc:
        errors = [
            {"path": field, "message": message}
            for field, messages in exc.message_dict.items() for message in messages
        ]
        raise engine.EngineError(400, errors[0]["message"], errors) from exc
    script.save()
    return _row(script, request.user)


def create(request, data):
    if LabScript.objects.count() >= CAP:
        raise engine.EngineError(400, f"The team can keep {CAP} scripts. Remove one first.", code="cap")
    return _apply(request, LabScript(), data)


def update(request, script, data):
    if not may_change(request.user, script):
        raise engine.EngineError(403, NOT_YOURS)
    return _apply(request, script, data)


def remove(request, script):
    if not may_change(request.user, script):
        raise engine.EngineError(403, NOT_YOURS)
    script.delete()


def forget_accounts(user_ids):
    """Take these accounts' names off the scripts they saved (account deletion
    and purge_user_pii, through gallery.erase_users). The scripts stay: they
    are the team's tooling and hold nothing about the person."""
    LabScript.objects.filter(saved_by_id__in=list(user_ids)).update(saved_by=None)
