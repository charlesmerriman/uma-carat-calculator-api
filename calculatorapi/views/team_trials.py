"""
GET /team-trials/rules             the game's Team Trials tables, whole. Public.
GET /team-trials/sparks            every spark the game has, for typing a borrowed parent's. Public.
GET /team-trials/affinity          the game's affinity tables, whole. Public.
GET /team-trials/lineups           the caller's two lineups and plans: {current, goal, planned_runners}.
PUT /team-trials/lineups/<kind>    save one whole: {races}. kind: current | goal.
PUT /team-trials/planned-runners/<key>     create or replace one plan.
DELETE /team-trials/planned-runners/<key>  remove one (not while a slot holds her).
PUT /team-trials/planned-runners/order     reorder one race's bench: {race, keys}.
GET /team-trials/weeks             the caller's weekly log: {this_week, weeks}.
PUT /team-trials/weeks/<monday>    create or replace one week's row.
DELETE /team-trials/weeks/<monday> remove it.
GET /team-trials/matches           the caller's stored matches: {matches}.
POST /team-trials/matches          store up to 50: {matches}. Counts new ones into their weeks.
DELETE /team-trials/matches/<id>   remove one. Its week stays as it is.
GET /team-trials/matches/skills    how often each veteran's skills fired: {runners}. ?since=<day> for recent weeks.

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

THE AFFINITY TABLES

    {relations: [{type, point, members: [character id]}],
     ranks: [{rank, min, max}],
     saddles: [{id, group, type, grade}]}

What a lineage's affinity (the game's △ ○ ◎) is added up from, as the game's
file gives it: served as it is, public and browser-cached like the rules.
What each field means is on extract_affinity; the sum itself is the web's
(notes/affinity-notes.md says which parts of it are confirmed).

THE SPARKS

    {sparks: [{id, kind, stars, name}]}   by id

The game's spark list (models/spark.py), what a planned runner's borrowed
parent's typed sparks are picked from. `id` is the game's factor id (Speed 1
star is 101, Speed 3 stars 103), `kind` one of stat, aptitude, unique, skill,
race, scenario, carnival, and `stars` 1..3. Public and browser-cached like
the rules: it changes only when import_game_data runs on a deploy.

A LINEUP, both ways (catalogue ids only, like a PvP team; the client draws
names and art from GET /pvp-catalogue and veterans from GET /trained-umas):

    {kind, updated_at,
     races: {sprint: [slot, slot, slot], mile: [...], medium: [...], long: [...], dirt: [...]}}

    slot = null (an empty place) or
           {uma, style: "front" | "pace" | "late" | "end", trained_uma,
            target_score, target_distance, target_surface, target_style, retrain,
            planned_runner}

POSITION IS ORDER: a race's first place is its Ace. Out, every race is three
places long. In, a race may be shorter or left out (the rest is empty), and
`updated_at` and `kind` are ignored. `trained_uma` null is a plan: an uma the
player has not trained yet. The targets are 1..8 (G..S) and a score, all
nullable; models/team_trials.py says when each is read. `retrain` (true or
false) is "the same uma, stronger", kept only on the goal lineup with a
veteran and saved false anywhere else. LEFT OUT, it is an old tab's save (one
loaded before the field), read the old way: true on a Goal veteran with a
target score, or one that keeps her plan (team_trials_lineups._retrain).

`planned_runner` is the key of the plan the slot runs (below), or null. In,
it must be one of the caller's plans, of the slot's race and uma; the slot
then takes the plan's style, and its own `target_score` is saved null (the
plan holds it). A plain veteran (no `retrain`, or the current lineup) holds no
plan: one sent is dropped. LEFT OUT, it is an old tab's save: each slot keeps
the plan its old slot held in the same race (the same veteran, or for a plan
slot the same uma), and a target score it sends is written to that plan
(team_trials_lineups._plans).

GET answers {current: lineup or null, goal: lineup or null,
planned_runners: [plan, ...]}: null for a lineup never saved, and every plan
the caller holds, in each race's bench order.

PLANNED RUNNERS (team_trials_plans.py has the rules)

    plan = {key, race, uma, style, target_score, note, order, updated_at,
            cards: [{slot, support_card}], parents: [{position, uma, trained_uma, sparks}]}

An uma planned for one race, with the deck (slot 6 borrowed) and the two
parents she is to be trained with. One list per race, shared by both lineups;
a slot points at a plan by `key`, a UUID the page makes. PUT takes the plan
without `key`, `order` and `updated_at`, creates it (201, at the foot of its
race's bench) or replaces it whole (200), and answers the plan. Refused: a
changed race or uma, a 31st plan in a race, a deck PvP teams would refuse, a
parent of the runner's own character or that cannot be trained, a veteran
that is not the caller's or not of that outfit, one veteran as both parents.
A new style is copied onto every slot holding her.

`note` is the player's own text about her (up to PLAYER_NOTE_MAX_LENGTH
characters; notes/team-trials-plan-3.md, T13). A planned uma's note is her
plan's; a veteran's is on the veteran (PATCH /trained-umas/<id>). Out, always
a string. In, LEFT OUT keeps the note the plan holds (a page older than the
field), and "" clears it; a new plan left without one starts blank.

A parent's `sparks` are a BORROWED parent's own, typed by the player: the
game's factor ids (GET /team-trials/sparks), at most one blue, one pink and
one green (her own unique skill's), each spark once, at most
TEAM_TRIALS_TYPED_SPARKS_MAX. Refused on a parent with `trained_uma`: a
veteran's sparks are read from her game data. Out, always a list (`[]` for
none). In, LEFT OUT is a page older than the field: a parent of the same
outfit in the same place keeps the sparks she had; `[]` clears them
(team_trials_plans._sparks_to_write). DELETE answers 204 (also
for a key already gone), or 400 while a slot holds her. The order PUT names
the race's keys in their new order and answers {planned_runners: [plan, ...]},
that race's bench; a key it does not know is skipped, and one it leaves out
follows the listed ones.

THE WEEKLY LOG (team_trials_weeks.py has the week's rule)

    {this_week: "2026-12-14",
     weeks: [{week_start, class_name, best_score, races_won, matches,
              top_uma, top_score, ended, note, updated_at}]}   newest first

One row a week, the week's best match. `week_start` is the Monday (UTC) whose
15:00 reset opened it, and it is the row's address: PUT and DELETE name it in
the URL as YYYY-MM-DD. `this_week` is the week running now, so the page never
works the reset out for "today" on its own. `ended` is "up", "stayed", "down"
or "" (still running, or not said). A PUT replaces the row; which of two
matches is the better one is the page's to decide before it sends. `note` is
the player's own text about the week (notes/team-trials-plan-3.md, T13): LEFT
OUT of a PUT, the row keeps the note it has (a page older than the field, or
one saving another change), and "" clears it. A stored match counted into a
week never touches it.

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

in the order sent, `new` true for a match the account had not stored, `id`
null for one a full account left out (it keeps its newest 1,000), and
`weeks` the weekly log's rows the save changed (the shape above), so the page
needs no second read.

GET answers the newest 500, newest first:

    {matches: [{id, played_at, week_start, score, victory, races_won, won_races,
                support, class_name,
                runners: [{race, position, card, uma, trained_uma, import_key,
                           style, place, score, base}]}]}

Runners in the game's race order, Ace first. `skills` and `fired` are stored
but not sent here: the race page reads them as a tally, from its own route
(500 matches of fifteen runners' skill lists would be megabytes, and the board
reads this list too):

    GET /team-trials/matches/skills
    {runners: [{import_key, card, race, skills: [[id, fired, of], ...]}]}

per veteran (her number and her outfit) and race over the same newest 500, `of` the matches she carried
the skill in and `fired` how many of those it fired in. A match with no
replay is left out (team_trials_matches.skill_tally). `?since=YYYY-MM-DD`
keeps only the matches, of those 500, whose `week_start` is that day or later;
anything else in it, blank included, is a 400.

Token auth, any account. (EARLY_ACCESS_ONLY, off since the page opened, makes
the lineup, week, match and planned-runner routes answer 403 to an account
without early access.) A refusal is a 400 with
{"error": "<one sentence for the player>"}.
"""

