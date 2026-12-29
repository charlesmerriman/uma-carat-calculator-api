"""
A player's veterans: umas they finished training, with the stats, aptitudes and
skills each one ended on (notes/pvp-planner-plan.md, R2, "Veterans for CM Runs").

A FACT ABOUT THE PERSON, NEVER A CHOICE
---------------------------------------
A veteran lives on the account, used by every event's teams and logged runs.
Nothing about it goes on Plan or PvpTeam. A team member and a logged run's
runner hold a LINK (`trained_uma`, nullable, SET_NULL) and never a copy of the
numbers: a game veteran cannot change once its training ends, so the link
always reads what a copy would, and the stats live in one place.

THREE SOURCES, ONE TABLE
------------------------
`import`: read from the player's own game export (umadump's
trained_chara_data.json), parsed in their browser. `import_key` is the game's
own id for the veteran (`trained_chara_id`, unique within one game account, so
two accounts' veterans can share one). A re-import matches on it together with
the outfit and `trained_at`; a race replay has only the number.

ALL OF IT IS KEPT, MINUS OTHER PEOPLE (owner, 2026-10-26)
---------------------------------------------------------
`game_data` holds the veteran's whole game object as the file gave it: sparks,
both parents, the training deck, the career's races, titles, the player's own
game account id and memo. Features promote a field to a real column when they
need to query it (the stats, aptitudes and skills already are). The one thing
removed is OTHER players' account ids (a borrowed veteran's owner, a borrowed
parent's owner): stripped in the browser before upload and again here
(trained_umas.strip_other_players), so they are never stored. `is_borrowed`
remembers that a veteran was someone else's after the id is gone.
`manual`: typed in on the Collection page, the path for phone players. The team's
"enter the stats and skills of your umas" is this.
`lookup`: found by her Partner ID (notes/partner-lookup-plan.md). Her numbers are
the game's, so they are locked like an import's, but she is no part of the
player's file: a re-import neither removes nor flags her. She may be anybody's,
and WHOSE SHE IS IS NEVER STORED: every account id and trainer name is removed,
her own `viewer_id` included (trained_umas.strip_owner), and `is_borrowed` stays
False. She has no `import_key`: the game's id is unique only inside one game
account, so on somebody else's veteran it could collide with the player's own.
It stays in `game_data`, one part of what "the same veteran" is
(trained_umas.same_veteran). When a file has her, the import turns this row
into the import row, so her label, note and links stay.

TWO NOTES, ONE OF THEM THE GAME'S
---------------------------------
`memo` is the game's own short memo, copied from the file on every import.
`note` is the site's, typed by the player in Team Trials or the Collection;
no import touches it (trained_umas.import_veterans).

A RE-IMPORT NEVER STRIPS CM HISTORY
-----------------------------------
A re-import updates in place each veteran the file still has: the same
`import_key`, outfit and `trained_at` (trained_umas._pick_held). One missing from
the new file is deleted, UNLESS a logged run links it: then it is kept and flagged
`missing_from_import`, so the run keeps its stats (trained_umas.import_veterans).

ONE GAME ACCOUNT AT A TIME
--------------------------
An import from another game account is refused unless the player chose to
replace this one (game_account.py). After that, a veteran kept for a logged run
can share her number with a new one, so `import_key` is unique among the rows
NOT flagged, and whatever looks a veteran up by it takes the unflagged row.

PRIVATE: content_snapshot.PRIVATE_MODELS, public_payload_cache._IRRELEVANT_MODELS.
"""

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Coalesce

from .custom_user import CustomUser
from .skill import Skill
from .uma import Uma

# NO cap on how many veterans an account keeps (owner, 2026-10-26: "we have no
# use for a limit"). The owner's account held 256 after 15 months, about 7 KB
# each raw. What bounds a request is the import's unpacked size and the
# per-veteran size below (views/trained_uma.py), which protect the server.

