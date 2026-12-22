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
class, so the row holds that match and how many were logged. A PUT replaces the
week's row with what it is given: deciding which of two matches is the better
one is then the page's job (utils/teamTrialsWeeks.ts). A match the server
stores (team_trials_matches.py) is added here instead, by tally(), the page's
addMatch done on the server.
"""

import datetime

from django.utils import timezone

from calculatorapi.models import TEAM_TRIALS_WEEK_MATCHES_MAX, TeamTrialsWeek, Uma

RESET_HOUR_UTC = 15
# The game launched in Japan on 2021-02-24; this is that week's Monday. A week
# before it is a typo.
EARLIEST_WEEK = datetime.date(2021, 2, 22)

# Only what a PUT names is written (save_week). `note` is the one a page can
# leave out on purpose: a save from a page older than the field, or one that
# changes something else, keeps the week's note.
FIELDS = ("class_name", "best_score", "races_won", "matches", "top_score", "ended", "note")


class WeekRefused(Exception):
    """A write the rules refuse. The message is shown to the player as is."""


def week_start(moment=None):
    """The date of the Monday whose 15:00 UTC reset opened the week `moment`
    falls in (now, when left out)."""
    moment = (moment or timezone.now()).astimezone(datetime.timezone.utc)
    # Shift the clock so a week turns over at midnight, then take that Monday.
    shifted = moment - datetime.timedelta(hours=RESET_HOUR_UTC)
    return shifted.date() - datetime.timedelta(days=shifted.weekday())


def opens_at(day):
    """week_start() read the other way: the moment the first week named `day`
    or later opened. A match was played in one of those weeks exactly when it
    was played at this moment or after, so a query can ask for them.

        Monday    2026-12-14   Monday 2026-12-14 15:00 UTC
        Tuesday   2026-12-15   Monday 2026-12-21 15:00 UTC
    """
    monday = day + datetime.timedelta(days=-day.weekday() % 7)
    return datetime.datetime.combine(monday, datetime.time(RESET_HOUR_UTC), tzinfo=datetime.timezone.utc)


def owned(user):
    """The account's logged weeks, newest first."""
    return list(TeamTrialsWeek.objects.filter(user=user).order_by("-week_start"))


def checked_week(week, now=None):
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
    checked_week(week, now)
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


def tally(rows, user, week, match, count):
    """Add one match to its week, the way the page's addMatch does
    (utils/teamTrialsWeeks.ts), and return the row when it changed, else None.

    `rows` is {week_start: TeamTrialsWeek} for the weeks in play, changed in
    place (a new row is added to it, unsaved). `match` carries score,
    races_won, top_uma (an Uma or None), top_score and class_name.

    A COUNTED match (`count`) adds one to the week's matches, starts the week
    when it has no row, and fills a blank class. Either way a better score
    takes the best: the match's races won and top runner come with it, and a
    tie keeps the row. A match that is not counted never starts a week (the
    player may have removed it) and never touches `matches` or `ended`.
    Nor ever the week's `note`: that is the player's own text.
    """
    best = {
        "best_score": match["score"],
        "races_won": match["races_won"],
        "top_uma": match["top_uma"],
        "top_score": match["top_score"],
    }
    row = rows.get(week)
    if row is None:
        if not count:
            return None
        row = TeamTrialsWeek(user=user, week_start=week, class_name=match["class_name"], matches=1, **best)
        rows[week] = row
        return row
    changed = False
    if match["score"] > row.best_score:
        for field, value in best.items():
            setattr(row, field, value)
        changed = True
    if count:
        row.matches = min(TEAM_TRIALS_WEEK_MATCHES_MAX, row.matches + 1)
        row.class_name = row.class_name or match["class_name"]
        changed = True
    return row if changed else None


def delete_week(user, week):
    """Remove `user`'s row for `week`. True when there was one."""
    deleted, _ = TeamTrialsWeek.objects.filter(user=user, week_start=week).delete()
    return bool(deleted)
