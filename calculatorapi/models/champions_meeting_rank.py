from django.db import models
from django.db.models import Q

from calculatorapi.race_payouts import DayAmountsChecks, day_amounts_field


class FinishLeague(models.TextChoices):
    """The codes PvpFinalsLeague stores on a logged Finals, so the client can
    match one to the other. Written out here because pvp_run.py imports far
    more than a rank row needs."""
    GRADED = "graded", "Graded League"
    OPEN = "open", "Open League"


class FinishGroup(models.TextChoices):
    A = "A", "Group A"
    B = "B", "Group B"


class FinishPlace(models.IntegerChoices):
    FIRST = 1, "1st"
    SECOND = 2, "2nd"
    THIRD = 3, "3rd"


class ChampionsMeetingRank(DayAmountsChecks, models.Model):
    RACE_KIND = "champions_meeting"

    name = models.CharField(max_length=255, null=False)
    income_amount = models.IntegerField()
    uma_ticket_amount = models.IntegerField(default=0)
    support_ticket_amount = models.IntegerField(default=0)
    ssr_shard_amount = models.IntegerField(default=0)
    sr_shard_amount = models.IntegerField(default=0)
    # How `income_amount` arrives over the event (race_payouts.py). Blank:
    # all of it at the finals, as before day-by-day payouts existed.
    day_amounts = day_amounts_field()
    # Explicit display order. Placements don't sort logically by income
    # (a top-league Third pays fewer carats than a Group B 1st) or by pk
    # (new placements were appended, not inserted), so ordering is its own
    # editor-controllable field rather than a side effect of another column.
    sort_order = models.IntegerField(default=0)
    # Which Finals result this row is ("Champion" is Graded League, Group A,
    # 1st), so a logged result finds its row without reading the display name.
    # All three or none: "None" has no result. db_default because the old
    # server still inserts without these columns while a deploy runs.
    finals_league = models.CharField(
        max_length=6, choices=FinishLeague.choices, blank=True, default="", db_default="",
        help_text="The Finals result this finish is. Blank on a row that isn't one.",
    )
    finals_group = models.CharField(
        max_length=1, choices=FinishGroup.choices, blank=True, default="", db_default="",
    )
    finals_place = models.PositiveSmallIntegerField(choices=FinishPlace.choices, null=True, blank=True)

    class Meta:
        # Proper-noun casing for the admin.
        verbose_name = "Champions Meeting rank"
        verbose_name_plural = "Champions Meeting ranks"
        # Applied to every unordered .all() (e.g. the /calculator-data payload
        # that feeds the rank dropdown). `id` tiebreaks so equal/blank
        # sort_orders stay deterministic instead of relying on DB row order.
        ordering = ["sort_order", "id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(finals_league="", finals_group="", finals_place__isnull=True)
                    | (~Q(finals_league="") & ~Q(finals_group="") & Q(finals_place__isnull=False))
                ),
                name="cm_rank_finish_whole_or_blank",
                violation_error_message="Set the league, the group and the place together, or leave all three blank.",
            ),
            # One row per result, or a logged Finals would match two.
            models.UniqueConstraint(
                fields=["finals_league", "finals_group", "finals_place"],
                condition=Q(finals_place__isnull=False),
                name="one_cm_rank_per_finish",
                violation_error_message="Another finish is already this Finals result.",
            ),
        ]

    def __str__(self):
        return str(self.name)
