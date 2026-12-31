"""
GET /gacha-pools/<uma|support>/<banner id>   what the banner can give: every
card, by name and art, and its chance.

Public, the same for everyone. Asked for by the planner's pull simulator when
its window opens, never on page load and never part of /calculator-data. The
pool and how it is matched to our banner: calculatorapi/gacha_pools.py.

    {"pool": null}   the game's files have none for this banner. An ordinary
                     answer, not a 404: the simulator then rolls the featured
                     cards alone, as it does against an API without this route

    {"pool": {"gacha", "odds", "cards"}}
        gacha   the game's own banner id
        odds    each rarity's chance on a pull, {"1": 0.79, "2": 0.18, "3": 0.03}
        cards   top rarity first: id (ours, null when we have no row), game_id,
                name, rarity, rate (a featured card's own chance, else null: the
                rest of a rarity share what is left of it evenly), and the art
                FramedUma or FramedCard draws

`rarity` is the POOL's: an uma not on Global yet has none on our row.
"""

from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import permissions
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from calculatorapi import gacha_pools
from calculatorapi.models import (
    BannerSupport, BannerUma, SupportCard, SupportsOnSupportBanner, Uma, UmasOnUmaBanner,
)

from .pvp_catalogue import image_url

# A pool changes with a deploy, its art with an editor's upload.
CACHE_CONTROL = "public, max-age=3600"


def _uma_art(uma):
    return {
        "image": image_url(uma.image.name) if uma else None,
        "portrait": image_url(uma.portrait.name) if uma else None,
        "portrait_layers": uma.portrait_layers if uma else None,
        "portrait_layers_small": uma.portrait_layers_small if uma else None,
    }


def _support_art(card):
    return {
        "image": image_url(card.image.name) if card else None,
        "image_borderless": image_url(card.image_borderless.name) if card else None,
        "card_type": card.card_type if card else None,
    }


# kind -> the banner, its cards' (game id, rarity) and how one of them is drawn.
KINDS = {
    gacha_pools.UMA: (
        BannerUma, Uma, _uma_art,
        lambda pk: UmasOnUmaBanner.objects.filter(banner_uma=pk).values_list("uma__game_id", "uma__rarity"),
    ),
    gacha_pools.SUPPORT: (
        BannerSupport, SupportCard, _support_art,
        lambda pk: SupportsOnSupportBanner.objects.filter(banner_support=pk).values_list(
            "support_card__game_id", "support_card__rarity"),
    ),
}


def _body(pool, card_model, art):
    """One pool as the page reads it: our row's name and art on every card."""
    rows = {row.game_id: row for row in card_model.objects.filter(game_id__in=pool["cards"])}
    cards = []
    for game_id, rarity in sorted(pool["cards"].items(), key=lambda card: (-card[1], card[0])):
        row = rows.get(game_id)
        cards.append({
            "id": row.pk if row else None,
            "game_id": game_id,
            "name": row.name if row else gacha_pools.names().get(game_id, ""),
            "rarity": rarity,
            "rate": pool["featured"].get(game_id),
            **art(row),
        })
    return {"gacha": pool["id"], "odds": pool["odds"], "cards": cards}


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def gacha_pool(request, kind, banner_id):  # pylint: disable=unused-argument
    if kind not in KINDS:
        raise Http404
    banner_model, card_model, art, listed = KINDS[kind]
    banner = get_object_or_404(banner_model.objects.select_related("banner_timeline"), pk=banner_id)
    # A blank rarity is a ★3 or SSR, as the odds read it.
    top = {game_id for game_id, rarity in listed(banner.pk) if rarity in (None, gacha_pools.TOP_RARITY)}
    # "10 Select 2": more on the list than a player picks.
    select = bool(banner.rate_up_picks) and banner.rate_up_picks < len(top)
    pool = gacha_pools.find_pool(kind, banner.banner_timeline, top, select)
    response = Response({"pool": _body(pool, card_model, art) if pool else None})
    response["Cache-Control"] = CACHE_CONTROL
    return response
