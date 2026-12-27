from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q

from .banner_timeline import BannerTimeline
from .event_kind import KIND_MAX_LENGTH, EventKind, StoryEventKind
from .source_notes import SourceNotes
from .support_card import SupportCard
from .uma import Uma

OTHER_REWARDS_MAX = 30

# The four hint books an event pays, in the order every list of four holds them:
# Book, Textbook, Rare Book, Rare Textbook of Hints.
HINT_BOOK_FIELDS = (
    "hint_book_amount", "hint_textbook_amount", "rare_hint_book_amount", "rare_hint_textbook_amount",
)


def validate_other_rewards(value):
    """A list of {"label": text, "amount": a whole number}: the items an event
    pays that the planner never counts (Monies, Alarm Clocks and so on). Kept so
    an import of the Carat Data Sheet loses nothing; shown nowhere yet."""
    if not isinstance(value, list):
        raise ValidationError("A list of rewards.")
    if len(value) > OTHER_REWARDS_MAX:
        raise ValidationError(f"At most {OTHER_REWARDS_MAX} rewards.")
    for index, reward in enumerate(value, start=1):
        if not isinstance(reward, dict) or set(reward) != {"label", "amount"}:
            raise ValidationError(f"Reward {index}: a label and an amount.")
        label, amount = reward["label"], reward["amount"]
        if not isinstance(label, str) or not label.strip() or len(label) > 60:
            raise ValidationError(f"Reward {index}: a label of 60 characters at most.")
        # bool is an int in Python; True is not an amount.
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise ValidationError(f"Reward {index}: a whole number, zero or more.")


class LaterDaysAt(models.TextChoices):
    """When day 2 onward of a multi-day payout arrives."""

    START_TIME = "start_time", "The same time of day as the start"
    RESET = "reset", "The daily reset (15:00 UTC)"


class StartHour(models.IntegerChoices):
    """The hour (UTC) a PREDICTED start snaps to. A confirmed start is typed as
    an instant and needs none."""

    RELEASE = 22, "22:00 UTC, when most things release"
    RESET = 15, "15:00 UTC, the daily reset"


