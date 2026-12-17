"""
GET /team-trials/rules             the game's Team Trials tables, whole. Public.
GET /team-trials/lineups           the caller's two lineups: {current, goal}.
PUT /team-trials/lineups/<kind>    save one whole: {races}. kind: current | goal.
GET /team-trials/weeks             the caller's weekly log: {this_week, weeks}.
PUT /team-trials/weeks/<monday>    create or replace one week's row.
DELETE /team-trials/weeks/<monday> remove it.
GET /team-trials/matches           the caller's stored matches: {matches}.
POST /team-trials/matches          store up to 50: {matches}. Counts new ones into their weeks.
DELETE /team-trials/matches/<id>   remove one. Its week stays as it is.

THE RULES

    {scores: [{id, condition_type, condition_value_1, condition_value_2, score, name, description}],
     bonuses: [{id, condition_type, condition_value_1, condition_value_2, score_rate, name}],
     support_bonus: [{level, score_rate}],
     evaluation_rates: [{proper_type, proper_rank, rate}],
     rank_steps: [{step, group, min, max, carats, name}],
     classes: [{team_class, runners_per_race, class_up_range, class_down_range}]}

Game data, the same for everyone, so it is public and browser-cached. What
each field means is on scripts/extract_master_snapshot.py's
extract_team_trials; why this is a file and not models is on
calculatorapi/team_trials_rules.py.

A LINEUP, both ways (catalogue ids only, like a PvP team; the client draws
names and art from GET /pvp-catalogue and veterans from GET /trained-umas):

    {kind, updated_at,
     races: {sprint: [slot, slot, slot], mile: [...], medium: [...], long: [...], dirt: [...]}}

    slot = null (an empty place) or
           {uma, style: "front" | "pace" | "late" | "end", trained_uma,
            target_score, target_distance, target_surface, target_style, retrain}

POSITION IS ORDER: a race's first place is its Ace. Out, every race is three
places long. In, a race may be shorter or left out (the rest is empty), and
`updated_at` and `kind` are ignored. `trained_uma` null is a plan: an uma the
player has not trained yet. The targets are 1..8 (G..S) and a score, all
nullable; models/team_trials.py says when each is read. `retrain` (true or
false) is "the same uma, stronger", kept only on the goal lineup with a
veteran and saved false anywhere else. LEFT OUT, it is an old tab's save (one
loaded before the field), read the old way: true on a Goal veteran with a
target score (team_trials_lineups._retrain).

GET answers {current: lineup or null, goal: lineup or null}: null for one
never saved.

THE WEEKLY LOG (team_trials_weeks.py has the week's rule)

    {this_week: "2026-12-14",
     weeks: [{week_start, class_name, best_score, races_won, matches,
              top_uma, top_score, ended, updated_at}]}   newest first

One row a week, the week's best match. `week_start` is the Monday (UTC) whose
15:00 reset opened it, and it is the row's address: PUT and DELETE name it in
the URL as YYYY-MM-DD. `this_week` is the week running now, so the page never
works the reset out for "today" on its own. `ended` is "up", "stayed", "down"
or "" (still running, or not said). A PUT replaces the row; which of two
matches is the better one is the page's to decide before it sends.

STORED MATCHES (team_trials_matches.py has the save's rules)

In, one POST:

    {matches: [{played_at, score, victory, races_won, won_races: ["sprint", ...],
                support, class_name, counted, runners: [runner, ...]}]}
    runner = {race, position, card, import_key, style, place, score, base,
              skills: [[id, level], ...], fired: [id, ...]}

`played_at` is an ISO moment and the match's address: posting it again
updates the match. `score` is the game's total with Victory; a runner's
`score` is hers as the game shows it, `base` before bonuses. `card` is the
outfit's game id and `import_key` the veteran's; the server links both.
`style` may be "" when the file does not say. `counted` (default false) marks
a match the page logged into its week before; it is stored and not counted
again. Out:

    {matches: [{id, played_at, new}], weeks: [week, ...]}

in the order sent, `new` true for a match the account had not stored, and
`weeks` the weekly log's rows the save changed (the shape above), so the page
needs no second read.

GET answers the newest 500, newest first:

    {matches: [{id, played_at, week_start, score, victory, races_won, won_races,
                support, class_name,
                runners: [{race, position, card, uma, trained_uma, import_key,
                           style, place, score, base}]}]}

Runners in the game's race order, Ace first. `skills` and `fired` are stored
but not sent: nothing reads them yet.

Token auth. While the page is in early access (EARLY_ACCESS_ONLY) the lineup
and week routes answer 403 to an account without it. A refusal is a 400 with
{"error": "<one sentence for the player>"}.
"""

