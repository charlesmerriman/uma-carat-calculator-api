"""
When each hint book amount no event pays takes effect on Global, for the
planner (`hint_book_stock_data` in /calculator-data).

A step Global's files date uses that date. One only JP has had is predicted
from its JP start, against the banner calendar and moved by its schedule
offsets, by the same function that dates an event from its own JP dates
(predictions.build_effective_date_maps). Then, per source:

  - A predicted step that JP had BEFORE one Global has already confirmed is
    left out: Global went past it.
  - A one-off's amounts are the same story: once Global has confirmed that id,
    JP's row for it is left out, whatever Global gave.
  - The paid pass's first step has no date of its own when it is only
    predicted (`start` null: from the beginning). A payout can't come before
    the pass launches, and that day is the constant `training_pass_start_date`,
    which an editor sets; two estimates of one launch could disagree and leave
    the first months paying nothing.

AN UMA OUTING IS A SITE EVENT TOO (StoryEvent, kind `special`, the same game
id), where its carats are counted. Its books are dated by that event, so the
two land together, and are left out once an editor puts books on the event
itself: they count once.
"""

from types import SimpleNamespace

from calculatorapi.models import BannerTimeline, HintBookSource, HintBookStock, StoryEvent
from calculatorapi.models.story_event import HINT_BOOK_FIELDS, StoryEventKind
from calculatorapi.predictions import build_effective_date_maps, effective_sort_key, story_event_dates


def _dates(rows):
    """{row id: entry}, dated as an event with those JP and Global starts. An
    outing takes its site event's dates, and has none when that event has its
    own books."""
    outings = {row.game_id: row for row in rows if row.source == HintBookSource.OUTING}
    site_events = list(StoryEvent.objects.filter(kind=StoryEventKind.SPECIAL, game_id__in=outings)) if outings else []
    events = [
        # Keyed apart from the site's events, whose ids are another table's.
        SimpleNamespace(id=("stock", row.id), kind=None, start_hour=None, jp_end_at=None, global_end_at=None,
                        jp_start_at=row.jp_start_at, global_start_at=row.global_start_at)
        for row in rows
    ]
    maps = build_effective_date_maps(events=[*events, *site_events])
    own = maps[StoryEvent]
    dates = {row.id: own[("stock", row.id)] for row in rows if ("stock", row.id) in own}
    for event in site_events:
        row_id = outings[event.game_id].id
        if any(getattr(event, field) for field in HINT_BOOK_FIELDS):
            dates.pop(row_id, None)
        else:
            dates[row_id] = story_event_dates(event, maps[BannerTimeline], own.get(event.id))
    return dates


def _passed(row, confirmed):
    """Did Global already get this row's one-off, or a later step of its source?"""
    return row.global_start_at is None and any(
        other.source == row.source and (
            (row.game_id and other.game_id == row.game_id)
            or (other.jp_start_at and row.jp_start_at and other.jp_start_at > row.jp_start_at)
        )
        for other in confirmed
    )


def stock_payload():
    """[{source, start, <the four amounts>}], each source's steps in date order."""
    rows = list(HintBookStock.objects.all())
    dates = _dates(rows)
    confirmed = [row for row in rows if row.global_start_at is not None]
    steps = []
    for source in HintBookSource.values:
        of_source = sorted(
            (row for row in rows if row.source == source and row.id in dates and not _passed(row, confirmed)),
            key=lambda row: effective_sort_key(dates[row.id]),
        )
        for index, row in enumerate(of_source):
            start = dates[row.id]["start_date"]
            if source == HintBookSource.PASS_PAID and index == 0 and row.global_start_at is None:
                start = None
            elif start is None:
                continue
            steps.append({"source": source, "start": start, **{
                field: getattr(row, field) for field in HINT_BOOK_FIELDS}})
    return steps
