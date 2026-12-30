from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models

from .anniversary_event import AnniversaryEvent
from .banner_timeline import BannerTimeline


CARD_TYPE_CHOICES = [
    ("uma", "★3 Uma"),
    ("support", "SSR Support"),
]

# What a paid banner sells. A new kind also needs its rules on the web side:
# frontend/src/utils/paidBanner.ts is the one place that reads this.
KIND_STEP_UP = "step_up"
KIND_SCOUT = "scout"
KIND_STAMP = "stamp"
KIND_CHOICES = [
    (KIND_STEP_UP, "Select Step-Up"),
    (KIND_SCOUT, "Guaranteed scout"),
    (KIND_STAMP, "Stamp Banner"),
]

# A Stamp Banner has three sheets of ten stamps. A 5-pull rolls at least one
# stamp, and so does the guaranteed 10-pull each full sheet unlocks; the third of
# those closes the banner. With the worst luck the 30 stamps take 30 rolls, two of
# them the first two 10-pulls: 28 x 5 pulls + 3 x 10 = 170.
STAMP_MOST_PULLS = 170

# The most ONE of each kind can take, in what its number counts: steps in a full
# climb, one scout (a one-step ladder), a Stamp Banner's pulls.
MOST_PER_BANNER = {KIND_STEP_UP: 5, KIND_SCOUT: 1, KIND_STAMP: STAMP_MOST_PULLS}

# What `UserPlannedBanner.number_of_pulls` counts on a row of each kind.
UNITS = {KIND_STEP_UP: "steps", KIND_SCOUT: "scouts", KIND_STAMP: "pulls"}


