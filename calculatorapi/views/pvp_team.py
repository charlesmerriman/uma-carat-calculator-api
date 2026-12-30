"""
GET    /pvp-teams        every team the caller holds, for every event.
POST   /pvp-teams        create one: {kind, event, name?, members?, notes?}.
                         Refused at PVP_TEAM_CAP_PER_EVENT for that event.
GET    /pvp-teams/<id>   one team.
PUT    /pvp-teams/<id>   replace its members and cards: {members, notes?}.
                         `notes` left out means "unchanged".
                         POST and PUT also take a team's `note_pass`.
PATCH  /pvp-teams/<id>   rename it and/or pin it: {name?, is_focus?}.
DELETE /pvp-teams/<id>   delete it.

All IsAuthenticated. A guest keeps teams on the device
(frontend services/guestPvpTeamStore.ts) and never calls these. Every id goes
through pvp_teams.get_owned_team(): somebody else's team is a 404 identical to
one that does not exist.

A team on the wire, both ways (catalogue ids only, never embedded objects; the
client draws them from GET /pvp-catalogue):

    {id, kind: "cm" | "loh", event, name, is_focus, notes: [{text, color}],
     members: [{position, uma, style, is_debuffer, trained_uma,
                cards: [{slot, support_card}],
                parents: [{position, uma, trained_uma, sparks}]}],
     updated_at, post}    (post: the gallery post's public id, or null; out only)

A team with a note over the free limit also carries `note_pass`, which its page
sends back with a save or a duplicate (note_limits.py, "A PvP TEAM'S NOTES").

`parents` are the ones planned for that uma (parents.py): positions 1 and 2,
then 11 and 12 under parent 1, 21 and 22 under parent 2, in one flat list.
`trained_uma` is the player's veteran of that outfit, or null; `sparks` are the
game's ids typed for one who isn't. In, a member WITHOUT the key keeps the
parents that uma has on the team (a tab older than the field); `[]` clears them.

A refusal is a 400 with {"error": "<one sentence for the player>"}; the builder
shows it as a toast. Never through PATCH /calculator-data: teams save on their
own routes (the client auto-saves them), so a refused team cannot take a
calculator save down with it.
"""

from django.db import transaction
from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from calculatorapi import note_limits, pvp_teams
from calculatorapi.models import (
    PVP_DECK_SIZE,
    PVP_NOTE_CAP,
    PVP_NOTE_MAX_LENGTH,
    PVP_PARENT_POSITIONS,
    PVP_TEAM_SIZE,
    TEAM_TRIALS_TYPED_SPARKS_MAX,
    PvpNoteColor,
    PvpStyle,
    PvpTeam,
)

_NOT_FOUND = {"error": "Team not found"}

# Every style but "everyone", which only a guide row uses.
_MEMBER_STYLES = [choice for choice in PvpStyle.choices if choice[0] != PvpStyle.EVERYONE]


# ── Input ────────────────────────────────────────────────────────────────────

class NoteSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """One sticky note. Kept as typed, spaces and line breaks included.
    The length here is the most any note holds, so a stored one always passes;
    how long this person may write is pvp_teams._check_notes."""
    text = serializers.CharField(
        max_length=PVP_NOTE_MAX_LENGTH, allow_blank=True, trim_whitespace=False
    )
    color = serializers.ChoiceField(choices=PvpNoteColor.choices)


class _CardInput(serializers.Serializer):  # pylint: disable=abstract-method
    slot = serializers.IntegerField(min_value=1, max_value=PVP_DECK_SIZE)
    support_card = serializers.IntegerField(min_value=1)


class _ParentInput(serializers.Serializer):  # pylint: disable=abstract-method
    position = serializers.ChoiceField(choices=PVP_PARENT_POSITIONS)
    uma = serializers.IntegerField(min_value=1)
    # The player's veteran of this outfit, or null for the outfit alone.
    trained_uma = serializers.IntegerField(min_value=1, allow_null=True, required=False, default=None)
    # Typed for a parent who isn't a veteran of theirs: the game's spark ids.
    sparks = serializers.ListField(
        child=serializers.IntegerField(min_value=1), max_length=TEAM_TRIALS_TYPED_SPARKS_MAX,
        required=False, default=list,
    )


