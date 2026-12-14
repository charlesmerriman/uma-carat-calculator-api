"""The operations on a player's Team Trials weekly log. Every
/team-trials/weeks view goes through these (the team_trials_lineups.py split).

THE WEEK IS THE GAME'S. Team Trials runs from Monday 15:00 UTC to the next
(`team_stadium` in the game file: races open at 15:00 on day 2; a Global guide
confirms day 2 is Monday). A week is named by that Monday's date, and
week_start() is the ONE place a moment becomes a week. Worked examples:

    Monday    2026-12-07 14:59 UTC   the week of 2026-11-30 (not reset yet)
    Monday    2026-12-07 15:00 UTC   the week of 2026-12-07
    Sunday    2026-12-13 23:00 UTC   the week of 2026-12-07
    Monday    2026-12-14 03:00 UTC   the week of 2026-12-07

ONE ROW A WEEK, THE BEST MATCH. Only a week's best match counts toward the
class, so the row holds that match and how many were logged. Deciding which of
two matches is the better one is the page's job (utils/teamTrialsWeeks.ts); a
save here replaces the week's row with what it is given.
"""

import datetime

from django.utils import timezone

from calculatorapi.models import TeamTrialsWeek, Uma

RESET_HOUR_UTC = 15
# The game launched in Japan on 2021-02-24; this is that week's Monday. A week
# before it is a typo.
EARLIEST_WEEK = datetime.date(2021, 2, 22)

FIELDS = ("class_name", "best_score", "races_won", "matches", "top_score", "ended")


class WeekRefused(Exception):
    """A write the rules refuse. The message is shown to the player as is."""


def week_start(moment=None):
    """The date of the Monday whose 15:00 UTC reset opened the week `moment`
    falls in (now, when left out)."""
    moment = (moment or timezone.now()).astimezone(datetime.timezone.utc)
    # Shift the clock so a week turns over at midnight, then take that Monday.
    shifted = moment - datetime.timedelta(hours=RESET_HOUR_UTC)
    return shifted.date() - datetime.timedelta(days=shifted.weekday())


def owned(user):
    """The account's logged weeks, newest first."""
    return list(TeamTrialsWeek.objects.filter(user=user).order_by("-week_start"))


def _checked_week(week, now=None):
    """`week` when it is a week a match can have been played in."""
    if week.weekday() != 0:
        raise WeekRefused("A Team Trials week starts on a Monday.")
    if week < EARLIEST_WEEK:
        raise WeekRefused("That week is before the game came out.")
    if week > week_start(now):
        raise WeekRefused("That week has not started yet.")
    return week


def save_week(user, week, fields, now=None):
    """Create or replace `user`'s row for `week` with `fields` (as
    views/team_trials.py validated them). Returns the row.

    Refuses a week that is not a Monday, is before the game, or has not
    started; a top runner that is not an uma that can race; and a week marked
    as ended while it is still running.
    """
    _checked_week(week, now)
    top_uma = None
    if fields.get("top_uma") is not None:
        top_uma = Uma.trainees().filter(pk=fields["top_uma"]).first()
        if top_uma is None:
            raise WeekRefused("That uma can't be a week's top runner.")
    if fields.get("ended") and week == week_start(now):
        raise WeekRefused("This week is still running.")
    row, _ = TeamTrialsWeek.objects.update_or_create(
        user=user, week_start=week,
        defaults={**{field: fields[field] for field in FIELDS if field in fields}, "top_uma": top_uma},
    )
    return row


def delete_week(user, week):
    """Remove `user`'s row for `week`. True when there was one."""
    deleted, _ = TeamTrialsWeek.objects.filter(user=user, week_start=week).delete()
    return bool(deleted)
