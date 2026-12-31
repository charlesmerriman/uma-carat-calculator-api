"""
A player's logged results for one Champions Meeting or League of Heroes event:
one row per ticket (an attempt of five races) and one for the final.

Built for the PvP page's "CM Runs" view (notes/pvp-planner-plan.md, "R3 CM
Runs"). Account only: a guest sees a sign-in card, so there is no device copy.

A RUN IS A FACT ONCE IT IS RACED, A TEAM IS A CHOICE
---------------------------------------------------
A run copies its lineup (uma, style and veteran per spot) from a My team team
and owns that copy. Until a race is logged it also FOLLOWS the team it came
from (`team`, owner 2026-11-12, notes/runs-follow-team-plan.md): a team edit
rewrites the lineup of its unraced tickets (pvp_teams.sync_followers), and a
veteran picked on an unraced ticket goes back to the team. Once raced, a ticket
keeps the lineup it ran with: race wins are stored by SPOT (PvpRunRace.winner),
so rewriting a raced ticket would hand its wins to whoever stands there now.
Deleting a team only clears the link. PvpRunRunner.trained_uma is a LINK to
the veteran that ran (a game veteran is frozen once trained, so a link reads
the same numbers a copy would, and the stats live in one place).

PRIVATE, LIKE A TEAM
--------------------
Every row here is user data (content_snapshot.PRIVATE_MODELS) and none of it
reaches /calculator-data (public_payload_cache._IRRELEVANT_MODELS: the CM Runs
view auto-saves on every dropdown change, the 2026-09-23 lesson). Only the
owner ever reads a row; any later analytics are totals across accounts. Two
things can leave, each copied onto the player's own gallery post when they ask
for it: a Champions Meeting Finals win, and how many races each uma of the
posted team won there (gallery_wins.py).

ONE TABLE FOR BOTH EVENT KINDS
------------------------------
The nullable FK pair and XOR constraint of PvpTeam and PvpGuide. Because one of
the pair is always NULL, and NULLs never collide in a unique constraint, each
"one per slot" rule is a PAIR of partial constraints, one per event FK.
"""

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from .champions_meeting import ChampionsMeeting
from .custom_user import CustomUser
from .league_of_heroes import LeagueOfHeroes
from .pvp_guide import PvpStyle
from .pvp_team import PVP_TEAM_SIZE
from .uma import Uma

# Races in one ticket. A final is one race.
PVP_RUN_RACES = 5
PVP_FINAL_RACES = 1

# Runners in one race, per event kind, so a place is 1st to this. CM: three
# trainers with three umas each (notes/cm-runs-plan-2.md). LoH: your three, the
# opponent's three and six NPCs (a tester, 2026-11-25; notes/loh-places-plan.md).
# The database checks only the largest (PvpRunRacePlace can't see its run's
# kind); pvp_runs._check_places holds each kind to its own.
PVP_RACE_RUNNERS = {"cm": 9, "loh": 12}
PVP_MAX_RACE_RUNNERS = max(PVP_RACE_RUNNERS.values())

# PvpRunRace.winner for a win whose uma the player didn't name: "one of mine won,
# not sure who" (notes/runs-without-winners-plan.md). A day's ticket of a Champions
# Meeting only (pvp_runs._check_races). A `winner` value and not a flag beside it,
# so everything that asks "won or lost" still reads one column and stays right. 9
# and not 3, so it is never mistaken for a fourth spot. Anything that looks the
# winner up among the runners must ask for this first.
PVP_WINNER_NOT_SAID = 9

# The highest day and ticket number per event kind ("cm" / "loh"), checked by
# pvp_runs.py rather than the database so a game change is one line here.
# CM: Round 1 is days 1-2 and Round 2 days 3-4, four attempts a day (GameTora,
# the team, 2026-10-26). LoH: five tickets a day for six days (a tester). A LoH
# ticket can be saved, up to ten at once, so its `day` only groups the 30
# tickets: it says nothing about when one ran, and the client never shows it.
PVP_RUN_DAYS = {"cm": 4, "loh": 6}
PVP_RUN_TICKETS = {"cm": 4, "loh": 5}

# A Champions Meeting final is three trainers, placed 1st to 3rd. LoH ends in
# the Top 96: two 48-player brackets. The player picks one of the teams they
# registered on days 1-6, then only watches (a tester, 2026-10-30), so its
# "final" row holds a lineup, a placement and a note, no race. Every player is
# ranked, not only the Top 96, so the placement goes up to a ceiling no ranking
# will reach (a tester, 2026-11-25), which also keeps a typo out.
PVP_FINAL_PLACEMENTS = 3
PVP_LOH_MAX_PLACEMENT = 1_000_000

