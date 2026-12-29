from django.core.exceptions import ValidationError
from django.db import models

from .banner_step_up import BannerStepUp
from .custom_user import CustomUser
from .support_card import SupportCard
from .uma import Uma


# The game fixes the selection at ten. Not a tunable: the 0.3% target rate the
# projection uses IS 3% / 10, so a different slot count would silently make that
# rate wrong. See frontend/src/utils/stepUpLadder.ts.
SELECTION_SLOTS = 10

# The climbs after the first that can have a step 5 pick of their own. The game
# has never sold one ladder more than three times (`BannerStepUp.banner_count`).
LATER_CLIMBS = [(2, "2nd climb"), (3, "3rd climb")]


class UserStepUpSelection(models.Model):
    """One of the ten cards a user intends to select at a Select Step-Up banner.

    WHAT IT RECORDS
    ---------------
    A Select Step-Up lets the player pick 10 cards from the back catalogue
    (everything released on JP on or before the campaign's `jp_cutoff_date`)
    before climbing the ladder. Steps 3 and 4 guarantee a RANDOM one of those
    ten; step 5 guarantees the one they choose, which is the row flagged
    `is_target`.

    WHY IT KEYS OFF BannerStepUp AND NOT UserPlannedBanner
    ------------------------------------------------------
    "Which ten cards would I pick here" is a fact about the BANNER, not about a
    particular plan row: it changes no cost, no odds and no eligibility. Keying
    it to the banner mirrors UserPlannedPurchase (keyed to a product, not to a
    planned banner) and buys three things:

      * The ids are real server ids that always exist, so this is a flat
        sibling collection in the PATCH body. Keying off UserPlannedBanner
        would have forced a writable nested serializer, because a newly staged
        planner row has no id until the same PATCH creates it.
      * A user can record a selection for a step-up they have not planned yet.
      * Guest migration carries a flat list, exactly like planned purchases.

    The trade: a selection outlives deleting its planner row. That is correct
    for the same reason -- it was never about the planner row.

    ONE STEP 5 PICK PER CLIMB
    -------------------------
    A campaign can sell the same ladder two or three times (`banner_count`), and
    step 5 is a free choice each time. `is_target` is the first climb's pick and
    `later_pick` (2 or 3) marks a later climb's. A climb with no pick of its own
    repeats the one before it, which is why one column is enough for three:

        A, A, A    A is the target
        A, B, B    A is the target, B has 2
        A, A, B    A is the target, B has 3
        A, B, A    A is the target and has 3, B has 2
        A, B, C    A is the target, B has 2, C has 3

    A pick for a climb the step-up doesn't sell is kept and ignored by the
    reader (the web's `pickForClimb`), so an editor correcting `banner_count`
    never costs anybody a pick or a save.

    WHAT IT DOES NOT DO
    -------------------
    No RATE reads this. The step-up target rate is 3% / 10 and is true whichever
    ten are picked, so a partial or empty selection changes no rate. What the
    step 5 picks decide is which card each climb's certain copy is of, and so
    which card's odds count it. A selection is also NOT a reserved copy: a
    reserved copy is one taken INSTEAD of pulling, funded by a ticket or crystal,
    while these are candidates for pulls already paid for.
    """

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE)
    banner_step_up = models.ForeignKey(
        BannerStepUp,
        on_delete=models.CASCADE,
        related_name="user_selections",
    )
    # CASCADE, unlike UserPlannedPurchase's SET_NULL target FKs, because the
    # two models mean different things by a null card. A purchase without a
    # target is still a purchase; a SELECTION without a card is nothing at all,
    # which is what exactly_one_selection_card below says. SET_NULL here would
    # produce rows that constraint forbids.
    #
    # Nothing is lost by it: the UI renders slots 1..SELECTION_SLOTS and derives
    # the empty ones from MISSING rows, so a cascaded delete and a nulled FK
    # look identical on screen -- an empty slot the user can re-fill.
    uma = models.ForeignKey(
        Uma,
        on_delete=models.CASCADE,
        blank=True,
        null=True,
    )
    support = models.ForeignKey(
        SupportCard,
        on_delete=models.CASCADE,
        blank=True,
        null=True,
    )
    slot = models.PositiveIntegerField(
        help_text=f"Which of the {SELECTION_SLOTS} selection slots, 1-based.",
    )
    is_target = models.BooleanField(
        default=False,
        help_text="The step 5 pick -- the copy the player chooses outright.",
    )
    # Nullable with no default, so the version still running during a deploy (or
    # after a rollback) inserts rows without knowing about it.
    later_pick = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        choices=LATER_CLIMBS,
        help_text=(
            "The later climb whose step 5 takes this card. Blank means that "
            "climb repeats the pick before it."
        ),
    )

    class Meta:
        ordering = ["banner_step_up", "slot"]
        constraints = [
            # EXACTLY one, unlike UserPlannedPurchase.at_most_one_selector_target
            # which permits neither. An empty slot is represented by the row not
            # existing, so a row with no card set means nothing at all.
            models.CheckConstraint(
                condition=(
                    models.Q(uma__isnull=False, support__isnull=True)
                    | models.Q(uma__isnull=True, support__isnull=False)
                ),
                name="exactly_one_selection_card",
            ),
            models.UniqueConstraint(
                fields=["user", "banner_step_up", "slot"],
                name="unique_step_up_selection_slot",
            ),
            # At most one step 5 pick per banner. A partial index, so rows with
            # is_target=False are unconstrained.
            models.UniqueConstraint(
                fields=["user", "banner_step_up"],
                condition=models.Q(is_target=True),
                name="one_step_up_target_per_banner",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(later_pick__isnull=True)
                    | models.Q(later_pick__in=[climb for climb, _ in LATER_CLIMBS])
                ),
                name="step_up_later_pick_is_a_climb",
            ),
            # One card per later climb, as is_target is one card for the first.
            models.UniqueConstraint(
                fields=["user", "banner_step_up", "later_pick"],
                condition=models.Q(later_pick__isnull=False),
                name="one_step_up_pick_per_later_climb",
            ),
        ]
        verbose_name = "step-up selection"
        verbose_name_plural = "step-up selections"

    @property
    def card(self):
        """Whichever card this slot holds.

        The one place the two FKs are inspected server-side. Callers wanting
        "the card" should not re-derive the precedence each time.
        """
        return self.uma or self.support

    def clean(self):
        """Readable errors for what the constraints enforce, plus the two
        cross-table rules a CheckConstraint cannot reach.

        Both layers exist on purpose: the constraints are the guarantee, this is
        what the admin form shows instead of an IntegrityError page.
        """
        chosen = [card for card in (self.uma, self.support) if card]
        if not chosen:
            raise ValidationError("One of uma or support must be set.")
        if len(chosen) > 1:
            raise ValidationError("Only one of uma or support may be set.")

        if not 1 <= self.slot <= SELECTION_SLOTS:
            raise ValidationError(
                {"slot": f"Slot must be between 1 and {SELECTION_SLOTS}."}
            )

        if self.banner_step_up_id is None:
            return
        if not self.banner_step_up.is_step_up:
            raise ValidationError({"banner_step_up": "Only a step-up has cards to pick."})
        # The pool a step-up draws from is fixed by its card_type, so a support
        # card on an uma step-up is not a card the game would ever offer.
        expected_uma = self.banner_step_up.card_type == "uma"
        if expected_uma and self.support_id is not None:
            raise ValidationError(
                {"support": "A ★3 uma step-up cannot select a support card."}
            )
        if not expected_uma and self.uma_id is not None:
            raise ValidationError(
                {"uma": "An SSR support step-up cannot select an uma."}
            )
        # For the admin form alone. The API keeps such a pick (the class docstring
        # says why), so the serializer must never copy this rule.
        climbs = self.banner_step_up.banner_count
        if self.later_pick is not None and self.later_pick > climbs:
            times = "once" if climbs == 1 else f"{climbs} times"
            raise ValidationError(
                {"later_pick": f"This step-up can only be climbed {times}."}
            )

    def __str__(self):
        card = self.card
        name = card.name if card else "(card removed)"
        climbs = [1] if self.is_target else []
        if self.later_pick is not None:
            climbs.append(self.later_pick)
        # Only the first climb's marker for almost every row, so it reads as before.
        marker = " ★step 5" if climbs == [1] else ""
        if climbs and not marker:
            marker = f" ★step 5, climb {' and '.join(map(str, climbs))}"
        return f"{self.user.username} - {self.banner_step_up.name} #{self.slot}: {name}{marker}"
