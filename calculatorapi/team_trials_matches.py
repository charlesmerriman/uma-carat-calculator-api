"""The operations on a player's stored Team Trials matches (notes/team-trials-plan-2.md,
PR 7). Every /team-trials/matches view goes through these.

WHAT A SAVE DOES, in one transaction:

  1. Each match is stored by its `played_at`: a moment the account has stored
     before is updated in place (its runners replaced), a new one is added.
  2. Each NEW match is counted into its week (team_trials_weeks.tally: matches
     + 1, the best raised when beaten), oldest first, so two matches of one
     week in one request count as two. A match seen before only raises the
     week's best (a re-read can score higher, as files did before the Victory
     fix). A new match sent with `counted` is one the page logged into its week
     before this route existed: it is stored and treated as seen.
  3. The week is never rebuilt from stored matches: typed matches feed the
     same tally and leave no match row (models/team_trials.py, TeamTrialsMatch).

Removing a match leaves its week alone, and reading the same file again after
that counts it again, as a first read would. That is the price of a week that
is only ever added to; the page offers removal for a match read by mistake.

THE SERVER LINKS, THE PAGE NEVER DOES. A runner arrives with the game's ids
only: `card` (the outfit) and `import_key` (the veteran). The uma and the
veteran are looked up here, one query each for the whole request, and the
veteran only among the caller's own. An outfit the site does not have yet is
stored with no uma rather than refused.

The query count does not grow with the request: the account row is locked
first (two tabs posting the same file wait for each other), then one read
each for the stored moments, the umas, the veterans and the weeks, and one
write each for new matches, updated matches, old runners, new runners, and
each week that changed.
"""

from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone

from calculatorapi import team_trials_weeks
from calculatorapi.models import CustomUser, TeamTrialsMatch, TeamTrialsMatchRunner, TeamTrialsWeek, TrainedUma, Uma

# A size cap on one request, not on how many an account keeps.
MATCHES_PER_SAVE = 50
# The list route's newest-first page. Two months of play, and the figures the
# page works out are for the runners fielded lately.
MATCHES_LISTED = 500

_MATCH_FIELDS = ("score", "victory", "races_won", "won_races", "support", "class_name")
_RUNNER_FIELDS = ("race", "position", "card", "import_key", "style", "place", "score", "base", "skills", "fired")


class MatchRefused(Exception):
    """A save the rules refuse. The message is shown to the player as is."""


def owned(user):
    """The account's newest stored matches, newest first, runners prefetched
    without their skill lists (nothing on the page reads them yet)."""
    runners = TeamTrialsMatchRunner.objects.defer("skills", "fired")
    return list(
        TeamTrialsMatch.objects.filter(user=user)
        .order_by("-played_at")
        .prefetch_related(Prefetch("runners", queryset=runners))[:MATCHES_LISTED]
    )


def _for_week(match, umas):
    """The match as its week reads it (team_trials_weeks.tally): its top
    runner is its highest scorer, as the page's loggedMatch picks her (the
    first of equals in the order sent; max keeps the first), and her score
    only when the site knows her uma, like the page."""
    top = max(match["runners"], key=lambda runner: runner["score"])
    uma = umas.get(top["card"])
    return {**match, "top_uma": uma, "top_score": top["score"] if uma else None}


def _row_for(user, match, stored):
    """The match's row with the match's fields set, and whether it is new."""
    row = stored.get(match["played_at"]) or TeamTrialsMatch(user=user, played_at=match["played_at"])
    for field in _MATCH_FIELDS:
        setattr(row, field, match[field])
    # bulk_update skips auto_now, so the row's time is set here.
    row.updated_at = timezone.now()
    return row, row.pk is None


def _weeks_of(matches, now):
    """{played_at: week_start} for each match, refused when two share a moment
    or a week can't hold a match."""
    moments = [match["played_at"] for match in matches]
    if len(set(moments)) != len(moments):
        raise MatchRefused("The same match is in this list twice.")
    weeks_of = {}
    for moment in moments:
        try:
            weeks_of[moment] = team_trials_weeks.checked_week(team_trials_weeks.week_start(moment), now)
        except team_trials_weeks.WeekRefused as refusal:
            raise MatchRefused(f"A match of {moment:%Y-%m-%d}: {refusal}") from refusal
    return weeks_of


def _links(user, matches):
    """The site's rows for the runners' game ids, one query each:
    ({card: Uma}, {import_key: TrainedUma id}), the veterans the caller's own."""
    runners = [runner for match in matches for runner in match["runners"]]
    cards = {runner["card"] for runner in runners}
    keys = {runner["import_key"] for runner in runners if runner["import_key"] is not None}
    umas = {uma.game_id: uma for uma in Uma.trainees().filter(game_id__in=cards)}
    veterans = dict(
        TrainedUma.objects.filter(user=user, import_key__in=keys).values_list("import_key", "id")
    ) if keys else {}
    return umas, veterans


def save_matches(user, matches, now=None):
    """Store `matches` (as views/team_trials.py validated them) for `user` and
    count each new one into its week. Returns (stored, weeks): each match as
    (row, new), in the order sent, and the week rows that changed."""
    weeks_of = _weeks_of(matches, now)
    with transaction.atomic():
        # Two tabs posting the same file wait for each other here, so a match
        # is new to exactly one of them.
        CustomUser.objects.select_for_update().filter(pk=user.pk).first()
        stored = {row.played_at: row for row in TeamTrialsMatch.objects.filter(user=user, played_at__in=weeks_of)}
        umas, veterans = _links(user, matches)
        weeks = {
            row.week_start: row
            for row in TeamTrialsWeek.objects.select_for_update().filter(
                user=user, week_start__in=set(weeks_of.values())
            )
        }

        results, changed = [], {}
        for match in sorted(matches, key=lambda each: each["played_at"]):
            row, new = _row_for(user, match, stored)
            week_row = team_trials_weeks.tally(
                weeks, user, weeks_of[match["played_at"]], _for_week(match, umas),
                count=new and not match["counted"],
            )
            if week_row is not None:
                changed[week_row.week_start] = week_row
            results.append((match, row, new))

        _write(results, umas, veterans)
        for week_row in changed.values():
            week_row.save()

    # In the order sent; `results` is oldest first.
    order = {match["played_at"]: index for index, match in enumerate(matches)}
    return [(row, new) for match, row, new in sorted(results, key=lambda each: order[each[0]["played_at"]])], sorted(
        changed.values(), key=lambda row: row.week_start, reverse=True
    )


def _write(results, umas, veterans):
    """The match rows and their runners, in four queries whatever the count:
    new matches, seen matches, the seen ones' old runners, every runner."""
    TeamTrialsMatch.objects.bulk_create([row for _, row, new in results if new])
    seen = [row for _, row, new in results if not new]
    if seen:
        TeamTrialsMatch.objects.bulk_update(seen, [*_MATCH_FIELDS, "updated_at"])
        TeamTrialsMatchRunner.objects.filter(match__in=seen).delete()
    TeamTrialsMatchRunner.objects.bulk_create([
        TeamTrialsMatchRunner(
            match=row,
            uma=umas.get(runner["card"]),
            trained_uma_id=veterans.get(runner["import_key"]),
            **{field: runner[field] for field in _RUNNER_FIELDS},
        )
        for match, row, _ in results
        for runner in match["runners"]
    ])


def delete_match(user, match_id):
    """Remove one of `user`'s matches; its week is left as it is (the module
    docstring). True when there was one."""
    deleted, _ = TeamTrialsMatch.objects.filter(user=user, pk=match_id).delete()
    return bool(deleted)
