"""
Which events the Timeline shows, and under which banner
(notes/carat-data-sheet-plan.md, "On the Timeline: one switch per event").

THE RULE (owner, 2026-12-01)
----------------------------
`StoryEvent.show_on_timeline` is yes, no, or not set. Yes and no are an
editor's choice and always win. Not set is AUTOMATIC: shown when the event is
one of the four built-in kinds (story, main story, anniversary, special) or
has a picture, its own or its kind's. A hidden event still counts in the
planner; this is about the Timeline only.

Legend Race events are never shown here: their place is the Legend Races page.

`shown_events()` is the one place the rule lives, as one query. PR 8's Admin
view route asks `hidden_events()` for the rest, so the two always split the
table between them.

A reader can ask for more than the default: the Timeline's filter has a
checkbox per kind, and ticking one shows every event of the kind.
`optional_events()` is what that adds, the events only the AUTOMATIC rule
leaves out. An editor's No stays a No: those never leave the server.
"""

from bisect import bisect_right

from django.db.models import Q

from .models import EventKind, EventKindSchedule, StoryEvent, StoryEventKind


def _rule():
    """(shown, excluded) as Q objects over StoryEvent."""
    # A picture (the event's own or its kind's) shows an event only when its
    # kind lets pictures do that (EventKind.pictures_show; off for the two
    # mission kinds, PR 10). The four built-in kinds always show.
    picture_kinds = EventKind.objects.filter(pictures_show=True)
    pictured_kinds = picture_kinds.exclude(image="").exclude(image__isnull=True).values("slug")
    legend_kinds = EventKind.objects.filter(schedule=EventKindSchedule.LEGEND_RACE).values("slug")
    has_picture = ~Q(image="") & Q(image__isnull=False)
    automatic = Q(show_on_timeline__isnull=True) & (
        Q(kind__in=StoryEventKind.values)
        | (has_picture & Q(kind__in=picture_kinds.values("slug")))
        | Q(kind__in=pictured_kinds)
    )
    return Q(show_on_timeline=True) | automatic, Q(kind__in=legend_kinds)


def shown_events(queryset=None):
    """The events the Timeline shows."""
    shown, excluded = _rule()
    queryset = StoryEvent.objects.all() if queryset is None else queryset
    return queryset.filter(shown).exclude(excluded)


def hidden_events(queryset=None):
    """The events it doesn't: what Admin view draws besides (never a Legend
    Race event, which has its own page)."""
    shown, excluded = _rule()
    queryset = StoryEvent.objects.all() if queryset is None else queryset
    return queryset.exclude(shown).exclude(excluded)


def optional_events(queryset=None):
    """The hidden events a reader may still switch on, kind by kind: hidden by
    the automatic rule alone (no picture, or a kind whose pictures don't show
    it), never one an editor set to Hide."""
    return hidden_events(queryset).filter(show_on_timeline__isnull=True)


def banner_placements(events, event_dates, banner_emap):
    """{event.id: banner id} for the banner card each event sits under: the
    one it is linked to, else the banner running at its resolved start (the
    latest banner starting at or before it). Worked out when the payload is
    built, never stored. An event with neither has no entry."""
    starts = sorted(
        (entry["start_date"], banner_id) for banner_id, entry in banner_emap.items()
        if entry["start_date"] is not None
    )
    instants = [start for start, _banner in starts]
    placements = {}
    for event in events:
        if event.banner_timeline_id is not None:
            placements[event.id] = event.banner_timeline_id
            continue
        entry = event_dates.get(event.id)
        start = entry["start_date"] if entry else None
        if start is None:
            continue
        index = bisect_right(instants, start) - 1
        if index >= 0:
            placements[event.id] = starts[index][1]
    return placements
