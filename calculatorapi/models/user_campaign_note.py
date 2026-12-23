from django.core.exceptions import ValidationError
from django.db import models

from .anniversary_event import AnniversaryEvent
from .custom_user import CustomUser
from .income_profile import IncomeProfile


class UserCampaignNote(models.Model):
    """What a player wrote about one campaign on the Selectors page.

    A banner row's note is a column on the row (UserPlannedBanner.note). A
    campaign has no row of the user's own, only the purchases inside it, so
    its note needs this table.

    WHOSE NOTE: THE STATS BLOCK'S, exactly like UserPlannedPurchase, whose
    docstring has the reasoning. `income_profile` null means the account's own
    notes, set means that profile's, and plans.purchase_scope() is the only
    place that decides which ones a plan reads. CASCADE on the profile for the
    same reason too: its purchases go with it, and so do the notes about them.

    PRIVATE TEXT. Served to its owner only, never through a share link or a
    copy into another account. The one way out is the author's own: a Library
    post they tick both notes and purchases for (plan_gallery.posted_purchases).
    `__str__` leaves it out because the admin
    and its history print `__str__`.

    An empty note is no row: the save deletes it (views/user_campaign_note.py).
    """

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE)
    income_profile = models.ForeignKey(
        IncomeProfile,
        on_delete=models.CASCADE,
        blank=True,
        null=True,
        related_name="campaign_notes",
    )
    anniversary_event = models.ForeignKey(AnniversaryEvent, on_delete=models.CASCADE)
    # No limit on the column, like the banner note's: the API is the only
    # writer and its serializer caps it.
    note = models.TextField()

    class Meta:
        constraints = [
            # One note per campaign per stats block takes TWO constraints. SQL
            # counts every NULL as different from every other, so a single
            # unique (user, income_profile, anniversary_event) would let the
            # account's own block (income_profile NULL) hold any number of
            # notes for one campaign.
            models.UniqueConstraint(
                fields=["user", "anniversary_event"],
                condition=models.Q(income_profile__isnull=True),
                name="one_account_note_per_campaign",
            ),
            models.UniqueConstraint(
                fields=["income_profile", "anniversary_event"],
                condition=models.Q(income_profile__isnull=False),
                name="one_profile_note_per_campaign",
            ),
        ]
        verbose_name = "campaign note"
        verbose_name_plural = "campaign notes"

    def clean(self):
        # The API can never produce this (the scope comes from an owned plan);
        # this is the backstop for the admin form.
        if (
            self.income_profile_id is not None
            and self.income_profile.user_id != self.user_id
        ):
            raise ValidationError(
                "A note's income profile must belong to the same user."
            )

    def __str__(self):
        return f"{self.user.username} - {self.anniversary_event.name}"