class _MemberInput(serializers.Serializer):  # pylint: disable=abstract-method
    position = serializers.IntegerField(min_value=0, max_value=PVP_TEAM_SIZE - 1)
    uma = serializers.IntegerField(min_value=1)
    style = serializers.ChoiceField(choices=_MEMBER_STYLES)
    # The team's debuffer: her deck is optional when posting. Left out = no.
    is_debuffer = serializers.BooleanField(required=False, default=False)
    cards = _CardInput(many=True, required=False, default=list)
    # The veteran that is this uma (R2), or null. Left out = none.
    trained_uma = serializers.IntegerField(min_value=1, allow_null=True, required=False, default=None)
    # The parents planned for her. NO DEFAULT: a key left out stays out, which
    # is how the save tells a tab older than the field (keep them) from an
    # emptied list (pvp_teams._kept_parents). A default would wipe them.
    parents = _ParentInput(many=True, required=False, max_length=len(PVP_PARENT_POSITIONS))

    def validate_parents(self, parents):
        if len({parent["position"] for parent in parents}) != len(parents):
            raise serializers.ValidationError("Two parents are in the same place.")
        return parents

    def validate_cards(self, cards):
        # The deck rules are pvp_teams.check_deck's (shared with a Team Trials
        # planned runner). They run HERE, inside the serializer, so a broken
        # deck is still refused before the lineup rules and before any write,
        # in DRF's field order; the refusal becomes a field error for
        # _first_error. "Every card on the site" waits for _write_members.
        try:
            pvp_teams.check_deck(cards)
        except pvp_teams.TeamRefused as refusal:
            raise serializers.ValidationError(str(refusal)) from refusal
        return cards


def _validate_members(members):
    if len(members) > PVP_TEAM_SIZE:
        raise serializers.ValidationError(f"A team has {PVP_TEAM_SIZE} umas.")
    if len({member["position"] for member in members}) != len(members):
        raise serializers.ValidationError("Two umas are in the same place on the team.")
    return members


class _ReplaceInput(serializers.Serializer):  # pylint: disable=abstract-method
    members = _MemberInput(many=True)
    notes = NoteSerializer(many=True, required=False, max_length=PVP_NOTE_CAP)

    def validate_members(self, members):
        return _validate_members(members)


class _CreateInput(_ReplaceInput):  # pylint: disable=abstract-method
    kind = serializers.ChoiceField(choices=list(pvp_teams.EVENT_FOR_KIND))
    event = serializers.IntegerField(min_value=1)
    name = serializers.CharField(max_length=40, allow_blank=True, required=False, default="")
    members = _MemberInput(many=True, required=False, default=list)


class _PatchInput(serializers.Serializer):  # pylint: disable=abstract-method
    name = serializers.CharField(max_length=40, allow_blank=True, required=False)
    is_focus = serializers.BooleanField(required=False)


def _first_error(errors):
    """DRF's nested error dict -> the first message in it, for {"error": ...}.
    The page shows one sentence; the field path is not useful to a player.

    A list field answers with one entry per item, {} for each that is fine, so
    the first entry is often empty and the walk has to go past it. Shared by
    every route that saves a player's own lists, hence the neutral fallback."""
    if isinstance(errors, (dict, list)):
        entries = errors.values() if isinstance(errors, dict) else errors
        return next((_first_error(entry) for entry in entries if entry), "That couldn't be saved.")
    return str(errors)


def _bad_request(message):
    return Response({"error": message}, status=status.HTTP_400_BAD_REQUEST)


# ── Output ───────────────────────────────────────────────────────────────────

