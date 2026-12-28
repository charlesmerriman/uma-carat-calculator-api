"""
The bell: telling someone that a person commented on their post or replied to
them (notes/comment-notifications-plan.md).

A ROW POINTS AT THE COMMENT AND COPIES NOTHING
----------------------------------------------
Who commented, their picture and what they said are read off the comment
when the list loads (notifications.visible_for), never stored here. So a
comment a moderator hides, its author deletes, or an account erasure clears
drops out of everyone's list by itself, and the bell never shows anything
that is not already public beside the comment. A copy of the name and text
on this row would be personal data in a second place for erase_users and the
moderation hooks to chase.

A hard-deleted comment takes its rows with it (CASCADE); a "[deleted]"
placeholder or a hidden comment stays a row here and is filtered on read.

Private user data: content_snapshot.PRIVATE_MODELS and
public_payload_cache._IRRELEVANT_MODELS list it. No admin page: staff have no
reason to read who was told what.
"""

from django.db import models
from django.db.models import Q
from django.utils import timezone

from .custom_user import CustomUser
from .gallery import GalleryComment


class NotificationReason(models.TextChoices):
    # Someone commented on (or replied under) a post this person made.
    POST = "post", "Commented on your post"
    # Someone replied to this person's comment, on a post or a guide.
    REPLY = "reply", "Replied to you"
    # Someone commented on one of the site's own guides: every guide editor
    # hears (the team, board 2026-12-04, "a ping for every comment on a PvP guide").
    GUIDE = "guide", "Commented on a guide"


class Notification(models.Model):
    recipient = models.ForeignKey(
        CustomUser, on_delete=models.CASCADE, related_name="notifications"
    )
    comment = models.ForeignKey(
        GalleryComment, on_delete=models.CASCADE, related_name="notifications"
    )
    reason = models.CharField(max_length=10, choices=NotificationReason.choices)
    created_at = models.DateTimeField(default=timezone.now)
    # Null until the bell is opened; opening it marks every row read at once
    # (owner, 2026-11-30).
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        constraints = [
            # One row per person per comment: a post author who is also the
            # one answered gets a single "replied to you".
            models.UniqueConstraint(fields=["recipient", "comment"], name="one_notification_per_comment"),
            models.CheckConstraint(
                condition=Q(reason__in=NotificationReason.values), name="notification_reason_known"
            ),
        ]
        indexes = [
            # The bell's poll: one person's unread count.
            models.Index(fields=["recipient", "read_at"], name="notification_unread"),
        ]

    def __str__(self):
        return f"{self.recipient.username}: {self.reason} {self.comment_id}"
