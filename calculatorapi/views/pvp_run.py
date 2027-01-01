"""
GET    /pvp-runs                                        every run the caller logged, in every event.
GET    /pvp-runs/<kind>/<event_id>                      every run the caller logged for the event.
PUT    /pvp-runs/<kind>/<event_id>/day/<d>/ticket/<t>   write one ticket whole (creates it).
DELETE /pvp-runs/<kind>/<event_id>/day/<d>/ticket/<t>   clear it.
PUT    /pvp-runs/<kind>/<event_id>/final                write the final whole (CM only).
DELETE /pvp-runs/<kind>/<event_id>/final                clear it.
PUT    /pvp-runs/<kind>/<event_id>/slots                write or clear many slots, all or nothing.

All IsAuthenticated, and account only by design: a guest sees a sign-in card
in the CM Runs view and never calls these. A run is addressed by its slot, not
an id (pvp_runs.py says why), and every query is scoped to request.user, so
nobody else's runs are reachable at all.

A run on the wire (catalogue ids only; the client draws them from
GET /pvp-catalogue):

    {kind: "cm" | "loh", event, stage: "day" | "final", day, ticket,
     finals_group: "" | "A" | "B", finals_league: "" | "graded" | "open" (a CM final only),
     round_two_group: "" | "A" | "B", missed_finals (a CM final only, both about the whole event),
     placement: null | 1..3 (LoH: 1..1,000,000), note, skipped, team,
     runners: [{position, uma, style, is_debuffer, trained_uma}],
     races: [{race, winner, places: [{position, place, loss_reason}], lost_to, lost_to_style}],
     updated_at}

A PUT body is the same minus kind, event, stage, day, ticket and updated_at
(the URL says those). `winner` is the spot (a runner's position) of the uma
that won, or null for a loss; a race not in the list has not been run yet,
unless `skipped` says it never will be (a day's ticket only). On a Champions
Meeting's day ticket it may also be PVP_WINNER_NOT_SAID (9): one of theirs won,
and they didn't say which.

`places` are where the player's umas finished, each optional: 1st to 9th in
a CM, 1st to 12th in a LoH (PVP_RACE_RUNNERS; a LoH's points come from them,
on the client); `lost_to` is the uma that won a loss, or null. A race in a PUT that
leaves either key out KEEPS what is stored for it, so a tab still on an older
build never wipes places another device logged (notes/cm-runs-plan-2.md, "Ship
between events": this is what lets them ship during an event). `finals_league`,
`round_two_group` and `missed_finals` left out are kept for the same reason;
"" (or false) clears one. They are about the whole event, so clearing the final
keeps them too: its row then holds those and nothing else. A missed Finals has
no race, group or placement.

An unknown kind, event, day or ticket is a 404; a refused write is a 400 with
{"error": "<one sentence for the player>"}, shown as a toast.

THE BULK ROUTE (pvp_run_slots) is the single routes in a list, for the clicks
that change many tickets at once ("Use Team 1 for all of them", "Clear them",
their Undo, the replay import's Save): one request where there were up to 30.
Its body is

    {slots: [{stage: "day", day, ticket, run: {a PUT body} | null}, {stage: "final", run: ...}]}

where `run: null` clears the slot (Undo puts back "nothing was here"). Every
`run` is read by the same _RunInput and saved by the same pvp_runs code as a
single PUT, in list order, inside one transaction: if any slot is refused
NOTHING is saved, and the 400 is the single route's {"error": ...} plus
`slot: {stage, day, ticket}`, the one that was refused. The answer is the
event's runs afterwards, exactly what GET /pvp-runs/<kind>/<event_id> returns.
"""