# The game's stats run 1..1200 in most scenarios and past that in some; the
# ceiling is generous on purpose, it only stops typos like 12000.
TRAINED_UMA_STAT_MAX = 2000
TRAINED_UMA_LABEL_MAX_LENGTH = 40
TRAINED_UMA_SKILL_CAP = 80
# The game's memo is a few characters; the ceiling only stops abuse.
TRAINED_UMA_MEMO_MAX_LENGTH = 100
# The player's own note on a Team Trials plan or a logged week: a few lines of
# text. The ceiling only stops abuse.
PLAYER_NOTE_MAX_LENGTH = 1000
# The same on a veteran, wherever it is written (the Collection, Team Trials).
# This is the most any of them holds; how long one THIS person may write is
# benefits.LIMITS' PVP_NOTE_LENGTH, applied by trained_umas.
VETERAN_NOTE_MAX_LENGTH = 2000
# One veteran's raw game object, serialized. The owner's average is 7 KB; the
# ceiling stops a crafted request from filling the database.
TRAINED_UMA_GAME_DATA_MAX_BYTES = 64 * 1024

# The ten aptitude columns, in the catalogue's key order (frontend AptitudeKey).
# 1..8 = G..S, as the game stores them. NULL = not known (a hand entry left blank).
APTITUDE_KEYS = ("turf", "dirt", "short", "mile", "medium", "long", "front", "pace", "late", "end")
STAT_FIELDS = ("speed", "stamina", "power", "guts", "wit")


class TrainedUmaSource(models.TextChoices):
    IMPORT = "import", "From the game"
    MANUAL = "manual", "By hand"
    LOOKUP = "lookup", "By Partner ID"


def _stat():
    return models.PositiveSmallIntegerField(validators=[MaxValueValidator(TRAINED_UMA_STAT_MAX)])


def _aptitude():
    return models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(8)]
    )


