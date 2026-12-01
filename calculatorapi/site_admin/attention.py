"""
Needs attention (notes/admin-mode-plan.md, PR 10, extra a): a short list of
checks, each naming the records that probably want an editor (a window with
no picture, an event whose rewards are all zero), shown on Today, in the
admin window for the records on the page, and on each record's editor.

ONE ANSWER, CACHED. `build()` runs every check (about one query each, plus
the date maps the dated checks share) and the answer is kept in the
"site-admin" cache for five minutes, never in "default" (its 40 slots hold
the public payload). Every admin write drops it, at once and again on
commit (`forget`, called by trail.record and by a dismissal), so a save is
reflected straight away; the five minutes only bound what an import or a
shell write leaves stale. The view filters the answer to the checks the
caller may see (access.can), so one cached copy serves everyone.

EACH CHECK names records by id, with their labels, and its Library link is
`?attention=<key>`: the list route swaps the key for the ids server side
(lists.list_rows), so a check of any size makes a short address.

"MARK AS FINE" (AttentionDismissal) takes one record out of one check. The
"missing from the game files" checks name game ids, not records: their
items open Add an uma or Add a support card with the game id and name
filled in, or point at an existing row with no game id whose name fits.

THE CHOICES, checked against production on 2026-12-01:
  * No purpose line: only umas and cards featured on a banner that is
    running or starts within SOON. No uma or card had one yet (447 umas,
    572 cards), and every featured one on the predicted timeline was 186
    and 260: a list that long is noise. The window is the bot's own look-ahead
    on Today.
  * Placeholder cards are never listed.
  * A check nobody acts on is removed, not kept: review the list with the
    team after two weeks of use.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Callable

from django.core.cache import caches
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from .. import game_data_sources, predictions, timeline_visibility
from ..models import (
    AttentionDismissal,
    BannerSupport,
    BannerTimeline,
    BannerUma,
    DailyLegendRaceRelease,
    EventKind,
    EventKindSchedule,
    GameEvent,
    StoryEvent,
    StoryEventKind,
    SupportCard,
    Uma,
)
from ..game_data_sources import name_matches
from . import game_files, registry

CACHE_ALIAS = "site-admin"
KEY = "attention"
TTL = 5 * 60
# "Soon", for the purpose-line check and Today's bot preview.
SOON = timedelta(days=14)

REWARD_FIELDS = (
    "carat_amount", "carats_throughout", "support_ticket_amount", "uma_ticket_amount",
    "sr_shard_amount", "sr_crystal_amount", "ssr_shard_amount", "ssr_crystal_amount",
)

RECORDS = "records"
MISSING = "missing"

# How pressing a check is, for Today's two groups (notes/admin-overhaul-plan.md):
# SOON is about something players are seeing now or are about to (a banner
# running or starting within two weeks, an upcoming event, dates the game
# files already hold); BACKLOG is everything that can wait, so 563 cards
# with no borderless picture stop sitting beside the one banner running on
# predicted dates. Said by each check, here, so the site never guesses it
# from a check's key.
URGENT = "soon"
BACKLOG = "backlog"


@dataclass(frozen=True)
class Check:
    key: str
    model: type
    title: str
    # One record's line on its own editor: "No picture".
    issue: str
    # (context) -> the check's items, before dismissals.
    find: Callable
    kind: str = RECORDS
    urgency: str = BACKLOG


class _Context:
    """What several checks share, built once per answer: now, and the
    effective-date maps (three calendars resolved together, offsets and all)."""

    def __init__(self):
        self.now = timezone.now()
        self._maps = None

    @property
    def maps(self):
        if self._maps is None:
            self._maps = predictions.build_effective_date_maps()
        return self._maps

    def soon_windows(self):
        """Banner windows running now or starting within SOON."""
        horizon = self.now + SOON
        return [
            row_id for row_id, entry in self.maps[BannerTimeline].items()
            if entry["start_date"] and entry["end_date"]
            and entry["start_date"] <= horizon and entry["end_date"] >= self.now
        ]


def _blank(name):
    return Q(**{f"{name}__isnull": True}) | Q(**{name: ""})


def _items(queryset, *names):
    """[{id, label}] in one query; the label is the first non-empty of `names`."""
    names = names or ("name",)
    return [
        {"id": row[0], "label": next((str(value) for value in row[1:] if value), f"#{row[0]}")}
        for row in queryset.values_list("pk", *names)
    ]


def _card_items(queryset):
    """A card's label as SupportCard.__str__ writes it, "name (game id)":
    several cards share a name."""
    return [
        {"id": pk, "label": f"{name} ({game_id})" if game_id else name}
        for pk, name, game_id in queryset.values_list("pk", "name", "game_id")
    ]


def _windows_without_picture(_context):
    return _items(BannerTimeline.objects.filter(_blank("image")).order_by("jp_start_date"))


def _windows_running_on_predictions(context):
    ids = [
        row_id for row_id, entry in context.maps[BannerTimeline].items()
        if entry["is_predicted"] and entry["start_date"] and entry["end_date"]
        and entry["start_date"] <= context.now <= entry["end_date"]
    ]
    return _items(BannerTimeline.objects.filter(pk__in=ids).order_by("jp_start_date"))


def _umas_without_purpose(context):
    featured = BannerUma.objects.filter(banner_timeline__in=context.soon_windows()).values("umas")
    return _items(Uma.objects.filter(purpose="", pk__in=featured).order_by("name"))


def _cards_without_purpose(context):
    featured = BannerSupport.objects.filter(banner_timeline__in=context.soon_windows()).values("support_cards")
    return _card_items(SupportCard.objects.filter(purpose="", is_placeholder=False, pk__in=featured).order_by("name"))


def _umas_without_borderless(_context):
    return _items(Uma.objects.filter(_blank("image_borderless")).order_by("name"))


def _cards_without_borderless(_context):
    return _card_items(SupportCard.objects.filter(_blank("image_borderless"), is_placeholder=False).order_by("name"))


def _events_without_rewards(context):
    events = list(GameEvent.objects.filter(banner_timeline__isnull=False, **{name: 0 for name in REWARD_FIELDS}))
    dates = predictions.build_game_event_date_map(events, context.maps[BannerTimeline])
    # Upcoming or running: an event with no date (no resolved banner) stays out.
    return [
        {"id": event.pk, "label": event.name}
        for event in sorted(events, key=lambda event: dates[event.pk]["start_date"] or context.now)
        if dates[event.pk]["end_date"] and dates[event.pk]["end_date"] >= context.now
    ]


def _batches_without_banner(_context):
    return _items(DailyLegendRaceRelease.objects.filter(banner_timeline__isnull=True).order_by("name"))


def _free_card_events_without_picture(_context):
    # Shown events only: a hidden one with no picture is the normal state of a
    # login gift or a race mission (timeline_visibility's rule).
    shown = timeline_visibility.shown_events(StoryEvent.objects.filter(_blank("image"), kind__in=StoryEventKind.values))
    return _items(shown.order_by("jp_start_at"), "name", "working_name")


EVENT_REWARD_FIELDS = (
    "carat_amount", "uma_ticket_amount", "support_ticket_amount", "ssr_shard_amount", "sr_shard_amount",
)


def _events_undated(_context):
    """Events in the planner's income that nothing can date: no Global
    start, no JP start and no banner."""
    return _items(StoryEvent.objects.filter(
        in_income=True, global_start_at__isnull=True, jp_start_at__isnull=True, banner_timeline__isnull=True,
    ).order_by("pk"), "name", "working_name", "kind")


def _income_events_without_rewards(context):
    """Upcoming events in the planner's income with every reward at zero."""
    events = [event for event in StoryEvent.objects.filter(
        in_income=True, **{name: 0 for name in EVENT_REWARD_FIELDS}).prefetch_related("legend_races")
        if not any(race.carat_amount for race in event.legend_races.all())]
    if not events:
        return []
    dates = predictions.resolve_event_dates(events)
    return [
        {"id": event.pk, "label": event.shown_name or event.kind}
        for event in events
        if dates[event.pk]["start_date"] and dates[event.pk]["start_date"] >= context.now
    ]


