"""
What a player pulled on one banner, and what they got (notes/pull-history-plan.md).

A FACT ABOUT THE PERSON, NEVER A CHOICE
---------------------------------------
A record lives on the account, beside the veterans and the roster. Nothing
about it goes on Plan: a plan is what someone means to do, this is what
happened. `UserPlannedBanner.pulls_already_made` is the planner's own number
and is never added to a record or read from one. The page may offer it as a
first answer, and that is all.

ONE ROW PER BANNER PER PERSON
-----------------------------
The target is the GAME's banner (GameGacha), so the paid banners and the
ticket scouts have records too, or a campaign's selector
(AnniversaryEventProduct): a record with no pulls and the card that was picked.
Exactly one of the two, by a check constraint.

`cards` is a list in the row, `[{"card", "pulled", "exchanged"}]`: a record is
read and written whole, and nothing searches across players by card. `card` is
the GAME's id (`Uma.game_id`, `SupportCard.game_id`) and not the site's:
merge_duplicate_umas and an editor can remove a row and keep another for the
same card, a foreign key would follow, and a number inside JSON would not.

WHAT AN EDITOR CAN'T TAKE AWAY
------------------------------
Both targets are PROTECT: a banner or a selector somebody has a record on
can't be deleted from under it. Renaming, merging or deleting the SITE's
banner touches only GameGacha's link to it.

PRIVATE: content_snapshot.PRIVATE_MODELS, public_payload_cache._IRRELEVANT_MODELS.
A record is shown to its owner alone. The privacy policy says the site may
also count everyone's into totals with no names; nothing does yet.
"""

from django.core.validators import MaxValueValidator
from django.db import models
from django.db.models import Q

from .anniversary_event_product import AnniversaryEventProduct
from .custom_user import CustomUser
from .game_gacha import GameGacha

# Caps on one record, checked in pull_records.py and views/pull_record.py. The
# number of records needs none of its own: one per banner is the most there is.
PULL_COUNT_MAX = 9_999
PULL_RECORD_CARDS_MAX = 60
PULL_CARD_COPIES_MAX = 999


def _count_field():
    return models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(PULL_COUNT_MAX)])


class PullRecord(models.Model):
    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="pull_records")
    gacha = models.ForeignKey(
        GameGacha, on_delete=models.PROTECT, null=True, blank=True, related_name="pull_records",
    )
    product = models.ForeignKey(
        AnniversaryEventProduct, on_delete=models.PROTECT, null=True, blank=True, related_name="pull_records",
    )
    # Pulls by how they were paid for. The total is their sum, never stored.
    full_price_pulls = _count_field()
    daily_pulls = _count_field()
    free_pulls = _count_field()
    ticket_pulls = _count_field()
    cards = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(gacha__isnull=False, product__isnull=True) | Q(gacha__isnull=True, product__isnull=False)
                ),
                name="pull_record_exactly_one_target",
            ),
            models.UniqueConstraint(fields=["user", "gacha"], name="one_pull_record_per_gacha"),
            models.UniqueConstraint(fields=["user", "product"], name="one_pull_record_per_product"),
        ]

    def __str__(self):
        # An admin's delete page lists what a protected row is held by: never whose.
        return "A player's pull record"
