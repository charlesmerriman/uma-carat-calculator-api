"""
PUT /star-pieces   save the caller's Star Piece counts, goals and order.

The Legend Races page's, one row an uma. IsAuthenticated, and only ever the
caller's own rows; a guest keeps theirs on the device. Read as
`user_star_piece_data` in /calculator-data, in the shape a save answers with:

    {version, rows: [{uma, pieces, pieces_at, goal_kind, goal}]}

in the player's order. `version` is 0 while they have none.

ITS OWN ROUTE, not a key in the calculator's save. That save replaces lists
whole, so a tab left open since yesterday would put yesterday's counts back.
Here the body names the version it was read at, and when the account has moved
on the answer is a 409 {error, current} with nothing written.

A ROW LEFT OUT IS KEPT, after the ones sent. Unmarking an uma must never delete
her count, so nothing here deletes.
"""

import datetime

from django.db import transaction
from django.db.models import BigIntegerField
from django.utils import timezone
from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from calculatorapi.models import CalculationConstants, CustomUser, StarPieceGoalKind, Uma, UserStarPieces

# Far past every uma there is (about 250 in 2026). It only bounds the query.
ROWS_MAX = 2000
PIECES_MAX = 99_999
# The star levels a goal can name, and the constant holding what that one step
# costs. A blank cost means the level isn't offered.
STAR_COSTS = {4: "star_pieces_to_star_4", 5: "star_pieces_to_star_5"}

# `user_star_piece_data` for a guest.
NO_STAR_PIECES = {"version": 0, "rows": []}

_SAVED_FIELDS = ("pieces", "pieces_at", "goal_kind", "goal", "position")


class _RowInput(serializers.Serializer):  # pylint: disable=abstract-method
    uma = serializers.IntegerField(min_value=1, max_value=BigIntegerField.MAX_BIGINT)
    pieces = serializers.IntegerField(min_value=0, max_value=PIECES_MAX, allow_null=True)
    pieces_at = serializers.DateTimeField(allow_null=True)
    goal_kind = serializers.ChoiceField(choices=StarPieceGoalKind.choices)
    goal = serializers.IntegerField(min_value=1, max_value=PIECES_MAX, allow_null=True)

    def validate(self, attrs):
        if (attrs["pieces"] is None) != (attrs["pieces_at"] is None):
            raise serializers.ValidationError({"pieces_at": ["A count and its time go together."]})
        kind, goal = attrs["goal_kind"], attrs["goal"]
        if (kind == StarPieceGoalKind.UNLOCK) != (goal is None):
            raise serializers.ValidationError({"goal": ["Blank for a goal to unlock her, and for no other."]})
        if kind == StarPieceGoalKind.STAR and goal not in STAR_COSTS:
            raise serializers.ValidationError({"goal": ["A star goal is 4 or 5."]})
        if attrs["pieces_at"] is not None:
            # A device whose clock runs fast would date the count in the future.
            # Whole milliseconds, as `_iso` sends it, so a row sent back as it
            # was read is not a change.
            at = min(attrs["pieces_at"], timezone.now())
            attrs["pieces_at"] = at.replace(microsecond=at.microsecond // 1000 * 1000)
        return attrs


class _BodyInput(serializers.Serializer):  # pylint: disable=abstract-method
    version = serializers.IntegerField(min_value=0)
    rows = serializers.ListField(child=_RowInput(), max_length=ROWS_MAX)

    def validate_rows(self, rows):
        """An uma has one place in the order, so she is named once."""
        if len({row["uma"] for row in rows}) != len(rows):
            raise serializers.ValidationError("An uma can only be listed once.")
        return rows


def _stored(user):
    return list(UserStarPieces.objects.filter(user=user).order_by("position", "uma_id"))


def _version(stored):
    return max((row.revision for row in stored), default=0)


def _iso(at):
    """The way a browser writes a time (Date.toISOString), to the character."""
    return at and at.astimezone(datetime.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _payload(stored):
    return {
        "version": _version(stored),
        "rows": [
            {
                "uma": row.uma_id,
                "pieces": row.pieces,
                "pieces_at": _iso(row.pieces_at),
                "goal_kind": row.goal_kind,
                "goal": row.goal,
            }
            for row in stored
        ],
    }


def serialize_star_pieces(user):
    """`user_star_piece_data`. One query."""
    return _payload(_stored(user))


def _asks_for_a_star_not_offered(rows, stored):
    """Does a row set a star goal whose cost is blank? A goal already stored
    passes: blanking a cost later must not stop its owner saving."""
    held = {row.uma_id: row.goal for row in stored if row.goal_kind == StarPieceGoalKind.STAR}
    asked = {
        row["goal"] for row in rows
        if row["goal_kind"] == StarPieceGoalKind.STAR and held.get(row["uma"]) != row["goal"]
    }
    if not asked:
        return False
    constants = CalculationConstants.load()
    return any(getattr(constants, STAR_COSTS[star]) is None for star in asked)


def _in_order(user, rows, stored):
    """[(row, the body's values for her)]: the ones sent, in their order, then
    the ones left out, in theirs and with no values.

    An uma the database doesn't know is dropped, not refused: an editor merging
    two umas must not stop an open tab from ever saving again."""
    left = {row.uma_id: row for row in stored}
    new = {row["uma"] for row in rows} - left.keys()
    known = set(Uma.objects.filter(id__in=new).values_list("id", flat=True)) if new else set()
    sent = [
        (left.pop(row["uma"], None) or UserStarPieces(user=user, uma_id=row["uma"]), row)
        for row in rows if row["uma"] in left or row["uma"] in known
    ]
    return sent + [(row, {}) for row in left.values()]


def _save(user, rows, stored):
    """Write the list and return it. Only a row that changed is written, and
    each takes the list's next version."""
    version = _version(stored) + 1
    wanted = _in_order(user, rows, stored)
    created, changed = [], []
    for position, (row, values) in enumerate(wanted):
        values = {**values, "position": position}
        new = {name: values[name] for name in _SAVED_FIELDS if name in values}
        if row.pk is None:
            created.append(row)
        elif any(getattr(row, name) != value for name, value in new.items()):
            changed.append(row)
        else:
            continue
        for name, value in new.items():
            setattr(row, name, value)
        row.revision = version
    if created:
        UserStarPieces.objects.bulk_create(created)
    if changed:
        UserStarPieces.objects.bulk_update(changed, [*_SAVED_FIELDS, "revision"])
    return [row for row, _ in wanted]


@api_view(["PUT"])
@permission_classes([permissions.IsAuthenticated])
def star_pieces(request):
    """Save the list. 200 with it as stored, 409 when it was read too long ago."""
    body = _BodyInput(data=request.data)
    body.is_valid(raise_exception=True)
    rows = body.validated_data["rows"]

    with transaction.atomic():
        # The account's row and not the counts': the first save has none to lock.
        CustomUser.objects.select_for_update().get(pk=request.user.pk)
        stored = _stored(request.user)
        if body.validated_data["version"] != _version(stored):
            return Response(
                {"error": "Your Star Pieces changed somewhere else.", "current": _payload(stored)},
                status=status.HTTP_409_CONFLICT,
            )
        if _asks_for_a_star_not_offered(rows, stored):
            return Response(
                {"error": "That star goal isn't offered yet."}, status=status.HTTP_400_BAD_REQUEST
            )
        return Response(_payload(_save(request.user, rows, stored)))
