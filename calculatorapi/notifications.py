"""
The bell's write side: who is told about a new comment
(notes/comment-notifications-plan.md, Design 1).

    a comment on a post         -> the post's author ("post")
    a reply in a thread         -> the top comment's author ("reply")
    a reply to a reply          -> the reply's author too, the one answered ("reply")
    a comment on a site guide   -> every guide editor ("guide")
    your own comment            -> nobody: never yourself
    an edit, a vote, a report   -> nobody

One row per person per comment, and "reply" wins: a post author who is also
the one answered gets a single "replied to you", and so does an editor answered
on a guide.

ONLY MODELS ARE IMPORTED HERE, on purpose. gallery.add_comment calls this,
and gallery.py cannot import the gates (gallery_access, guide_access: their
modules import gallery.py back). So the READ side, which needs the gates,
lives in views/notifications.py.
"""

from django.utils import timezone

from calculatorapi.models import CustomUser, Notification, NotificationReason

# Every kind the bell knows, by the key the Account page's switches and
# CustomUser.notifications_off use. The first seven shipped together
# (notes/comment-notifications-plan.md); "new_video" came later
# (notes/latest-video-plan.md) and is last so the Account page lists its
# switch last. A new kind starts ON for everyone: the list stores what is OFF.
# Order is the Account page's.
COMMENTS = "comments"
KINDS = (
    COMMENTS,
    "changelog",
    "banner_confirmed",
    "banner_started",
    "banner_ending",
    "pvp_registration",
    "pvp_guide",
    "new_video",
)

# Each person keeps their newest this many. Trimmed on every write, so no
# scheduled job is needed: App Platform has no cron, and at about ten
# comments a day this is months of history.
KEEP_PER_PERSON = 50


def recipients_for(comment, answered_id=None):
    """{user id: reason} for a new comment. `answered_id` is the author of the
    comment it directly replied to, before add_comment re-attached a reply to
    a reply to its top comment (the stored parent no longer says who)."""
    told = {}
    if comment.post_id is not None:
        told[comment.post.author_id] = NotificationReason.POST
    if comment.guide_id is not None:
        # The site's own guides only: a community guide is a post, and its
        # author hears through "post" above. Editors are pvp_guide_editing.can_edit's
        # active staff, queried here because this module imports models only.
        for user_id in _guide_editor_ids():
            told[user_id] = NotificationReason.GUIDE
    if comment.parent_id is not None:
        told[comment.parent.author_id] = NotificationReason.REPLY
    if answered_id is not None:
        told[answered_id] = NotificationReason.REPLY
    # A "[deleted]" comment's author is None; the commenter never hears
    # about their own words.
    told.pop(None, None)
    told.pop(comment.author_id, None)
    if told:
        # Nobody who switched comments off. The JSON list can't be filtered
        # the same way on SQLite and PostgreSQL, so it's read for these few
        # (three, plus the editors on a guide) and checked here.
        off = {
            user_id
            for user_id, kinds in CustomUser.objects.filter(pk__in=told).values_list("pk", "notifications_off")
            if COMMENTS in (kinds or [])
        }
        told = {user_id: reason for user_id, reason in told.items() if user_id not in off}
    return told


def _guide_editor_ids():
    """Who edits the site's guides: the same rule as pvp_guide_editing.can_edit
    (an active staff account), a handful of people."""
    return list(CustomUser.objects.filter(is_staff=True, is_active=True).values_list("pk", flat=True))


def notify_comment(comment, answered_id=None):
    """Write the rows for a new comment and trim each recipient's list. Call
    it in the same transaction as the comment's own write."""
    told = recipients_for(comment, answered_id)
    if not told:
        return
    Notification.objects.bulk_create(
        [
            Notification(recipient_id=user_id, comment=comment, reason=reason, created_at=comment.created_at)
            for user_id, reason in told.items()
        ],
        ignore_conflicts=True,
    )
    for user_id in told:
        stale = list(
            Notification.objects.filter(recipient_id=user_id)
            .order_by("-created_at", "-id")
            .values_list("pk", flat=True)[KEEP_PER_PERSON:]
        )
        if stale:
            Notification.objects.filter(pk__in=stale).delete()


def unread_count(user):
    """How many comment rows `user` has not seen (site news joins in the
    plan's PR 2). The poll, and GET /account's `unread_notifications`: one
    indexed COUNT. It counts rows whose comment
    has since been hidden too; the list drops those, and opening the bell
    marks them read, so the badge settles on the next poll."""
    if COMMENTS in (user.notifications_off or []):
        return 0
    return Notification.objects.filter(recipient=user, read_at__isnull=True).count()


def mark_read(user):
    """Opening the bell: every comment row read, and the seen time moved to
    now so the site news before it reads as seen too."""
    now = timezone.now()
    Notification.objects.filter(recipient=user, read_at__isnull=True).update(read_at=now)
    CustomUser.objects.filter(pk=user.pk).update(notifications_seen_at=now)
