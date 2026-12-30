"""
The operations on gallery posts. Every gallery view goes through these.

The plans.py / pvp_teams.py split, for the same reasons: the rules (who may
post, what a post must hold, one post per event, who may vote, how a view or
a copy is counted) live here once, so the views, the demo data and the
moderation admin cannot each re-derive them.

What a post is: models/gallery.py. How a gallery is ordered:
gallery_ranking.py. What is shown about a poster: public_identity.py. The
text filters: gallery_moderation.py.
"""

import datetime
import hashlib
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import caches
from django.db import IntegrityError, transaction
from django.db.models import Count, F
from django.utils import timezone

from calculatorapi import (
    benefits,
    discord_messages,
    gallery_moderation,
    gallery_parents,
    gallery_wins,
    moderation_cards,
    notifications,
    post_text,
    visits,
)
from calculatorapi.models import (
    GalleryComment,
    GalleryCommentVote,
    GalleryPost,
    GalleryPostKind,
    GalleryPostVisibility,
    GalleryReport,
    GalleryReportReason,
    GallerySave,
    GalleryVote,
    Notification,
    VoteValue,
    GALLERY_CAPTION_MAX_LENGTH,
    GALLERY_STRATEGY_MAX_LENGTH,
    GALLERY_REPORT_NOTE_MAX_LENGTH,
    PVP_DECK_SIZE,
    PVP_TEAM_SIZE,
    PvpCommunityGuide,
    SupportCard,
    Uma,
)
from calculatorapi.public_ids import generate_public_id
from calculatorapi.site_admin import lab_scripts, trail as site_admin_trail

# How long one viewer's view of one post is remembered, so opening it again
# the same day is not a second view.
VIEW_WINDOW_SECONDS = 24 * 60 * 60

# A post whose score reaches this tells the moderators, once ever (the team,
# 2026-10-26: "notified if post goes below -10"; the owner, 2026-10-30: at -10
# or lower, posts only).
DOWNVOTE_ALERT_SCORE = -10


