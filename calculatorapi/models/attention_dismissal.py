"""
"Mark as fine" on a needs-attention check (notes/admin-mode-plan.md, PR 10,
round 2's n): an editor says one record is right as it is (a window that
really has no picture yet, an event whose rewards really are zero), and it
leaves that check's count. Undo deletes the row.

`check_key` is the check's key in site_admin/attention.py (never `check`,
which would shadow Model.check()); `object_id` the record's id, or for the
"missing from the game files" checks the game id, as text. `label` is the
record's name when it was dismissed, so "Show dismissed" reads without a
query per check; it is content, never a person.

PRIVATE (content_snapshot.PRIVATE_MODELS): it names who dismissed what. Off
the public payload cache's radar (public_payload_cache._IRRELEVANT_MODELS):
nothing on /calculator-data reads it.
"""

from django.conf import settings
from django.db import models


class AttentionDismissal(models.Model):
    check_key = models.CharField(max_length=64)
    object_id = models.CharField(max_length=64)
    label = models.CharField(max_length=255, blank=True)
    dismissed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    dismissed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["check_key", "object_id"], name="attentiondismissal_once"),
        ]

    def __str__(self):
        return f"{self.check_key}: {self.label or self.object_id}"
