"""
A player's Team Trials lineup: fifteen runners, three in each of five races
(notes/team-trials-plan.md, PR 2).

TWO LINEUPS AN ACCOUNT, TOLD APART BY `kind`
--------------------------------------------
`current` is the team the player fields today; `goal` is the team they are
building toward. One of each at most. They are the same table and the same
save, and only the analytics treat them differently: "who is running what"
reads `current` alone.

A SLOT MIRRORS PvpTeamMember: AN UMA, A STRATEGY, AND MAYBE A VETERAN
---------------------------------------------------------------------
A slot holds the uma (one outfit), the strategy she runs here, and a LINK to
the player's veteran of her (`trained_uma`, nullable, SET_NULL), never a copy
of the veteran's numbers: models/trained_uma.py says why. This is a PLANNING
page, so a slot may name an uma the player has not trained yet. That is simply
a slot with no veteran: a "plan". A deleted veteran (a re-import that no
longer has her) leaves the plan standing, and the analytics can tell a fielded
runner from a wish.

`target_*` is what a slot aims for. It is read when the slot has no veteran (a
plan counts at its target on the goal lineup) and, on the GOAL lineup only,
when it has one and `retrain` is set: that is "the same uma, stronger" (owner,
2026-12-11), counted at the target instead of her own evaluation. Until 0180
"stronger" was implied by a target on a Goal veteran; `retrain` says it
outright (notes/team-trials-plan-2.md, PR 5.1), and 0181 set it on every slot
that drew as stronger. The current lineup never reads a target or `retrain` on
a slot with a veteran, so the save clears both there
(team_trials_lineups.save_lineup).

A SLOT MAY POINT AT A PLANNED RUNNER (`planned_runner`, from 0182): a plan
on the account's bench for that race, holding her deck and parents
(models/team_trials_planned_runner.py). The plan then owns her style and
target, so a linked slot's `target_score` stays NULL (a CHECK). A plain
veteran holds no plan; a stronger one (Goal, `retrain`) and a plan slot may.

WHAT A SAVE MAY HOLD
--------------------
What the game refuses, the save refuses: one veteran in two places (a unique
constraint here), and one character twice across the whole team, whatever the
outfit (the owner's own answer about the game's picker, 2026-12-11; checked by
team_trials_lineups.py with pvp_teams.check_lineup, since it spans rows). An
incomplete lineup is fine: an empty slot is no row.

THE WEEKLY LOG IS ITS OWN TABLE (TeamTrialsWeek, at the foot): one row per
week of the player's best match, typed in or read from a match file. It hangs
off the account, not off a lineup, because it is a record of what happened and
a lineup is a plan.

PRIVATE, LIKE A PvP TEAM: content_snapshot.PRIVATE_MODELS and
public_payload_cache._IRRELEVANT_MODELS (the page auto-saves).
"""

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from .custom_user import CustomUser
from .trained_uma import PLAYER_NOTE_MAX_LENGTH
from .uma import Uma

# Three runners a race: the Ace (position 1) and two more.
TEAM_TRIALS_RACE_SIZE = 3
# A typed target evaluation. The game's highest single-uma grades sit near
# 40,000 today; the ceiling only stops a typo like 1900000.
TEAM_TRIALS_TARGET_SCORE_MAX = 99_999


class TeamTrialsLineupKind(models.TextChoices):
    CURRENT = "current", "Current"
    GOAL = "goal", "Goal"


class TeamTrialsRace(models.TextChoices):
    """The five races, in the game's column order. Dirt is always a Mile."""
    SPRINT = "sprint", "Sprint"
    MILE = "mile", "Mile"
    MEDIUM = "medium", "Medium"
    LONG = "long", "Long"
    DIRT = "dirt", "Dirt"


class TeamTrialsStyle(models.TextChoices):
    """The four strategies a runner is entered on. Its own choices, not
    PvpStyle: that also holds "runaway" and "everyone", which a slot has no
    use for (the game enters a Runaway as a Front Runner)."""
    FRONT = "front", "Front Runner"
    PACE = "pace", "Pace Chaser"
    LATE = "late", "Late Surger"
    END = "end", "End Closer"


