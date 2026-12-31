from django.db import models

from .custom_user import CustomUser
from .uma import Uma


class StarPieceGoalKind(models.TextChoices):
    """What a player is saving an uma's Star Pieces for."""
    UNLOCK = "unlock", "Unlock her"
    STAR = "star", "A star level"
    NUMBER = "number", "A number of pieces"


class UserStarPieces(models.Model):
    """How many Star Pieces a player has for one uma, what they are saving for,
    and her place in their order. The Legend Races page works out from these the
    day she is ready, which is never stored.

    ITS OWN TABLE, NOT COLUMNS ON UserLegendRaceMark. The marks are saved as a
    whole list, so a tab left open since yesterday can take a mark off, and the
    count would go with it. Here unmarking an uma leaves her count alone, and
    marking her again brings it back.

    The account's, the same under every plan, and shown to no other player.

    No unique constraint on (user, position): a reorder would break it halfway.
    """

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="star_pieces")
    uma = models.ForeignKey(Uma, on_delete=models.CASCADE, related_name="star_pieces")
    pieces = models.PositiveIntegerField(
        null=True, blank=True, help_text="How many the player said they have. Blank until they type it."
    )
    # The date holds because of this: the days since are played out from here,
    # so opening the page a week later gives the same finish.
    pieces_at = models.DateTimeField(
        null=True, blank=True, help_text="When that count was true. Blank exactly when the count is."
    )
    goal_kind = models.CharField(
        max_length=8, choices=StarPieceGoalKind.choices, default=StarPieceGoalKind.UNLOCK
    )
    # A star goal keeps the STAR, never its cost: a cost an editor corrects in
    # CalculationConstants then reaches every goal already saved.
    goal = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Blank to unlock her (her stars say how many), the star level (4 or 5), or the number of pieces.",
    )
    position = models.PositiveSmallIntegerField(default=0, help_text="Her place in the player's order, from 0.")
    # The highest of a player's rows is their list's version, which a save must
    # name (views/star_pieces.py). A counter and not a time: a time loses its
    # microseconds in a browser and would then never match.
    revision = models.PositiveIntegerField(default=0, help_text="The save that last changed this row.")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "uma"], name="one_star_piece_count_per_uma"),
        ]
        verbose_name = "Star Piece count"
        verbose_name_plural = "Star Piece counts"

    def __str__(self):
        return f"{self.user.username} - {self.uma.name}"
