"""
A kind of in-game event beyond the four the site began with: a login gift, a
race mission, a Trainer Skill Test, and whatever the game adds next
(notes/carat-data-sheet-plan.md, "Kinds are admin data").

WHY A TABLE AND NOT A LIST IN CODE
----------------------------------
The Carat Data Sheet has eleven event tabs and a hidden twelfth nobody listed.
A new kind has to be a row an editor adds, not a migration and a deploy. A
kind also owns two facts that belong to no single event: the label a player
reads, and the one logo the game draws for every event of that kind (Agnes
Tachyon's and the Trainer Skill Test's, for two).

THE FOUR BUILT-IN KINDS HAVE NO ROW HERE
----------------------------------------
story, main_story, anniversary and special (StoryEventKind, below) keep
their labels and date rules in code, so the 80 rows that
exist are untouched. `StoryEvent.kind` is plain text holding either one of
those four or a slug from this table; `event_kind_choices()` is the one list
of both, and `StoryEvent.clean()` checks against it.

BEHAVIOUR IS CHOSEN BY THE RULE COLUMNS, NEVER BY A SLUG IN AN `if`
-------------------------------------------------------------------
date_source        where an event of this kind gets its dates
prediction_anchor  what a predicted date is measured from
schedule           one event, or a Legend Race event's races three days apart
Nothing reads them yet: the date and income code arrives in later PRs of the
same plan.
"""

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import ProtectedError

# One width for a kind's name everywhere it is stored.
KIND_MAX_LENGTH = 32


class EventKindDateSource(models.TextChoices):
    BANNER = "banner", "The banner it runs with"
    OWN = "own", "Its own JP dates"


class EventKindAnchor(models.TextChoices):
    BANNERS = "banners", "The banner calendar"
    OWN_KIND = "own_kind", "The last confirmed event of this kind"


class EventKindSchedule(models.TextChoices):
    STANDARD = "standard", "One event"
    LEGEND_RACE = "legend_race", "A Legend Race event: races three days apart"


class StoryEventKind(models.TextChoices):
    """What kind of event a row is. The game numbers each kind on its own, so a
    `game_id` means something only beside its kind (notes/story-events-plan-2.md).

    story        a story event (`story_event_data`), runs with its banner
    main_story   a main story chapter (`main_story_part`), arrives with a banner
                 and never closes
    anniversary  an anniversary's Part 2 missions and login bonus (the missions'
                 `event_id` in `mission_data`), outlasts its banner
    special      a one-off event (`fan_raid_data`, or one an editor adds by hand)
    """

    STORY = "story", "Story event"
    MAIN_STORY = "main_story", "Main story"
    ANNIVERSARY = "anniversary", "Anniversary missions"
    SPECIAL = "special", "Special event"


def validate_not_built_in(value):
    """A slug can't shadow one of the four kinds the code already knows."""
    if value in StoryEventKind.values:
        raise ValidationError(f'"{value}" is one of the built-in kinds. Pick another name.')


# The two mission kinds (the Carat Data Sheet's Missions and Race Missions
# tabs, imported in 2026-12 before the sheet was retired): the rows the game
# import gives a campaign id and the linker a mission logo (PR 10). Here so
# event_art can read it without a cycle.
MISSION_KINDS = ("missions", "race_missions")


def _events_of_kind(slug):
    # Through the app registry, not an import: story_event.py imports this
    # module, and the two must not import each other.
    return apps.get_model("calculatorapi", "StoryEvent").objects.filter(kind=slug)


def event_kind_choices():
    """Every kind an event can be: the four built in, then this table's, as
    (value, label) pairs. One query."""
    return [*StoryEventKind.choices, *EventKind.objects.values_list("slug", "name")]


class EventKind(models.Model):
    slug = models.SlugField(
        max_length=KIND_MAX_LENGTH,
        unique=True,
        validators=[validate_not_built_in],
        help_text=(
            "The kind's short name in the data, e.g. login_gift. Lower case, no spaces. "
            "It can't be changed once events use it."
        ),
    )
    name = models.CharField(
        max_length=60,
        help_text='The label a player reads on an event of this kind, e.g. "Login gift".',
    )
    order = models.PositiveSmallIntegerField(
        default=100,
        help_text="Where this kind sorts among a banner's events. Lower comes first.",
    )
    image = models.ImageField(
        upload_to="event_kinds/", null=True, blank=True,
        help_text=(
            "One picture for every event of this kind that has none of its own, like the "
            "game's Trainer Skill Test logo. Optional. Twice as wide as tall (1024 x 512)."
        ),
    )
    # Whether a picture (an event's own, or this one) puts an event of this kind
    # on the Timeline by itself. Off for Missions and Race Missions: they have
    # logos since PR 10 (notes/carat-data-sheet-plan.md) and would crowd the
    # banners (the owner, 2026-12-02: add them, kept off for now). An event's
    # own switch still wins either way; Admin view shows the hidden ones.
    pictures_show = models.BooleanField(
        default=True, verbose_name="Pictures put these on the Timeline",
        help_text=(
            "On: an event of this kind shows on the Timeline once it has a picture (its own, "
            "or the kind's). Off: it stays hidden until its own switch is set to Show."
        ),
    )
    date_source = models.CharField(
        max_length=8, choices=EventKindDateSource.choices, default=EventKindDateSource.OWN,
        help_text="Where an event of this kind gets its dates until Global confirms them.",
    )
    prediction_anchor = models.CharField(
        max_length=8, choices=EventKindAnchor.choices, default=EventKindAnchor.BANNERS,
        help_text=(
            "What a predicted date is measured from. Race missions use the last confirmed "
            "one of their own kind, so none lands before it."
        ),
    )
    schedule = models.CharField(
        max_length=12, choices=EventKindSchedule.choices, default=EventKindSchedule.STANDARD,
    )

    class Meta:
        verbose_name = "event kind"
        verbose_name_plural = "event kinds"
        ordering = ("order", "name")

    def __str__(self):
        return self.name

    def events_in_use(self):
        """The events of this kind. `kind` is text on the event, not a foreign
        key, so the database doesn't protect a kind that is in use; this does."""
        return _events_of_kind(self.slug)

    def clean(self):
        super().clean()
        if self.pk is None:
            return
        # A renamed slug would orphan every event still holding the old one.
        saved = type(self).objects.filter(pk=self.pk).values_list("slug", flat=True).first()
        if saved is not None and saved != self.slug and _events_of_kind(saved).exists():
            raise ValidationError({"slug": "Events already use this name, so it can't change."})

    def delete(self, *args, **kwargs):
        used = list(self.events_in_use()[:5])
        if used:
            raise ProtectedError(
                f'Events still use the kind "{self.name}". Move or delete them first.', used,
            )
        return super().delete(*args, **kwargs)
