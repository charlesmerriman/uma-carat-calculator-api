"""
Where a record's facts came from, and the team's notes on it: the JP and
Global announcement links, any other sources, and a notes box
(notes/admin-mode-plan.md, PR 8; Daptrius's ask in the Carat Data Sheet post).

AN ABSTRACT CLASS, so the records that need it carry the same four fields
and cannot drift: BannerTimeline, ChampionsMeeting and LeagueOfHeroes (a
field on a CM belongs on a LoH too: .claude/rules/backend-models.md). Not
GameEvent: the Carat Data Sheet rework replaces it with typed events, which
will inherit this class and get links and notes with no other work.

EDITORS' DATA, NEVER PUBLIC. No public serializer lists these fields (each
lists its fields by name), and a test pins that /calculator-data carries
none of them. They are shown in both admins only.
"""

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import models

EXTRA_LINKS_MAX = 20
_url = URLValidator(schemes=["http", "https"])


def validate_extra_links(value):
    """A list of {"label": text, "url": an http(s) address}, at most 20."""
    if not isinstance(value, list):
        raise ValidationError("A list of links.")
    if len(value) > EXTRA_LINKS_MAX:
        raise ValidationError(f"At most {EXTRA_LINKS_MAX} links.")
    for index, link in enumerate(value, start=1):
        if not isinstance(link, dict) or set(link) - {"label", "url"} or not isinstance(link.get("url"), str):
            raise ValidationError(f"Link {index}: a label and an address.")
        if not isinstance(link.get("label", ""), str) or len(link.get("label", "")) > 120:
            raise ValidationError(f"Link {index}: a label of 120 characters at most.")
        try:
            _url(link["url"])
        except ValidationError as exc:
            raise ValidationError(f"Link {index}: not a web address.") from exc


class SourceNotes(models.Model):
    jp_link = models.URLField(
        "JP source", max_length=500, blank=True,
        help_text="Where the JP dates or details were announced.",
    )
    global_link = models.URLField(
        "Global source", max_length=500, blank=True,
        help_text="Where global announced it, once it has.",
    )
    extra_links = models.JSONField(
        "Other sources", default=list, blank=True, validators=[validate_extra_links],
        help_text='Any other links, as [{"label": "...", "url": "https://..."}].',
    )
    editor_notes = models.TextField(
        "Editor notes", blank=True,
        help_text="For the team only. Never shown on the site.",
    )

    class Meta:
        abstract = True

    def source_list(self):
        """Every link the record names, JP and Global first, each as
        {"label", "url"}: the site editor's link buttons and its "Open all
        sources" list. Defensive about extra_links' shape, since only the
        form's validator enforces it (a shell write could skip it)."""
        links = []
        if self.jp_link:
            links.append({"label": "JP source", "url": self.jp_link})
        if self.global_link:
            links.append({"label": "Global source", "url": self.global_link})
        for link in self.extra_links or []:
            if isinstance(link, dict) and isinstance(link.get("url"), str) and link["url"]:
                links.append({"label": link.get("label") or "Link", "url": link["url"]})
        return links

    def source_count(self):
        """How many sources the record names: the list column's figure."""
        return len(self.source_list())
