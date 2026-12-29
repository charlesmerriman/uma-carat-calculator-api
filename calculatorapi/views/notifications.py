"""
The bell (notes/comment-notifications-plan.md): the signed-in reader's list of
comments on their posts and replies to them, merged with the site's news
(site_news.py: the changelog, banners confirmed and live, a planned banner
ending, CM / LoH registration, a new official guide). Every item says its
`kind`, one of notifications.KINDS, and the reader's switches
(CustomUser.notifications_off) leave out the kinds they turned off.

    GET  /notifications          {unread, items: [...]}, newest first
    GET  /notifications/count    {unread}: the poll, every 5 minutes while a tab is visible
    POST /notifications/read     marks every row read (opening the bell)

The write side is notifications.py, called from gallery.add_comment. This is
the read side, which needs the gates gallery.py cannot import.

Comment rows are read by their own `read_at`; news, which has no row, is
read when it is older than the reader's `notifications_seen_at` (blank:
since the account was made, so a new account starts with nothing unread).

A row shows only what the comment's thread would show the same reader
(Design 2 and 6 of the plan): the comment visible (not hidden, not deleted,
its author not blocked), its post visible, and the post or official guide one
the reader may still open. Who commented comes from public_identity, the one
public block, read now and never copied.
"""

from django.db.models import Q
from rest_framework import permissions
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from calculatorapi import gallery, gallery_access, guide_access, notifications, public_identity, site_news
from calculatorapi.models import GalleryPostVisibility, Notification

# How many rows the bell's panel lists. The table keeps up to
# notifications.KEEP_PER_PERSON; the panel shows the newest of them.
LIST_LIMIT = 30
# A preview of the comment, not the comment: the row links to the thread.
SNIPPET_LENGTH = 140


def _candidates(user):
    """The reader's rows whose comment and post anyone could still see, with
    everything the list draws in a fixed number of queries. The access gates
    are asked per row afterwards (_may_open)."""
    return (
        Notification.objects.filter(
            recipient=user,
            comment__is_hidden=False,
            comment__is_deleted=False,
            comment__author__isnull=False,
            comment__author__publishing_blocked=False,
        )
        # A comment on a guide has no post; one on a post needs it readable
        # (gallery.readable_posts' three conditions). Readable, not listed: a
        # reply on a link-only plan reaches the people who commented there.
        .filter(
            Q(comment__post__isnull=True)
            | (
                Q(comment__post__is_hidden=False, comment__post__author__publishing_blocked=False)
                & ~Q(comment__post__visibility=GalleryPostVisibility.PRIVATE)
            )
        )
        .select_related(
            "comment__author",
            "comment__post__champions_meeting",
            "comment__post__league_of_heroes",
            "comment__guide__champions_meeting",
            "comment__guide__league_of_heroes",
        )
        .order_by("-created_at", "-id")
    )


def _may_open(user, comment):
    """Whether the reader may still reach the comment's thread: a lapsed
    supporter loses a row on someone else's plan post, never one on their own
    (gallery_access.can_open lets an author through)."""
    if comment.post_id is not None:
        return gallery_access.can_open(comment.post, user)
    return guide_access.can_read(user, comment.guide)


def _where(user, comment):
    """What the comment is on, for the row's sentence: the client words it.

    kind: "team", "plan" or "guide" for a post, "official_guide" for the
    site's own guide; own: whether the post is the reader's; event: the CM or
    LoH name (None for a plan); section: an official guide's running style,
    "" for the whole guide.
    """
    if comment.post_id is not None:
        post = comment.post
        kind = "plan" if post.is_plan else "guide" if post.is_guide else "team"
        event = post.event
        return {
            "kind": kind,
            "own": post.author_id == user.pk,
            "event": str(event) if event is not None else None,
            "section": "",
        }
    guide = comment.guide
    return {
        "kind": "official_guide",
        "own": False,
        "event": str(guide.champions_meeting or guide.league_of_heroes),
        "section": comment.section,
    }


def _link(comment):
    """Where the row goes in the app: the post opened in its gallery, or the
    guide at the comment's section, and there the comment itself.

    `comment` is the row's own comment, so a reply names the reply and not the
    comment above it. The id is one the thread's own route already sends, and
    the page ignores one it can't find, so an older page still opens the post.
    Only the bell adds it: the share redirect, the moderation cards and the bot
    mean the whole thread. Both paths always carry a query string, hence the
    "&"; a plan's is the address any version of the website opens, since a
    tab from before a release still reads this list."""
    path = gallery.app_path_for_any_build(comment.post) if comment.post_id is not None else comment.link_path()
    return f"{path}&comment={comment.pk}"


def _snippet(body):
    return body if len(body) <= SNIPPET_LENGTH else body[:SNIPPET_LENGTH].rstrip() + "…"


def _comment_items(user):
    """The comment rows the reader may see, newest first, as list items."""
    if notifications.COMMENTS in (user.notifications_off or []):
        return []
    rows = [row for row in _candidates(user)[: notifications.KEEP_PER_PERSON] if _may_open(user, row.comment)]
    rows = rows[:LIST_LIMIT]
    blocks = public_identity.poster_blocks([row.comment.author for row in rows])
    return [
        {
            "id": f"comment-{row.pk}",
            "kind": notifications.COMMENTS,
            "reason": row.reason,
            "created_at": row.created_at,
            "read": row.read_at is not None,
            "who": blocks[row.comment.author_id],
            "snippet": _snippet(row.comment.body),
            "where": _where(user, row.comment),
            "link": _link(row.comment),
        }
        for row in rows
    ]


def _seen_at(user):
    return user.notifications_seen_at or user.date_joined


def _news(user):
    """The site's news and the reader's planned banners ending soon, minus
    the kinds they switched off."""
    off = set(user.notifications_off or [])
    news = [item for item in site_news.recent() if item["kind"] not in off]
    if site_news.BANNER_ENDING not in off:
        news += site_news.ending_soon(user)
    return news


def unread_total(user):
    """The badge: unread comment rows plus news newer than the seen time.
    The poll and GET /account's `unread_notifications`."""
    seen = _seen_at(user)
    return notifications.unread_count(user) + sum(1 for item in _news(user) if item["created_at"] > seen)


def _absolute(request, url):
    return request.build_absolute_uri(url) if url else url


def _news_item(request, item, seen):
    out = {
        **{key: value for key, value in item.items() if key != "key"},
        "id": item["key"],
        "read": item["created_at"] <= seen,
    }
    if "banner" in item:
        # Stored as the storage's URL, which is relative on a local disk;
        # absolute like every other picture the API sends.
        out["banner"] = {**item["banner"], "image": _absolute(request, item["banner"]["image"])}
    return out


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def notification_list(request):
    """The newest LIST_LIMIT items of every kind the reader has on, and the
    unread count."""
    user = request.user
    seen = _seen_at(user)
    items = _comment_items(user) + [_news_item(request, item, seen) for item in _news(user)]
    items.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
    return Response({"unread": unread_total(user), "items": items[:LIST_LIMIT]})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def notification_count(request):
    """The poll: an indexed COUNT, the cached news, and one plan lookup."""
    return Response({"unread": unread_total(request.user)})


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
def notification_read(request):
    """Opening the bell marks everything read (owner, 2026-11-30)."""
    notifications.mark_read(request.user)
    return Response({"unread": 0})