from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from calculatorapi import pvp_runs, pvp_teams, trained_umas
from calculatorapi.models import (
    PVP_MAX_RACE_RUNNERS,
    PVP_RUN_NOTE_MAX_LENGTH,
    PvpLossReason,
    PVP_RUN_RACES,
    PVP_TEAM_SIZE,
    PVP_WINNER_NOT_SAID,
    PvpFinalsGroup,
    PvpFinalsLeague,
    PvpRunStage,
)
from calculatorapi.views.pvp_team import _MEMBER_STYLES, _first_error

_NOT_FOUND = {"error": "That ticket isn't in this event."}


# ── Input ────────────────────────────────────────────────────────────────────

class _RunnerInput(serializers.Serializer):  # pylint: disable=abstract-method
    position = serializers.IntegerField(min_value=0, max_value=PVP_TEAM_SIZE - 1)
    uma = serializers.IntegerField(min_value=1)
    style = serializers.ChoiceField(choices=_MEMBER_STYLES)
    # Ran as the team's debuffer. Left out = no.
    is_debuffer = serializers.BooleanField(required=False, default=False)
    # The veteran that ran (R2), or null. Left out = none.
    trained_uma = serializers.IntegerField(min_value=1, allow_null=True, required=False, default=None)


class _PlaceInput(serializers.Serializer):  # pylint: disable=abstract-method
    position = serializers.IntegerField(min_value=0, max_value=PVP_TEAM_SIZE - 1)
    # Each kind's own bound (9 for a CM, 12 for a LoH) is pvp_runs._check_places's.
    place = serializers.IntegerField(min_value=1, max_value=PVP_MAX_RACE_RUNNERS)
    loss_reason = serializers.ChoiceField(
        choices=PvpLossReason.choices, allow_blank=True, required=False, default=""
    )


class _RaceInput(serializers.Serializer):  # pylint: disable=abstract-method
    race = serializers.IntegerField(min_value=1, max_value=PVP_RUN_RACES)
    # Where PVP_WINNER_NOT_SAID is allowed is pvp_runs._check_races's.
    winner = serializers.ChoiceField(choices=[*range(PVP_TEAM_SIZE), PVP_WINNER_NOT_SAID], allow_null=True)
    # Left out = kept as stored (no defaults, so the keys stay absent).
    places = _PlaceInput(many=True, required=False)
    lost_to = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    lost_to_style = serializers.ChoiceField(choices=_MEMBER_STYLES, allow_blank=True, required=False)


class _RunInput(serializers.Serializer):  # pylint: disable=abstract-method
    runners = _RunnerInput(many=True, required=False, default=list)
    races = _RaceInput(many=True, required=False, default=list)
    finals_group = serializers.ChoiceField(
        choices=PvpFinalsGroup.choices, allow_blank=True, required=False, default=""
    )
    # Left out = kept as stored (no default, so the key stays absent).
    finals_league = serializers.ChoiceField(
        choices=PvpFinalsLeague.choices, allow_blank=True, required=False
    )
    round_two_group = serializers.ChoiceField(
        choices=PvpFinalsGroup.choices, allow_blank=True, required=False
    )
    missed_finals = serializers.BooleanField(required=False)
    placement = serializers.IntegerField(min_value=1, allow_null=True, required=False, default=None)
    note = serializers.CharField(
        max_length=PVP_RUN_NOTE_MAX_LENGTH, allow_blank=True, required=False, default=""
    )
    # Left out = not skipped, so an older client's PUT un-skips, never skips.
    skipped = serializers.BooleanField(required=False, default=False)
    # The My team team the ticket was filled from. Left out = the link stays
    # (no default, so the key is absent); null = no team (pvp_runs.write_run).
    team = serializers.IntegerField(allow_null=True, required=False)

    def validate_runners(self, runners):
        if len(runners) > PVP_TEAM_SIZE:
            raise serializers.ValidationError(f"A ticket is run by {PVP_TEAM_SIZE} umas.")
        if len({runner["position"] for runner in runners}) != len(runners):
            raise serializers.ValidationError("Two umas are in the same spot.")
        return runners


