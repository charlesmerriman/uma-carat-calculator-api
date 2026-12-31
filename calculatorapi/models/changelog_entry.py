from urllib.parse import quote

from django.db import models
from django.utils import timezone

class ChangelogEntry(models.Model):
    title = models.CharField(max_length=255, null=False)
    # Optional short version label (e.g. "v1.2"); shown as a badge when filled.
    version = models.CharField(max_length=50, blank=True)
    # A patch note is a whole-day event, so a plain date is enough.
    date = models.DateField()
    # Stable identifier for entries authored in calculatorapi/data/changelog.yaml
    # and written by `manage.py sync_changelog`. Entries created by hand in the
    # admin leave it empty and are never touched by that command.
    #
    # NULL rather than "" for those: `unique` permits any number of NULLs but
    # only one empty string, so a blank default would turn the SECOND
    # hand-written entry into an IntegrityError. See save() below.
    key = models.SlugField(
        max_length=100, unique=True, null=True, blank=True,
        help_text=(
            "Leave blank. A key means this entry is written in the repository "
            "(calculatorapi/data/changelog.yaml) and edits made here are replaced "
            "on the next deploy — edit the file instead."
        ),
    )

    # The entry's words, free-written (calculatorapi/changelog_notes.py says what
    # the text may hold). Blank on every entry from before it existed: those
    # keep their ChangelogChange rows, and the page draws them as it always has.
    notes = models.TextField(
        # `db_default` for an insert from the version before, during a deploy
        # or after a rollback.
        blank=True, default="", db_default="",
        help_text=(
            "Plain text, with a few marks. '- ' starts a line, two spaces and '- ' a line under "
            "the one above, '## ' a heading, and an empty line a new paragraph. **Two stars** make "
            "words bold, and [words](/app/timeline) links to a page. When this is filled in, the "
            "old lines below are not shown."
        ),
    )

    # When the entry first appeared on the site: the bell's "changelog
    # updated" news. Not `date`, which is the day the release is ABOUT and
    # often days before sync_changelog creates the row at deploy. Set by
    # save() on creation; blank on entries older than the bell.
    created_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        # Proper-noun casing (default capfirst would render "Changelog entrys").
        verbose_name = "Changelog Entry"
        verbose_name_plural = "Changelog Entries"

    def save(self, *args, **kwargs):
        # A blank admin field submits "", which the unique constraint allows
        # exactly once. Normalise it to NULL here rather than on the form, so
        # every write path — admin, shell, tests, sync_changelog — agrees.
        if not self.key:
            self.key = None
        if self._state.adding and self.created_at is None:
            self.created_at = timezone.now()
        return super().save(*args, **kwargs)

    @property
    def anchor(self):
        """What names this entry in a link: /changelog#v3.5, or its key, or its
        id for one written by hand with no version. The page, the bell and the
        Discord post all read it from here."""
        return self.version or self.key or str(self.pk)

    @property
    def path(self):
        """The page, open at this entry."""
        return f"/changelog#{quote(self.anchor, safe='')}"

    def __str__(self):
        return str(self.title)