def _target_letter():
    """An aptitude letter to aim for, on the game's 1..8 (G..S). NULL = "as she is"."""
    return models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(8)]
    )


class TeamTrialsLineup(models.Model):
    """One of an account's two lineups. Its slots hang off it."""

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="team_trials_lineups")
    kind = models.CharField(max_length=7, choices=TeamTrialsLineupKind.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("user", "kind")
        constraints = [
            models.UniqueConstraint(fields=["user", "kind"], name="one_team_trials_lineup_per_kind"),
        ]

    def __str__(self):
        return f"{self.user.username} - Team Trials ({self.kind})"


class TeamTrialsSlot(models.Model):
    """One runner's place: a race, a position in it (1 is the Ace), an uma on
    a strategy, and the veteran that is her when the player has one."""

    lineup = models.ForeignKey(TeamTrialsLineup, on_delete=models.CASCADE, related_name="slots")
    race = models.CharField(max_length=6, choices=TeamTrialsRace.choices)
    position = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(TEAM_TRIALS_RACE_SIZE)]
    )
    uma = models.ForeignKey(Uma, on_delete=models.CASCADE, related_name="+")
    # A LINK, never a copy of her numbers. NULL = a plan (module docstring).
    trained_uma = models.ForeignKey(
        "TrainedUma", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    style = models.CharField(max_length=5, choices=TeamTrialsStyle.choices)
    # What the slot aims for (module docstring). All NULL = nothing aimed for.
    target_score = models.PositiveIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(TEAM_TRIALS_TARGET_SCORE_MAX)]
    )
    target_distance = _target_letter()
    target_surface = _target_letter()
    target_style = _target_letter()
    # "The same uma, stronger": her veteran trained again (module docstring).
    # Means something only on the GOAL lineup with a veteran; the save keeps it
    # there and nowhere else. Not a CHECK: `kind` is on the lineup, and the
    # veteran FK is SET_NULL, so deleting her would trip one. A reader treats
    # it without a veteran as a plan. `db_default` so the old app's inserts
    # while `migrate` runs get false from the database (0180).
    retrain = models.BooleanField(default=False, db_default=False)
    # The plan this slot runs, when the player has opened her deck, parents or
    # target on the race page (module docstring). SET_NULL, so erasing an
    # account or a plan never trips on a slot; deleting one a slot holds is
    # refused by the route instead (team_trials_plans.delete_plan).
    planned_runner = models.ForeignKey(
        "TeamTrialsPlannedRunner", on_delete=models.SET_NULL, null=True, blank=True, related_name="slots"
    )

    class Meta:
        ordering = ("lineup", "race", "position")
        constraints = [
            models.UniqueConstraint(
                fields=["lineup", "race", "position"], name="unique_team_trials_slot"
            ),
            # One veteran, one place. A plan (NULL) may repeat.
            models.UniqueConstraint(
                fields=["lineup", "trained_uma"],
                condition=Q(trained_uma__isnull=False),
                name="one_team_trials_slot_per_veteran",
            ),
            # One plan, one place in a lineup; the other lineup may hold her too.
            models.UniqueConstraint(
                fields=["lineup", "planned_runner"],
                condition=Q(planned_runner__isnull=False),
                name="one_team_trials_slot_per_plan",
            ),
            # A linked slot's target is its plan's, never both.
            models.CheckConstraint(
                condition=Q(planned_runner__isnull=True) | Q(target_score__isnull=True),
                name="team_trials_slot_target_on_plan_or_slot",
            ),
            models.CheckConstraint(
                condition=Q(position__gte=1, position__lte=TEAM_TRIALS_RACE_SIZE),
                name="team_trials_slot_position_in_range",
            ),
            *[
                models.CheckConstraint(
                    # NULL passes a CHECK, which is what "as she is" needs.
                    condition=Q(**{f"{field}__gte": 1, f"{field}__lte": 8}) | Q(**{f"{field}__isnull": True}),
                    name=f"team_trials_slot_{field}_in_range",
                )
                for field in ("target_distance", "target_surface", "target_style")
            ],
        ]

    def __str__(self):
        return f"{self.race} {self.position}: {self.uma}"