class _SlotInput(serializers.Serializer):  # pylint: disable=abstract-method
    """One entry of a bulk write: which slot, and what to do there. `run` is
    kept as sent (JSONField reads nothing into it): the view hands it to
    _RunInput untouched, so it is validated as a single PUT's body is."""
    stage = serializers.ChoiceField(choices=PvpRunStage.choices)
    # Both set for a day's ticket; both left out (or null) for the final.
    day = serializers.IntegerField(allow_null=True, required=False, default=None)
    ticket = serializers.IntegerField(allow_null=True, required=False, default=None)
    # Required, so a forgotten key can never read as "clear this ticket".
    run = serializers.JSONField(allow_null=True)

    def validate(self, attrs):
        is_final = attrs["stage"] == PvpRunStage.FINAL
        if (attrs["day"] is None) != is_final or (attrs["ticket"] is None) != is_final:
            raise serializers.ValidationError(
                "A day's ticket names its day and its ticket, and the final names neither."
            )
        return attrs


class _BulkInput(serializers.Serializer):  # pylint: disable=abstract-method
    """The bulk write's envelope: a list of entries, capped. The entries are
    read one at a time by the view (_SlotInput, then _RunInput), so a refusal
    can say which slot it was about."""
    slots = serializers.ListField(
        child=serializers.DictField(),
        max_length=pvp_runs.BULK_SLOT_CAP,
        error_messages={"max_length": "One save takes up to {max_length} tickets."},
    )


# ── Output ───────────────────────────────────────────────────────────────────

def _slot_out(day, ticket):
    """A slot as a bulk refusal names it: the three keys a run carries."""
    stage = PvpRunStage.FINAL if day is None else PvpRunStage.DAY
    return {"stage": stage.value, "day": day, "ticket": ticket}


def serialize_run(run):
    """One run on the wire. Reads `runners` and `races` through whatever the
    caller prefetched (pvp_runs.runs_for_event)."""
    return {
        "kind": run.kind,
        "event": run.event_id,
        "stage": run.stage,
        "day": run.day,
        "ticket": run.ticket,
        "finals_group": run.finals_group,
        "finals_league": run.finals_league,
        "round_two_group": run.round_two_group,
        "missed_finals": run.missed_finals,
        "placement": run.placement,
        "note": run.note,
        "skipped": run.skipped,
        # The team it follows while unraced (models/pvp_run.py), or null.
        "team": run.team_id,
        "runners": [
            {
                "position": runner.position,
                "uma": runner.uma_id,
                "style": runner.style,
                "is_debuffer": runner.is_debuffer,
                "trained_uma": runner.trained_uma_id,
            }
            for runner in run.runners.all()
        ],
        "races": [
            {
                "race": race.race,
                "winner": race.winner,
                "places": [
                    {"position": place.position, "place": place.place, "loss_reason": place.loss_reason}
                    for place in race.places.all()
                ],
                "lost_to": race.lost_to_uma_id,
                "lost_to_style": race.lost_to_style,
            }
            for race in run.races.all()
        ],
        "updated_at": run.updated_at,
    }


# ── Routes ───────────────────────────────────────────────────────────────────

@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def pvp_run_history(request):
    """The Collection's CM history: each run says its own kind and event."""
    return Response([serialize_run(run) for run in pvp_runs.all_runs(request.user)])


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def pvp_run_list(request, kind, event_id):
    try:
        runs = pvp_runs.runs_for_event(request.user, kind, event_id)
    except pvp_teams.TeamRefused as refusal:
        return Response({"error": str(refusal)}, status=status.HTTP_404_NOT_FOUND)
    return Response([serialize_run(run) for run in runs])


