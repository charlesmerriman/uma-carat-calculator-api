"""
When an event pays its carats, day by day (notes/carat-data-sheet-plan.md,
"The income rule"; the owner's pick, 2026-12-01, after a teammate confirmed it).

Pure and DB-free, like race_payouts.py: it takes an event's columns and its
resolved start and returns instants and amounts. The ledger (ledger.py) puts
them on one row; the client counts each payout whose instant is between now
and the planned banner's end. So a banner that ends two days into a four-day
story event is credited the two days already paid, and income stays a
function of the banner's end date alone.

THE RULE
--------
- Day 1, at the event's start: `first_day_carats` plus the first share of
  the rest.
- Days 2 to `payout_days`: one share each, at the start's time of day on
  each following day (`start_time`), or at the daily reset (15:00:00 UTC)
  that follows (`reset`, login gifts: a teammate, 2026-12-01: a 22:00 Day 1 is
  followed by Day 2 at the next reset).
- Shares are whole numbers that add up exactly: day k pays
  round(rest x k / days) - round(rest x (k - 1) / days), with halves rounded
  up, so 2,160 over 4 days is 540 a day and 1,000 over 3 is 333, 334, 333.

A Legend Race event pays each race on its own: ledger.py dates one row per
race from predictions.legend_race_dates.
"""

from datetime import timedelta

DAILY_RESET_HOUR = 15
DAY = timedelta(days=1)


def _rounded(numerator, denominator):
    """numerator / denominator to the nearest whole number, halves up."""
    return (2 * numerator + denominator) // (2 * denominator)


def shares(total, days):
    """`total` split into `days` whole shares that add up to it exactly."""
    days = max(1, days)
    return [_rounded(total * k, days) - _rounded(total * (k - 1), days) for k in range(1, days + 1)]


def payout_instants(start, days, later_days_at):
    """The instant each of `days` payouts lands, the first at `start`."""
    instants = [start]
    if later_days_at == "reset":
        reset = start.replace(hour=DAILY_RESET_HOUR, minute=0, second=0, microsecond=0)
        if reset <= start:
            reset += DAY
        instants += [reset + DAY * index for index in range(days - 1)]
    else:
        instants += [start + DAY * index for index in range(1, days)]
    return instants


def event_payouts(event, start):
    """[(instant, carats)] for an event resolved to start at `start`: one
    entry per payout day, the first at `start`. One entry when the event pays
    in one go."""
    days = max(1, event.payout_days)
    first = min(event.first_day_carats, event.carat_amount)
    amounts = shares(event.carat_amount - first, days)
    amounts[0] += first
    return list(zip(payout_instants(start, days, event.later_days_at), amounts))