PVP_RUN_NOTE_MAX_LENGTH = 120


class PvpRunStage(models.TextChoices):
    DAY = "day", "Day"
    FINAL = "final", "Final"


class PvpFinalsGroup(models.TextChoices):
    """Which finals the player reached. 1st in Group B is not 1st in Group A,
    so a placement means nothing without it. Round 2 has the same two groups
    (PvpRun.round_two_group)."""
    A = "A", "Group A"
    B = "B", "Group B"


class PvpFinalsLeague(models.TextChoices):
    """Which league of the Champions Meeting the player entered. The Finals
    title a player earns depends on league, group and place together, so the
    group and the place alone can't say which one it was."""
    GRADED = "graded", "Graded League"
    OPEN = "open", "Open League"


class PvpRun(models.Model):
    """One ticket of one day, or the final, for one event."""

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="pvp_runs")
    champions_meeting = models.ForeignKey(
        ChampionsMeeting,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="pvp_runs",
    )
    league_of_heroes = models.ForeignKey(
        LeagueOfHeroes,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="pvp_runs",
    )
    stage = models.CharField(max_length=5, choices=PvpRunStage.choices)
    # Set for a day's ticket, NULL for the final (the stage_shape constraint).
    day = models.PositiveSmallIntegerField(null=True, blank=True)
    ticket = models.PositiveSmallIntegerField(null=True, blank=True)
    # The final only; both optional, so a player can log the race before
    # remembering the group, or the other way round.
    finals_group = models.CharField(
        max_length=1, choices=PvpFinalsGroup.choices, blank=True, default=""
    )
    # A Champions Meeting final only (pvp_runs.py refuses it on a LoH's).
    # Blank means the player hasn't said, every final from before the column
    # included: it is never guessed. db_default as well as default, because
    # the old server still inserts rows, without this column, while a deploy runs.
    finals_league = models.CharField(
        max_length=6, choices=PvpFinalsLeague.choices, blank=True, default="", db_default=""
    )
    # Two more things the player says once about the whole Champions Meeting,
    # kept on its final's row beside the league: the group they were in for
    # Round 2 (a ticket's carats depend on it), and that they never reached the
    # Finals. Neither is guessed. pvp_runs.py: a save that leaves one out keeps
    # it, and clearing the final keeps all three. db_default as above.
    round_two_group = models.CharField(
        max_length=1, choices=PvpFinalsGroup.choices, blank=True, default="", db_default=""
    )
    missed_finals = models.BooleanField(default=False, db_default=False)
    # 1..3 on a CM final, 1..PVP_LOH_MAX_PLACEMENT on a LoH one: past a small
    # integer's 32,767, so a PositiveIntegerField.
    placement = models.PositiveIntegerField(null=True, blank=True)
    note = models.CharField(max_length=PVP_RUN_NOTE_MAX_LENGTH, blank=True, default="")
    # The player's word that the races this ticket does not list were never
    # run: with none listed the ticket went unused, with some they stopped
    # after those. Only ever set by the player, never from the clock: "not
    # logged" on a past day may only be slow typing, and a guessed skip would
    # stay wrong. A day's ticket only (pvp_run_stage_shape).
    skipped = models.BooleanField(default=False)
    # The team this ticket was filled from, while it still holds that team's
    # lineup. Only an unraced ticket is ever rewritten through it (module
    # docstring); NULL means no team, or the team was deleted.
    team = models.ForeignKey(
        "PvpTeam", on_delete=models.SET_NULL, null=True, blank=True, related_name="runs"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("stage", "day", "ticket")
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(champions_meeting__isnull=False, league_of_heroes__isnull=True)
                    | Q(champions_meeting__isnull=True, league_of_heroes__isnull=False)
                ),
                name="exactly_one_pvp_run_event",
            ),
            # A day's ticket has a day and a number; a final has neither. Only
            # a final has a group or a placement, and only a day's ticket can
            # be skipped. The isnull terms are not redundant: NULL >= 1 is
            # unknown, and a CHECK passes unknown.
            models.CheckConstraint(
                condition=(
                    Q(
                        stage=PvpRunStage.DAY,
                        day__isnull=False,
                        ticket__isnull=False,
                        day__gte=1,
                        ticket__gte=1,
                        finals_group="",
                        placement__isnull=True,
                    )
                    | Q(stage=PvpRunStage.FINAL, day__isnull=True, ticket__isnull=True, skipped=False)
                ),
                name="pvp_run_stage_shape",
            ),
            # Only a final has a league. A rule of its own, so adding it never
            # dropped the one above from a live table.
            models.CheckConstraint(
                condition=Q(stage=PvpRunStage.FINAL) | Q(finals_league=""),
                name="pvp_run_league_final_only",
            ),
            models.CheckConstraint(
                condition=Q(stage=PvpRunStage.FINAL) | Q(round_two_group=""),
                name="pvp_run_round_two_group_final_only",
            ),
            # Someone who missed the Finals has no result there. A race can't
            # be checked here (another table): pvp_runs.py refuses it.
            models.CheckConstraint(
                condition=(
                    Q(missed_finals=False)
                    | Q(stage=PvpRunStage.FINAL, finals_group="", placement__isnull=True)
                ),
                name="pvp_run_missed_finals_has_no_result",
            ),
            models.UniqueConstraint(
                fields=["user", "champions_meeting", "day", "ticket"],
                condition=Q(champions_meeting__isnull=False, stage=PvpRunStage.DAY),
                name="one_pvp_run_per_cm_ticket",
            ),
            models.UniqueConstraint(
                fields=["user", "league_of_heroes", "day", "ticket"],
                condition=Q(league_of_heroes__isnull=False, stage=PvpRunStage.DAY),
                name="one_pvp_run_per_loh_ticket",
            ),
            models.UniqueConstraint(
                fields=["user", "champions_meeting"],
                condition=Q(champions_meeting__isnull=False, stage=PvpRunStage.FINAL),
                name="one_pvp_final_per_cm",
            ),
            models.UniqueConstraint(
                fields=["user", "league_of_heroes"],
                condition=Q(league_of_heroes__isnull=False, stage=PvpRunStage.FINAL),
                name="one_pvp_final_per_loh",
            ),
        ]

    def __str__(self):
        slot = "final" if self.stage == PvpRunStage.FINAL else f"day {self.day} #{self.ticket}"
        return f"{self.user.username} - {self.event} {slot}"

    @property
    def event(self):
        return self.champions_meeting or self.league_of_heroes

    @property
    def kind(self):
        """The short tag the URLs and the client use: "cm" or "loh"."""
        return "cm" if self.champions_meeting_id else "loh"

    @property
    def event_id(self):
        return self.champions_meeting_id or self.league_of_heroes_id