import datetime
import math

from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from calculatorapi import (
    benefits, team_trials_lineups, team_trials_matches, team_trials_plans, team_trials_rules, team_trials_weeks,
)
from calculatorapi.models import (
    PLAYER_NOTE_MAX_LENGTH,
    PVP_DECK_SIZE,
    TEAM_TRIALS_PARENTS,
    TEAM_TRIALS_PLANS_PER_RACE,
    TEAM_TRIALS_MATCH_RUNNERS,
    TEAM_TRIALS_MATCH_SCORE_MAX,
    TEAM_TRIALS_RACE_FIELD,
    TEAM_TRIALS_RACE_SIZE,
    TEAM_TRIALS_RACES_PER_MATCH,
    TEAM_TRIALS_TARGET_SCORE_MAX,
    TEAM_TRIALS_RUNNER_SKILLS_MAX,
    TEAM_TRIALS_SUPPORT_MAX,
    TEAM_TRIALS_TYPED_SPARKS_MAX,
    TEAM_TRIALS_WEEK_MATCHES_MAX,
    Spark,
    TeamTrialsRace,
    TeamTrialsStyle,
    TeamTrialsWeekEnd,
)
from calculatorapi import pvp_teams
from calculatorapi.views.gallery import GalleryThrottle
from calculatorapi.views.pvp_team import _first_error

