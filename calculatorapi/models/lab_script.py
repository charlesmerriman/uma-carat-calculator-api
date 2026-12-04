"""
A script an editor saved in the Lab for the team to use (notes/data-lab-plan.md,
PR 12): its name, its text, and who saved it.

THE SERVER STORES THE TEXT AND NEVER RUNS IT. A saved script runs only in the
browser of whoever opens it, inside the Lab's cage (a sandboxed frame with no
network and no sign-in token), and whatever it proposes still waits in Review
like any other Lab change. So this table is a shared notebook, nothing more.

`kind` is `script` (run when an editor presses Run) or `check` (PR 13: run,
read-only, when Checks opens). Because a check runs without anyone pressing
anything, only the person who saved a script, or a superuser, may change or
remove it (site_admin/lab_scripts.py).

The caps live HERE, on the fields, and the routes call `full_clean()`: there
is no serializer and no Django admin page, so the model is the one place a
limit can sit.

PRIVATE (content_snapshot.PRIVATE_MODELS): it names who saved what, and it is
the editors' tooling, not site content. It is not a tier A table (the Lab's
snapshot and the change trail never see it), it follows AttentionDismissal's
shape instead: a tooling table behind its own gated routes. Off the public
payload cache's radar (public_payload_cache._IRRELEVANT_MODELS): nothing on
/calculator-data reads it.
"""

from django.conf import settings
from django.core.validators import MaxLengthValidator
from django.db import models

# The same cap the web puts on a text value a script hands back.
SOURCE_MAX = 20_000
NAME_MAX = 80


class LabScriptKind(models.TextChoices):
    SCRIPT = "script", "Script"
    CHECK = "check", "Check"


class LabScript(models.Model):
    name = models.CharField(max_length=NAME_MAX)
    kind = models.CharField(max_length=16, choices=LabScriptKind.choices, default=LabScriptKind.SCRIPT)
    # A TextField's max_length is not enforced by the database or by
    # full_clean(), so the cap is a validator.
    source = models.TextField(validators=[MaxLengthValidator(SOURCE_MAX)])
    saved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at", "-id")
        verbose_name = "Lab script"

    def __str__(self):
        return self.name