class StoryEvent(SourceNotes):
    """An event, shown on the Timeline under its banner: a story event (most
    rows), a main story chapter, an anniversary's missions or a special event,
    or one of the kinds in EventKind (`kind`). notes/story-events-plan.md is the plan
    for story events, notes/story-events-plan-2.md for the other kinds. The
    class keeps its first name: renaming it would rename the table, the payload
    key and the snapshot entry for nothing a player sees.

    Its reward figures are the event's own (2,160 carats for a recent story
    event). The income ledger reads them for every row `in_income`
    (ledger._event_rows); the odds and selector eligibility never do. Until
    2026-12-02 income came from GameEvent, one bucket per banner window, which
    release 2 of the Carat Data Sheet rework dropped.

    WHO OWNS WHICH COLUMN. The deploy's import_game_data writes what the game
    states: `game_id`, `name` (Global's), `jp_name`, the five instants, and the
    rewards while `rewards_edited` is off. The rewards and free cards are
    Global's, else JP's; Global's all-zero rewards or empty card list mean not
    filled in yet, so JP's stay until Global states one. Editors own the
    picture, the working English name of an event Global hasn't named yet,
    and each card's mark and note. An editor who changes a reward ticks
    `rewards_edited` (the admin does it for them), and the import leaves the
    rewards alone from then on: the team's own figures (the Carat Data Sheet)
    win over the files'.

    DATES. A story event runs with its banner, and its rewards can be claimed
    for a few days after. A main story chapter has a start and no end. An
    anniversary's missions and a special event have their own end. The game's
    own instants are used when Global has run the event; until then they come
    from the banner (predictions.story_event_dates has the rule per kind).

    BECOMING THE ROW FOR EVERY IN-GAME EVENT (notes/carat-data-sheet-plan.md).
    The columns from `payout_days` down, the links and notes (SourceNotes) and
    LegendRaceEntry were added for that, in the plan's first PR. NOTHING READS
    THEM YET: this table is still display only until the plan's income switch
    (PR 4), and every row still shows on the Timeline as before until its
    switch is read (PR 6). `carat_amount` stays the event's WHOLE carat total,
    as the import, the Timeline and every existing row mean it.
    """

    # Plain text, with no `choices`: a kind is one of the four built in above
    # or a slug from EventKind, a table editors add to. clean() checks it, and
    # the admin form offers both as one list (models/event_kind.py).
    kind = models.CharField(
        max_length=KIND_MAX_LENGTH,
        default=StoryEventKind.STORY,
        db_index=True,
        help_text="What kind of event this is. It decides the row's label and which dates it shows.",
    )
    # Unique within a kind, not across the table: main story part 7 and story
    # event 7 would be different things. Blank on an event an editor adds by
    # hand (a gift or a collaboration the game's files don't describe).
    game_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="game id",
        help_text=(
            "The game's id for this event within its kind, e.g. story event 1022. Written by "
            "the game-data import; blank on an event added by hand."
        ),
    )
    name = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Global's name for the event. Written by the import; blank until Global runs it.",
    )
    # Shown while `name` is blank, so Global's official name replaces it the day
    # the game ships one (owner, 2026-11-17). Never the Japanese title: an event
    # with neither reads "Story event" on the site.
    working_name = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text=(
            "An English name for an event Global hasn't named yet, written by an editor. "
            "Shown only while Name is blank."
        ),
    )
    jp_name = models.CharField(
        max_length=255, blank=True, default="", verbose_name="JP name",
        help_text="The event's name in the JP client. For editors only; the site never shows it.",
    )
    # Every kind's picture lives here and draws in the same place on the row
    # (owner, 2026-11-20: "prepare a place for those images just like the story
    # events"). The import never writes it.
    image = models.ImageField(
        upload_to="story_events/", null=True, blank=True,
        help_text=(
            "The event's logo or picture. Optional: the row is drawn without one. Best as a "
            "transparent PNG twice as wide as tall (1024 x 512), like the story event logos, so "
            "stacked rows line up. For a batch, name files by kind and id: main-story-7.png, "
            "anniversary-138.png, special-1001.png."
        ),
    )
    banner_timeline = models.ForeignKey(
        BannerTimeline,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="story_events",
        help_text=(
            "The banner this event runs with. The import matches it by start date and "
            "never changes it once set, so a correction here sticks."
        ),
    )

    global_start_at = models.DateTimeField(null=True, blank=True, verbose_name="Global start")
    global_end_at = models.DateTimeField(null=True, blank=True, verbose_name="Global end")
    global_claim_end_at = models.DateTimeField(
        null=True, blank=True, verbose_name="Global claim deadline",
        help_text="The last moment to claim the event's rewards, a few days after it ends.",
    )
    jp_start_at = models.DateTimeField(null=True, blank=True, verbose_name="JP start")
    jp_end_at = models.DateTimeField(null=True, blank=True, verbose_name="JP end")

    carat_amount = models.PositiveIntegerField(default=0, verbose_name="carats")
    uma_ticket_amount = models.PositiveIntegerField(default=0, verbose_name="uma scout tickets")
    support_ticket_amount = models.PositiveIntegerField(
        default=0, verbose_name="support scout tickets")
    ssr_shard_amount = models.PositiveIntegerField(
        default=0, verbose_name="SSR crystal shards",
        help_text="Rainbow Crystal Shards.")
    sr_shard_amount = models.PositiveIntegerField(
        default=0, verbose_name="SR crystal shards",
        help_text="Gold Crystal Shards.")
    # Hint books: what an uma's skills are levelled with (the planner's Hint
    # Books panel, notes/hint-books-plan.md). Named as the game names them; the
    # Carat Data Sheet calls them Green, Rare Green, Gold and Rare Gold. A
    # database default as well: the version before this one makes events too,
    # while both run and after a rollback, and it doesn't know the columns.
    hint_book_amount = models.PositiveIntegerField(
        default=0, db_default=0, verbose_name="Books of Hints",
        help_text="For white skills, steps 1 and 2. Green on the sheet.")
    hint_textbook_amount = models.PositiveIntegerField(
        default=0, db_default=0, verbose_name="Textbooks of Hints",
        help_text="For white skills, step 3. Rare Green on the sheet.")
    rare_hint_book_amount = models.PositiveIntegerField(
        default=0, db_default=0, verbose_name="Rare Books of Hints",
        help_text="For gold skills, steps 1 and 2. Gold on the sheet.")
    rare_hint_textbook_amount = models.PositiveIntegerField(
        default=0, db_default=0, verbose_name="Rare Textbooks of Hints",
        help_text="For gold skills, step 3. Rare Gold on the sheet.")
    rewards_edited = models.BooleanField(
        default=False,
        verbose_name="rewards set by hand",
        help_text=(
            "Ticked automatically when a reward is changed here. While ticked, the game-data "
            "import leaves the rewards alone. Untick it to let the next deploy refill them from "
            "the game files."
        ),
    )

    # ── How the carats are paid (the sheet's "Length" and "First Day") ──────
    # With the defaults an event pays everything at its start, which is what
    # `carat_amount` alone has always meant.
    payout_days = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
        verbose_name="days it pays over",
        help_text=(
            "How many days the carats are paid over. 1 pays everything at the start. A story "
            "event pays over 4."
        ),
    )
    first_day_carats = models.PositiveIntegerField(
        default=0,
        verbose_name="first-day carats",
        help_text=(
            "The part of the carats above that is paid in one go at the start, on top of that "
            "day's share. A login gift of 3,300 then 300 a day for nine more days is 6,000 "
            "carats, 3,000 of them first-day, over 10 days."
        ),
    )
    later_days_at = models.CharField(
        max_length=10,
        choices=LaterDaysAt.choices,
        default=LaterDaysAt.START_TIME,
        verbose_name="later days arrive at",
        help_text="When day 2 onward pays. Login gifts usually follow the daily reset.",
    )
    start_hour = models.PositiveSmallIntegerField(
        choices=StartHour.choices,
        default=StartHour.RELEASE,
        verbose_name="predicted start hour",
        help_text="The time of day a predicted start lands on. Ignored once Global's start is known.",
    )
    other_rewards = models.JSONField(
        default=list, blank=True, validators=[validate_other_rewards],
        help_text=(
            'What else the event pays that the planner never counts, as '
            '[{"label": "Monies", "amount": 100000}]. Kept for the record; not shown on the site. '
            "Green, Rare Green, Gold and Rare Gold here are the sheet's names for the hint books "
            "above, which are what the planner reads."
        ),
    )
    in_income = models.BooleanField(
        default=False,
        verbose_name="counts in the planner",
        help_text="Whether the planner counts this event's rewards as income.",
    )
    # Which row of the Carat Data Sheet made this event (tab, JP start, name),
    # so importing the sheet again updates the row instead of adding a twin.
    # Blank on an event typed by hand or made by the game import.
    sheet_key = models.CharField(max_length=200, blank=True, default="", editable=False)
    # Three values on purpose. Empty means AUTOMATIC: shown when the event is
    # one of the four built-in kinds or has a picture, its own or its kind's
    # (the owner's rule, 2026-12-01). True and False are an editor's choice and
    # always win. A plain tick would have to be flipped by every piece of code
    # that can add a picture, and none of them could tell "nobody decided" from
    # "an editor hid it".
    show_on_timeline = models.BooleanField(
        null=True, blank=True, default=None,
        verbose_name="show on Timeline",
        help_text=(
            "Automatic shows the event when it has a picture (its own or its kind's) or is a "
            "story-type event. Show and Hide are your own choice and always win. A hidden event "
            "still counts in the planner."
        ),
    )

    class Meta:
        verbose_name = "free card event"
        verbose_name_plural = "free card events"
        ordering = ("kind", "game_id", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("kind", "game_id"), condition=Q(game_id__isnull=False),
                name="one_story_event_per_kind_and_game_id",
            ),
            models.UniqueConstraint(
                fields=("sheet_key",), condition=~Q(sheet_key=""),
                name="one_story_event_per_sheet_row",
            ),
            models.CheckConstraint(
                condition=Q(first_day_carats__lte=F("carat_amount")),
                name="story_event_first_day_within_total",
                violation_error_message="First-day carats can't be more than the event's carats.",
            ),
        ]

    def clean(self):
        super().clean()
        if self.kind not in StoryEventKind.values and not EventKind.objects.filter(slug=self.kind).exists():
            raise ValidationError({"kind": f'"{self.kind}" is not a kind of event. Add it under Event kinds first.'})

    @property
    def shown_name(self):
        """Global's name, else the editors' working name, else blank."""
        return self.name or self.working_name

    def __str__(self):
        label = StoryEventKind(self.kind).label if self.kind in StoryEventKind.values else "Event"
        number = f" {self.game_id}" if self.game_id is not None else ""
        return self.shown_name or self.jp_name or f"{label}{number}"


