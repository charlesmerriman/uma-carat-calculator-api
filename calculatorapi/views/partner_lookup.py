"""
Looking a veteran up by her Partner ID, the 9 digits the game gives a player to
share one veteran (notes/partner-lookup-plan.md).

GET  /partner-lookups                {"available": true | false}: are lookups set up here?
POST /partner-lookups                {"partner_id": "012345678"}: put it on the waiting list. 202.
GET  /partner-lookups/<partner_id>   how that lookup is getting on.

The last two answer the same thing:

    {"partner_id": "012345678", "status": "waiting", "veteran": null, "owned": null}

`status` is waiting, found, not_found, expired, unavailable, or unknown (never
asked for, or forgotten). `veteran` is her raw game object with nothing left of
her owner (partner_lookup/strip.py), null unless found. `owned` is the id of the
same veteran in the caller's own Collection, or null.

NO REQUEST WAITS ON THE GAME. partner_lookup/ has one background thread that does
the talking; everything called here only reads or adds to its list in memory.
The page asks again once a second until the lookup settles, so a GET is kept
cheap and carries NO throttle of its own: a wait of a minute is 60 of them. The
site's own limit (rate_limit.py, 240 a minute and 1,200 in ten) is the only cap
on them, and ten lookups each waited on for a full minute stay near half of it.

A Partner ID IS TEXT EVERYWHERE. It can start with 0, which a number would drop.

Nothing here is saved. Keeping her is POST /trained-umas/lookup
(views/trained_uma.py).

Signed in and early access, on every route: without early access, 403. A refusal
is {"error": "<one sentence for the player>"}, and the page shows it as it is.
"""

import math
import re

from django.core.cache import caches
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

import partner_lookup
from calculatorapi import benefits, trained_umas
from calculatorapi.models import STAT_FIELDS, Uma

# [0-9], not \d: \d also matches digits from other alphabets.
_PARTNER_ID = re.compile(r"[0-9]{9}")

# The game's name for a stat where it isn't the site's.
_GAME_STAT = {"wit": "wiz"}

# The client's states (partner_lookup.health) in which nobody can ever look anyone up.
_NOT_SET_UP = ("off", "incomplete")

# Shown to the player as they are (.claude/rules/copy.md).
_EARLY_ACCESS = "Partner ID lookups are in early access for supporters right now."
_BAD_ID = "A Partner ID is 9 digits."
_TOO_MANY = "That's a lot of lookups. Try again in a few minutes."
_UNAVAILABLE = "Lookups aren't available right now. You can still add her by hand."
_LIST_FULL = "A lot of people are looking right now. Try again in a minute."


class PartnerLookupThrottle(UserRateThrottle):
    """How many lookups one account may ask for. Counted in a cache of its own
    ("partner-lookup"), never "default", whose 40 slots are for the
    /calculator-data payload (settings.CACHES).

    Asked by hand in the POST rather than through throttle_classes. DRF checks
    those before the view runs, so someone without early access would be told to
    slow down, and its 429 says {"detail"} where these routes promise {"error"}.
    """

    scope = "partner_lookup"
    cache = caches["partner-lookup"]

    def parse_rate(self, rate):
        """"10/600s" as (10, 600). DRF's own rates are per one second, minute,
        hour or day, and this one is per ten minutes."""
        lookups, seconds = rate.removesuffix("s").split("/")
        return int(lookups), int(seconds)


def _refused(message, code, **headers):
    return Response({"error": message}, status=code, headers=headers)


def _no_early_access(request):
    """The 403 for an account without early access, or None."""
    if benefits.early_access(request.user):
        return None
    return _refused(_EARLY_ACCESS, status.HTTP_403_FORBIDDEN)


def _is_partner_id(value):
    return isinstance(value, str) and _PARTNER_ID.fullmatch(value) is not None


def _owned(user, veteran):
    """The id of this veteran in `user`'s own Collection, or None.

    trained_umas.same_veteran decides, and it reads an import item (what the page
    sends to save her), so her raw game object is put in that shape first: the
    game's outfit id becomes the site's uma. An outfit the site doesn't have can't
    be in a Collection. A missing number stays None, which matches nobody.
    """
    card_id = veteran.get("card_id")
    if not isinstance(card_id, int):
        return None
    uma_id = Uma.objects.filter(game_id=card_id).values_list("id", flat=True).first()
    if uma_id is None:
        return None
    held = trained_umas.same_veteran(user, {
        "uma": uma_id,
        "import_key": veteran.get("trained_chara_id"),
        "game_data": veteran,
        **{stat: veteran.get(_GAME_STAT.get(stat, stat)) for stat in STAT_FIELDS},
    })
    return held.id if held else None


def _answer(request, lookup, code=status.HTTP_200_OK):
    """One lookup on the wire. `owned` is worked out per request, never kept with
    the answer: two players asking for one ID share the lookup, not a Collection."""
    veteran = lookup.veteran
    return Response(
        {
            "partner_id": lookup.partner_id,
            "status": lookup.status,
            "veteran": veteran,
            "owned": _owned(request.user, veteran) if veteran else None,
        },
        status=code,
        # A looked-up veteran is kept in this process's memory for ten minutes
        # and nowhere else, a browser's cache included.
        headers={"Cache-Control": "private, no-store"},
    )


def _ask(request):
    """The POST: put one ID on the waiting list."""
    partner_id = request.data.get("partner_id") if isinstance(request.data, dict) else None
    if not _is_partner_id(partner_id):
        return _refused(_BAD_ID, status.HTTP_400_BAD_REQUEST)
    # Every real ID asked for counts, whatever comes of it. A mistyped one doesn't.
    throttle = PartnerLookupThrottle()
    if not throttle.allow_request(request, None):
        return _refused(
            _TOO_MANY, status.HTTP_429_TOO_MANY_REQUESTS, **{"Retry-After": str(math.ceil(throttle.wait() or 1))}
        )
    try:
        lookup = partner_lookup.submit(partner_id)
    except partner_lookup.Unavailable:
        return _refused(_UNAVAILABLE, status.HTTP_503_SERVICE_UNAVAILABLE)
    except partner_lookup.QueueFull:
        return _refused(_LIST_FULL, status.HTTP_503_SERVICE_UNAVAILABLE)
    # Usually "waiting". Already settled when somebody asked for her in the last
    # ten minutes, so this carries her too.
    return _answer(request, lookup, status.HTTP_202_ACCEPTED)


@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated])
def partner_lookup_list(request):
    refusal = _no_early_access(request)
    if refusal:
        return refusal
    if request.method == "GET":
        # Still true while the client rests after a failure: the box stays where
        # it was, and asking says lookups aren't available right now. A box that
        # came and went by the minute would look broken.
        return Response({"available": partner_lookup.health()["state"] not in _NOT_SET_UP})
    return _ask(request)


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def partner_lookup_detail(request, partner_id):
    refusal = _no_early_access(request)
    if refusal:
        return refusal
    if not _is_partner_id(partner_id):
        return _refused(_BAD_ID, status.HTTP_400_BAD_REQUEST)
    return _answer(request, partner_lookup.read(partner_id))
