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

AN ACCOUNT KEEPS ITS NEWEST MATCHES_KEPT (owner, 2026-12-24). A save that takes
it past that deletes the oldest, for good; their weeks keep the counts. The
page reads only the newest MATCHES_LISTED, so nothing on screen changes. Once
an account is full, a match older than all it keeps is left out: not stored,
not counted, answered with no id and `new` false. Stored, it would be the next
one deleted; counted, a file whose match was dropped would add to its week
again every time it was read.

  Worked example, had the cap been 3: the account holds the 10th, 11th and
  12th. The 13th arrives: stored and counted, and the 10th goes. The file of
  the 10th is read again: older than the 11th, so nothing happens.

THE SERVER LINKS, THE PAGE NEVER DOES. A runner arrives with the game's ids
only: `card` (the outfit) and `import_key` (the veteran). The uma and the
veteran are looked up here, one query each for the whole request, and the
veteran only among the caller's own. An outfit the site does not have yet is
stored with no uma rather than refused.

The query count does not grow with the request: the account row is locked
first (two tabs posting the same file wait for each other), then one read
each for the stored moments, the oldest match a full account keeps, the umas,
the veterans and the weeks, and one write each for new matches, updated
matches, old runners, new runners, and each week that changed. Then one read
for matches past the cap, and the delete when there are any.
"""

from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone

from calculatorapi import team_trials_weeks
from calculatorapi.models import CustomUser, TeamTrialsMatch, TeamTrialsMatchRunner, TeamTrialsWeek, TrainedUma, Uma

# A size cap on one request. How many an account keeps is MATCHES_KEPT.
MATCHES_PER_SAVE = 50
# How many an account keeps, newest first (the module docstring). Twice what the
# page reads, so removing a few recent ones still leaves a full list. A match is
# about 19 KB with its runners and indexes, so an account tops out near 19 MB.
MATCHES_KEPT = 1000
# The list route's newest-first page. Two months of play, and the figures the
# page works out are for the runners fielded lately.
MATCHES_LISTED = 500

_MATCH_FIELDS = ("score", "victory", "races_won", "won_races", "support", "class_name")
_RUNNER_FIELDS = ("race", "position", "card", "import_key", "style", "place", "score", "base", "skills", "fired")


class MatchRefused(Exception):
    """A save the rules refuse. The message is shown to the player as is."""


def _newest(user):
    """The account's newest MATCHES_LISTED matches, newest first: the one
    list both the matches route and the skill tally read, so a skill's "of"
    can never be more than the runner's match count on the page."""
    return TeamTrialsMatch.objects.filter(user=user).order_by("-played_at")[:MATCHES_LISTED]


def owned(user):
    """The account's newest stored matches, newest first, runners prefetched
    without their skill lists (skill_tally reads those, on its own route)."""
    runners = TeamTrialsMatchRunner.objects.defer("skills", "fired")
    return list(_newest(user).prefetch_related(Prefetch("runners", queryset=runners)))