class StoryEventCard(models.Model):
    """A free reward an event gives away, with the editors' mark: a support
    card, or an uma (Special Week (Commander) from a main story chapter). Exactly
    one of the two, by a check constraint (the UserPlannedBanner idiom).

    No copies column: every event gives five of each support card (a teammate,
    2026-11-17; the game files agree for every kind), and an uma is one.

    `must_get` is the one mark the site has (owner, 2026-11-17): only the cards
    the old sheet marked "Must" carry it, and a card without it shows nothing in
    its place. Never a scale.
    """

    story_event = models.ForeignKey(StoryEvent, on_delete=models.CASCADE, related_name="cards")
    support_card = models.ForeignKey(
        SupportCard, on_delete=models.CASCADE, null=True, blank=True,
        related_name="story_event_links")
    # Never read by selector eligibility, like the card above: an uma on an
    # event and no banner stays refused under a real cutoff.
    uma = models.ForeignKey(
        Uma, on_delete=models.CASCADE, null=True, blank=True, related_name="story_event_links",
        help_text="A free character, instead of a support card.")
    must_get = models.BooleanField(
        default=False,
        verbose_name="must get",
        help_text="Marks a card worth going out of your way for. Most cards don't have it.",
    )
    note = models.CharField(
        max_length=80, blank=True, default="",
        help_text="Optional, shown beside the card. 80 characters.",
    )
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        verbose_name = "free reward"
        verbose_name_plural = "free rewards"
        ordering = ("order", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("story_event", "support_card"), name="one_story_event_card_per_event",
            ),
            models.UniqueConstraint(
                fields=("story_event", "uma"), condition=Q(uma__isnull=False),
                name="one_story_event_uma_per_event",
            ),
            models.CheckConstraint(
                condition=(Q(support_card__isnull=False, uma__isnull=True)
                           | Q(support_card__isnull=True, uma__isnull=False)),
                name="story_event_reward_is_a_card_or_an_uma",
            ),
        ]

    def __str__(self):
        reward = self.support_card if self.support_card_id else self.uma
        return f"{reward.name if reward else '?'} from {self.story_event}"