def serialize_team(team, held=()):
    """One team on the wire. Reads `members`, their `cards` and their `parents` through
    whatever the caller prefetched (pvp_teams.owned_teams). `held` is what a save
    was compared with, for the pass its answer carries (note_limits.team_pass)."""
    return {
        "id": team.id,
        "kind": team.kind,
        "event": team.event_id,
        "name": team.name,
        "is_focus": team.is_focus,
        "notes": team.notes,
        "members": [
            {
                "position": member.position,
                "uma": member.uma_id,
                "style": member.style,
                "is_debuffer": member.is_debuffer,
                "trained_uma": member.trained_uma_id,
                "cards": [
                    {"slot": card.slot, "support_card": card.support_card_id}
                    for card in member.cards.all()
                ],
                "parents": [
                    {
                        "position": parent.position,
                        "uma": parent.uma_id,
                        "trained_uma": parent.trained_uma_id,
                        "sparks": parent.sparks,
                    }
                    for parent in member.parents.all()
                ],
            }
            for member in team.members.all()
        ],
        "updated_at": team.updated_at,
        # The public id of the gallery post copied from this team, or null.
        # So My team can say "Posted" on the right team and link to it. At
        # most one: a post is per event, and posting another team for the
        # same event moves the post's source to that team.
        "post": next((post.public_id for post in team.gallery_posts.all()), None),
        **note_limits.team_pass(team.user_id, team.notes, held),
    }


def _fresh(team):
    """Re-read one team with its rows prefetched, after a write."""
    return pvp_teams.owned_teams(team.user).get(id=team.id)


# ── Routes ───────────────────────────────────────────────────────────────────

@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated])
def pvp_team_list(request):
    if request.method == "GET":
        return Response(
            [serialize_team(team) for team in pvp_teams.owned_teams(request.user)]
        )

    payload = _CreateInput(data=request.data)
    if not payload.is_valid():
        return _bad_request(_first_error(payload.errors))
    data = payload.validated_data
    try:
        team = pvp_teams.create_team(
            request.user,
            kind=data["kind"],
            event_id=data["event"],
            name=data["name"],
            members=data["members"],
            notes=data.get("notes", []),
            note_pass=request.data.get("note_pass"),
        )
    except pvp_teams.REFUSALS as refusal:
        return _bad_request(str(refusal))
    return Response(serialize_team(_fresh(team)), status=status.HTTP_201_CREATED)


def _replace(request, team):
    payload = _ReplaceInput(data=request.data)
    if not payload.is_valid():
        return _bad_request(_first_error(payload.errors))
    data = payload.validated_data
    note_pass = request.data.get("note_pass")
    held = note_limits.held_lengths(team.user_id, team.notes, note_pass)
    try:
        pvp_teams.replace_team(team, members=data["members"], notes=data.get("notes"), note_pass=note_pass)
    except pvp_teams.REFUSALS as refusal:
        return _bad_request(str(refusal))
    # How many unraced CM Runs tickets took the new lineup, for the client's toast.
    return Response({**serialize_team(_fresh(team), held), "tickets_followed": getattr(team, "tickets_followed", 0)})


def _update(request, team):
    payload = _PatchInput(data=request.data)
    if not payload.is_valid():
        return _bad_request(_first_error(payload.errors))
    data = payload.validated_data
    # Both in one transaction, so a failing pin cannot leave a rename behind.
    with transaction.atomic():
        pvp_teams.lock_team(team)
        if "name" in data:
            team.name = data["name"]
            team.save(update_fields=["name", "updated_at"])
        if "is_focus" in data:
            pvp_teams.set_focus(team, data["is_focus"])
    return Response(serialize_team(_fresh(team)))


@api_view(["GET", "PUT", "PATCH", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
def pvp_team_detail(request, team_id):
    try:
        team = pvp_teams.get_owned_team(request.user, team_id)
        if request.method == "GET":
            return Response(serialize_team(_fresh(team)))
        if request.method == "PUT":
            return _replace(request, team)
        if request.method == "PATCH":
            return _update(request, team)
        pvp_teams.delete_team(team)
    except PvpTeam.DoesNotExist:
        # Not theirs, never there, or deleted by another request while this
        # one waited its turn (pvp_teams.lock_team).
        return Response(_NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    return Response(status=status.HTTP_204_NO_CONTENT)
