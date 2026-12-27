"""
A banner as the GAME knows it, by the game's own id (notes/pull-history-plan.md).

WHY BESIDE BannerUma AND BannerSupport
--------------------------------------
A site banner is something to plan: it sits on the Timeline and in the
planner. The game also runs banners the site has no row for, and shouldn't:
the paid ones each player can pull once, and the guaranteed ticket scouts. A
player's pull history (PullRecord) has to name all of them, so it points here,
and a row here points at the site's banner when there is one.

GAME DATA, ONE WAY IN
---------------------
Filled by `import_game_data` on every deploy from
scripts/data/master_snapshot/gachas.json (calculatorapi/gacha_import.py). The
game's columns are overwritten each time. The two links are filled only while
both are blank, so an editor's correction stays. An editor may add a banner by
hand before a release's game file knows it; the import takes the row over by
its id. Nothing deletes a row: a player's record may hang off it.

The links are SET_NULL: an editor who merges or removes a site banner loses
the link and never a player's record.

`starts_at` is blank for the banners that were there from the start (the game
dates them before Global existed), `ends_at` for the ones with no end.
"""

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from .banner_support import BannerSupport
from .banner_uma import BannerUma


class GachaCardType(models.TextChoices):
    UMA = "uma", "Uma"
    SUPPORT = "support", "Support card"


class GachaKind(models.TextChoices):
    """The game's `gacha_data.type`, by what it is to a player."""

    RATE_UP = "rate_up", "Banner"
    PAID_ONCE = "paid_once", "Paid, once per player"
    TICKET = "ticket", "Guaranteed ticket"
    # A type the game adds later: its title says what it is.
    OTHER = "other", "Other"


class GameGacha(models.Model):
    id = models.PositiveIntegerField(
        primary_key=True, validators=[MinValueValidator(1)], help_text="The game's own banner id.",
    )
    card_type = models.CharField(max_length=8, choices=GachaCardType.choices)
    kind = models.CharField(max_length=16, choices=GachaKind.choices, default=GachaKind.RATE_UP)
    title = models.CharField(max_length=255, blank=True, default="", help_text="The game's own title for it.")
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    once_only = models.BooleanField(default=False, help_text="Each player can pull on it once.")
    # Carats a pull costs, and the daily discounted one; 0 where there is none.
    pull_cost = models.PositiveSmallIntegerField(default=150)
    daily_cost = models.PositiveSmallIntegerField(default=50)
    # Game ids, not rows: a card can be on a banner before an editor has added it.
    featured = models.JSONField(default=list, blank=True, help_text="Game ids of the cards it features.")
    banner_uma = models.ForeignKey(
        BannerUma, on_delete=models.SET_NULL, null=True, blank=True, related_name="game_gachas",
        verbose_name="uma banner",
    )
    banner_support = models.ForeignKey(
        BannerSupport, on_delete=models.SET_NULL, null=True, blank=True, related_name="game_gachas",
        verbose_name="support card banner",
    )

    class Meta:
        ordering = ("-id",)
        verbose_name = "game banner"
        verbose_name_plural = "game banners"
        constraints = [
            models.CheckConstraint(
                condition=Q(banner_uma__isnull=True) | Q(banner_support__isnull=True),
                name="game_gacha_at_most_one_banner",
            ),
        ]

    def clean(self):
        """The link is to a banner of its own kind, and the featured cards are ids."""
        super().clean()
        errors = {}
        if self.card_type == GachaCardType.UMA and self.banner_support_id:
            errors["banner_support"] = "This is an uma banner."
        if self.card_type == GachaCardType.SUPPORT and self.banner_uma_id:
            errors["banner_uma"] = "This is a support card banner."
        ids = self.featured
        if not isinstance(ids, list) or not all(type(card) is int and card > 0 for card in ids):  # pylint: disable=unidiomatic-typecheck
            errors["featured"] = "A list of the game's card ids, like [100101, 100201]."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.id} {self.title}".strip()
