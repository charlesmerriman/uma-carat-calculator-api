"""
GET /team-trials/rules    the game's Team Trials tables, whole. Public.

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
"""

from rest_framework import permissions
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from calculatorapi import team_trials_rules

# The tables change only with a game update, which reaches the site as a
# deploy. An hour is long enough that a session fetches them once and short
# enough that a new step or score line is on every screen the same evening.
RULES_CACHE_CONTROL = "public, max-age=3600"


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def team_trials_rules_view(request):  # pylint: disable=unused-argument
    response = Response(team_trials_rules.rules())
    response["Cache-Control"] = RULES_CACHE_CONTROL
    return response
