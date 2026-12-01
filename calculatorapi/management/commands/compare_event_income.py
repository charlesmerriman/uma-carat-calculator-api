"""
What the planner's event income would be under each source, banner by banner,
before the owner flips CalculationConstants.event_income_source
(notes/carat-data-sheet-plan.md, PR 4). Read-only.

    python manage.py compare_event_income --dry-run

For every banner still ahead: the carats, tickets and shards the old game
events pay by its end, and what the events pay by its end, counted the way the
client counts them: every payout after now and at or before the banner's end,
and a game event's throughout pool as frontend/src/utils/incomeLedger.ts
counts it (cumulativeThroughoutCarats): what is left of it on the decay curve
now, for every banner ending at or after the pool's own banner end less the
grace days. A pool is NOT dropped because its banner started before now: one
that began hours earlier was, and the old column read thousands short
(Daptrius, 2026-12-01).
Then the events that could pay but are not in income, and the events in
income with no date.

`--dry-run` is accepted and changes nothing (the command never writes); it is
there so the command reads like every other one run on production.
"""

import math
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from calculatorapi.ledger import build_income_ledger
from calculatorapi.models import (
    BannerTimeline, CalculationConstants, EventKind, EventKindSchedule, GameEvent, StoryEvent,
)
from calculatorapi.predictions import build_effective_date_maps, build_game_event_date_map, resolve_event_dates

ITEMS = ("carats", "uma_tickets", "support_tickets", "ssr_shards", "sr_shards")


def _days(start, end):
    """Whole UTC days between two instants' days (utcDaysBetween)."""
    return (end.date() - start.date()).days


def _throughout_left(row, now, k):
    """What a throughout pool still pays now, on the client's decay curve
    (remainingThroughoutForRow), rounded up to ten as it rounds."""
    curve_end = row["throughout_end"] - timedelta(days=k.throughout_end_offset_days)
    span = _days(row["date"], curve_end)
    if span <= 0:
        return 0
    fraction = min(max(_days(row["date"], now) / span, 0), 1)
    decay, slope = float(k.throughout_decay_k), float(k.throughout_decay_linear_slope)
    e_neg_k = math.exp(-decay)
    exponential = (math.exp(-decay * fraction) - e_neg_k) / (1 - e_neg_k)
    share = max(0, min(1, exponential), min(1, (1 - fraction) * slope))
    return math.ceil(round(share * row["carats_throughout"], 6) / 10) * 10


def _throughout_counts(row, now, end, k):
    """Whether a banner ending at `end` reaches this pool (throughoutCountsBy)."""
    pool_end = row["throughout_end"]
    if not row["carats_throughout"] or pool_end is None or pool_end < now:
        return False
    return pool_end - timedelta(days=k.throughout_filter_grace_days) <= end


def _paid_by(rows, now, end, k):
    """Each item's total over the rows' payouts after `now` and by `end`, and
    what is left of each throughout pool the banner reaches."""
    totals = dict.fromkeys(ITEMS, 0)
    for row in rows:
        if row["day_carats"]:
            totals["carats"] += sum(carats for instant, carats in zip(row["payouts"], row["day_carats"])
                                    if now < instant <= end)
        elif now < row["date"] <= end:
            totals["carats"] += row["carats"]
        if _throughout_counts(row, now, end, k):
            totals["carats"] += _throughout_left(row, now, k)
        if now < row["date"] <= end:
            for item in ITEMS[1:]:
                totals[item] += row[item]
    return totals


class Command(BaseCommand):
    help = "Compare the planner's event income from game events and from events, banner by banner. Read-only."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Accepted; the command never writes.")
        parser.add_argument("--limit", type=int, default=60, help="How many banners ahead to list.")

    def handle(self, *args, **options):  # pylint: disable=too-many-locals
        now = timezone.now()
        k = CalculationConstants.load()
        maps = build_effective_date_maps()
        banners = maps[BannerTimeline]
        game_events = list(GameEvent.objects.all())
        old_rows = build_income_ledger(
            game_events=game_events, game_event_emap=build_game_event_date_map(game_events, banners),
            race_sources=())
        events = list(StoryEvent.objects.filter(in_income=True).prefetch_related("legend_races__uma"))
        dates = resolve_event_dates(events)
        legend = EventKind.objects.filter(schedule=EventKindSchedule.LEGEND_RACE).values_list("slug", flat=True)
        new_rows = build_income_ledger(game_events=[], game_event_emap={}, race_sources=(),
                                       events=events, event_dates=dates, legend_kinds=list(legend))
        names = dict(BannerTimeline.objects.values_list("id", "name"))
        ahead = sorted(
            (entry["end_date"], banner_id) for banner_id, entry in banners.items()
            if entry["end_date"] is not None and entry["end_date"] > now
        )[: options["limit"]]
        self.stdout.write(f"{'Banner ends':<12} {'carats: old':>12} {'events':>8} {'diff':>7}   "
                          f"tickets old/events   shards old/events   banner")
        for end, banner_id in ahead:
            old, new = _paid_by(old_rows, now, end, k), _paid_by(new_rows, now, end, k)
            self.stdout.write(
                f"{end.date().isoformat():<12} {old['carats']:>12} {new['carats']:>8} "
                f"{new['carats'] - old['carats']:>+7}   "
                f"{old['uma_tickets'] + old['support_tickets']:>6}/{new['uma_tickets'] + new['support_tickets']:<12}"
                f"{old['ssr_shards'] + old['sr_shards']:>6}/{new['ssr_shards'] + new['sr_shards']:<12} "
                f"{names.get(banner_id, '')[:40]}")
        left_out = StoryEvent.objects.filter(in_income=False).filter(
            Q(carat_amount__gt=0) | Q(uma_ticket_amount__gt=0) | Q(support_ticket_amount__gt=0)
            | Q(ssr_shard_amount__gt=0) | Q(sr_shard_amount__gt=0))
        self.stdout.write(f"\nEvents with rewards that are not in income: {left_out.count()}")
        for event in left_out.order_by("kind", "id")[:30]:
            self.stdout.write(f"  {event.kind:<14} {event.pk:>6}  {event.shown_name or '(no name)'}")
        undated = [event for event in events if dates[event.id]["start_date"] is None]
        self.stdout.write(f"Events in income with no date: {len(undated)}")
        for event in undated[:30]:
            self.stdout.write(f"  {event.kind:<14} {event.pk:>6}  {event.shown_name or '(no name)'}")