class LegendRaceEntry(models.Model):
    """One race of a Legend Race event: the uma to beat, what beating her
    pays, and her picture. The event is a StoryEvent whose kind's `schedule`
    is `legend_race`; an event has two to four of these.

    NO DATES HERE. A Legend Race event follows a fixed step: race 1 starts with
    the event, each later race three days on at the daily reset, so a race's
    dates come from the event's start and this row's `order`, never typed
    (notes/carat-data-sheet-plan.md, "How the sheet dates an event").

    No uniqueness on the uma: one uma has run in two events.
    """

    event = models.ForeignKey(StoryEvent, on_delete=models.CASCADE, related_name="legend_races")
    uma = models.ForeignKey(Uma, on_delete=models.CASCADE, related_name="legend_race_entries")
    order = models.PositiveSmallIntegerField(
        default=0, help_text="The race's place in the event, first is 0.")
    carat_amount = models.PositiveIntegerField(default=0, verbose_name="carats")
    ssr_shard_amount = models.PositiveIntegerField(default=0, verbose_name="SSR crystal shards")
    sr_shard_amount = models.PositiveIntegerField(default=0, verbose_name="SR crystal shards")
    other_rewards = models.JSONField(default=list, blank=True, validators=[validate_other_rewards])
    image = models.ImageField(
        upload_to="legend_races/", null=True, blank=True,
        help_text="The race's own picture from the game: her name, with or without her portrait.",
    )

    class Meta:
        verbose_name = "legend race"
        verbose_name_plural = "legend races"
        ordering = ("order", "id")

    def __str__(self):
        return f"{self.uma} ({self.event})"