class TrainedUma(models.Model):
    """One veteran. One outfit: a member may only link a veteran of her own outfit."""

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name="trained_umas")
    uma = models.ForeignKey(Uma, on_delete=models.CASCADE, related_name="+")
    # The player's own name for it ("Oguri for CM 21"); blank shows the uma's name.
    label = models.CharField(max_length=TRAINED_UMA_LABEL_MAX_LENGTH, blank=True, default="")

    speed = _stat()
    stamina = _stat()
    power = _stat()
    guts = _stat()
    wit = _stat()

    apt_turf = _aptitude()
    apt_dirt = _aptitude()
    apt_short = _aptitude()
    apt_mile = _aptitude()
    apt_medium = _aptitude()
    apt_long = _aptitude()
    apt_front = _aptitude()
    apt_pace = _aptitude()
    apt_late = _aptitude()
    apt_end = _aptitude()

    # The game's evaluation score, or one typed by hand.
    rank_score = models.PositiveIntegerField(null=True, blank=True)
    # The game's grade for that score as its own number (1 = G ... 18 = SS+,
    # 19 = UG, 20 = UG1 ...), promoted out of game_data["rank"] so the list can
    # show "A+ 13,815" without loading the raw object. The frontend owns the
    # letters (utils/veteranGrade.ts). NULL for a hand entry: the game's
    # thresholds are not published, so a score typed by hand gets no grade.
    rank_grade = models.PositiveSmallIntegerField(null=True, blank=True)

    # The strategy she was trained on, as the game numbers it (1 Front Runner,
    # 2 Pace Chaser, 3 Late Surger, 4 End Closer), promoted out of
    # game_data["running_style"] for the Team Trials planner: its picker
    # starts her on it and its analytics count it. NULL for a hand entry, and
    # for an import whose file did not say.
    running_style = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(4)]
    )

    source = models.CharField(max_length=6, choices=TrainedUmaSource.choices)
    # The game's trained_chara_id; set exactly when source is "import" (a
    # looked-up veteran's stays in game_data: module docstring).
    import_key = models.PositiveBigIntegerField(null=True, blank=True)
    imported_at = models.DateTimeField(null=True, blank=True)
    # Kept by a re-import only because a logged run links it (module docstring).
    missing_from_import = models.BooleanField(default=False)
    # The whole game object, other players' ids removed (module docstring).
    # NULL for a hand entry. Never in the list route: it is about 7 KB each.
    game_data = models.JSONField(null=True, blank=True)
    # The player's own note on the veteran, from the game. Shown only to them.
    memo = models.CharField(max_length=TRAINED_UMA_MEMO_MAX_LENGTH, blank=True, default="")
    # The SITE's note on her, typed on the site (Team Trials or the Collection;
    # notes/team-trials-plan-3.md, T13), never the game's `memo` above. An
    # import never writes it, so it survives a re-import, a lineup swap and
    # "Make active". Shown only to the player, like `label`. `db_default`, so
    # an insert from the app still running during `migrate` (which knows no
    # such column) gets "".
    note = models.CharField(max_length=VETERAN_NOTE_MAX_LENGTH, blank=True, default="", db_default="")
    # Another player's veteran (a rental), from the game's use_type / owner.
    is_borrowed = models.BooleanField(default=False)
    # When the game says she finished training (`create_time`), promoted out
    # of game_data so the list can be newest first: one import saves every
    # row at the same instant, so created_at cannot order them. NULL for a
    # hand entry, which then sorts by when it was added.
    trained_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Newest first: when she was trained if the game said, else when added.
        ordering = (Coalesce("trained_at", "created_at").desc(), "-id")
        constraints = [
            models.UniqueConstraint(
                fields=["user", "import_key"],
                # Not the flagged: "ONE GAME ACCOUNT AT A TIME" above.
                condition=Q(import_key__isnull=False, missing_from_import=False),
                name="one_trained_uma_per_import_key",
            ),
            models.CheckConstraint(
                condition=(
                    Q(source=TrainedUmaSource.IMPORT, import_key__isnull=False)
                    | Q(source__in=[TrainedUmaSource.MANUAL, TrainedUmaSource.LOOKUP], import_key__isnull=True)
                ),
                name="trained_uma_source_matches_key",
            ),
            models.CheckConstraint(
                condition=Q(running_style__gte=1, running_style__lte=4) | Q(running_style__isnull=True),
                name="trained_uma_running_style_in_range",
            ),
            *[
                models.CheckConstraint(
                    condition=Q(**{f"{stat}__lte": TRAINED_UMA_STAT_MAX}),
                    name=f"trained_uma_{stat}_in_range",
                )
                for stat in STAT_FIELDS
            ],
            *[
                models.CheckConstraint(
                    # NULL passes a CHECK, which is what "not known" needs.
                    condition=Q(**{f"apt_{key}__gte": 1, f"apt_{key}__lte": 8})
                    | Q(**{f"apt_{key}__isnull": True}),
                    name=f"trained_uma_apt_{key}_in_range",
                )
                for key in APTITUDE_KEYS
            ],
        ]

    def __str__(self):
        return f"{self.user.username} - {self.label or self.uma}"

    @property
    def from_game(self):
        """Whether her numbers are the game's (locked, with `game_data` behind
        them) and not typed by hand. Ask this, never `source == "import"`."""
        return self.source in (TrainedUmaSource.IMPORT, TrainedUmaSource.LOOKUP)

    def aptitudes(self):
        """{"turf": 7, ...}: the wire's `apt`, the catalogue's shape."""
        return {key: getattr(self, f"apt_{key}") for key in APTITUDE_KEYS}


class TrainedUmaSkill(models.Model):
    """A skill a veteran learned, at its level (a unique skill levels up)."""

    trained_uma = models.ForeignKey(TrainedUma, on_delete=models.CASCADE, related_name="skills")
    skill = models.ForeignKey(Skill, on_delete=models.CASCADE, related_name="+")
    level = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(10)]
    )

    class Meta:
        ordering = ("id",)
        constraints = [
            models.UniqueConstraint(fields=["trained_uma", "skill"], name="unique_trained_uma_skill"),
            models.CheckConstraint(
                condition=Q(level__gte=1, level__lte=10), name="trained_uma_skill_level_in_range"
            ),
        ]

    def __str__(self):
        return f"{self.skill} (level {self.level})"