import datetime

from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from calculatorapi import benefits, team_trials_lineups, team_trials_matches, team_trials_rules, team_trials_weeks
from calculatorapi.models import (
    TEAM_TRIALS_MATCH_RUNNERS,
    TEAM_TRIALS_MATCH_SCORE_MAX,
    TEAM_TRIALS_RACE_FIELD,
    TEAM_TRIALS_RACE_SIZE,
    TEAM_TRIALS_RACES_PER_MATCH,
    TEAM_TRIALS_TARGET_SCORE_MAX,
    TEAM_TRIALS_RUNNER_SKILLS_MAX,
    TEAM_TRIALS_SUPPORT_MAX,
    TEAM_TRIALS_WEEK_MATCHES_MAX,
    TeamTrialsRace,
    TeamTrialsStyle,
    TeamTrialsWeekEnd,
)
from calculatorapi.views.pvp_team import _first_error

# The tables change only with a game update, which reaches the site as a
# deploy. An hour is long enough that a session fetches them once and short
# enough that a new step or score line is on every screen the same evening.
RULES_CACHE_CONTROL = "public, max-age=3600"

# Supporters, staff and early-access accounts get the planner first (owner,
# 2026-12-10). The web gates the page; this is the same gate on the data, so
# an account without it cannot save lineups into the analytics before the
# page opens. Opening the page to everyone flips this to False
# (notes/team-trials-plan.md, PR 6).
EARLY_ACCESS_ONLY = True
_EARLY_ACCESS = {"error": "Team Trials is in early access for supporters right now."}


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def team_trials_rules_view(request):  # pylint: disable=unused-argument
    response = Response(team_trials_rules.rules())
    response["Cache-Control"] = RULES_CACHE_CONTROL
    return response


# ── Input ────────────────────────────────────────────────────────────────────

def _letter():
    return serializers.IntegerField(min_value=1, max_value=8, allow_null=True, required=False, default=None)


class _SlotInput(serializers.Serializer):  # pylint: disable=abstract-method
    uma = serializers.IntegerField(min_value=1)
    style = serializers.ChoiceField(choices=TeamTrialsStyle.choices)
    # The veteran that is this uma, or null for a plan. Left out = a plan.
    trained_uma = serializers.IntegerField(min_value=1, allow_null=True, required=False, default=None)
    target_score = serializers.IntegerField(
        min_value=0, max_value=TEAM_TRIALS_TARGET_SCORE_MAX, allow_null=True, required=False, default=None,
    )
    target_distance = _letter()
    target_surface = _letter()
    target_style = _letter()
    # No default: a key left out stays out of the validated slot, which is how
    # the save tells an old tab (no key) from a player who switched it off.
    retrain = serializers.BooleanField(required=False)


class _LineupInput(serializers.Serializer):  # pylint: disable=abstract-method
    # {race: [slot or null, ...]}. A null is an empty place, which keeps the
    # places after it where they are.
    races = serializers.DictField(
        child=serializers.ListField(child=_SlotInput(allow_null=True), max_length=TEAM_TRIALS_RACE_SIZE),
    )

    def validate_races(self, races):
        unknown = sorted(set(races) - set(team_trials_lineups.RACES))
        if unknown:
            raise serializers.ValidationError(f"There is no {unknown[0]} race in Team Trials.")
        return races


# ── Output ───────────────────────────────────────────────────────────────────

def _serialize_slot(slot):
    return {
        "uma": slot.uma_id,
        "style": slot.style,
        "trained_uma": slot.trained_uma_id,
        **{field: getattr(slot, field) for field in team_trials_lineups.TARGET_FIELDS},
        "retrain": slot.retrain,
    }


def serialize_lineup(lineup):
    """One lineup on the wire. Reads `slots` through whatever was prefetched."""
    races = {race: [None] * TEAM_TRIALS_RACE_SIZE for race in team_trials_lineups.RACES}
    for slot in lineup.slots.all():
        races[slot.race][slot.position - 1] = _serialize_slot(slot)
    return {"kind": lineup.kind, "updated_at": lineup.updated_at, "races": races}


# ── Routes ───────────────────────────────────────────────────────────────────

def _locked(user):
    return EARLY_ACCESS_ONLY and not benefits.early_access(user)