class PvpRunRunner(models.Model):
    """One of the three umas that ran the ticket, in a spot 0..2.

    A copy of the lineup at the time, never a pointer at a team member: see the
    module docstring. Same shape and rules as PvpTeamMember minus the deck, a
    stand-in uma in two spots included."""

    run = models.ForeignKey(PvpRun, on_delete=models.CASCADE, related_name="runners")
    position = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(PVP_TEAM_SIZE - 1)]
    )
    uma = models.ForeignKey(Uma, on_delete=models.CASCADE, related_name="+")
    style = models.CharField(max_length=10, choices=PvpStyle.choices)
    # Ran as the team's debuffer: copied from the team like the style
    # (pvp_teams.sync_followers), part of the lineup a ticket compares.
    is_debuffer = models.BooleanField(default=False)
    # The veteran that ran (R2), or NULL. A LINK, never a copy of
    # her numbers: models/trained_uma.py says why. Must be the owner's own
    # veteran of this same outfit (trained_umas.check_links, on every save).
    trained_uma = models.ForeignKey(
        "TrainedUma", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        ordering = ("position",)
        constraints = [
            models.UniqueConstraint(
                fields=["run", "position"], name="unique_pvp_run_position"
            ),
            models.CheckConstraint(
                condition=Q(position__lte=PVP_TEAM_SIZE - 1),
                name="pvp_run_position_in_range",
            ),
            models.CheckConstraint(
                condition=~Q(style=PvpStyle.EVERYONE),
                name="pvp_run_runner_runs_one_style",
            ),
        ]

    def __str__(self):
        return f"{self.position}: {self.uma}"


class PvpRunRace(models.Model):
    """One race of a ticket and who won it.

    No row means "not raced yet"; a row with a NULL winner means "lost". The
    two are different on screen (an empty dropdown vs "Loss") and in a win
    rate (an unraced race is not in the denominator)."""

    run = models.ForeignKey(PvpRun, on_delete=models.CASCADE, related_name="races")
    race = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(PVP_RUN_RACES)]
    )
    # The spot (PvpRunRunner.position) of the player's uma that finished
    # first, PVP_WINNER_NOT_SAID when one of theirs did and they didn't say
    # which, or NULL for a loss. pvp_runs.py checks the spot has a runner.
    # pvp_run_winner_in_range below holds the values, so no validator repeats it.
    winner = models.PositiveSmallIntegerField(null=True, blank=True)
    # On a loss, the uma that won it, or NULL (skippable; a catalogue delete
    # leaves the loss standing). Its style only from a replay: a guessed style
    # would muddy the stats (notes/cm-runs-plan-2.md, "Won by"). Never another
    # player's name, account or build.
    lost_to_uma = models.ForeignKey(Uma, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    lost_to_style = models.CharField(max_length=10, blank=True, choices=PvpStyle.choices)

    class Meta:
        ordering = ("race",)
        constraints = [
            models.UniqueConstraint(fields=["run", "race"], name="unique_pvp_run_race"),
            models.CheckConstraint(
                condition=Q(race__gte=1, race__lte=PVP_RUN_RACES),
                name="pvp_run_race_in_range",
            ),
            models.CheckConstraint(
                condition=(
                    Q(winner__isnull=True) | Q(winner__lte=PVP_TEAM_SIZE - 1) | Q(winner=PVP_WINNER_NOT_SAID)
                ),
                name="pvp_run_winner_in_range",
            ),
            models.CheckConstraint(
                condition=Q(winner__isnull=True) | (Q(lost_to_uma__isnull=True) & Q(lost_to_style="")),
                name="pvp_run_lost_to_only_on_loss",
            ),
            models.CheckConstraint(
                condition=~Q(lost_to_style=PvpStyle.EVERYONE), name="pvp_run_lost_to_one_style"
            ),
        ]

    def __str__(self):
        if self.winner is None:
            return f"race {self.race}: lost"
        return f"race {self.race}: {'won' if self.winner == PVP_WINNER_NOT_SAID else f'spot {self.winner}'}"


class PvpLossReason(models.TextChoices):
    """The game's own reason a runner lost (umadump's DefeatType), stored by
    its code so a relabel needs no migration. Only a replay import writes it
    (notes/cm-runs-plan-2.md, PR 5); nothing does yet."""

    WIN = "Win"
    LOSE = "Lose"
    RUNNING_STYLE_MANY = "RunningStyleMany"
    TEMPTAION = "Temptaion"  # sic, the game's spelling
    GUTS_ORDER = "GutsOrder"
    STAMINA = "Stamina"
    LAST_SPURT_FALSE = "LastSpurtFalse"
    LAST_SPURT_TARGET_SPEED_DEC = "LastSpurtTargetSpeedDec"
    PASSIVE_SKILL_NUM = "PassiveSkillNum"
    BLOCK_FRONT_TIME = "BlockFrontTime"
    SPEED = "Speed"
    PROPER_DISTANCE = "ProperDistance"
    PROPER_GROUND = "ProperGround"
    MOTIVATION = "Motivation"


class PvpRunRacePlace(models.Model):
    """Where one of the player's umas finished a race, 1st to 9th: optional
    detail beside the race's `winner`, which stays the one fact a win rate
    reads (notes/cm-runs-plan-2.md, "Places"). A row per runner per race,
    joined to the runner on (run, position), so "no two of yours share a
    place" is one unique constraint."""

    race = models.ForeignKey(PvpRunRace, on_delete=models.CASCADE, related_name="places")
    position = models.PositiveSmallIntegerField(
        validators=[MaxValueValidator(PVP_TEAM_SIZE - 1)]
    )
    place = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(PVP_MAX_RACE_RUNNERS)]
    )
    loss_reason = models.CharField(max_length=40, blank=True, choices=PvpLossReason.choices)

    class Meta:
        ordering = ("position",)
        constraints = [
            models.UniqueConstraint(fields=["race", "position"], name="unique_pvp_run_place_position"),
            models.UniqueConstraint(fields=["race", "place"], name="unique_pvp_run_place_place"),
            models.CheckConstraint(
                condition=Q(position__lte=PVP_TEAM_SIZE - 1), name="pvp_run_place_position_in_range"
            ),
            models.CheckConstraint(
                condition=Q(place__gte=1, place__lte=PVP_MAX_RACE_RUNNERS), name="pvp_run_place_in_range"
            ),
        ]

    def __str__(self):
        return f"spot {self.position}: {self.place}"
