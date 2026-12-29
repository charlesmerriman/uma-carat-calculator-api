from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from .game_stats import GameStats


class CustomUser(GameStats, AbstractUser):
    # ACCOUNT PREFERENCE -- the name a person chooses to go by. Set through
    # PATCH /account (views/account.py). Public in exactly two places: beside
    # the gallery posts and comments they make (public_identity.py), and in the
    # home page's supporter list while their Patreon is linked and
    # `show_name_on_supporters` is on (views/patreon_supporters.py). Not
    # provider data: it does not touch the OAuth scopes or oauth.Identity.
    #
    # The picture is NOT here. Supporters pick "oshis" (models/user_oshi.py)
    # and the first one is their picture; free accounts have none.
    #
    # display_name sits BESIDE the generated `user_xxxxxx` handle, never in
    # place of it. The handle is the row's identity in the admin and in every
    # __str__, and nothing can change it; the name is what the person wants to
    # be called. UNIQUE, case-insensitively, among non-blank names (the
    # constraint in Meta): display names will be visible to other users through
    # future features (decided 2026-09-13), so nobody may take a name someone
    # else already goes by. It IS personal data in a way the handle is not, so
    # purge_user_pii blanks it. The serializer also refuses a name that matches
    # any account's HANDLE, so a chosen "user_b7e2d0" cannot impersonate one.
    display_name = models.CharField(
        max_length=32,
        blank=True,
        default="",
        help_text=(
            "A name the person chose for themselves. Blank means they use the "
            "handle. Unique among non-blank names, ignoring case."
        ),
    )
    # GALLERY (models/gallery.py). The person's own switch: off hides their
    # supporter look AND tier name beside everything they post or comment.
    # Their pledge is unaffected; only what others see changes.
    show_supporter_badge = models.BooleanField(
        default=True,
        help_text="The person's choice to show their supporter tier on gallery posts and comments.",
    )
    # SUPPORTER LIST (views/patreon_supporters.py). The person's switch for
    # being thanked by their display name on the home page while their Patreon
    # is linked. ON by default (the team, 2026-12-11): choosing a display name is
    # choosing to be seen by it, and the list names nobody without one. The
    # Patreon-side name is never shown (notes/supporter-names-plan.md), so this
    # switch and a non-blank name are the whole of the consent.
    show_name_on_supporters = models.BooleanField(
        default=True,
        help_text="The person's choice to be named by their display name in the supporter list.",
    )
    # The person's switch for listing their shared plans on their profile card
    # (views/profile_card.py). Off until they turn it on: sharing a plan said
    # "anyone with the link", and a list that anyone can open says more.
    show_shared_plans_on_card = models.BooleanField(
        default=False,
        help_text="The person's choice to list their shared plans on their profile card.",
    )
    # The bell (notes/comment-notifications-plan.md). The kinds this person
    # switched OFF, by key (notifications.KINDS): empty means every kind is
    # on, so a kind added later starts on for everyone with no migration.
    # Written only through PATCH /account, which accepts known keys only.
    notifications_off = models.JSONField(default=list, blank=True)
    # When they last opened the bell. Site news newer than this is unread;
    # blank means "since the account was made" (date_joined), so a new
    # account starts with nothing unread.
    notifications_seen_at = models.DateTimeField(null=True, blank=True)
    # Admin only, never settable through PATCH /account. Blocks posting,
    # commenting, voting and reporting, and hides everything they posted
    # through the gallery's read filter WITHOUT deleting it, so unblocking
    # restores it. Their votes stop counting. Applies to every gallery.
    publishing_blocked = models.BooleanField(
        default=False,
        help_text=(
            "Stops this account posting, commenting, voting or reporting in the "
            "gallery, and hides what it already posted until unblocked."
        ),
    )
    # Admin only, never settable through PATCH /account (the serializer's
    # field list is the whitelist). The owner's grant: it opens the features
    # that are still in early access to this account the way a live pledge or
    # staff does, through the ONE function every route reads,
    # benefits.early_access_for, so the three ways in can never disagree.
    #
    # It replaces the old habit of ticking is_staff for a tester or a friend.
    # Staff-ness is far more than "let them try the PvP page": it opens the
    # admin login, bypasses every supporter ladder and drops the account from
    # analytics. This opens early access and NOTHING else a supporter gets: no
    # extra favourite slots, no badge, no gallery look (owner,
    # 2026-10-15). A plain switch with no end date: the admin history records
    # who granted it and when, and revoking it is unticking it.
    early_access = models.BooleanField(
        default=False,
        help_text=(
            "Opens features still in early access to this account, as a live "
            "pledge or staff would. Nothing else a supporter gets."
        ),
    )
    # Admin only, never settable through PATCH /account. Staff mark somebody who
    # makes videos or streams about the game as a content creator
    # (notes/content-creators-plan.md). It gives the paid features with no
    # pledge, through benefits.is_complimentary, and a "Content Creator" label
    # beside their name (public_identity's `creator`). It gives no tier, no
    # tier look and no row on the supporter list: those say somebody pays.
    #
    # It breaks no "entitlement is derived, never stored" rule. A pledge is
    # Patreon's fact, so a copy here could go stale. That this person was
    # accepted as a creator is the site's own fact, and this is its only home.
    #
    # db_default as well as default: for a few minutes of every deploy the code
    # from before this column still creates accounts, and its INSERT leaves the
    # column out.
    content_creator = models.BooleanField(
        default=False,
        db_default=False,
        help_text=(
            "Marks a content creator: a label beside their name, no ads and "
            "every supporter feature, with no pledge needed."
        ),
    )
    # The one thing on an account that can say who somebody is, typed by them on
    # the Account page and never read from a provider. Only a YouTube or Twitch
    # channel, in one of the three shapes channel_links.clean() builds, never the
    # text as pasted. Public on the profile card alone, through
    # public_identity.channel_for.
    #
    # It exists only while content_creator is on: save() below clears it with the
    # switch, and the check constraint refuses a row that has one without the
    # other, whoever writes it.
    channel_url = models.CharField(
        "channel",
        max_length=100,
        blank=True,
        default="",
        db_default="",
        help_text="Their YouTube or Twitch channel. Shown on their profile card. Removed with the switch above.",
    )
    # The 25 stat fields (ranks, income toggles, balances) come from GameStats.
    # They are THIS ACCOUNT'S numbers. A plan can read an IncomeProfile's set
    # instead (models/income_profile.py); plans.stats_target() decides which.

    # No Meta needed: AbstractUser already sets verbose_name "user" / "users".

    class Meta(AbstractUser.Meta):
        constraints = [
            # Two people may not go by the same name, whatever the case. Partial
            # over non-blank names because "" is the default and most rows hold
            # it. Lower() rather than a collation so SQLite (dev) and PostgreSQL
            # (prod) agree. The serializer checks first for a friendly 400; this
            # is the backstop against a race.
            models.UniqueConstraint(
                Lower("display_name"),
                name="unique_display_name_ci",
                condition=~Q(display_name=""),
            ),
            models.CheckConstraint(
                condition=Q(content_creator=True) | Q(channel_url=""),
                name="channel_only_for_creators",
            ),
        ]

    def save(self, *args, **kwargs):
        """Taking the creator switch off deletes the channel link, whichever
        way it is saved. Here and not in the admin's form, because Admin mode
        puts back every field its editor didn't touch after the form has run
        (site_admin/engine.py)."""
        if not self.content_creator:
            self.channel_url = ""
            # Whatever this copy of the row held: a link saved after it was
            # loaded has to go too, or the constraint refuses the removal.
            if "content_creator" in (kwargs.get("update_fields") or ()):
                kwargs["update_fields"] = {*kwargs["update_fields"], "channel_url"}
        super().save(*args, **kwargs)

    def __str__(self):
        return self.username
