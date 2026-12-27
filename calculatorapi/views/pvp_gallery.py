"""
The PvP team gallery: posting a team, and one event's feed.

POST /pvp-teams/<id>/publish            post the team, or replace your post for
                                        its event (signed in)
GET  /pvp-gallery/<kind>/<event_id>     the event's posts, ranked (anyone)
     ?sort=hot|top|new&uma=<id>&card=<id>&styles=front,front,late
     &supporters=all|<tier name>&won=1&limit=N

Everything about one post (votes, views, copies, taking it down) is on the
shared /gallery/posts routes (views/gallery.py).

PUBLISHING IS THE OPT-IN
------------------------
The body must carry `"confirm_public_identity": true`, literally: it is the
person's agreement, in the post dialog, that their display name, favourite uma
picture and (if they allow it) supporter tier show beside the team. The rules
are gallery.publish_team's; this view only shapes the request.

`"show_win": true` in the same body also shows the player's Finals win from
their private CM Runs, and false takes it off; left out, nothing is added
(gallery_wins.py). `"show_win_rates"` is the same choice for the umas' win
rates.

`"show_parents": true` shows the umas' parents and grandparents. The body says
yes or no and nothing else about them: what a post holds is read from the saved
team (gallery_parents.py). Left out means no, on a re-post too.
"""

from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response

from calculatorapi import gallery, gallery_filters, gallery_ranking, public_identity, pvp_teams
from calculatorapi.models import PvpTeam
from calculatorapi.views.gallery import (
    BadShowFlag,
    GalleryReadThrottle,
    GalleryThrottle,
    known_ids,
    post_payload,
    refused,
    serialize_posts,
    show_flags,
)

# How many rows a feed request returns by default, and the most it may ask for.
# "Load more" asks for a LONGER list from the top, never for the next slice:
# Hot and Top are re-ranked on every request, so an offset page cut from a
# fresh ranking repeats a post that sank and skips one that rose since the
# page before it. Re-sending the rows above costs a few kilobytes; one event's
# gallery is small (gallery_ranking.py, "Scale").
GALLERY_PAGE_SIZE = 20
GALLERY_LIMIT_MAX = 200


class GalleryPublishThrottle(GalleryThrottle):
    """Posting again replaces your post and moves it to the top of New, so it
    is capped: a handful of honest re-posts an hour, not a bump every minute."""

    scope = "gallery_publish"


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([GalleryPublishThrottle])
def pvp_team_publish(request, team_id):
    try:
        team = pvp_teams.get_owned_team(request.user, team_id)
    except PvpTeam.DoesNotExist:
        return Response({"error": "Team not found"}, status=status.HTTP_404_NOT_FOUND)
    caption = request.data.get("caption", "")
    strategy = request.data.get("strategy", "")
    if not isinstance(caption, str) or not isinstance(strategy, str):
        return Response({"error": "The caption and strategy must be text."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        # A null is the same as leaving the key out: a post dialog that has
        # nothing to say about it.
        flags = show_flags({key: value for key, value in request.data.items() if value is not None})
    except BadShowFlag as bad:
        return Response({"error": str(bad)}, status=status.HTTP_400_BAD_REQUEST)
    show_parents = request.data.get("show_parents")
    if show_parents is not None and not isinstance(show_parents, bool):
        return Response({"error": "Parents can be shown or hidden."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        post, created = gallery.publish_team(
            request.user,
            team,
            caption=caption,
            strategy=strategy,
            confirm_public_identity=request.data.get("confirm_public_identity"),
            show_parents=show_parents is True,
            **flags,
        )
    except gallery.GalleryRefused as refusal:
        return refused(refusal)
    return Response(
        post_payload(post, request.user),
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
@throttle_classes([GalleryReadThrottle])
def pvp_gallery_feed(request, kind, event_id):
    """One event's posts, ranked, the top `limit` of them.

    The whole event is ranked and then cut, because Hot depends on every
    post's age and points together; one event's gallery is small enough
    (gallery_ranking.py, "Scale"). The filters then work on that one list, in
    Python: which posts match, and the choices each filter has left to offer
    (gallery_filters.py). A filter adds no query.
    """
    try:
        event = pvp_teams.resolve_event(kind, event_id)
    except pvp_teams.TeamRefused:
        return Response({"error": "Event not found"}, status=status.HTTP_404_NOT_FOUND)
    sort = request.query_params.get("sort", gallery_ranking.SORT_HOT)
    if sort not in gallery_ranking.SORTS:
        sort = gallery_ranking.SORT_HOT
    limit = _int_param(request, "limit", GALLERY_PAGE_SIZE)
    limit = min(max(limit, 1), GALLERY_LIMIT_MAX) if limit is not None else GALLERY_PAGE_SIZE
    # An unreadable value is no filter at all; a readable one nobody used is an
    # empty feed, which the client words as such.
    filters = gallery_filters.TeamFilters(
        uma=_int_param(request, "uma", None),
        card=_int_param(request, "card", None),
        styles=gallery_filters.parse_styles(request.query_params.get("styles")),
        supporters=request.query_params.get("supporters") or None,
        won=request.query_params.get("won") == "1",
    )

    # Teams only: community guides on the same event have their own list.
    posts = gallery.visible_teams().filter(**event).select_related(
        "author", f"author__{public_identity.SHOWN_TIER_JOIN}"
    )
    ranked = gallery_ranking.ranked(posts, sort)
    ranked, choices = gallery_filters.apply(ranked, filters, known_ids(ranked))
    return Response({
        "count": len(ranked),
        "sort": sort,
        "limit": limit,
        "has_more": len(ranked) > limit,
        "results": serialize_posts(ranked[:limit], request.user),
        **choices,
    })


def _int_param(request, name, default):
    """A whole-number query parameter, `default` when it is missing, and None
    when it is there but not a number."""
    raw = request.query_params.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return None
