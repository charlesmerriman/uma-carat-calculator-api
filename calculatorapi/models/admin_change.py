"""
One write an admin made: who, when, from where, to which record, and what
changed. The change trail behind Admin mode's History and Undo
(notes/admin-mode-plan.md, Design 5).

WHAT WRITES ONE
---------------
Every admin write, whichever admin made it, through site_admin/trail.py:

  * the Django admin's saves and deletes (site_admin/django_admin.py, mixed
    into every app model's admin by CalculatorAdminSite.register, so no page
    can forget it);
  * the site's own admin routes (from the next PR on).

Django's own LogEntry is still written beside it, so the Django admin's
History pages keep working. This row is the richer one: it holds the values,
so it can be read as "what was it before" and, later, put back.

WHAT IT HOLDS, AND WHAT IT NEVER HOLDS
--------------------------------------
`before` and `after` are {field name: value} for the fields that changed (the
whole record on an add or a delete). `rows` is the inline rows the same save
added, changed or removed, each kept whole on its side, so a removed row can
be put back. Values are JSON (a foreign key is its id, a picture its storage
path, a date an ISO string).

For a record that is NOT content (tier B or C in site_admin/tiers.py: an
account, a supporter, a player's plan) the row keeps field NAMES and on/off
values only, and its label is "User #93", never the handle: no email, name
or handle is ever copied in here. Authors are shown by handle at read time
through `actor`, never stored as text.

PRIVATE (content_snapshot.PRIVATE_MODELS): it names who did what, so it never
leaves production in a content snapshot. Off the public payload cache's radar
too (public_payload_cache._IRRELEVANT_MODELS): it is written on every admin
save and is never part of the catalogue.
"""

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils import timezone


class AdminChangeSource(models.TextChoices):
    """Where a write came from."""
    SITE = "site", "The site's admin"
    DJANGO = "django", "The Django admin"
    IMPORT = "import", "An import"


class AdminChange(models.Model):
    # Who. SET_NULL: the history outlives an account. Shown by handle when the
    # list is read, never copied into the row.
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    source = models.CharField(max_length=10, choices=AdminChangeSource.choices)

    # Which record. A content type and an id rather than a foreign key, since
    # it can be any of the app's tables. SET_NULL on the content type: a table
    # dropped from the app takes nothing else with it.
    content_type = models.ForeignKey(
        ContentType, on_delete=models.SET_NULL, null=True, related_name="+",
    )
    object_id = models.CharField(max_length=64)
    # What the record was called at the time ("Kitasan Black"), so a deleted
    # record still reads as something. Neutral ("User #93") for a record that
    # is not content; see the module docstring.
    object_label = models.CharField(max_length=200, blank=True)

    # "add", "change", "delete", "revert", or the name of the admin action
    # that made the write ("grant_early_access").
    action = models.CharField(max_length=64)
    before = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder)
    after = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder)
    # [{model, id, op, label, before, after}] for the inline rows the same save
    # touched (a banner in its window, a skill row on an uma).
    rows = models.JSONField(default=list, blank=True, encoder=DjangoJSONEncoder)
    # A short line the writer gave instead of fields ("Granted early access.").
    note = models.CharField(max_length=200, blank=True)

    # Rows written by one batch share this, so History shows them as one entry
    # with one Undo ("Confirmed dates on 6 banners").
    batch = models.UUIDField(null=True, blank=True, db_index=True)
    # The row an Undo put back. Its own row, so an Undo is in the history too.
    reverts = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="reverted_by",
    )
    # Why Undo is not offered for this row, in words History shows. Blank
    # means it is offered. A delete is never undone: deleting a banner also
    # deletes the players' planned rows on it.
    undo_blocked = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        verbose_name = "admin change"
        verbose_name_plural = "admin changes"
        indexes = [
            # A record's own history: "its last changes" on its editor.
            models.Index(fields=["content_type", "object_id", "-created_at"], name="adminchange_record"),
        ]

    def __str__(self):
        return f"{self.action} {self.object_label or self.object_id} ({self.get_source_display()})"
