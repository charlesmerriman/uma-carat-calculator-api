"""
One sitting of edits to a PvP guide, as the list of what changed: the guide's
changelog, written by the site itself (pvp_guide_changelog.py).

WHY ITS OWN TABLE, WHEN EVERY SAVE IS ALREADY A PvpGuideRevision
----------------------------------------------------------------
Revisions can't say what a sitting changed. Autosaves by one author fold into
one row, which overwrites the "before", and only the last 40 are kept. So an
entry keeps a "before" of its own (`baseline`) for as long as it is open.

FACTS, NOT SENTENCES. `changes` is what pvp_guide_changes.diff found (ids and
values), never text: the sentences are built for each reader when the guide is
read, so a line about a skill only out in Japan can be left out for one reader
and sent to another.

PRIVATE (content_snapshot.PRIVATE_MODELS): it names an editor. Off the public
payload cache's radar too (public_payload_cache._IRRELEVANT_MODELS): a row is
written on every autosave.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from .pvp_guide import PvpGuide


class PvpGuideChangelogAudience(models.TextChoices):
    """Who an entry is for. Only PUBLIC ever leaves with the guide."""
    PUBLIC = "public", "Readers"
    # A readers' entry waiting for the guide to be finished again: it keeps the
    # guide as readers last saw it finished.
    HELD = "held", "Readers, once the guide is finished again"
    # What was done while the guide was Private or under construction. Never
    # becomes public.
    INTERNAL = "internal", "Editors only"


class PvpGuideChangelogEntry(models.Model):
    guide = models.ForeignKey(PvpGuide, on_delete=models.CASCADE, related_name="changelog_entries")
    opened_at = models.DateTimeField()
    # The last save of the sitting (whether or not that save made a line), or
    # when a held entry was released. The date readers see, and what the
    # one-hour limit counts from.
    changed_at = models.DateTimeField()
    audience = models.CharField(max_length=10, choices=PvpGuideChangelogAudience.choices)
    # The guide before the sitting (pvp_guide_changes.compared), 10 to 15 KB
    # for a full guide. SET MEANS OPEN: closing an entry empties it, because nothing
    # will ever be compared with it again.
    baseline = models.JSONField(null=True, blank=True)
    # pvp_guide_changes.with_names(diff(...)), replaced on every save of the sitting.
    changes = models.JSONField(default=list, blank=True)
    # What an editor did to a line, by the line's key:
    # {"<key>": {"text": "their wording", "hidden": true, "at": when}}, either or
    # both of the first two (pvp_guide_changelog.edit_entry).
    edits = models.JSONField(default=dict, blank=True)
    # Who last touched the entry by hand. SET_NULL: the entry outlives an account.
    edited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    # The whole entry deleted by an editor (it can be put back).
    is_hidden = models.BooleanField(default=False)

    class Meta:
        ordering = ("-changed_at", "-id")
        verbose_name = "PvP guide changelog entry"
        verbose_name_plural = "PvP guide changelog entries"
        constraints = [
            # At most one open entry of each audience per guide. The guide row's
            # lock is what keeps two saves apart (pvp_guide_revisions.record);
            # this is the backstop for a writer that forgets it.
            models.UniqueConstraint(
                fields=["guide", "audience"], condition=Q(baseline__isnull=False),
                name="one_open_pvp_guide_changelog_entry",
            ),
        ]

    def __str__(self):
        return f"{self.guide} changelog, {self.changed_at:%Y-%m-%d %H:%M} ({self.get_audience_display()})"