# Five races a match.
TEAM_TRIALS_RACES_PER_MATCH = 5
# Ceilings that only stop a typo: a strong match scores under a million points
# today, and nobody logs a thousand matches in a week.
TEAM_TRIALS_MATCH_SCORE_MAX = 9_999_999
TEAM_TRIALS_WEEK_MATCHES_MAX = 999


class TeamTrialsWeekEnd(models.TextChoices):
    """How a finished week left the player's class. Blank while it runs."""
    UP = "up", "Went up a class"
    STAYED = "stayed", "Stayed"
    DOWN = "down", "Went down a class"


class TeamTrialsWeek(models.Model):
    """One week of an account's Team Trials: its best match, since only the
    week's best counts toward the class (the weekly log, notes/team-trials-plan.md
    PR 8).

    `week_start` is the Monday (UTC) whose 15:00 reset opens the week: the
    game's own week, worked out by team_trials_weeks.week_start() and nowhere
    else. `class_name` is the class the player was in, as text ("Class 6"),
    so a row still reads right after they move class. The top runner is the
    best match's highest scorer; SET_NULL, so removing an uma from the site
    leaves the week standing without her.
    """

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="team_trials_weeks")
    week_start = models.DateField()
    class_name = models.CharField(max_length=20, blank=True)
    best_score = models.PositiveIntegerField(validators=[MaxValueValidator(TEAM_TRIALS_MATCH_SCORE_MAX)])
    races_won = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(TEAM_TRIALS_RACES_PER_MATCH)]
    )
    # Matches logged that week, the best one included.
    matches = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(TEAM_TRIALS_WEEK_MATCHES_MAX)]
    )
    top_uma = models.ForeignKey(Uma, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    top_score = models.PositiveIntegerField(
        null=True, blank=True, validators=[MaxValueValidator(TEAM_TRIALS_MATCH_SCORE_MAX)]
    )
    ended = models.CharField(max_length=6, choices=TeamTrialsWeekEnd.choices, blank=True)
    # The player's own note on the week (notes/team-trials-plan-3.md, T13).
    # Only a PUT that names it changes it: a match counted into the week
    # (tally) and a save from a page older than the field both keep it.
    # `db_default` for inserts from the app still running during `migrate`.
    note = models.CharField(max_length=PLAYER_NOTE_MAX_LENGTH, blank=True, default="", db_default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("user", "-week_start")
        constraints = [
            models.UniqueConstraint(fields=["user", "week_start"], name="one_team_trials_week_per_account"),
            models.CheckConstraint(
                condition=Q(races_won__lte=TEAM_TRIALS_RACES_PER_MATCH) | Q(races_won__isnull=True),
                name="team_trials_week_races_won_in_range",
            ),
            models.CheckConstraint(condition=Q(matches__gte=1), name="team_trials_week_has_a_match"),
        ]

    def __str__(self):
        return f"{self.user.username} - Team Trials week of {self.week_start}"


# ── Match history (notes/team-trials-plan-2.md, PR 7) ───────────────────────

# A race has twelve runners: three of yours, three of the opponent's and six more.
TEAM_TRIALS_RACE_FIELD = 12
# Fifteen of the player's runners a match at most (fewer in a low class).
TEAM_TRIALS_MATCH_RUNNERS = TEAM_TRIALS_RACES_PER_MATCH * TEAM_TRIALS_RACE_SIZE
# The support bonus as the game writes it, in hundredths of a percent (1229 is
# 12.29%). The ceiling only stops a typo.
TEAM_TRIALS_SUPPORT_MAX = 10_000
# Skills one runner carries, or fired. An uma carries under 30 today.
TEAM_TRIALS_RUNNER_SKILLS_MAX = 60


class TeamTrialsMatch(models.Model):
    """One match the player read from an umadump file, kept so the page can
    work out a runner's figures over many matches (average, median, best).

    A RECORD, NOT A TALLY. The weekly log (TeamTrialsWeek) is its own tally,
    which typed matches feed too; a stored match is counted into it ONCE, when
    the server first sees it (team_trials_matches.save_matches), and the log is
    never rebuilt from these rows.

    `played_at` is the match's address: reading the same file again updates
    the row instead of adding one. `score` is the game's total, Victory
    included; `won_races` lists the races won by key, in the game's order.
    """

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="team_trials_matches")
    played_at = models.DateTimeField()
    score = models.PositiveIntegerField(validators=[MaxValueValidator(TEAM_TRIALS_MATCH_SCORE_MAX)])
    # The Victory line with its opponent bonus. 0 when the match was lost.
    victory = models.PositiveIntegerField(default=0, validators=[MaxValueValidator(TEAM_TRIALS_MATCH_SCORE_MAX)])
    races_won = models.PositiveSmallIntegerField(validators=[MaxValueValidator(TEAM_TRIALS_RACES_PER_MATCH)])
    won_races = models.JSONField(default=list, blank=True)
    support = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(TEAM_TRIALS_SUPPORT_MAX)])
    # The class it was played in, as text, like a week's.
    class_name = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("user", "-played_at")
        constraints = [
            models.UniqueConstraint(fields=["user", "played_at"], name="one_team_trials_match_per_moment"),
            models.CheckConstraint(
                condition=Q(races_won__lte=TEAM_TRIALS_RACES_PER_MATCH), name="team_trials_match_races_won_in_range"
            ),
        ]

    def __str__(self):
        return f"{self.user.username} - Team Trials match of {self.played_at:%Y-%m-%d %H:%M}"


