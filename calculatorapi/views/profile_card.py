"""
GET /profile-cards/post/<public_id>    the card of whoever posted this team.
GET /profile-cards/comment/<id>        the card of whoever wrote this comment.

Clicking a name on a post or comment opens this. AllowAny, like the post page
it sits on.

NO ADDRESS FOR A PERSON
-----------------------
A card is reached through something the person posted, never an id of theirs:
an account has no public id on purpose, and a /u/<name> page would give every
player a permanent public address. So a card can't be linked to or bookmarked,
and these routes reach only what the post and comment threads already show.

WHAT IT HOLDS, AND WHY NOTHING ELSE
-----------------------------------
    favorites  every favorite uma their tier covers (public_identity)
    posts      their visible gallery posts, teams and Community plans, newest
               POSTS_SHOWN; a team says its event, a plan its totals
    channel    a content creator's YouTube or Twitch channel, or null: the one
               thing here that can say who somebody is (public_identity.channel_for)
    plans      always [] since 2026-12-01 (the old share links are listed nowhere)

The name, picture and tier aren't here: the card opens from a post or comment
that already shows them, so the client has them. A plan's name and id never
leave (the same rule as views/plan_public.py). "label", never "name": every
gallery test forbids a "name" key, so a team's private name can't slip through.

A hidden post, a blocked author, a deleted or hidden comment and an unknown id
all answer one 404 body. So does a Community plans or community guide post, or
a comment on one, for a viewer gallery_access.can_open refuses, and their card
lists no posts of that kind: nothing links to a page they can't open (early
access first, Design 8 of notes/pull-plan-database-plan.md).
"""

from rest_framework import permissions
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from calculatorapi import gallery, gallery_access, gallery_ranking, plan_gallery, public_identity
from calculatorapi.models import GalleryComment, GalleryPost, GalleryPostKind
from calculatorapi.views.gallery import vote_fields

POSTS_SHOWN = 10

_NOT_FOUND = {"error": "This card isn't available."}


class ProfileCardThrottle(UserRateThrottle):
    """A person opens a handful. Stops a script walking the comment ids."""

    scope = "profile_card"


def _post_row(post, known):
    """One post on the card: what it is, and a team's or guide's event or a
    plan's totals."""
    row = {
        "public_id": post.public_id,
        "kind": post.kind,
        "caption": post.caption,
        "score": vote_fields(post.ups, post.downs, None, None)["score"],
    }
    if post.is_plan:
        rows = plan_gallery.rows_for_display(post.plan_snapshot, known)
        row_count, pulls, steps, scouts = plan_gallery.summary(rows, known)
        # "totals", not "plan": the card's tests forbid a "plan" key, which is
        # what a plan's id is called everywhere else.
        row["totals"] = {"row_count": row_count, "pull_count": pulls, "step_count": steps, "scout_count": scouts}
    else:
        row["event"] = {
            "kind": post.event_kind,
            "id": post.champions_meeting_id or post.league_of_heroes_id,
            "label": post.event.name,
        }
    return row


def _posts(user, viewer):
    visible = gallery.visible_posts().filter(author=user)
    if not (viewer.is_authenticated and viewer.pk == user.pk):
        # Only the kinds this reader may open: nothing links to a page they can't.
        hidden = [kind for kind in GalleryPostKind.values if not gallery_access.can_list(kind, viewer)]
        visible = visible.exclude(kind__in=hidden)
    posts = list(
        gallery_ranking.with_points(visible)
        .select_related("champions_meeting", "league_of_heroes")
        .order_by("-published_at", "-id")[:POSTS_SHOWN]
    )
    known = plan_gallery.known_banners([post.plan_snapshot for post in posts if post.is_plan])
    return [_post_row(post, known) for post in posts]


def _card(user, viewer):
    return Response({
        "favorites": public_identity.favorite_umas(user),
        "posts": _posts(user, viewer),
        "channel": public_identity.channel_for(user),
        # Always empty since 2026-12-01: the old share links are listed
        # nowhere, and a plan in the Library is already in `posts`
        # (notes/pull-plan-database-plan-3.md; the owner retired the
        # "shared plans on my card" switch). Kept as a key until the web that
        # reads it is gone, then dropped with the column.
        "plans": [],
    })


def _comment_author(comment_id, viewer):
    """Who wrote this comment, or None if this reader couldn't see it."""
    comment = (
        GalleryComment.objects.select_related("author", "guide", "post")
        .filter(pk=comment_id, is_deleted=False, is_hidden=False)
        .first()
    )
    if comment is None or comment.author is None or comment.author.publishing_blocked:
        return None
    # readable, not visible: a reader on a link-only plan can open its
    # commenters' cards, since they hold the post already.
    if comment.post_id and not gallery.readable_posts().filter(pk=comment.post_id).exists():
        return None
    if comment.post_id and not gallery_access.can_open(comment.post, viewer):
        return None
    if comment.guide_id and not comment.guide.is_out_of_draft:
        return None
    return comment.author


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
@throttle_classes([ProfileCardThrottle])
def profile_card_for_post(request, public_id):
    try:
        post = gallery.get_post(public_id)
    except GalleryPost.DoesNotExist:
        return Response(_NOT_FOUND, status=404)
    if not gallery_access.can_open(post, request.user):
        return Response(_NOT_FOUND, status=404)
    return _card(post.author, request.user)


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
@throttle_classes([ProfileCardThrottle])
def profile_card_for_comment(request, comment_id):
    author = _comment_author(comment_id, request.user)
    return Response(_NOT_FOUND, status=404) if author is None else _card(author, request.user)
