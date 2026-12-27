"""
GET    /pull-records                 all of the caller's records.
DELETE /pull-records                 start over.
PUT    /pull-records/gacha/<id>      one banner's record, written whole.
DELETE /pull-records/gacha/<id>
PUT    /pull-records/product/<id>    one selector's (a campaign product).
DELETE /pull-records/product/<id>
POST   /pull-records/import          add the draws of umadump's gacha history; 30 an hour.

All IsAuthenticated and scoped to the caller: a record is reached by what it is
OF, never by an id of its own, so another player's can't be asked for. Rules:
pull_records.py; what a record is: models/pull_record.py.

On the wire:

    {gacha, product, full_price_pulls, daily_pulls, free_pulls, ticket_pulls,
     cards: [{card, pulled, exchanged}], source: "hand" | "file", carats, updated_at}

`gacha` is the game's banner id (GET /game-gachas), `product` the site's id;
one of them is null. `carats` is what a file's draws cost, null on a typed
record: the page works that one out from the banner's prices. `card` is a GAME id (`game_id` on an uma or a card). A PUT
takes the four counts and the cards; what it leaves out is 0 or none.

THE IMPORT. The page reads the file in the browser and sends only this:

    {banners: [{gacha, use_file?, draws: [[time, count, kind, carats, [card]]]}]}

A draw is pull_draws.py's; `use_file` takes the file's over what the player
typed. Every key and every number is checked against that shape, and anything
more is refused, so a game account id can't come along: the file's folder is
named after one. It answers {banners: [{gacha, new, typed}], unknown: [ids],
records: [...]}: how many draws were new, which banners stayed as typed, which
the site doesn't have, and every record as it is now.

A refusal is a 400 with {"error": "<one sentence for the player>"}.
"""

import datetime

from django.utils import timezone
from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response

from calculatorapi import pull_draws, pull_records
from calculatorapi.models import (
    PULL_CARD_COPIES_MAX, PULL_COUNT_MAX, PULL_RECORD_CARDS_MAX, PULL_RECORD_DRAWS_MAX, PullRecordSource,
)
from calculatorapi.views.gallery import GalleryThrottle
from calculatorapi.views.pvp_team import _first_error

# A full record (60 cards) is about 4 KB. Refused before the body is read.
BODY_MAX_BYTES = 32 * 1024

# One import. A draw is about 35 bytes, so the most draws are about 180 KB; a
# player with more sends them in parts (the web's collectionWork.ts).
IMPORT_MAX_BYTES = 1024 * 1024
IMPORT_DRAWS_MAX = 5_000
IMPORT_BANNERS_MAX = 500
# One draw: the game's buttons give 1 or 10 cards, and a player picks how many tickets to use.
DRAW_COUNT_MAX = 100
DRAW_CARATS_MAX = 100_000
# Before Global opened. A draw can't be older, nor from tomorrow (a day of slack for clocks).
FIRST_DRAW = int(datetime.datetime(2025, 6, 1, tzinfo=datetime.timezone.utc).timestamp())
# The game's ids are six digits; this only keeps a crafted one inside an integer column.
_ID_MAX = 2_147_483_647


def _count(most):
    return serializers.IntegerField(min_value=0, max_value=most, required=False, default=0)


class _CardInput(serializers.Serializer):  # pylint: disable=abstract-method
    card = serializers.IntegerField(min_value=1, max_value=_ID_MAX)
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


class PullImportThrottle(GalleryThrottle):
    """Counted apart from the typing above, and checked before the body is
    read. The web's folder watch spaces its own 5 minutes apart."""

    scope = "pull_record_import"


def _whole(value, least, most):
    # `type`, since True is an int to isinstance.
    return type(value) is int and least <= value <= most  # pylint: disable=unidiomatic-typecheck


def _is_draw(draw, latest):
    if not isinstance(draw, list) or len(draw) != 5:
        return False
    time, count, kind, carats, cards = draw
    return (
        _whole(time, FIRST_DRAW, latest) and _whole(count, 1, DRAW_COUNT_MAX)
        and _whole(kind, 0, len(pull_records.COUNTS) - 1) and _whole(carats, 0, DRAW_CARATS_MAX)
        and isinstance(cards, list) and len(cards) <= count and all(_whole(card, 1, _ID_MAX) for card in cards)
    )


def _read_import(data):
    """The body as pull_records.import_draws takes it. By hand: thousands of
    draws through a serializer each is seconds, and DRF drops a key it doesn't
    know where this must refuse one."""
    malformed = pull_records.PullRecordRefused("That import couldn't be read.")
    if not isinstance(data, dict) or set(data) != {"banners"} or not isinstance(data["banners"], list):
        raise malformed
    if not 1 <= len(data["banners"]) <= IMPORT_BANNERS_MAX:
        raise malformed
    latest = int(timezone.now().timestamp()) + 24 * 60 * 60
    banners = []
    total = 0
    for each in data["banners"]:
        if not isinstance(each, dict) or not {"gacha", "draws"} <= set(each) <= {"gacha", "draws", "use_file"}:
            raise malformed
        gacha, draws, use_file = each["gacha"], each["draws"], each.get("use_file", False)
        if not _whole(gacha, 1, _ID_MAX) or not isinstance(use_file, bool) or not isinstance(draws, list) or not draws:
            raise malformed
        total += len(draws)
        if len(draws) > PULL_RECORD_DRAWS_MAX or total > IMPORT_DRAWS_MAX:
            raise pull_records.PullRecordRefused("That import has too many draws in it.")
        if not all(_is_draw(draw, latest) for draw in draws):
            raise malformed
        banners.append({"gacha": gacha, "use_file": use_file, "draws": draws})
    if len({each["gacha"] for each in banners}) != len(banners):
        raise malformed
    return banners


def serialize_record(record):
    source = pull_records.source_of(record)
    return {
        "gacha": record.gacha_id,
        "product": record.product_id,
        **{name: getattr(record, name) for name in pull_records.COUNTS},
        "cards": record.cards,
        "source": source,
        "carats": pull_draws.carats(record.draws) if source == PullRecordSource.FILE else None,
        "updated_at": record.updated_at,
    }


def _all_records(user):
    return [serialize_record(record) for record in pull_records.records(user)]


def _refused(message):
    return Response({"error": message}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([PullRecordThrottle])
def pull_record_list(request):
    if request.method == "DELETE":
        pull_records.clear(request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)
    return Response({"records": _all_records(request.user)})


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([PullImportThrottle])
def pull_record_import(request):
    if int(request.META.get("CONTENT_LENGTH") or 0) > IMPORT_MAX_BYTES:
        return _refused("That import is too large.")
    try:
        banners, unknown = pull_records.import_draws(request.user, _read_import(request.data))
    except pull_records.PullRecordRefused as refusal:
        return _refused(str(refusal))
    return Response({"banners": banners, "unknown": unknown, "records": _all_records(request.user)})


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
