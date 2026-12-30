"""
One paid banner as the GAME sells it: its picture, its name and the cards it can
give (notes/paid-pictures-plan.md).

A `BannerStepUp` is a row to PLAN, and one row can stand for many banners:

    5th Anniversary ★3 Scouts (banner_count 8)   8 here: Sprint, Mile, Medium 1...
    5th Anniversary SSR Select Step-Up           1 here: Step-Up
    November 2025 Stamp Banner                   1 here: Stamp Banner

The Timeline and the Selectors page draw these; the planner doesn't, and nothing
here changes a price, a limit or an odd. `BannerStepUp.banner_count` alone says
how much a plan may hold.

THE PICTURE GOES HERE, NEVER IN `BannerStepUp.image`. The planner's rows and lists
draw that field in a small square whenever it is set, in place of the staircase,
ticket or stamp a row is known by, so filling it would squeeze a wide banner into
each of them.
"""

from django.core.exceptions import ValidationError
from django.db import models

from .banner_step_up import BannerStepUp
from .support_card import SupportCard
from .uma import Uma


class PaidGameBanner(models.Model):
    banner = models.ForeignKey(
        BannerStepUp,
        on_delete=models.CASCADE,
        related_name="game_banners",
        help_text="The paid banner players plan, which this is one of.",
    )
    game_id = models.PositiveIntegerField(
        unique=True, help_text="The game's own banner id, e.g. 50201. Its picture is named after it.",
    )
    label = models.CharField(
        max_length=60,
        help_text="What tells it from the others in its row: \"Mile\", \"Medium 2\", \"2024 releases\", \"Step-Up\".",
    )
    image = models.ImageField(
        upload_to="paid_banners/", null=True, blank=True,
        help_text="The game's own banner picture, 696 x 256. Without one the site shows a plain tile.",
    )
    # A list and not two link tables: the game's file owns it, nobody edits it by
    # hand, and the browser already holds every card by game id. 1,299 link rows
    # and two more queries on the site's busiest request would say the same thing.
    # The price is that the database can't check the ids, so clean() does.
    card_game_ids = models.JSONField(
        "cards it can give",
        default=list,
        blank=True,
        help_text=(
            "Game ids of the ★3 umas or SSR cards a scout can give, from the game's file. Empty on a "
            "step-up or a Stamp Banner."
        ),
    )
    order = models.PositiveIntegerField(default=0, help_text="Its place among the others in its row.")

    class Meta:
        ordering = ["order", "id"]
        # Not "game banner": that is GameGacha's name in the admin.
        verbose_name = "banner in the game"
        verbose_name_plural = "banners in the game"

    def clean(self):
        """Every id is a card of the banner's own pool, listed once."""
        ids = self.card_game_ids
        # `type(...) is int`: JSON's true is an int to isinstance.
        if not isinstance(ids, list) or any(type(card) is not int for card in ids):  # pylint: disable=unidiomatic-typecheck
            raise ValidationError({"card_game_ids": "This is a list of game ids, e.g. [100201, 100301]."})
        if len(set(ids)) != len(ids):
            raise ValidationError({"card_game_ids": "A card is listed twice."})
        if not ids or self.banner_id is None and not hasattr(self, "banner"):
            return
        model = Uma if self.banner.card_type == "uma" else SupportCard
        known = set(model.objects.filter(game_id__in=ids).values_list("game_id", flat=True))
        unknown = [str(card) for card in ids if card not in known]
        if unknown:
            kind = "uma" if model is Uma else "support card"
            raise ValidationError({"card_game_ids": f"No {kind} on the site has the game id {', '.join(unknown)}."})

    def __str__(self):
        return f"{self.label} ({self.game_id})"