class GalleryRefused(Exception):
    """An action the gallery's rules refuse. `message` is shown to the person
    as is (written as copy, .claude/rules/copy.md); `status` is the HTTP code
    the view answers with: 400 for something they can fix, 403 for something
    they may not do. `field` names the request field at fault when there is
    one, so a form with two text boxes can mark the right one."""

    def __init__(self, message, status=400, field=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.field = field


# ── Reading ─────────────────────────────────────────────────────────────────


def readable_posts():
    """Posts anyone may READ who holds their address: not hidden, not by a
    blocked account, and not private. Includes link-only plans, so it is for a
    check on one post a reader already has (a comment's post), never a list.

    `publishing_blocked` hides through here rather than by changing the posts,
    which is what lets unblocking restore them.
    """
    return GalleryPost.objects.filter(is_hidden=False, author__publishing_blocked=False).exclude(
        visibility=GalleryPostVisibility.PRIVATE
    )


def visible_posts():
    """Posts any LIST may show: readable, and listed (public).

    THE list filter (models/gallery.py, "THREE LEVELS"). A link-only plan is
    readable by its address and must never turn up in a feed, a profile card
    or a count, so every list starts here; a list that starts anywhere else
    is the leak this column exists to stop.
    """
    return readable_posts().filter(visibility=GalleryPostVisibility.PUBLIC)


def visible_teams():
    """The visible TEAM posts. What every per-event team read starts from (the
    PvP Gallery's feed, Rankings' gallery counts): a community guide posted for
    the same event is a post of that event too, and must not be counted or
    listed as a team (notes/community-guides-plan.md)."""
    return visible_posts().filter(kind=GalleryPostKind.PVP_TEAM)


def get_post(public_id, viewer=None):
    """The post with this public id IF `viewer` may see it, else
    GalleryPost.DoesNotExist. Its author always may, so the account page can
    show a hidden post as "Hidden while we review it", and their own private
    plan. Anyone else gets a private post exactly as an id that was never
    issued, so a probe can't tell it's there. A link-only post is readable:
    holding its address is the point of it."""
    post = GalleryPost.objects.select_related("author").get(public_id=public_id)
    hidden = (
        post.is_hidden
        or post.author.publishing_blocked
        or post.visibility == GalleryPostVisibility.PRIVATE
    )
    if hidden and not (viewer and viewer.is_authenticated and viewer.pk == post.author_id):
        raise GalleryPost.DoesNotExist
    return post


def app_path(post):
    """The site path that opens `post` in the app: a plan's own page, the
    event's Community guides for a guide, the event's Gallery for a team.
    Where /post/<id> sends a person."""
    if post.is_plan:
        return f"/app/plans/{post.public_id}"
    if post.is_guide:
        params = {"event": f"{post.event_kind}-{post.event.pk}", "guides": "community", "guide": post.public_id}
        return f"/app/pvp?{urlencode(params)}"
    params = {"event": f"{post.event_kind}-{post.event.pk}", "view": "gallery", "post": post.public_id}
    return f"/app/pvp?{urlencode(params)}"


def app_path_for_any_build(post):
    """`app_path` as every version of the website can open it.

    A plan has had a page of its own only since 2026-12-29. A website from
    before that answers "Page not found" there, and one can still be running:
    the two repos don't go live in the same second, and a tab opened before a
    release keeps the old site until it reloads. The address the plan had then
    works in both, because the site moves it on to the plan's page. It is what
    the bell's rows link, and what /post/<id> falls back to. Every one of these
    carries a query string, which the bell adds a comment to."""
    if post.is_plan:
        return f"/app/plans?{urlencode({'post': post.public_id})}"
    return app_path(post)


def generate_unique_post_id():
    """A public id no post holds yet. plans.generate_unique_public_id's
    reasoning: the field default cannot see the table, this loop can, and the
    unique constraint is the backstop for a same-instant race."""
    public_id = generate_public_id()
    while GalleryPost.objects.filter(public_id=public_id).exists():
        public_id = generate_public_id()
    return public_id


# ── How much is written in a post ───────────────────────────────────────────


def count_written_words(pieces, rivals, published_at, *, own_id=None):
    """GalleryPost.written_words for a post holding `pieces` (post_text.pieces_of)
    that went up at `published_at`.

    `rivals` are the listed posts it shares a list with: every Library plan, or
    the same event's teams. A note identical to one on a rival that went up
    EARLIER counts for nothing, so a copied plan earns only for what its new
    author wrote, and posting your own plan twice pays once. Private and
    link-only posts are never rivals, or your own draft would cancel the post
    you list. `own_id` keeps a post from being its own rival.

    Reads the text of the long rivals only: a shorter post earns nothing with
    its notes, so nothing is taken from it. Fine for hundreds of long posts; past
    a thousand or so, keep the notes' keys in a table of their own.
    """
    if not any(post_text.piece_key(text) for text in pieces):
        return 0
    older = rivals.filter(written_words__gte=post_text.LONG_POST_WORDS, published_at__lt=published_at)
    if own_id is not None:
        older = older.exclude(pk=own_id)
    known = {
        post_text.piece_key(text)
        for strategy, snapshot in older.values_list("strategy", "plan_snapshot").iterator()
        for text in post_text.pieces_of(strategy, snapshot)
    }
    return post_text.count_words(pieces, known)


# ── Posting a PvP team ──────────────────────────────────────────────────────


def snapshot_from_team(team, *, show_parents=False):
    """The frozen copy a post holds, or GalleryRefused when the team is not
    finished: three umas each with a style, all six card slots filled for
    every uma but a debuffer, and no two outfits of one character (the game's
    CM rule). A debuffer's deck is optional (a tester, 2026-11-28: her deck is
    mostly SR or free cards); what she has is posted.

    `is_debuffer` is in a member ONLY when true. Every reader treats a missing
    key as false, so a post made before the flag reads the same, and an
    unchanged team re-posted compares equal to its old snapshot (publish_team's
    `same_team`) instead of reading "Edited".

    `parents` is in a member only when the player ticked "Show parents" and she
    has any, for the same reason: what a posted parent may hold is
    gallery_parents.py's. Without the tick they are not even read.

    The character rule is also enforced on every team save (pvp_teams.py), so
    a draft cannot hold a team that breaks it; it is checked again here
    because a post must not depend on how the team got into the database.
    """
    rows = team.members.select_related("uma").prefetch_related("cards")
    if show_parents is True:
        rows = rows.select_related("trained_uma").prefetch_related("parents__trained_uma")
    members = list(rows)
    positions = sorted(member.position for member in members)
    if positions != list(range(PVP_TEAM_SIZE)):
        raise GalleryRefused("A team needs three umas before it can be posted.")
    for member in members:
        if member.is_debuffer:
            continue
        slots = sorted(card.slot for card in member.cards.all())
        if slots != list(range(1, PVP_DECK_SIZE + 1)):
            raise GalleryRefused("Fill all six card slots for every uma that isn't a debuffer before posting.")
    characters = [member.uma.character_id for member in members]
    known = [character for character in characters if character is not None]
    if len(set(known)) != len(known):
        raise GalleryRefused("A team can't have two outfits of the same uma.")
    parents = gallery_parents.for_team(members) if show_parents is True else {}
    return [
        {
            "position": member.position,
            "uma": member.uma_id,
            "style": member.style,
            **({"is_debuffer": True} if member.is_debuffer else {}),
            "cards": [
                {"slot": card.slot, "support_card": card.support_card_id}
                for card in sorted(member.cards.all(), key=lambda card: card.slot)
            ],
            **({"parents": parents[member.uma_id]} if member.uma_id in parents else {}),
        }
        for member in sorted(members, key=lambda member: member.position)
    ]


def preview_version_for(snapshot):
    """A short hash of what the preview image draws: each uma and its style,
    in position order. Cards are not in the picture, so a re-post that only
    changes cards keeps the version, and the image URL with it."""
    drawn = "|".join(f"{member['uma']}:{member['style']}" for member in snapshot)
    return hashlib.sha1(drawn.encode("utf-8")).hexdigest()[:12]


def clean_text(text, *, field, label, limit):
    """A post's public text, trimmed and through the filters, or
    GalleryRefused naming `field`. `label` is what the form calls the box."""
    text = (text or "").strip()
    if len(text) > limit:
        raise GalleryRefused(f"Keep the {label} to {limit:,} characters.", field=field)
    try:
        gallery_moderation.check_text(text)
    except gallery_moderation.TextRefused as refusal:
        raise GalleryRefused(str(refusal), field=field) from refusal
    return text


def check_may_publish(user):
    """GalleryRefused unless `user` may post or comment at all."""
    if user.publishing_blocked:
        raise GalleryRefused("Your account can't post in the gallery.", status=403)
    if not user.display_name:
        raise GalleryRefused("Set a display name first.")


def _logged_win(user, team, snapshot, show_win):
    """The Finals win publish_team may show with `snapshot`, or None. Refused
    when the player asked for one (`show_win` True) and there is none to show.
    Locks the logged Finals, so it runs inside the transaction and before the
    post is locked (gallery_wins.py, "LOCKS")."""
    if show_win is False:
        return None
    win = gallery_wins.finals_win(user, team.champions_meeting_id)
    if show_win is True:
        try:
            gallery_wins.check_showable(win, team.champions_meeting_id, snapshot)
        except gallery_wins.WinRefused as refusal:
            raise GalleryRefused(str(refusal)) from refusal
    return win


def _logged_rates(user, team, snapshot, post, show_win_rates):
    """The win rates publish_team shows with `snapshot` (post.run_record), or
    None. Refused when the player asked for them and this team has no logged
    race. `post` is the one being replaced, locked, or None: win rates are
    counted under its lock (gallery_wins.py, "LOCKS")."""
    kept = show_win_rates is None and post is not None and gallery_wins.keeps_rates(post, snapshot)
    if not (show_win_rates or kept):
        return None
    record = gallery_wins.run_record(user, team.champions_meeting_id, snapshot)
    # Kept ones aren't checked: with no race left they go, and the post stands.
    if show_win_rates:
        try:
            gallery_wins.check_rates_showable(record, team.champions_meeting_id)
        except gallery_wins.WinRefused as refusal:
            raise GalleryRefused(str(refusal)) from refusal
    return record


def publish_team(  # pylint: disable=too-many-arguments,too-many-locals
    user, team, *, caption="", strategy="", confirm_public_identity=False, show_win=None, show_win_rates=None,
    show_parents=False,
):
    """Post `team` to its event's gallery, or replace the post already there.

    Returns (post, created). A replacement keeps the post's public id, so its
    link keeps working, and its comments. When the TEAM changed (any uma,
    style or card), the comments read "On an earlier version" from then on
    and the post reads "Edited". The votes stay either way (the team,
    2026-10-26), and the post keeps its place in every sort, which ages it
    from `published_at` (gallery_ranking.py). `confirm_public_identity` must be
    literally True: it is the person's agreement, in the dialog, to show
    their name, picture and tier.

    `show_win` is the dialog's box for a Champions Meeting Finals win
    (gallery_wins.py): True shows it, or refuses the post when there is none
    to show with this team; False takes it off; None (a page that doesn't ask)
    adds nothing, and keeps a win on show only while it still belongs to the
    team posted. `show_win_rates` is the box beside it, and means the same for
    the umas' win rates.

    `show_parents` puts the umas' parents in the snapshot (gallery_parents.py),
    and only a literal True does. Unlike the two above there is no None: a page
    that doesn't ask takes them OFF a post that had them, since they are read
    afresh from the team and an old tab may only ever show less.

    A hidden post stays hidden when replaced: re-posting is not a way out of
    moderation.
    """
    if confirm_public_identity is not True:
        raise GalleryRefused("Tick the box to agree to what will show with your team.")
    check_may_publish(user)
    if team.user_id != user.pk:
        # The view resolves the team through pvp_teams.get_owned_team; this is
        # the backstop for any other caller.
        raise GalleryRefused("That team isn't yours.", status=403)
    caption = clean_text(caption, field="caption", label="caption", limit=GALLERY_CAPTION_MAX_LENGTH)
    strategy = clean_text(strategy, field="strategy", label="strategy", limit=GALLERY_STRATEGY_MAX_LENGTH)
    snapshot = snapshot_from_team(team, show_parents=show_parents)
    event = (
        {"champions_meeting_id": team.champions_meeting_id}
        if team.champions_meeting_id
        else {"league_of_heroes_id": team.league_of_heroes_id}
    )
    now = timezone.now()
    fields = {
        "caption": caption,
        "strategy": strategy,
        "team_snapshot": snapshot,
        "preview_version": preview_version_for(snapshot),
        "source_team": team,
        "content_updated_at": now,
    }
    with transaction.atomic():
        win = _logged_win(user, team, snapshot, show_win)
        # kind: the same person may have guide posts for this event too.
        post = (
            GalleryPost.objects.select_for_update()
            .filter(author=user, kind=GalleryPostKind.PVP_TEAM, **event)
            .first()
        )
        if show_win is not True:
            win = gallery_wins.still_shown(post, win, snapshot) if post is not None else None
        # Not part of `same_team` below: neither is an edit or a bump.
        fields.update(gallery_wins.win_fields(win))
        fields["run_record"] = _logged_rates(user, team, snapshot, post, show_win_rates)
        # Compared with this event's teams only: reusing your own write-up at the
        # next event is fine, since the two never share a list.
        fields["written_words"] = count_written_words(
            post_text.pieces_of(strategy), visible_teams().filter(**event),
            post.published_at if post is not None else now, own_id=post.pk if post is not None else None,
        )
        if post is None:
            post = GalleryPost.objects.create(
                public_id=generate_unique_post_id(),
                author=user,
                kind=GalleryPostKind.PVP_TEAM,
                published_at=now,
                **event,
                **fields,
            )
            return post, True
        # The snapshot is built the same way every time (positions and slots
        # in order), so equal lists are the same team. Showing or hiding the
        # parents doesn't make it another one.
        same_team = gallery_parents.same_team(post.team_snapshot, snapshot)
        if same_team:
            # Still the new source team: a copy of the team saved under
            # another name is the same team to everyone voting on it.
            del fields["content_updated_at"]
        for name, value in fields.items():
            setattr(post, name, value)
        post.save(update_fields=list(fields))
    # A reported post that is re-posted shows its new caption and strategy.
    moderation_cards.refresh(post)
    return post, False


def take_down(post):
    """Remove a post with its votes, comments and reports (all CASCADE)."""
    post.delete()


def posted_team_ids(user):
    """{team id: post public id} for `user`'s teams that are posted, so My
    team can say which team is in the gallery."""
    return dict(
        GalleryPost.objects.filter(author=user, source_team__isnull=False)
        .values_list("source_team_id", "public_id")
    )


def snapshot_for_display(snapshot):
    """A stored snapshot with anything that has left the catalogue dropped.

    An uma or card deleted (or merged away) after posting would otherwise send
    the client an id it cannot draw. Two queries for the whole snapshot, and two
    more when it shows parents, who go through every rule a team save has
    (gallery_parents.for_copy): this is what somebody else is about to save.
    """
    card_ids = {card["support_card"] for member in snapshot for card in member["cards"]}
    umas = Uma.objects.in_bulk({member["uma"] for member in snapshot})
    cards = set(SupportCard.objects.filter(id__in=card_ids).values_list("id", flat=True))
    parents = gallery_parents.for_copy(snapshot, umas)
    return [
        {
            **{key: value for key, value in member.items() if key != "parents"},
            "cards": [card for card in member["cards"] if card["support_card"] in cards],
            **({"parents": parents[member["uma"]]} if member["uma"] in parents else {}),
        }
        for member in snapshot
        if member["uma"] in umas
    ]


# ── Votes ───────────────────────────────────────────────────────────────────


def tally(votes):
    """(ups, downs) of a vote queryset, blocked accounts left out."""
    counts = dict(
        votes.filter(user__publishing_blocked=False).values("value").annotate(n=Count("id")).values_list("value", "n")
    )
    return counts.get(VoteValue.UP, 0), counts.get(VoteValue.DOWN, 0)


def _check_may_vote(user, author_id, own_message):
    if author_id == user.pk:
        raise GalleryRefused(own_message, status=403)
    if user.publishing_blocked:
        raise GalleryRefused("Your account can't vote in the gallery.", status=403)


def vote(user, post, value=VoteValue.UP):
    """Vote `post` up or down as `user`. One vote per person: a second call
    switches it, or changes nothing if it is the same."""
    _check_may_vote(user, post.author_id, "You can't vote on your own team.")
    GalleryVote.objects.update_or_create(post=post, user=user, defaults={"value": value})
    if value == VoteValue.DOWN:
        _alert_if_sunk(post)


def unvote(user, post):
    """Take `user`'s vote off `post`, whichever way it was. Idempotent."""
    GalleryVote.objects.filter(post=post, user=user).delete()


# ── Saving ──────────────────────────────────────────────────────────────────
# Which posts a person keeps to find again (models.GallerySave,
# notes/saved-posts-plan.md). The saver's alone: nothing here is ever read for
# anyone else.

# How far back the Upvoted list looks, for everyone. How many posts an account may
# keep SAVED is benefits.SAVED_POSTS: 200, or 500 with a pledge (the owner,
# 2026-12-28; a flat 200 until then).
UPVOTED_LIST_LENGTH = 200


def save_post(user, post):
    """Keep `post` in `user`'s saved list. Saving twice is not an error; a
    NEW save past their limit is refused."""
    with transaction.atomic():
        # Locks the account row, so two quick saves cannot both pass the cap
        # (publish_plan's idiom).
        type(user).objects.select_for_update().get(pk=user.pk)
        if GallerySave.objects.filter(user=user, post=post).exists():
            return
        limit = benefits.full_at(user, benefits.SAVED_POSTS, GallerySave.objects.filter(user=user).count())
        if limit is not None:
            raise GalleryRefused(f"You can save up to {limit} posts. Remove one to save another.", status=403)
        GallerySave.objects.create(user=user, post=post)


def unsave_post(user, post):
    """Take `post` out of `user`'s saved list. Idempotent."""
    GallerySave.objects.filter(user=user, post=post).delete()


def readable_in_order(post_ids):
    """The readable posts among `post_ids`, in that order. A post that turned
    private, was hidden or whose author is blocked is left out without a
    trace (readable_posts), and comes back once it is readable again.

    Without the posts' contents: these are read to know which may be opened,
    and the caller reads the ones it shows again."""
    posts = readable_posts().filter(id__in=post_ids).defer("plan_snapshot", "guide_snapshot", "strategy")
    by_id = {post.pk: post for post in posts}
    return [by_id[post_id] for post_id in post_ids if post_id in by_id]


def saved_marks(user):
    """[(post id, when)] for every post `user` saved, newest save first: every
    kind, link-only plans included (the owner, 2026-12-15). Which of them may
    still be shown is readable_in_order's and then gallery_access's to say."""
    saves = GallerySave.objects.filter(user=user).order_by("-created_at", "-id")
    return list(saves.values_list("post_id", "created_at"))


def upvoted_marks(user):
    """The same for the posts `user` upvoted, newest vote first. The newest
    UPVOTED_LIST_LENGTH upvotes: a list for finding something again, not an
    archive."""
    votes = GalleryVote.objects.filter(user=user, value=VoteValue.UP).order_by("-created_at", "-id")
    return list(votes.values_list("post_id", "created_at")[:UPVOTED_LIST_LENGTH])


def _alert_if_sunk(post):
    """Tell #calc-mod-queue once a post's score reaches DOWNVOTE_ALERT_SCORE.

    Once per post, ever (discord_messages' never-twice key), so a post that
    climbs back and sinks again doesn't page anyone twice. The message holds
    the link, the event and the split, never the caption or a name: Discord
    keeps what it is sent (moderation_cards.py, "Why so little stays").
    A plan post has no event, so it is named as a pull plan and nothing more.
    """
    ups, downs = tally(post.votes)
    if ups - downs > DOWNVOTE_ALERT_SCORE:
        return
    site = settings.FRONTEND_URL.rstrip("/")
    what = {
        GalleryPostKind.PVP_TEAM: f"A team on {post.event}",
        GalleryPostKind.PLAN: "A pull plan",
        GalleryPostKind.PVP_GUIDE: f"A community guide on {post.event}",
    }[post.kind]
    discord_messages.send(
        f"downvoted:post:{post.pk}",
        settings.DISCORD_MOD_QUEUE_CHANNEL_ID,
        content=(
            f"{what} is down to {ups - downs} ({ups} up, {downs} down): "
            f"[View the post]({site}/post/{post.public_id})"
        ),
    )


def vote_comment(user, comment, value=VoteValue.UP):
    """A thumbs-up or thumbs-down on `comment` as `user`, switching any vote
    they had. Never on your own, never from a blocked account."""
    _check_may_vote(user, comment.author_id, "You can't vote on your own comment.")
    GalleryCommentVote.objects.update_or_create(comment=comment, user=user, defaults={"value": value})


def unvote_comment(user, comment):
    """Take `user`'s vote off `comment`. Idempotent."""
    GalleryCommentVote.objects.filter(comment=comment, user=user).delete()


def comment_votes(comment_ids, viewer=None):
    """({comment id: (ups, downs)}, {comment id: the viewer's VoteValue}) for a
    page of comments, in two queries however long the page. Blocked accounts'
    votes don't count, as on posts."""
    tallies = {}
    rows = (
        GalleryCommentVote.objects.filter(comment_id__in=comment_ids, user__publishing_blocked=False)
        .values("comment_id", "value").annotate(n=Count("id")).values_list("comment_id", "value", "n")
    )
    for comment_id, value, count in rows:
        ups, downs = tallies.get(comment_id, (0, 0))
        tallies[comment_id] = (ups + count, downs) if value == VoteValue.UP else (ups, downs + count)
    mine = {}
    if viewer is not None and viewer.is_authenticated:
        mine = dict(
            GalleryCommentVote.objects.filter(comment_id__in=comment_ids, user=viewer)
            .values_list("comment_id", "value")
        )
    return tallies, mine


# ── Views and copies ────────────────────────────────────────────────────────


def _viewer_key(request, post):
    """Who is viewing, as a cache key that is useless outside this process.

    The account id when signed in. Otherwise a digest of the IP address and
    user agent salted with the secret key and TODAY, the recipe of
    visits._visitor_hash with a day in place of the month: enough to tell
    one visitor from another for a day, and unlinkable across days.
    """
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        who = f"u{user.pk}"
    else:
        ip = visits.client_ip(request)
        agent = request.META.get("HTTP_USER_AGENT", "")
        raw = f"{settings.SECRET_KEY}:{timezone.now().date().isoformat()}:{ip}:{agent}"
        who = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
    return f"gallery-view:{post.pk}:{who}"


def record_view(request, post):
    """Count one view of `post`, at most once per viewer per day. Returns
    whether it counted.

    NOTHING ABOUT THE VIEWER REACHES THE DATABASE. The "already counted" mark
    is a cache key that expires in a day, and only the post's counter is
    written. The cost of that: a restart empties the cache, so somebody who
    opens a post again after a deploy is counted twice that day. A view count
    is approximate social proof; a table of who viewed what would be a privacy
    cost for no real gain.

    Not counted: the author's own views, and user agents that say they are
    bots (visits._BOT_UA), which is what keeps Discord's and X's crawlers of
    the share page from inflating the number.
    """
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and user.pk == post.author_id:
        return False
    if visits._BOT_UA.search(request.META.get("HTTP_USER_AGENT", "")):  # pylint: disable=protected-access
        return False
    # The "gallery" cache, never "default": see its comment in settings.CACHES.
    if not caches["gallery"].add(_viewer_key(request, post), 1, VIEW_WINDOW_SECONDS):
        return False
    GalleryPost.objects.filter(pk=post.pk).update(view_count=F("view_count") + 1)
    return True


def copy_snapshot(request, post):
    """The team a "Copy to my teams" adds, counting the copy unless it is the
    author's own. The client adds the team through its ordinary path
    (POST /pvp-teams, or a guest's device store), so the rules every path into
    a team applies, the card release rule included, apply here too.

    Teams only. The view answers 404 for any other kind first; this is the
    backstop for any other caller, before anything is counted."""
    if not post.is_team:
        raise GalleryRefused("Only a team can be copied to My team.", status=404)
    count_post_copy(request, post)
    return snapshot_for_display(post.team_snapshot)


def count_post_copy(request, post):
    """One more copy of `post` was taken, unless by its own author: the number
    says how many OTHER people took it. An F() update, so two copies at once
    both count. Shared by a team's copy and a plan's (views/plan_gallery.py)."""
    user = getattr(request, "user", None)
    if not (user is not None and user.is_authenticated and user.pk == post.author_id):
        GalleryPost.objects.filter(pk=post.pk).update(copy_count=F("copy_count") + 1)


# ── Comments ────────────────────────────────────────────────────────────────

# The same text from the same person within this window is refused: the cheap
# half of spam is pasting one line under every post.
REPEAT_WINDOW = datetime.timedelta(hours=24)


def _clean_comment(user, body, stored=""):
    """`body` as it will be stored, or GalleryRefused. `stored` is the text an edit
    replaces (benefits.too_long)."""
    body = (body or "").strip()
    if not body:
        raise GalleryRefused("Write something first.")
    limit = benefits.too_long(user, benefits.COMMENT_LENGTH, body, stored)
    if limit is not None:
        raise GalleryRefused(f"Keep comments to {limit:,} characters.")
    try:
        gallery_moderation.check_text(body)
    except gallery_moderation.TextRefused as refusal:
        raise GalleryRefused(str(refusal)) from refusal
    return body


def add_comment(user, post, body, parent_id=None, *, guide=None, section=""):  # pylint: disable=too-many-arguments
    """A new comment on `post`, or on a section of `guide` (pass `post=None`),
    or a reply. Returns the comment.

    One level of replies: a reply to a reply is attached to the top comment it
    sits under, so the thread never nests deeper than the page draws it. A
    reply must be in the same thread (the same post, or the same guide
    section). Commenting needs what posting needs (a display name, not
    blocked): the comment shows the same public block.
    """
    check_may_publish(user)
    body = _clean_comment(user, body)
    siblings = post.comments.all() if post is not None else guide.comments.filter(section=section)
    parent = None
    if parent_id is not None:
        try:
            parent = siblings.get(pk=int(parent_id), is_hidden=False)
        except (TypeError, ValueError, GalleryComment.DoesNotExist) as error:
            raise GalleryRefused("That comment isn't there any more.") from error
        # Who was answered, before a reply to a reply moves up to its top
        # comment: the bell tells them as well as the top comment's author.
        answered_id = parent.author_id
        parent = parent.parent or parent
    else:
        answered_id = None
    since = timezone.now() - REPEAT_WINDOW
    if GalleryComment.objects.filter(author=user, body=body, created_at__gte=since).exists():
        raise GalleryRefused("You've already posted that comment.")
    where = {"post": post} if post is not None else {"guide": guide, "section": section}
    # One transaction, so a comment and the bell's rows about it land together.
    with transaction.atomic():
        comment = GalleryComment.objects.create(author=user, parent=parent, body=body, **where)
        notifications.notify_comment(comment, answered_id)
    return comment


def get_own_comment(user, comment_id):
    """The comment with this id IF `user` wrote it and it is not deleted, else
    GalleryComment.DoesNotExist. Somebody else's comment reads as missing."""
    try:
        return GalleryComment.objects.select_related("post").get(
            pk=int(comment_id), author=user, is_deleted=False
        )
    except (TypeError, ValueError) as error:
        raise GalleryComment.DoesNotExist from error


def edit_comment(comment, body):
    """Replace a comment's text. It runs the same filters as a new one and is
    marked edited, so a reply that answered the old text still makes sense."""
    comment.body = _clean_comment(comment.author, body, comment.body)
    comment.edited_at = timezone.now()
    comment.save(update_fields=["body", "edited_at"])
    return comment


def delete_comment(comment):
    """Remove a comment. One with replies stays as "[deleted]", body and author
    cleared, so the replies under it keep their place."""
    if comment.parent_id is None and comment.replies.exists():
        comment.body = ""
        comment.author = None
        comment.is_deleted = True
        comment.save(update_fields=["body", "author", "is_deleted"])
        # A hard delete strips its card through the post_delete hook; a
        # "[deleted]" placeholder stays a row, so its card is stripped here.
        moderation_cards.mark_deleted("comment", comment.pk)
    else:
        comment.delete()


def thread(post, viewer=None):
    """A post's thread: see _thread."""
    return _thread(post.comments.select_related("author"), viewer)


def guide_thread(guide, section, viewer=None):
    """One section of a guide's comments (blank = the whole guide): see _thread."""
    return _thread(guide.comments.filter(section=section).select_related("author"), viewer)


def _thread(queryset, viewer=None):
    """The comments of one thread a viewer may see: top comments oldest first, each
    with its replies. A list of (comment, state, [(reply, state), ...]).

    state is "visible", "deleted" ("[deleted]"), "removed" ("[removed]", hidden
    by moderation or by its author's block) or "under_review" (the viewer's
    OWN hidden comment, so they know why nobody else sees it). A removed top
    comment with no visible replies is left out: the placeholder only exists
    to keep a conversation's shape. A top comment with a negative score moves
    to the end.
    """
    viewer_id = viewer.pk if viewer is not None and viewer.is_authenticated else None
    comments = list(queryset)

    def state(comment):
        if comment.is_deleted:
            return "deleted"
        hidden = comment.is_hidden or (comment.author and comment.author.publishing_blocked)
        if not hidden:
            return "visible"
        return "under_review" if comment.author_id == viewer_id else "removed"

    replies = {}
    for comment in comments:
        if comment.parent_id:
            replies.setdefault(comment.parent_id, []).append((comment, state(comment)))
    result = []
    for comment in comments:
        if comment.parent_id:
            continue
        under = [(reply, kind) for reply, kind in replies.get(comment.pk, []) if kind != "removed"]
        kind = state(comment)
        if kind in ("removed", "deleted") and not under:
            continue
        result.append((comment, kind, under))
    # A top comment below 0 goes to the end, the others keep their order
    # (owner, 2026-10-30). Sinks, never hidden; replies stay in order.
    tallies, _ = comment_votes([comment.pk for comment, _, _ in result])
    return sorted(result, key=lambda entry: _sinks(tallies.get(entry[0].pk)))


def _sinks(votes):
    """True for a (ups, downs) pair whose score is negative: the sort key above."""
    ups, downs = votes or (0, 0)
    return ups - downs < 0


# ── Reports ─────────────────────────────────────────────────────────────────


def report(user, *, reason, post=None, comment=None, note=""):
    """File a report on a post or a comment. Returns the report.

    Raises GalleryRefused for your own item (400), when blocked (403) and on a
    repeat (409). Then gallery_moderation decides whether the item hides and
    whether a moderator is pinged.
    """
    if user.publishing_blocked:
        raise GalleryRefused("Your account can't report in the gallery.", status=403)
    target = post or comment
    if target.author_id == user.pk:
        raise GalleryRefused("You can't report your own post or comment.")
    if reason not in GalleryReportReason.values:
        raise GalleryRefused("Pick a reason.")
    note = (note or "").strip()[:GALLERY_REPORT_NOTE_MAX_LENGTH]
    try:
        with transaction.atomic():
            filed = GalleryReport.objects.create(
                reporter=user, post=post, comment=comment, reason=reason, note=note
            )
    except IntegrityError as error:
        raise GalleryRefused("You've already reported this.", status=409) from error
    gallery_moderation.after_report(filed)
    return filed


# ── Erasing a person ────────────────────────────────────────────────────────


def erase_users(users):
    """Remove what these accounts put in the gallery. Called by
    DELETE /account (before the account row goes) and purge_user_pii.

      * their posts, with every vote, comment and report on them;
      * their community guides' working copies;
      * their votes, and what they saved;
      * their comments: removed when nobody replied, otherwise "[deleted]"
        with the author and the text cleared, so replies keep their place;
      * their reports stay, with the reporter cleared: the moderation record;
      * what the bell told them (comment-notifications-plan.md);
      * what the admins' change trail says about their account
        (site_admin/trail.py): the rows stay, blanked down to the account id;
      * their name on the Lab scripts they saved (site_admin/lab_scripts.py):
        the scripts stay, with no saver.
    Any moderation card in Discord drops their text and name to match.

    ONE function for both paths, so an account deletion and a purge cannot
    drift into erasing different things. Takes a queryset or list of users.
    """
    ids = [user.pk for user in users]
    site_admin_trail.forget_accounts(ids)
    # The scripts they saved in the Lab stay (the team's tooling); their name comes off.
    lab_scripts.forget_accounts(ids)
    # What the bell told them. The purge keeps the account row, so the
    # CASCADE on the recipient alone would leave these behind. Rows about
    # THEIR comments go with the comments below, or drop out on read once
    # a comment is a "[deleted]" placeholder.
    Notification.objects.filter(recipient_id__in=ids).delete()
    GalleryPost.objects.filter(author_id__in=ids).delete()
    # Their community guides' working copies: private drafts, never shown,
    # but theirs (the purge keeps the account row, so CASCADE would not).
    PvpCommunityGuide.objects.filter(author_id__in=ids).delete()
    GalleryVote.objects.filter(user_id__in=ids).delete()
    # What they saved (the purge keeps the account row, so CASCADE would not).
    GallerySave.objects.filter(user_id__in=ids).delete()
    GalleryCommentVote.objects.filter(user_id__in=ids).delete()
    comments = GalleryComment.objects.filter(author_id__in=ids)
    # Replies first: a reply has no replies of its own, so it always goes.
    comments.filter(parent__isnull=False).delete()
    comments.filter(replies__isnull=True).delete()
    # update() sends no signal, so the "[deleted]" placeholders' cards and the
    # cards showing these people as reporters are fixed by hand. Deleted rows
    # strip their own cards (moderation_cards.connect_signals).
    placeholders = list(comments.values_list("pk", flat=True))
    comments.update(body="", author=None, is_deleted=True, edited_at=None)
    for comment_id in placeholders:
        moderation_cards.mark_deleted("comment", comment_id)
    reported = GalleryReport.objects.filter(reporter_id__in=ids, resolved_at__isnull=True)
    items = {report.post or report.comment for report in reported.select_related("post", "comment__post")}
    GalleryReport.objects.filter(reporter_id__in=ids).update(reporter=None)
    for item in items:
        # Their name comes off the card; the report itself stays open.
        moderation_cards.refresh(item)
