"""
GET /game-gachas   every banner Global has run so far, by the game's own id.

Public. Newest first. What a player's pull history is a history OF: the normal
banners, the paid one-time ones and the guaranteed ticket scouts
(models/game_gacha.py). `banner_uma` / `banner_support` is the site's banner
for it, null for the ones the site has none for.

A banner that hasn't started is left out: a game file can name one days early.
One with no start was there from the beginning, so it is listed.
"""

from django.db.models import Q
from django.utils import timezone
from rest_framework import permissions
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from calculatorapi.models import GameGacha

# Short, because the list grows at the daily reset and not only on a deploy.
CACHE_CONTROL = "public, max-age=300"


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def game_gacha_list(request):  # pylint: disable=unused-argument
    # One query over about 200 small rows, asked for only by the page that
    # records pulls, so it needs no server cache.
    gachas = GameGacha.objects.filter(
        Q(starts_at__isnull=True) | Q(starts_at__lte=timezone.now()),
    ).order_by("-id").values(
        "id", "kind", "card_type", "title", "starts_at", "ends_at", "once_only", "pull_cost", "daily_cost",
        "featured", "banner_uma", "banner_support",
    )
    response = Response({"gachas": list(gachas)})
    response["Cache-Control"] = CACHE_CONTROL
    return response