def skill_tally(user, since=None):
    """How often each veteran's skills fired, by veteran and race, over the
    same newest matches as `owned` (add-on "Fired in 4 of 6",
    notes/team-trials-plan-2.md). One query, whatever the count.

    `since` (a date) keeps the matches whose week_start is that day or later,
    WITHIN those newest matches and never past them: the page narrows its own
    averages to recent weeks by the same rule (notes/team-trials-plan-4.md,
    U5), and the two must be over the same matches. A week that has not
    started holds none.

    Returns [{import_key, card, race, skills: [[id, fired, of], ...]}]: `of` is the
    matches she carried the skill in, `fired` how many of those it fired in.
    Skills in the order she carries them in her newest match (the game lists
    her unique first); the page orders them for showing.

    A VETERAN IS HER NUMBER AND HER OUTFIT (`card`). The numbers are small and
    each game account counts from the start, and an account whose Collection was
    replaced by another's keeps its matches: by number alone, the old account's
    games would count for the new one's veteran.

    A MATCH WITH NO REPLAY IS LEFT OUT. The page sends `fired: []` for every
    runner when a file's replay could not be read, and nothing else marks it,
    so a match where none of the fifteen fired anything is taken as one with
    no replay: counted, it would read as every skill failing. A fired id she
    does not carry is ignored (the review page does the same), and a runner
    the file named no veteran for belongs to nobody, as in the page's figures.

    Worked example, one veteran in the Mile over three matches, carrying
    skills 10 and 20; skill 10 fired in two, skill 20 in one, and the third
    match had no replay: [[10, 2, 2], [20, 1, 2]].
    """
    if since is not None and since > team_trials_weeks.week_start():
        return []
    runners = TeamTrialsMatchRunner.objects.filter(match__in=_newest(user).values("id"))
    if since is not None:
        # Outside the slice above, so the 500 are counted first, then narrowed.
        runners = runners.filter(match__played_at__gte=team_trials_weeks.opens_at(since))
    rows = (
        runners.order_by("-match__played_at", "race", "position")
        .values_list("match_id", "import_key", "card", "race", "skills", "fired")
    )
    by_match = {}
    for match_id, *runner in rows:
        by_match.setdefault(match_id, []).append(runner)

    tally = {}
    for runners in by_match.values():
        if not any(fired for *_, fired in runners):
            continue
        for *veteran, skills, fired in runners:
            if veteran[0] is None:
                continue
            fired = set(fired)
            # {skill id: [fired, of]}; a dict keeps the first-seen order (her newest match's).
            counts = tally.setdefault(tuple(veteran), {})
            for skill_id, _level in skills:
                count = counts.setdefault(skill_id, [0, 0])
                count[1] += 1
                if skill_id in fired:
                    count[0] += 1

    return [
        {
            "import_key": import_key, "card": card, "race": race,
            "skills": [[skill_id, *count] for skill_id, count in counts.items()],
        }
        for (import_key, card, race), counts in tally.items()
    ]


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
    ({card: Uma}, {import_key: TrainedUma id}), the veterans the caller's own.

    Only a veteran from the player's file has an import_key, so one added by
    Partner ID is never linked here: a match gives the game's id alone, which
    may be the same number as somebody else's veteran (trained_umas._identity).

    Two veterans can share a number: the current one, and one kept for a logged
    run from a game account imported before (trained_umas._pick_held). dict() keeps
    the last it is given, so the flagged come first and the current one wins."""
    runners = [runner for match in matches for runner in match["runners"]]
    cards = {runner["card"] for runner in runners}
    keys = {runner["import_key"] for runner in runners if runner["import_key"] is not None}
    umas = {uma.game_id: uma for uma in Uma.trainees().filter(game_id__in=cards)}
    veterans = dict(
        TrainedUma.objects.filter(user=user, import_key__in=keys)
        .order_by("-missing_from_import", "id").values_list("import_key", "id")
    ) if keys else {}
    return umas, veterans


def _left_out(user, matches, stored):
    """The new matches a full account has no room for: those older than all it
    keeps, as {played_at: (unsaved row, False)}. Empty while there is room."""
    # When the last match that fits was played; None on an account below the cap.
    oldest_kept = (
        TeamTrialsMatch.objects.filter(user=user).order_by("-played_at")
        .values_list("played_at", flat=True)[MATCHES_KEPT - 1:MATCHES_KEPT].first()
    )
    if oldest_kept is None:
        return {}
    return {
        match["played_at"]: (_row_for(user, match, stored)[0], False)
        for match in matches
        if match["played_at"] < oldest_kept and match["played_at"] not in stored
    }


def _drop_past_the_cap(user):
    """Delete all but the account's newest MATCHES_KEPT, runners included."""
    past = list(
        TeamTrialsMatch.objects.filter(user=user).order_by("-played_at")
        .values_list("id", flat=True)[MATCHES_KEPT:]
    )
    if past:
        TeamTrialsMatch.objects.filter(pk__in=past).delete()


def save_matches(user, matches, now=None):
    """Store `matches` (as views/team_trials.py validated them) for `user` and
    count each new one into its week. Returns (stored, weeks): each match as
    (row, new), in the order sent, and the week rows that changed. `row` has no
    id for a match a full account left out (the module docstring)."""
    weeks_of = _weeks_of(matches, now)
    with transaction.atomic():
        # Two tabs posting the same file wait for each other here, so a match
        # is new to exactly one of them.
        CustomUser.objects.select_for_update().filter(pk=user.pk).first()
        stored = {row.played_at: row for row in TeamTrialsMatch.objects.filter(user=user, played_at__in=weeks_of)}
        # Each match's answer by its moment: these now, the saved ones below.
        answers = _left_out(user, matches, stored)
        umas, veterans = _links(user, matches)
        weeks = {
            row.week_start: row
            for row in TeamTrialsWeek.objects.select_for_update().filter(
                user=user, week_start__in=set(weeks_of.values())
            )
        }

        results, changed = [], {}
        for match in sorted(matches, key=lambda each: each["played_at"]):
            if match["played_at"] in answers:
                continue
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
        _drop_past_the_cap(user)

    answers.update({match["played_at"]: (row, new) for match, row, new in results})
    return [answers[match["played_at"]] for match in matches], sorted(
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