class TeamTrialsMatchRunner(models.Model):
    """One of the player's runners in a stored match: where she ran, how she
    placed and what she scored.

    THE STATISTICS' KEY IS `import_key`, the game's own id for the veteran
    (the Collection's TrainedUma.import_key), not `trained_uma`: a re-import
    can delete a veteran and bring her back as a new row, and her figures must
    not fall off with the old one. `trained_uma` is the link for drawing her,
    SET_NULL like everything else here, and `card` (the outfit's game id) says
    who ran even after the site's uma row is gone.

    `score` is her points as the game shows them; `base` is before bonuses,
    the figure "top of her three" compares. `skills` ([[id, level], ...]) and
    `fired` ([id, ...]) are the game's skill ids, kept because a file's
    replay ages out and they cannot be read later; the race page's "fired in
    4 of 6" reads them (team_trials_matches.skill_tally).
    """

    match = models.ForeignKey(TeamTrialsMatch, on_delete=models.CASCADE, related_name="runners")
    race = models.CharField(max_length=6, choices=TeamTrialsRace.choices)
    position = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(TEAM_TRIALS_RACE_SIZE)]
    )
    card = models.PositiveIntegerField()
    uma = models.ForeignKey(Uma, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    trained_uma = models.ForeignKey(
        "TrainedUma", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    import_key = models.PositiveBigIntegerField(null=True, blank=True)
    # Blank when the file did not say.
    style = models.CharField(max_length=5, choices=TeamTrialsStyle.choices, blank=True)
    place = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(TEAM_TRIALS_RACE_FIELD)]
    )
    score = models.PositiveIntegerField(validators=[MaxValueValidator(TEAM_TRIALS_MATCH_SCORE_MAX)])
    base = models.PositiveIntegerField(validators=[MaxValueValidator(TEAM_TRIALS_MATCH_SCORE_MAX)])
    skills = models.JSONField(default=list, blank=True)
    fired = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ("match", "race", "position")
        constraints = [
            models.UniqueConstraint(fields=["match", "race", "position"], name="unique_team_trials_match_runner"),
            models.CheckConstraint(
                condition=Q(position__gte=1, position__lte=TEAM_TRIALS_RACE_SIZE),
                name="team_trials_match_runner_position_in_range",
            ),
            models.CheckConstraint(
                condition=Q(place__gte=1, place__lte=TEAM_TRIALS_RACE_FIELD),
                name="team_trials_match_runner_place_in_range",
            ),
        ]

    def __str__(self):
        return f"{self.race} {self.position}: {self.card}"
