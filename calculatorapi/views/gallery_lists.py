"""
The account page's Saved and Upvoted lists (notes/saved-posts-plan.md).

GET    /gallery/saved                     the caller's saved posts     (signed in)
GET    /gallery/upvoted                   the posts the caller upvoted (signed in)

Both come a page at a time. The feeds (views/gallery.py) don't: they are ranked
again on every request, and these stay in the order things were saved. Saving,
voting and the wire format are views/gallery.py's.
"""

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response

from calculatorapi import benefits, gallery, gallery_access, gallery_ranking
from calculatorapi.models import GalleryPost
from calculatorapi.views.gallery import GalleryReadThrottle, serialize_posts

PAGE_SIZE = 20
PAGE_LONGEST = 50


def _openable(marks, wanted, viewer):
    """The first `wanted` of `marks` whose post `viewer` may open, as (post,
    when). Read a batch at a time: nearly every saved post is still there, so
    one batch is nearly always enough."""
    found = []
    for start in range(0, len(marks), wanted):
        batch = dict(marks[start:start + wanted])
        for post in gallery.readable_in_order(list(batch)):
            if gallery_access.can_open(post, viewer):
                found.append((post, batch[post.pk]))
        if len(found) >= wanted:
            break
    return found[:wanted]


def _own_list(request, marks):
    """A page of one of the caller's lists, as {results, has_more, next}: the
    posts they may open, `limit` of them, as rows of the account page. Nothing
    says how many were left out: that would tell the reader a private post
    still exists.

    `next` is when the last row on the page was saved, and `before` asks for
    what comes after it. A time and not a page number, because taking a post
    off the list moves every later one up a place, and a page number would
    then skip one. It is the reader's own time, so it tells them nothing, and
    it still works once that last post is off the list. No two are the same: an
    account saves and votes one request at a time.
    """
    try:
        limit = int(request.query_params.get("limit", PAGE_SIZE))
    except ValueError:
        limit = PAGE_SIZE
    # A tab opened before the pages (2026-12-29) asks again from the top with a
    # longer `limit`, up to the most anyone keeps, and never sends `before`.
    longest = benefits.highest_limit(benefits.SAVED_POSTS)
    if "before" in request.query_params:
        before = _instant(request.query_params["before"])
        if before is None:
            return Response({"error": "That page of the list doesn't exist."}, status=status.HTTP_400_BAD_REQUEST)
        marks = [mark for mark in marks if mark[1] < before]
        longest = PAGE_LONGEST
    limit = min(max(limit, 1), longest)
    opened = _openable(marks, limit + 1, request.user)
    shown = [post.pk for post, _when in opened[:limit]]
    has_more = len(opened) > limit
    annotated = gallery_ranking.with_points(GalleryPost.objects.filter(pk__in=shown)).select_related(
        "author", "champions_meeting", "league_of_heroes", "plan_range"
    )
    by_id = {post.pk: post for post in annotated}
    return Response({
        "results": serialize_posts([by_id[pk] for pk in shown if pk in by_id], request.user, own_list=True),
        "has_more": has_more,
        "next": opened[limit - 1][1].isoformat() if has_more else None,
    })


def _instant(text):
    """The moment `next` names, or None for anything else."""
    try:
        moment = parse_datetime(text)
    except ValueError:
        return None
    return moment if moment is not None and timezone.is_aware(moment) else None


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([GalleryReadThrottle])
def gallery_saved(request):
    """GET /gallery/saved?before=T&limit=N: the caller's saved posts, newest
    save first, every kind, link-only plans included."""
    return _own_list(request, gallery.saved_marks(request.user))


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([GalleryReadThrottle])
def gallery_upvoted(request):
    """GET /gallery/upvoted?before=T&limit=N: the posts the caller upvoted,
    newest vote first. Taking one off the list is taking the vote back (DELETE
    /gallery/posts/<id>/vote)."""
    return _own_list(request, gallery.upvoted_marks(request.user))
