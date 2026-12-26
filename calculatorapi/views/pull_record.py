"""
GET    /pull-records                 all of the caller's records.
DELETE /pull-records                 start over.
PUT    /pull-records/gacha/<id>      one banner's record, written whole.
DELETE /pull-records/gacha/<id>
PUT    /pull-records/product/<id>    one selector's (a campaign product).
DELETE /pull-records/product/<id>

All IsAuthenticated and scoped to the caller: a record is reached by what it is
OF, never by an id of its own, so another player's can't be asked for. Rules:
pull_records.py; what a record is: models/pull_record.py.

On the wire:

    {gacha, product, full_price_pulls, daily_pulls, free_pulls, ticket_pulls,
     cards: [{card, pulled, exchanged}], updated_at}

`gacha` is the game's banner id (GET /game-gachas), `product` the site's id;
one of them is null. `card` is a GAME id (`game_id` on an uma or a card). A PUT
takes the four counts and the cards; what it leaves out is 0 or none.

A refusal is a 400 with {"error": "<one sentence for the player>"}.
"""

from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response

from calculatorapi import pull_records
from calculatorapi.models import PULL_CARD_COPIES_MAX, PULL_COUNT_MAX, PULL_RECORD_CARDS_MAX
from calculatorapi.views.gallery import GalleryThrottle
from calculatorapi.views.pvp_team import _first_error

# A full record (60 cards) is about 4 KB. Refused before the body is read.
BODY_MAX_BYTES = 32 * 1024


def _count(most):
    return serializers.IntegerField(min_value=0, max_value=most, required=False, default=0)


class _CardInput(serializers.Serializer):  # pylint: disable=abstract-method
    # The game's ids are six digits; the ceiling only keeps a crafted one inside an integer column.
    card = serializers.IntegerField(min_value=1, max_value=2_147_483_647)
    pulled = _count(PULL_CARD_COPIES_MAX)
    exchanged = _count(PULL_CARD_COPIES_MAX)


class _RecordInput(serializers.Serializer):  # pylint: disable=abstract-method
    full_price_pulls = _count(PULL_COUNT_MAX)
    daily_pulls = _count(PULL_COUNT_MAX)
    free_pulls = _count(PULL_COUNT_MAX)
    ticket_pulls = _count(PULL_COUNT_MAX)
    cards = _CardInput(many=True, required=False, default=list, max_length=PULL_RECORD_CARDS_MAX)


class PullRecordThrottle(GalleryThrottle):
    """Writes only, per account: typing in every banner since launch in one
    sitting is about 200 saves."""

    scope = "pull_record_write"

    def allow_request(self, request, view):
        return request.method == "GET" or super().allow_request(request, view)


def serialize_record(record):
    return {
        "gacha": record.gacha_id,
        "product": record.product_id,
        **{name: getattr(record, name) for name in pull_records.COUNTS},
        "cards": record.cards,
        "updated_at": record.updated_at,
    }


def _refused(message):
    return Response({"error": message}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([PullRecordThrottle])
def pull_record_list(request):
    if request.method == "DELETE":
        pull_records.clear(request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)
    return Response({"records": [serialize_record(record) for record in pull_records.records(request.user)]})


@api_view(["PUT", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([PullRecordThrottle])
def pull_record_detail(request, kind, target_id):
    """`kind` is "gacha" or "product" (the two routes in urls.py)."""
    target = pull_records.find_target(request.user, kind, target_id)
    if target is None:
        return Response({"error": "Not found"}, status=status.HTTP_404_NOT_FOUND)
    if request.method == "DELETE":
        pull_records.remove(request.user, target)
        return Response(status=status.HTTP_204_NO_CONTENT)
    if int(request.META.get("CONTENT_LENGTH") or 0) > BODY_MAX_BYTES:
        return _refused("That record is too large.")
    payload = _RecordInput(data=request.data)
    if not payload.is_valid():
        return _refused(_first_error(payload.errors))
    try:
        record = pull_records.save(request.user, target, **payload.validated_data)
    except pull_records.PullRecordRefused as refusal:
        return _refused(str(refusal))
    return Response(serialize_record(record))