# The tables change only with a game update, which reaches the site as a
# deploy. An hour is long enough that a session fetches them once and short
# enough that a new step or score line is on every screen the same evening.
RULES_CACHE_CONTROL = "public, max-age=3600"

# The planner is open to every account (notes/team-trials-plan.md, PR 6; it was
# supporters, staff and early-access accounts first, the owner's call of
# 2026-12-10). The switch stays so the lineup and week routes can be held back
# again in one line: True answers 403 to an account without early access. A
# guest never reaches these routes; their lineup lives on their device.
EARLY_ACCESS_ONLY = False
_EARLY_ACCESS = {"error": "Team Trials is in early access for supporters right now."}


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def team_trials_rules_view(request):  # pylint: disable=unused-argument
    response = Response(team_trials_rules.rules())
    response["Cache-Control"] = RULES_CACHE_CONTROL
    return response


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def team_trials_affinity_view(request):  # pylint: disable=unused-argument
    response = Response(team_trials_rules.affinity())
    response["Cache-Control"] = RULES_CACHE_CONTROL
    return response


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def team_trials_sparks_view(request):  # pylint: disable=unused-argument
    # One query over about 1,200 small rows; the browser keeps it an hour, and
    # only the spark picker asks, so it needs no server cache.
    sparks = Spark.objects.order_by("id").values("id", "kind", "stars", "name")
    response = Response({"sparks": list(sparks)})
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
    # The plan's key, or null for none. No default, for the same reason:
    # an old tab sends no key, and its save keeps the slot's plan.
    planned_runner = serializers.UUIDField(allow_null=True, required=False)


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
        # Joined in by team_trials_lineups._slots, so no query per slot.
        "planned_runner": slot.planned_runner.key if slot.planned_runner_id else None,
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
        **{kind: serialize_lineup(lineups[kind]) if kind in lineups else None for kind in team_trials_lineups.KINDS},
        # In the same read, so every slot's plan key resolves.
        "planned_runners": [serialize_plan(plan) for plan in team_trials_plans.owned(request.user)],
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


# ── Planned runners ──────────────────────────────────────────────────────────

def _note_field():
    """The player's own note on a plan or a week. No default: a key left out
    stays out of the validated data, which is how a save tells a page older
    than the field (keep the note) from an emptied box (""). Whitespace kept:
    the line breaks are the player's."""
    return serializers.CharField(
        max_length=PLAYER_NOTE_MAX_LENGTH, allow_blank=True, trim_whitespace=False, required=False,
    )


class _PlanCardInput(serializers.Serializer):  # pylint: disable=abstract-method
    slot = serializers.IntegerField(min_value=1, max_value=PVP_DECK_SIZE)
    support_card = serializers.IntegerField(min_value=1)


class _PlanParentInput(serializers.Serializer):  # pylint: disable=abstract-method
    position = serializers.IntegerField(min_value=1, max_value=TEAM_TRIALS_PARENTS)
    uma = serializers.IntegerField(min_value=1)
    # The player's veteran of this outfit, or null for the outfit alone.
    trained_uma = serializers.IntegerField(min_value=1, allow_null=True, required=False, default=None)
    # A borrowed parent's sparks as the player typed them: the game's factor
    # ids. No default: a key left out stays out, which is how the save tells
    # a page older than the field (keep what she had) from an emptied list
    # (team_trials_plans._sparks_to_write).
    sparks = serializers.ListField(
        child=serializers.IntegerField(min_value=1), max_length=TEAM_TRIALS_TYPED_SPARKS_MAX, required=False,
    )


class _PlanInput(serializers.Serializer):  # pylint: disable=abstract-method
    race = serializers.ChoiceField(choices=TeamTrialsRace.choices)
    uma = serializers.IntegerField(min_value=1)
    style = serializers.ChoiceField(choices=TeamTrialsStyle.choices)
    target_score = serializers.IntegerField(
        min_value=0, max_value=TEAM_TRIALS_TARGET_SCORE_MAX, allow_null=True, required=False, default=None,
    )
    cards = _PlanCardInput(many=True, required=False, default=list)
    parents = _PlanParentInput(many=True, required=False, default=list)
    note = _note_field()

    def validate_cards(self, cards):
        # The deck rules are PvP teams' (pvp_teams.check_deck), asked here so a
        # broken deck is a field error like a team member's. "Every card on
        # the site" waits for team_trials_plans.save_plan, once.
        try:
            pvp_teams.check_deck(cards)
        except pvp_teams.TeamRefused as refusal:
            raise serializers.ValidationError(str(refusal)) from refusal
        return cards

    def validate_parents(self, parents):
        if len(parents) > TEAM_TRIALS_PARENTS:
            raise serializers.ValidationError(f"A plan has {TEAM_TRIALS_PARENTS} parents.")
        if len({parent["position"] for parent in parents}) != len(parents):
            raise serializers.ValidationError("Two parents are in the same place.")
        return parents


