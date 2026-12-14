"""
GET /team-trials/rules             the game's Team Trials tables, whole. Public.
GET /team-trials/lineups           the caller's two lineups: {current, goal}.
PUT /team-trials/lineups/<kind>    save one whole: {races}. kind: current | goal.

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
            target_score, target_distance, target_surface, target_style}

POSITION IS ORDER: a race's first place is its Ace. Out, every race is three
places long. In, a race may be shorter or left out (the rest is empty), and
`updated_at` and `kind` are ignored. `trained_uma` null is a plan: an uma the
player has not trained yet. The targets are 1..8 (G..S) and a score, all
nullable; models/team_trials.py says when each is read.

GET answers {current: lineup or null, goal: lineup or null}: null for one
never saved.

Token auth. While the page is in early access (EARLY_ACCESS_ONLY) both lineup
routes answer 403 to an account without it. A refusal is a 400 with
{"error": "<one sentence for the player>"}.
"""

from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from calculatorapi import benefits, team_trials_lineups, team_trials_rules
from calculatorapi.models import (
    TEAM_TRIALS_RACE_SIZE,
    TEAM_TRIALS_TARGET_SCORE_MAX,
    TeamTrialsStyle,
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