def _write_or_clear(request, kind, event_id, day=None, ticket=None):
    """PUT or DELETE one slot. `day` and `ticket` None mean the final."""
    try:
        if request.method == "DELETE":
            pvp_runs.clear_run(request.user, kind, event_id, day=day, ticket=ticket)
            return Response(status=status.HTTP_204_NO_CONTENT)

        payload = _RunInput(data=request.data)
        if not payload.is_valid():
            return Response(
                {"error": _first_error(payload.errors)}, status=status.HTTP_400_BAD_REQUEST
            )
        # Checked before the write so an unknown event is a 404, not a 400.
        pvp_runs.check_slot(kind, day, ticket)
        pvp_teams.resolve_event(kind, event_id)
    except pvp_runs.NoSuchSlot:
        return Response(_NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    except pvp_teams.TeamRefused as refusal:
        return Response({"error": str(refusal)}, status=status.HTTP_404_NOT_FOUND)

    try:
        run = pvp_runs.write_run(
            request.user, kind, event_id, day=day, ticket=ticket, data=payload.validated_data
        )
    except (pvp_runs.RunRefused, trained_umas.VeteranRefused) as refusal:
        return Response({"error": str(refusal)}, status=status.HTTP_400_BAD_REQUEST)
    # Re-read with the prefetch, so the response is exactly what a GET returns.
    fresh = pvp_runs.runs_for_event(request.user, kind, event_id).get(id=run.id)
    return Response(serialize_run(fresh))


@api_view(["PUT", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
def pvp_run_ticket(request, kind, event_id, day, ticket):
    return _write_or_clear(request, kind, event_id, day=day, ticket=ticket)


@api_view(["PUT", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
def pvp_run_final(request, kind, event_id):
    return _write_or_clear(request, kind, event_id)


def _read_slots(entries):
    """A bulk body's entries as pvp_runs.write_slots takes them: a list of
    (day, ticket, data), with `data` None for a clear. Returns (writes, None),
    or (None, the 400's body) for the first entry that can't be read.

    Every entry is read before the database is touched. Each `run` goes
    through _RunInput, the single route's own serializer, so a body is held to
    the same bounds here as there."""
    writes = []
    for entry in entries:
        slot = _SlotInput(data=entry)
        if not slot.is_valid():
            return None, {"error": _first_error(slot.errors)}
        day, ticket, body = (slot.validated_data[key] for key in ("day", "ticket", "run"))
        data = None
        if body is not None:
            payload = _RunInput(data=body)
            if not payload.is_valid():
                return None, {"error": _first_error(payload.errors), "slot": _slot_out(day, ticket)}
            data = payload.validated_data
        writes.append((day, ticket, data))
    return writes, None


@api_view(["PUT"])
@permission_classes([permissions.IsAuthenticated])
def pvp_run_slots(request, kind, event_id):
    """Write or clear many slots of one event in one request, all or nothing
    (the module docstring, "THE BULK ROUTE")."""
    envelope = _BulkInput(data=request.data)
    if not envelope.is_valid():
        return Response({"error": _first_error(envelope.errors)}, status=status.HTTP_400_BAD_REQUEST)
    writes, refused = _read_slots(envelope.validated_data["slots"])
    if refused is not None:
        return Response(refused, status=status.HTTP_400_BAD_REQUEST)

    # The refusals are caught HERE, after write_slots has let its transaction
    # roll back (pvp_runs.write_slots says why that matters).
    try:
        runs = pvp_runs.write_slots(request.user, kind, event_id, writes)
    except pvp_runs.SlotRefused as refusal:
        return Response(
            {"error": str(refusal), "slot": _slot_out(refusal.day, refusal.ticket)},
            status=status.HTTP_400_BAD_REQUEST,
        )
    except pvp_runs.NoSuchSlot:
        return Response(_NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    # Every refused ticket is a SlotRefused by now, so this one can only be
    # the event lookup's: no such event.
    except pvp_teams.TeamRefused as refusal:
        return Response({"error": str(refusal)}, status=status.HTTP_404_NOT_FOUND)
    return Response([serialize_run(run) for run in runs])