class _PlanOrderInput(serializers.Serializer):  # pylint: disable=abstract-method
    race = serializers.ChoiceField(choices=TeamTrialsRace.choices)
    keys = serializers.ListField(child=serializers.UUIDField(), max_length=TEAM_TRIALS_PLANS_PER_RACE)


def serialize_plan(plan):
    """One plan on the wire. Reads `cards` and `parents` through the prefetch
    (team_trials_plans.owned)."""
    return {
        "key": plan.key,
        "race": plan.race,
        "uma": plan.uma_id,
        "style": plan.style,
        "target_score": plan.target_score,
        "note": plan.note,
        "order": plan.order,
        "updated_at": plan.updated_at,
        "cards": [{"slot": card.slot, "support_card": card.support_card_id} for card in plan.cards.all()],
        "parents": [
            {
                "position": parent.position,
                "uma": parent.uma_id,
                "trained_uma": parent.trained_uma_id,
                "sparks": parent.sparks,
            }
            for parent in plan.parents.all()
        ],
    }


@api_view(["PUT", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
def team_trials_planned_runner_detail(request, key):
    if _locked(request.user):
        return Response(_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN)
    try:
        if request.method == "DELETE":
            team_trials_plans.delete_plan(request.user, key)
            return Response(status=status.HTTP_204_NO_CONTENT)
        payload = _PlanInput(data=request.data)
        if not payload.is_valid():
            return Response({"error": _first_error(payload.errors)}, status=status.HTTP_400_BAD_REQUEST)
        plan, created = team_trials_plans.save_plan(request.user, key, payload.validated_data)
    except team_trials_plans.REFUSALS as refusal:
        return Response({"error": str(refusal)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(serialize_plan(plan), status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


@api_view(["PUT"])
@permission_classes([permissions.IsAuthenticated])
def team_trials_planned_runner_order(request):
    if _locked(request.user):
        return Response(_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN)
    payload = _PlanOrderInput(data=request.data)
    if not payload.is_valid():
        return Response({"error": _first_error(payload.errors)}, status=status.HTTP_400_BAD_REQUEST)
    plans = team_trials_plans.reorder(request.user, payload.validated_data["race"], payload.validated_data["keys"])
    return Response({"planned_runners": [serialize_plan(plan) for plan in plans]})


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
    note = _note_field()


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
        "note": week.note,
        "updated_at": week.updated_at,
    }


def _week_of(text):
    """A YYYY-MM-DD from the URL as a date, or None when it is not one."""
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


class MatchSaveThrottle(GalleryThrottle):
    """Saving matches, per account (settings, DEFAULT_THROTTLE_RATES). Asked by
    hand in the view: the same route's GET is every planner load and not counted."""

    scope = "team_trials_match_save"


def _too_many_saves(throttle):
    """The 429 in the player's words. `error`, not DRF's `detail`, which the web
    words for the gallery."""
    wait = throttle.wait() or 60
    minutes = max(1, math.ceil(wait / 60))
    unit = "minute" if minutes == 1 else "minutes"
    return Response(
        {"error": f"That's a lot of matches at once. Try again in about {minutes} {unit}."},
        status=status.HTTP_429_TOO_MANY_REQUESTS,
        headers={"Retry-After": str(math.ceil(wait))},
    )


@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated])
def team_trials_match_list(request):
    if _locked(request.user):
        return Response(_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN)
    if request.method == "GET":
        return Response({"matches": [serialize_match(match) for match in team_trials_matches.owned(request.user)]})
    # Before the body is read, so a refused save costs nothing.
    throttle = MatchSaveThrottle()
    if not throttle.allow_request(request, None):
        return _too_many_saves(throttle)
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


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def team_trials_match_skills(request):
    if _locked(request.user):
        return Response(_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN)
    since = None
    if "since" in request.query_params:
        since = _week_of(request.query_params["since"])
        if since is None:
            return Response({"error": "That is not a date."}, status=status.HTTP_400_BAD_REQUEST)
    return Response({"runners": team_trials_matches.skill_tally(request.user, since)})


@api_view(["DELETE"])
@permission_classes([permissions.IsAuthenticated])
def team_trials_match_detail(request, match_id):
    if _locked(request.user):
        return Response(_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN)
    team_trials_matches.delete_match(request.user, match_id)
    return Response(status=status.HTTP_204_NO_CONTENT)
