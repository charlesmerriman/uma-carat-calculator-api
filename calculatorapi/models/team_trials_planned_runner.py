"""
A planned runner: an uma the player means to train for one Team Trials race,
with the deck and the two parents they plan to train her with
(notes/team-trials-plan-2.md, PR 5; the reasoning and a worked example are in
notes/team-trials/pr5-design-draft.md).

WHY ITS OWN ROW AND NOT A SLOT'S COLUMNS
----------------------------------------
A race page holds any number of planned umas besides its three runners, and
team_trials_lineups.save_lineup deletes and recreates every slot on each
autosave, so a deck hung off a slot would not survive a save. A plan is a row
on the ACCOUNT, one list per race shared by the Current and Goal lineups, and
a slot POINTS at one (TeamTrialsSlot.planned_runner, SET_NULL).

WHAT THE PLAN OWNS ONCE A SLOT POINTS AT IT
-------------------------------------------
  * `uma` and `race`, fixed at creation: a PUT that changes either is refused,
    and the lineup save refuses a slot whose uma or race is not its plan's.
  * `style`: the lineup save writes it onto the slot, and a plan PUT that
    changes it updates every slot holding her in the same transaction. The
    slot keeps a copy because pvp_teams.check_lineup and the analytics read
    the slot alone.
  * `target_score`: a linked slot's own stays NULL (a CHECK on the slot).

`key` is a UUID the PAGE makes, unique per account: a plan made and slotted in
one gesture needs no wait for a server id, and a retried PUT cannot make a
second row. Every lookup is scoped to the caller, so another account's key is
simply a key this account has not used.

The bench has no "one character once" rule (that is the fifteen slots' rule):
the same uma may be planned twice in a race, two decks to compare. It is
capped at TEAM_TRIALS_PLANS_PER_RACE a race, against a runaway script.

A deck is PvpTeamCard's shape (slot 6 is the borrowed card) and obeys its
rules, pvp_teams.check_deck. A parent is an outfit, and maybe a LINK to the
player's veteran of it (never a copy of her sparks: models/trained_uma.py).

PRIVATE, like every Team Trials table: content_snapshot.PRIVATE_MODELS and
public_payload_cache._IRRELEVANT_MODELS. Erased with the account by CASCADE.
No admin page.
"""

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from .custom_user import CustomUser
from .pvp_team import PVP_DECK_SIZE
from .support_card import SupportCard
from .team_trials import TEAM_TRIALS_TARGET_SCORE_MAX, TeamTrialsRace, TeamTrialsStyle
from .trained_uma import PLAYER_NOTE_MAX_LENGTH
from .uma import Uma

# Plans one race's bench may hold (owner, 2026-12-17).
TEAM_TRIALS_PLANS_PER_RACE = 30
# A trainee has two parents.
TEAM_TRIALS_PARENTS = 2
# The most sparks a borrowed parent's typed list holds: one blue, one pink,
# one green and the white ones. The owner's 1,788 umas (veterans and their
# lineages, 2026-12-17) carried at most 19 whites; this is a ceiling against a
# runaway script, not a game rule.
TEAM_TRIALS_TYPED_SPARKS_MAX = 30


class TeamTrialsPlannedRunner(models.Model):
    """One planned uma on one race's bench (module docstring)."""

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="team_trials_planned_runners")
    key = models.UUIDField()
    race = models.CharField(max_length=6, choices=TeamTrialsRace.choices)
    uma = models.ForeignKey(Uma, on_delete=models.CASCADE, related_name="+")
    style = models.CharField(max_length=5, choices=TeamTrialsStyle.choices)
    target_score = models.PositiveIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(TEAM_TRIALS_TARGET_SCORE_MAX)]
    )
    # Her place on the bench. No unique: a reorder rewrites every row at once
    # and would fight one.
    order = models.PositiveSmallIntegerField(default=0)
    # The player's own note on her (notes/team-trials-plan-3.md, T13). A
    # PLANNED uma's note lives here and follows the plan (onto the bench after
    # "Make active", into a copy when a trade carries her to another race); a
    # veteran's lives on the veteran (TrainedUma.note). A save that leaves the
    # key out keeps it (team_trials_plans._replace). `db_default` for inserts
    # from the app still running during `migrate`.
    note = models.CharField(max_length=PLAYER_NOTE_MAX_LENGTH, blank=True, default="", db_default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("user", "race", "order", "id")
        constraints = [
            models.UniqueConstraint(fields=["user", "key"], name="one_team_trials_plan_per_key"),
        ]

    def __str__(self):
        return f"{self.race}: {self.uma} (plan {self.key})"


class TeamTrialsPlannedCard(models.Model):
    """One support card in a plan's deck. Slot 6 is the borrowed card. Named
    like PvpTeamCard's, so pvp_teams.check_deck takes the rows unchanged."""

    planned_runner = models.ForeignKey(TeamTrialsPlannedRunner, on_delete=models.CASCADE, related_name="cards")
    slot = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(PVP_DECK_SIZE)])
    support_card = models.ForeignKey(SupportCard, on_delete=models.CASCADE, related_name="+")

    class Meta:
        ordering = ("planned_runner", "slot")
        constraints = [
            models.UniqueConstraint(fields=["planned_runner", "slot"], name="unique_team_trials_plan_deck_slot"),
            models.CheckConstraint(
                condition=Q(slot__gte=1, slot__lte=PVP_DECK_SIZE), name="team_trials_plan_deck_slot_in_range"
            ),
        ]

    def __str__(self):
        return f"{self.planned_runner_id} slot {self.slot}: {self.support_card_id}"


class TeamTrialsPlannedParent(models.Model):
    """One of a plan's two parents: an outfit, and the player's veteran of it
    when they have one (a LINK, SET_NULL: a re-import that drops her leaves
    the outfit standing)."""

    planned_runner = models.ForeignKey(TeamTrialsPlannedRunner, on_delete=models.CASCADE, related_name="parents")
    position = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(TEAM_TRIALS_PARENTS)]
    )
    uma = models.ForeignKey(Uma, on_delete=models.CASCADE, related_name="+")
    trained_uma = models.ForeignKey(
        "TrainedUma", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # A BORROWED parent's own sparks, typed by the player from the game's
    # screen (a friend's or a rental uma has no file here): a list of the
    # game's factor ids, which are Spark's primary keys, so each one already
    # says its kind, name and stars (101 is Speed 1 star, 103 Speed 3 stars).
    # Empty on a linked veteran: her sparks come from her own game_data, and
    # team_trials_plans._check_sparks refuses both at once. What the list may
    # hold is that function's docstring. `db_default` so an insert from the
    # app still running during `migrate` (which knows no such column) gets [].
    sparks = models.JSONField(default=list, db_default=[], blank=True)

    class Meta:
        ordering = ("planned_runner", "position")
        constraints = [
            models.UniqueConstraint(fields=["planned_runner", "position"], name="unique_team_trials_plan_parent"),
            models.CheckConstraint(
                condition=Q(position__gte=1, position__lte=TEAM_TRIALS_PARENTS),
                name="team_trials_plan_parent_position_in_range",
            ),
        ]

    def __str__(self):
        return f"{self.planned_runner_id} parent {self.position}: {self.uma_id}"