def _legend_events_with_one_race(_context):
    legend = EventKind.objects.filter(schedule=EventKindSchedule.LEGEND_RACE).values("slug")
    events = StoryEvent.objects.filter(kind__in=legend).annotate(races=Count("legend_races")).filter(races__lt=2)
    return _items(events.order_by("pk"), "name", "working_name")


def _global_dates_known(_context):
    """Predicted windows the global game file already dates (PR 15): each item
    carries the file's dates, so its editor opens with them filled in."""
    return game_files.global_dates_known()


def _missing(model, snapshot_name):
    def find(_context):
        known = set(model.objects.exclude(game_id__isnull=True).values_list("game_id", flat=True))
        # Rows with no game id yet: "Add" would duplicate one whose name fits.
        unlinked = list(model.objects.filter(game_id__isnull=True).values_list("pk", "name"))
        items = []
        for card in game_data_sources.missing_cards(game_data_sources.snapshot_cards(snapshot_name), known):
            existing = next(
                ({"id": pk, "label": name} for pk, name in unlinked if name_matches(name, card.get("chara_name", ""))),
                None,
            )
            items.append({"game_id": card["id"], "name": card.get("name", ""), "existing": existing})
        return items
    return find


CHECKS = (
    Check("window-no-picture", BannerTimeline, "Banner windows with no picture", "No picture",
          _windows_without_picture),
    Check("window-predicted-running", BannerTimeline, "Banners running on predicted dates",
          "Running on predicted dates", _windows_running_on_predictions, urgency=URGENT),
    Check("uma-no-purpose", Uma, "Umas on a banner soon with no purpose line", "No purpose line",
          _umas_without_purpose, urgency=URGENT),
    Check("card-no-purpose", SupportCard, "Support cards on a banner soon with no purpose line",
          "No purpose line", _cards_without_purpose, urgency=URGENT),
    Check("uma-no-borderless", Uma, "Umas with no borderless picture", "No borderless picture",
          _umas_without_borderless),
    Check("card-no-borderless", SupportCard, "Support cards with no borderless picture",
          "No borderless picture", _cards_without_borderless),
    Check("event-no-rewards", GameEvent, "Upcoming game events with every reward at zero",
          "Every reward at zero", _events_without_rewards, urgency=URGENT),
    Check("legend-batch-no-banner", DailyLegendRaceRelease, "Legend race batches with no banner", "No banner",
          _batches_without_banner, urgency=URGENT),
    Check("free-card-event-no-picture", StoryEvent, "Free card events with no picture", "No picture",
          _free_card_events_without_picture),
    Check("event-undated", StoryEvent, "Events in the planner with no date at all", "No date",
          _events_undated, urgency=URGENT),
    Check("event-income-no-rewards", StoryEvent, "Upcoming events in the planner with every reward at zero",
          "Every reward at zero", _income_events_without_rewards, urgency=URGENT),
    Check("legend-race-one-race", StoryEvent, "Legend Race events with fewer than two races", "Fewer than two races",
          _legend_events_with_one_race),
    Check("window-global-dates-known", BannerTimeline, "Banners whose Global dates the game files already have",
          "Global dates in the game files", _global_dates_known, urgency=URGENT),
    Check("uma-missing", Uma, "Umas in the game files but not on the site", "Not on the site",
          _missing(Uma, "cards"), kind=MISSING),
    Check("card-missing", SupportCard, "Support cards in the game files but not on the site", "Not on the site",
          _missing(SupportCard, "support_cards"), kind=MISSING),
)
BY_KEY = {check.key: check for check in CHECKS}