class BannerStepUp(models.Model):
    """A banner that takes paid carats only: a Select Step-Up, a guaranteed
    scout or a Stamp Banner (`kind`). The model is named after the first of them.

    A SCOUT
    -------
    One 10-pull with a guaranteed ★3 or SSR, at a flat price
    (`CalculationConstants.paid_scout_cost`), each sold once. `banner_count` is
    how many the batch sells, so 10 distance sets are one row with a count of
    10 and their names in `groups`. A scout has no ten picks, no odds and not
    always a campaign. Everything below about the ladder and the picks is a
    step-up's; the dates, the one row per card type and the paid carats are
    every kind's.

    A STAMP BANNER
    --------------
    Pulls at a flat price (`CalculationConstants.stamp_pull_cost`), each 5-pull
    giving 1 to 5 stamps at the chances in `stamp_odds`. Ten stamps unlock a
    10-pull with a guaranteed SSR, at the same price a pull, and the third one
    closes the banner (STAMP_MOST_PULLS). A plan on it counts real PULLS, so
    they join a plan's pull total. One row is one banner: `banner_count` is 1.
    No picks and, like a scout, not always a campaign.

    WHAT A STEP-UP IS
    -----------------
    The player picks 10 cards from the back catalogue (everything released on JP
    on or before the campaign's `jp_cutoff_date`), then climbs a five-step
    ladder of 10-pulls at 500/700/1000/1300/1500 paid carats. Steps 3 and 4
    guarantee a random one of their 10; step 5 guarantees the one they choose.
    5,000 paid carats buys 50 pulls, against 7,500 at the normal rate.

    WHY IT IS A PEER OF BannerUma / BannerSupport
    ---------------------------------------------
    It carries the same `banner_timeline` FK as they do, which is the whole
    reason this feature is tractable: income in the projection is a pure
    function of a banner's end date, so every date, ordering and income path
    resolves a step-up through exactly the same code as its siblings. Only the
    SPEND half of the engine branches.

    WHEN IT ENDS ON A DAY OF ITS OWN
    --------------------------------
    The game keeps some paid banners open after the ordinary banner they opened
    with. `jp_end_date` and `global_end_date` hold that end, and both empty
    means the window's. The start, the delays and the prediction are the
    window's either way: income still needs one date per row, worked out one
    way. So `predictions.paid_banner_dates` is the ONE place that applies these
    two columns. Ask it for a paid banner's dates, and never look its window up
    in the date map yourself.

    WHY banner_timeline IS EXPLICIT AND NOT DERIVED FROM THE CAMPAIGN
    ----------------------------------------------------------------
    A campaign's resolved range spans ALL its parts, while the source sheet runs
    the step-up over Part 2 only. For the 5th anniversary that is 2029-01-10 vs
    2029-01-18 — eight days of income the projection would otherwise credit.
    The two FKs are therefore both load-bearing: the timeline dates it, the
    campaign supplies the cutoff. `clean()` keeps them consistent.

    WHY ONE ROW PER CARD TYPE
    -------------------------
    The sheet keeps a single pooled row per campaign and contradicts itself
    doing it: its Max Steps sums the ★3 and SSR counts while its odds cells read
    the SSR count alone, so a ★3 step-up at an SSR-only campaign computes its
    odds off zero. Splitting also lets a row label its own odds column, which a
    pooled row cannot — ★3 copies read 1x..5x and SSR copies read 0LB..MLB.
    """

    # The three columns added with scouts have database defaults: the version
    # still running during the deploy inserts rows without naming them, and so
    # does that version after a rollback.
    kind = models.CharField(
        max_length=10,
        choices=KIND_CHOICES,
        default=KIND_STEP_UP,
        db_default=KIND_STEP_UP,
        help_text="A five-step ladder with ten picks, scouts at one flat price each, or pulls that collect stamps.",
    )
    is_shown = models.BooleanField(
        "shown on the site",
        default=True,
        db_default=True,
        help_text=(
            "Off hides it from players: nobody new can plan it. Someone who already "
            "planned it keeps their row."
        ),
    )
    banner_timeline = models.ForeignKey(
        BannerTimeline,
        on_delete=models.CASCADE,
        related_name="step_up_banners",
        help_text=(
            "The banner window it runs alongside. For a campaign's, one of its parts, "
            "normally Part 2. Supplies the dates the projection uses."
        ),
    )
    # Its own end, for a banner that outlasts its window (the docstring has the
    # rule). Nullable with no default, so a version from before them can still
    # insert a row.
    jp_end_date = models.DateTimeField(
        "JP end date",
        null=True,
        blank=True,
        help_text=(
            "Leave empty when it ends with its banner. Otherwise the day it ended in the JP game: "
            "the site ends it as many days after (or before) its banner on Global as it did in JP."
        ),
    )
    global_end_date = models.DateTimeField(
        "Global end date",
        null=True,
        blank=True,
        help_text=(
            "Leave empty until the game announces a Global end that isn't its banner's. "
            "The site then uses this date."
        ),
    )
    anniversary_event = models.ForeignKey(
        AnniversaryEvent,
        on_delete=models.CASCADE,
        related_name="step_up_banners",
        null=True,
        blank=True,
        help_text=(
            "The campaign selling it. A step-up needs one (it supplies the JP cutoff "
            "for the ten picks). A scout or a Stamp Banner can go without."
        ),
    )
    name = models.CharField(
        max_length=255,
        help_text="As shown on the planner, e.g. '5th Anniversary SSR Select Step-Up'.",
    )
    card_type = models.CharField(
        max_length=10,
        choices=CARD_TYPE_CHOICES,
        default="support",
        help_text="Which pool this step-up draws from. Drives the odds labels.",
    )
    banner_count = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
        help_text=(
            "How many of this card type it sells: times a step-up can be climbed, or "
            "scouts in the batch. This is the hard ceiling on a plan. 1 on a Stamp Banner."
        ),
    )
    groups = models.CharField(
        max_length=255,
        blank=True,
        default="",
        db_default="",
        help_text=(
            "Scouts only: what each one gives cards from, as shown on the campaign "
            "card, e.g. 'Sprint, Mile, Medium, Long'."
        ),
    )
    # A step-up has no featured cards to borrow art from — the player picks their
    # own 10 — so this is the row's only thumbnail source. Campaigns carry no
    # image in practice, which is why it lives here rather than being inherited.
    image = models.ImageField(upload_to="step_up_banners/", null=True, blank=True)
    admin_comments = models.TextField(blank=True, null=True, help_text="Notes for editors.")
    order = models.PositiveIntegerField(
        default=0,
        help_text="Sort order within a campaign, e.g. to put ★3 before SSR.",
    )

    class Meta:
        ordering = ["order", "id"]
        # Default would be "banner step up / banner step ups" — confusing for editors.
        verbose_name = "paid banner"
        verbose_name_plural = "paid banners"
        constraints = [
            # A step-up with no campaign has no cutoff, and no cutoff reads as
            # "every card may be picked". The other kinds have no picks to bound,
            # so the rule names the step-up and not each of them.
            models.CheckConstraint(
                condition=models.Q(anniversary_event__isnull=False) | ~models.Q(kind=KIND_STEP_UP),
                name="step_up_needs_a_campaign",
            ),
        ]

    @property
    def is_step_up(self):
        """The ladder: the one kind with ten picks and a campaign it must have."""
        return self.kind == KIND_STEP_UP

    @property
    def unit(self):
        """What a planned number counts here: "steps", "scouts" or "pulls"."""
        return UNITS[self.kind]

    @property
    def jp_cutoff_date(self):
        """The campaign's cutoff for the ten picks. None means unrestricted, or
        no campaign at all, which a step-up can't have."""
        return self.anniversary_event.jp_cutoff_date if self.anniversary_event_id else None

    def clean(self):
        """The two FKs must agree: the timeline has to be one of the campaign's
        own parts.

        Not a database constraint because it is a cross-table condition —
        CheckConstraint cannot reach through AnniversaryEventBanner. Enforced
        here (so the admin form catches it) rather than left to editor
        discipline, because a step-up pointed at an unrelated banner would date
        itself off an unrelated window and silently project the wrong income.
        """
        if self.anniversary_event_id is None and self.is_step_up:
            raise ValidationError({"anniversary_event": "A step-up needs the campaign that sells it."})
        # Its stamps are one count that ends the banner, so two of them are two rows.
        if self.kind == KIND_STAMP and self.banner_count != 1:
            raise ValidationError({"banner_count": "A Stamp Banner is one row per banner, so this is 1."})
        self._clean_own_end()
        if self.anniversary_event_id is None or self.banner_timeline_id is None:
            return
        is_part = self.anniversary_event.banner_links.filter(
            banner_timeline_id=self.banner_timeline_id
        ).exists()
        if not is_part:
            raise ValidationError({
                "banner_timeline": (
                    "Must be one of the selected campaign's banner parts. Add it "
                    "to the campaign first if it belongs there."
                )
            })

    def _clean_own_end(self):
        """An end of its own needs a start on the same server to run from, and a
        JP one needs the window's JP end, which it is measured against
        (predictions.paid_banner_dates)."""
        if self.banner_timeline_id is None:
            return
        window = self.banner_timeline
        errors = {}
        if self.jp_end_date is not None:
            if window.jp_start_date is None or window.jp_end_date is None:
                errors["jp_end_date"] = (
                    "Its banner window has no JP dates to measure this from. Fill those in first.")
            elif self.jp_end_date <= window.jp_start_date:
                errors["jp_end_date"] = "It can't end before its banner window opens."
        if self.global_end_date is not None:
            if window.global_start_date is None:
                errors["global_end_date"] = (
                    "Its banner window has no confirmed Global start yet. Fill that in first.")
            elif self.global_end_date <= window.global_start_date:
                errors["global_end_date"] = "It can't end before its banner window opens."
        if errors:
            raise ValidationError(errors)

    @property
    def max_steps(self):
        """The most a plan can hold: five steps per step-up sold, one per scout,
        170 pulls on a Stamp Banner.

        The source sheet caps at 35, but that is the extent of its lookup table
        rather than a game rule — with at most 3 banners the real ceiling is
        always lower. Exposed here so the count and the rule live together.
        """
        return self.banner_count * MOST_PER_BANNER[self.kind]

    def __str__(self):
        return str(self.name)
