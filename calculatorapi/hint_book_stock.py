"""
When each monthly hint book amount takes effect on Global, for the planner
(`hint_book_stock_data` in /calculator-data).

A step Global's files date uses that date. One only JP has had is predicted
from its JP start, against the banner calendar and moved by its schedule
offsets, by the same function that dates an event from its own JP dates
(predictions.build_effective_date_maps). Then, per source:

  - A predicted step that JP had BEFORE one Global has already confirmed is
    left out: Global went past it.
  - The paid pass's first step has no date of its own when it is only
    predicted (`start` null: from the beginning). A payout can't come before
    the pass launches, and that day is the constant `training_pass_start_date`,
    which an editor sets; two estimates of one launch could disagree and leave
    the first months paying nothing.
"""

from types import SimpleNamespace

from calculatorapi.models import HintBookSource, HintBookStock, StoryEvent
from calculatorapi.models.story_event import HINT_BOOK_FIELDS
from calculatorapi.predictions import build_effective_date_maps, effective_sort_key


def _dates(rows):
    """{row id: entry}, dated as an event with those JP and Global starts."""
    events = [
        SimpleNamespace(id=row.id, kind=None, start_hour=None, jp_end_at=None, global_end_at=None,
                        jp_start_at=row.jp_start_at, global_start_at=row.global_start_at)
        for row in rows
    ]
    return build_effective_date_maps(events=events)[StoryEvent]


def _passed(row, confirmed):
    """Did Global already get a later step of this row's source?"""
    return row.global_start_at is None and any(
        other.source == row.source and other.jp_start_at and row.jp_start_at
        and other.jp_start_at > row.jp_start_at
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