def item_key(check, item):
    return str(item["game_id"] if check.kind == MISSING else item["id"])


def build():
    """Every check's answer, dismissals left out. Uncached: see `answer`."""
    context = _Context()
    marked = set(AttentionDismissal.objects.values_list("check_key", "object_id"))
    checks = []
    for check in CHECKS:
        items = [item for item in check.find(context) if (check.key, item_key(check, item)) not in marked]
        checks.append({
            "key": check.key,
            "kind": check.kind,
            "urgency": check.urgency,
            "resource": registry.resource_name(check.model),
            "title": check.title,
            "issue": check.issue,
            "count": len(items),
            "items": items,
        })
    return {"checks": checks, "built_at": context.now.isoformat()}


def answer():
    """The cached answer (built when absent)."""
    cache = caches[CACHE_ALIAS]
    cached = cache.get(KEY)
    if cached is None:
        cached = build()
        cache.set(KEY, cached, TTL)
    return cached


def forget():
    """Drop the cached answer now, and again when the write commits: a request
    between the two would otherwise cache the answer from before it."""
    cache = caches[CACHE_ALIAS]
    cache.delete(KEY)
    transaction.on_commit(lambda: cache.delete(KEY))


def ids_for(key, model):
    """A records check's ids, for the Library's `?attention=<key>`, or None
    when the key is unknown or names another table."""
    check = BY_KEY.get(key)
    if check is None or check.kind != RECORDS or check.model is not model:
        return None
    entry = next(entry for entry in answer()["checks"] if entry["key"] == key)
    return [item["id"] for item in entry["items"]]


def dismissed():
    """Every dismissal, newest first, for "Show dismissed"."""
    rows = AttentionDismissal.objects.select_related("dismissed_by").order_by("-dismissed_at", "-id")
    return [
        {
            "check": row.check_key,
            "title": BY_KEY[row.check_key].title if row.check_key in BY_KEY else row.check_key,
            "resource": registry.resource_name(BY_KEY[row.check_key].model) if row.check_key in BY_KEY else None,
            "object_id": row.object_id,
            "label": row.label,
            "by": row.dismissed_by.username if row.dismissed_by else None,
            "at": row.dismissed_at.isoformat(),
        }
        for row in rows
    ]


def dismiss(request, check, object_id, label=""):
    AttentionDismissal.objects.get_or_create(
        check_key=check.key, object_id=object_id,
        defaults={"label": label[:255], "dismissed_by": request.user},
    )
    forget()


def undismiss(check, object_id):
    AttentionDismissal.objects.filter(check_key=check.key, object_id=object_id).delete()
    forget()
