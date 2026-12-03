from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from .source_notes import SourceNotes


class BannerCategory(models.TextChoices):
    """What kind of banner window this is.

    Mirrors the "Banner Type" column (BC) of the source Google Sheet's Timeline
    tab, so the two can be diffed when auditing parity. The sheet's codes map:

        1  -> STANDARD              105 rows
        2  -> RACE_PREP_SUPPORT      32 rows
       -2  -> GOLDEN_WEEK_REVIVAL     4 rows
        0  -> RERUN                   2 rows
       -1  -> (no member)            46 rows

    Sheet code -1 deliberately has no member here: those rows are Champions
    Meetings and Leagues of Heroes, which are their own models on our side and
    never become BannerTimeline rows. A parity harness has to know that or it
    will report 46 phantom missing banners.

    NOTE the name. Elsewhere in the codebase "banner type" already means
    Uma-vs-Support (`initialBannerType`, `bannerKey(bannerType, id)`, the
    `banner-type-tab--uma` CSS class). This is a different axis entirely, so it
    is "category" to keep the two from colliding in the same component.
    """

    STANDARD = "standard", "Standard"
    RACE_PREP_SUPPORT = "race_prep_support", "Race prep support rerun"
    GOLDEN_WEEK_REVIVAL = "golden_week_revival", "Golden Week revival"
    RERUN = "rerun", "Rerun"


class BannerTimeline(SourceNotes):
    name = models.CharField(max_length=255)
    # Presentation and filtering only — nothing in the projection math reads
    # this. The timeline card keys its chrome (accent, label, column layout) off
    # the category, but how many tiles fit per row stays derived from the actual
    # card count, so a miscategorised row still renders every card it has.
    banner_category = models.CharField(
        max_length=32,
        choices=BannerCategory.choices,
        default=BannerCategory.STANDARD,
        help_text="What kind of banner window this is. Drives the timeline "
                  "card's layout and the category filter. Leave as Standard "
                  "unless this is a revival, a rerun, or a race-prep support batch.",
    )
    # JP server dates: always known well in advance (JP runs banners first).
    # Nullable so historical rows migrated from the old schema (which only had
    # confirmed global dates) can be backfilled gradually in the admin.
    jp_start_date = models.DateTimeField(blank=True, null=True)
    jp_end_date = models.DateTimeField(blank=True, null=True)
    # Global server dates: only filled once the banner is officially confirmed
    # (~1 month out). When null, the global dates are predicted from the JP
    # dates (see calculatorapi/predictions.py).
    global_start_date = models.DateTimeField(blank=True, null=True)
    global_end_date = models.DateTimeField(blank=True, null=True)
    # Manual correction to the JP-based prediction, for when global slips its
    # schedule. Pushes this row AND every dated row after it (banners, Champions
    # Meetings and League of Heroes alike) forward by this many days; offsets
    # stack. Ignored entirely once this row's global dates are confirmed — see
    # calculatorapi/predictions.py.
    schedule_offset_days = models.IntegerField(
        default=0,
        blank=True,
        verbose_name="schedule offset (days)",
        help_text="Days to push this and every later date forward. Leave at 0 unless "
                  "global has slipped its schedule. Ignored once global dates are confirmed.",
    )
    # A RELATIVE offset (notes/relative-offsets-plan.md): "this banner's end
    # lands N days after that banner's end". The offset pass works out the
    # number that makes it true, a decimal, and cascades it to every later row
    # exactly like schedule_offset_days. A banner has a rule or a plain number,
    # never both (clean()). Ignored once this banner's global dates are
    # confirmed, like the plain number.
    offset_relative_to = models.ForeignKey(
        "self",
        # PROTECT: deleting the reference would silently drop the rule and move
        # every later predicted date. The editor clears the rule first.
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="offset_dependents",
        verbose_name="relative to banner",
        help_text="The banner this one is placed against. It must start earlier on JP.",
    )
    offset_reference_point = models.CharField(
        max_length=5,
        choices=[("start", "its start"), ("end", "its end")],
        default="end",
        verbose_name="counting from that banner's",
    )
    offset_own_point = models.CharField(
        max_length=5,
        choices=[("start", "this banner's start"), ("end", "this banner's end")],
        default="end",
        verbose_name="place",
    )
    offset_relative_days = models.IntegerField(
        default=0,
        blank=True,
        verbose_name="days after",
        help_text="Days after that date; negative for before. 0 with end and end means "
                  "the two banners end on the same day.",
    )
    image = models.ImageField(upload_to="banner_timelines/", blank=True, null=True)
    # When an editor first filled global_start_date: the bell's "banner
    # confirmed" news (notes/comment-notifications-plan.md, Design 7). Set by
    # save() below, never typed. Blank on every row confirmed before the bell
    # existed, so old banners never make news.
    global_confirmed_at = models.DateTimeField(blank=True, null=True, editable=False)

    def clean(self):
        """A relative offset must point BACKWARDS: its reference starts on an
        earlier JP day. The offset pass walks the calendar in date order, so a
        reference at or after this banner would be moved by this banner's own
        offset, and the rule could never be met. The pass also skips such a
        rule if dates drift after the save (schedule_offsets._rule_offset)."""
        super().clean()
        reference = self.offset_relative_to
        if reference is None:
            return
        errors = {}
        if self.schedule_offset_days:
            errors["schedule_offset_days"] = (
                "Use either a relative offset or a plain number of days, not both. "
                "Set this to 0 to keep the relative offset."
            )
        if self.pk is not None and reference.pk == self.pk:
            errors["offset_relative_to"] = "A banner can't be placed relative to itself."
        elif self.jp_start_date is not None and (
            reference.jp_start_date is None
            or reference.jp_start_date.date() >= self.jp_start_date.date()
        ):
            errors["offset_relative_to"] = "Pick a banner that starts on an earlier day on JP."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        """Stamp global_confirmed_at the first time the Global start is filled
        in: on a new row that arrives confirmed, or on an existing row whose
        stored start was blank. A row confirmed before the column existed
        keeps a blank stamp, so editing it later never makes old news."""
        if self.global_start_date is not None and self.global_confirmed_at is None:
            was_blank = self._state.adding or (
                type(self).objects.filter(pk=self.pk, global_start_date__isnull=True).exists()
            )
            if was_blank:
                self.global_confirmed_at = timezone.now()
                if kwargs.get("update_fields") is not None:
                    kwargs["update_fields"] = {*kwargs["update_fields"], "global_confirmed_at"}
        super().save(*args, **kwargs)

    def __str__(self):
        return str(self.name) if self.name else "Unnamed Timeline"