def early_access_refusal(user):
    """The 403 for a reader outside early access while the page is in it, else
    None. For a route that is about Team Trials but lives elsewhere: the
    Rankings numbers (views/rankings.py), which a guest may call."""
    return Response(_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN) if _locked(user) else None


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def team_trials_lineup_list(request):
    if _locked(request.user):
        return Response(_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN)
    lineups = team_trials_lineups.owned(request.user)
    return Response({
        kind: serialize_lineup(lineups[kind]) if kind in lineups else None
        for kind in team_trials_lineups.KINDS
    })


@api_view(["PUT"])
@permission_classes([permissions.IsAuthenticated])
def team_trials_lineup_detail(request, kind):
    if _locked(request.user):
        return Response(_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN)
    payload = _LineupInput(data=request.data)
    if not payload.is_valid():
        return Response({"error": _first_error(payload.errors)}, status=status.HTTP_400_BAD_REQUEST)
    try:
        lineup = team_trials_lineups.save_lineup(request.user, kind, payload.validated_data["races"])
    except team_trials_lineups.REFUSALS as refusal:
        return Response({"error": str(refusal)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(serialize_lineup(lineup))


# ── The weekly log ───────────────────────────────────────────────────────────

class _WeekInput(serializers.Serializer):  # pylint: disable=abstract-method
    class_name = serializers.CharField(max_length=20, allow_blank=True, required=False, default="")
    best_score = serializers.IntegerField(min_value=0, max_value=TEAM_TRIALS_MATCH_SCORE_MAX)
    races_won = serializers.IntegerField(
        min_value=0, max_value=TEAM_TRIALS_RACES_PER_MATCH, allow_null=True, required=False, default=None,
    )
    matches = serializers.IntegerField(min_value=1, max_value=TEAM_TRIALS_WEEK_MATCHES_MAX, required=False, default=1)
    top_uma = serializers.IntegerField(min_value=1, allow_null=True, required=False, default=None)
    top_score = serializers.IntegerField(
        min_value=0, max_value=TEAM_TRIALS_MATCH_SCORE_MAX, allow_null=True, required=False, default=None,
    )
    ended = serializers.ChoiceField(choices=TeamTrialsWeekEnd.choices, allow_blank=True, required=False, default="")


def serialize_week(week):
    return {
        "week_start": week.week_start,
        "class_name": week.class_name,
        "best_score": week.best_score,
        "races_won": week.races_won,
        "matches": week.matches,
        "top_uma": week.top_uma_id,
        "top_score": week.top_score,
        "ended": week.ended,
        "updated_at": week.updated_at,
    }


def _week_of(text):
    """The URL's YYYY-MM-DD as a date, or None when it is not one."""
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        return None


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def team_trials_week_list(request):
    if _locked(request.user):
        return Response(_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN)
    return Response({
        "this_week": team_trials_weeks.week_start(),
        "weeks": [serialize_week(week) for week in team_trials_weeks.owned(request.user)],
    })


@api_view(["PUT", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
def team_trials_week_detail(request, week_start):
    if _locked(request.user):
        return Response(_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN)
    week = _week_of(week_start)
    if week is None:
        return Response({"error": "That is not a week."}, status=status.HTTP_400_BAD_REQUEST)
    if request.method == "DELETE":
        team_trials_weeks.delete_week(request.user, week)
        return Response(status=status.HTTP_204_NO_CONTENT)
    payload = _WeekInput(data=request.data)
    if not payload.is_valid():
        return Response({"error": _first_error(payload.errors)}, status=status.HTTP_400_BAD_REQUEST)
    try:
        saved = team_trials_weeks.save_week(request.user, week, payload.validated_data)
    except team_trials_weeks.WeekRefused as refusal:
        return Response({"error": str(refusal)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(serialize_week(saved))


# ── Stored matches ───────────────────────────────────────────────────────────

def _points():
    return serializers.IntegerField(min_value=0, max_value=TEAM_TRIALS_MATCH_SCORE_MAX)


def _skill_ids():
    return serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        max_length=TEAM_TRIALS_RUNNER_SKILLS_MAX, required=False, default=list,
    )


# The columns' own ceilings, so an oversized id is a 400 and never a database
# error (PostgreSQL refuses it; the SQLite the tests run on would not).
_INTEGER_MAX = 2**31 - 1
_BIG_INTEGER_MAX = 2**63 - 1


class _MatchRunnerInput(serializers.Serializer):  # pylint: disable=abstract-method
    race = serializers.ChoiceField(choices=TeamTrialsRace.choices)
    position = serializers.IntegerField(min_value=1, max_value=TEAM_TRIALS_RACE_SIZE)
    card = serializers.IntegerField(min_value=1, max_value=_INTEGER_MAX)
    import_key = serializers.IntegerField(
        min_value=1, max_value=_BIG_INTEGER_MAX, allow_null=True, required=False, default=None,
    )
    style = serializers.ChoiceField(
        choices=TeamTrialsStyle.choices, allow_blank=True, allow_null=True, required=False, default="",
    )
    place = serializers.IntegerField(min_value=1, max_value=TEAM_TRIALS_RACE_FIELD)
    score = _points()
    base = _points()
    # [[id, level], ...]: a pair each, nothing else from the file.
    skills = serializers.ListField(
        child=serializers.ListField(child=serializers.IntegerField(min_value=0), min_length=2, max_length=2),
        max_length=TEAM_TRIALS_RUNNER_SKILLS_MAX, required=False, default=list,
    )
    fired = _skill_ids()

    def validate_style(self, style):
        return style or ""


class _MatchInput(serializers.Serializer):  # pylint: disable=abstract-method
    played_at = serializers.DateTimeField()
    score = _points()
    victory = serializers.IntegerField(min_value=0, max_value=TEAM_TRIALS_MATCH_SCORE_MAX, required=False, default=0)
    races_won = serializers.IntegerField(min_value=0, max_value=TEAM_TRIALS_RACES_PER_MATCH)
    won_races = serializers.ListField(
        child=serializers.ChoiceField(choices=TeamTrialsRace.choices),
        max_length=TEAM_TRIALS_RACES_PER_MATCH, required=False, default=list,
    )
    support = serializers.IntegerField(min_value=0, max_value=TEAM_TRIALS_SUPPORT_MAX, required=False, default=0)
    class_name = serializers.CharField(max_length=20, allow_blank=True, required=False, default="")
    counted = serializers.BooleanField(required=False, default=False)
    runners = serializers.ListField(child=_MatchRunnerInput(), min_length=1, max_length=TEAM_TRIALS_MATCH_RUNNERS)

    def validate_runners(self, runners):
        places = [(runner["race"], runner["position"]) for runner in runners]
        if len(set(places)) != len(places):
            raise serializers.ValidationError("Two runners in one place.")
        return runners


class _MatchesInput(serializers.Serializer):  # pylint: disable=abstract-method
    matches = serializers.ListField(
        child=_MatchInput(), min_length=1, max_length=team_trials_matches.MATCHES_PER_SAVE,
    )


_RACE_ORDER = {race: index for index, race in enumerate(team_trials_lineups.RACES)}


def serialize_match(match):
    """One stored match on the wire. Reads `runners` through the prefetch."""
    runners = sorted(match.runners.all(), key=lambda runner: (_RACE_ORDER[runner.race], runner.position))
    return {
        "id": match.id,
        "played_at": match.played_at,
        "week_start": team_trials_weeks.week_start(match.played_at),
        "score": match.score,
        "victory": match.victory,
        "races_won": match.races_won,
        "won_races": match.won_races,
        "support": match.support,
        "class_name": match.class_name,
        "runners": [
            {
                "race": runner.race,
                "position": runner.position,
                "card": runner.card,
                "uma": runner.uma_id,
                "trained_uma": runner.trained_uma_id,
                "import_key": runner.import_key,
                "style": runner.style,
                "place": runner.place,
                "score": runner.score,
                "base": runner.base,
            }
            for runner in runners
        ],
    }


@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated])
def team_trials_match_list(request):
    if _locked(request.user):
        return Response(_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN)
    if request.method == "GET":
        return Response({"matches": [serialize_match(match) for match in team_trials_matches.owned(request.user)]})
    payload = _MatchesInput(data=request.data)
    if not payload.is_valid():
        return Response({"error": _first_error(payload.errors)}, status=status.HTTP_400_BAD_REQUEST)
    try:
        stored, weeks = team_trials_matches.save_matches(request.user, payload.validated_data["matches"])
    except team_trials_matches.MatchRefused as refusal:
        return Response({"error": str(refusal)}, status=status.HTTP_400_BAD_REQUEST)
    return Response({
        "matches": [{"id": row.id, "played_at": row.played_at, "new": new} for row, new in stored],
        "weeks": [serialize_week(week) for week in weeks],
    })


@api_view(["DELETE"])
@permission_classes([permissions.IsAuthenticated])
def team_trials_match_detail(request, match_id):
    if _locked(request.user):
        return Response(_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN)
    team_trials_matches.delete_match(request.user, match_id)
    return Response(status=status.HTTP_204_NO_CONTENT)
