from django.db import models

from .custom_user import CustomUser
from .uma import Uma


class UserLegendRaceMark(models.Model):
    """An uma a player marked on the Legend Races page: one they want to farm.

    THE UMA, NOT HER RACE. Her Star Pieces come from two races, her daily one
    and the limited event before it, and both name her by this same row. An
    editor can also move her to another batch while its date is unknown
    (DailyLegendRaceUma), and the mark stays on her.

    THE OUTFIT, not the character: each outfit has a race and pieces of its own.

    The account's, the same under every plan, like a step-up pick, and shown to
    nobody else. A mark says nothing but that it is there, so taking it off
    deletes the row.
    """

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="legend_race_marks")
    # A real related_name: merge_duplicate_umas can't see a relation named "+".
    uma = models.ForeignKey(Uma, on_delete=models.CASCADE, related_name="legend_race_marks")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "uma"], name="one_legend_race_mark_per_uma"),
        ]
        verbose_name = "legend race mark"
        verbose_name_plural = "legend race marks"

    def __str__(self):
        return f"{self.user.username} - {self.uma.name}"
