"""
Everything about ONE gallery post, whatever gallery it is in.

GET    /gallery/posts/<public_id>         the post in full            (anyone)
PATCH  /gallery/posts/<public_id>         a plan's level, sticker or yearly spend, or a team's
                                          {"show_win": true|false,
                                           "show_win_rates": true|false} (its author)
DELETE /gallery/posts/<public_id>         take it down                (its author)
PUT    /gallery/posts/<public_id>/vote    vote it {"value": "up"|"down"} (signed in)
DELETE /gallery/posts/<public_id>/vote    take the vote back          (signed in)
POST   /gallery/posts/<public_id>/view    count a view                (anyone)
POST   /gallery/posts/<public_id>/copy    the team, for "Copy to my teams" (anyone)
GET    /gallery/my-posts                  the caller's own posts, hidden too (signed in)
PUT    /gallery/posts/<public_id>/save    keep it in your saved list  (signed in)
DELETE /gallery/posts/<public_id>/save    take it out of the list     (signed in)
GET    /gallery/saved                     the caller's saved posts     (signed in)
GET    /gallery/upvoted                   the posts the caller upvoted (signed in)
GET    /gallery/posts/<public_id>/comments   the thread, oldest first (anyone)
POST   /gallery/posts/<public_id>/comments   comment or reply      (signed in)
PATCH  /gallery/comments/<id>             edit your comment       (its author)
DELETE /gallery/comments/<id>             delete your comment     (its author)
POST   /gallery/reports                   report a post or comment (signed in)

The feed that lists posts is per gallery (views/pvp_gallery.py); these routes
are shared, so a pull plan post (Community plans) is read, voted on, viewed,
commented on, reported and taken down through them exactly as a team is.

THREE KINDS OF POST
-------------------
Every row says which it is (`kind`: "pvp_team", "plan" or "pvp_guide"). What
is common to all (the poster, the counts, the votes, the caption and the long
text) is built once in serialize_posts(); what only one kind has comes from
that kind's function in _KIND_FIELDS: a team's umas, team and event, a plan's
own fields, a community guide's event and guide. A new kind adds a function
there, never a branch in the common part. The copy route below is the team's
"Copy to my teams" and answers 404 for any other kind; a plan is copied
through its own route (views/plan_gallery.py). Every route here asks
gallery_access.can_open first: plans and guides open to supporters first.

WHAT A POST SENDS, AND WHAT IT NEVER DOES
-----------------------------------------
serialize_posts() is the field list: catalogue ids and styles for a team,
the counts people see, and public_identity.poster_block for the author. Never
a username, a user id, the team's name, notes or pin, a tier order, or who
voted, viewed or reported. A test pins the exact keys.

A FINALS WIN, AND WIN RATES
---------------------------
A team row's `win` is null, or {"group": "A" | "B" | null} when its player
chose to show their Champions Meeting Finals win, and `won: true` marks the
uma who won it. `win_rates` is null, or {"races": 20, "umas": [{"uma": 41,
"wins": 12}]} when they chose to show those: one number of races for the team,
and each uma's wins in them. On the row and not on each uma in `umas` or
`team`, so nothing that saves a team has a key to take off. All of it comes
from the post's own columns, never from CM Runs, which are private
(gallery_wins.py).

VOTES ON THE WIRE (the team, 2026-10-26)
-------------------------------------
`score` is ups minus downs, never below 0 for anyone; the ranking uses the
real number. `my_vote` is "up", "down" or "none", null for a guest (who
cannot vote). Staff also get `split`, {"up", "down"}, to spot a pile-on
either way: how many, never who. vote_fields() builds all three.

SAVES ARE THE SAVER'S ALONE (notes/saved-posts-plan.md)
-------------------------------------------------------
`my_save` is true or false for the viewer, null for a guest, and the only
place a save is ever on the wire: no count, no list of savers, for anyone,
staff included. The saved and upvoted lists read gallery.readable_posts()
and then ask gallery_access.can_open per post, like every route to a post.

A hidden post, a post by a blocked account and a post that does not exist all
answer the same 404, except to the post's own author, who sees theirs with
"hidden": true so the account page can say it is under review.
"""

import datetime

from django.core.cache import caches
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from calculatorapi import (
    benefits,
    comment_flair,
    gallery, gallery_access, gallery_parents, gallery_ranking, gallery_wins, guide_access, guide_gallery, plan_gallery,
    public_identity,
)
from calculatorapi.models import (
    GalleryComment, GalleryPost, GalleryPostKind, GallerySave, GalleryVote, PvpGuide, SupportCard, Uma, VoteValue,
)
from calculatorapi.models.pvp_guide import PvpStyle
from calculatorapi.views.pvp_guide import EVENT_FIELD_FOR_KIND

# Kind-neutral: the same routes answer for a team and for a plan.
NOT_FOUND = {"error": "This post isn't available any more."}
# What a team's author may show from their CM Runs (gallery_wins.py), and the
# answer when the value isn't a boolean: a client's mistake, never a player's.
_SHOW_FLAGS = {
    "show_win": "The win can be shown or hidden.",
    "show_win_rates": "Win rates can be shown or hidden.",
}


class BadShowFlag(Exception):
    """A key of _SHOW_FLAGS that was sent and is not true or false."""


def show_flags(data):
    """The _SHOW_FLAGS keys in a request body, as sent, or BadShowFlag."""
    flags = {key: data[key] for key in _SHOW_FLAGS if key in data}
    for key, value in flags.items():
        if not isinstance(value, bool):
            raise BadShowFlag(_SHOW_FLAGS[key])
    return flags


class GalleryThrottle(UserRateThrottle):
    """Every gallery throttle counts in the "gallery" cache, not "default",
    so browsing the gallery cannot push the /calculator-data payload out of
    its 40 slots (settings.CACHES explains)."""

    cache = caches["gallery"]


def read_scope(request):
    """The read budget this request spends: a signed-in reader's own, larger
    one, or a guest's, shared by everyone behind their IP.

    Opening one team is two reads (the post and its comments), so 120/hour
    stopped a signed-in player reading one event's gallery about 60 teams
    in, on every device at once, since UserRateThrottle counts by account
    (2026-11-10). An account is the cheaper thing to rate-limit generously:
    making one costs a Google, Discord or Patreon sign-in."""
    return "gallery_read_account" if request.user.is_authenticated else "gallery_read"


def use_scope(throttle, scope):
    """Point a throttle at another scope for this request. SimpleRateThrottle
    reads its rate from `scope` once, in __init__, so switching the scope
    alone would keep the old rate."""
    throttle.scope = scope
    throttle.rate = throttle.get_rate()
    throttle.num_requests, throttle.duration = throttle.parse_rate(throttle.rate)


class GalleryReadThrottle(GalleryThrottle):
    """Feeds and posts (and comment threads, through GalleryCommentThrottle).
    A page of posts is one ranking query plus a few lookups. The guest rate
    stops a script walking the id space; the account rate is a reader going
    through a whole event's gallery with room to spare."""

    scope = "gallery_read"

    def allow_request(self, request, view):
        use_scope(self, read_scope(request))
        return super().allow_request(request, view)


class GalleryVoteThrottle(GalleryThrottle):
    scope = "gallery_vote"


class GalleryViewThrottle(GalleryThrottle):
    """Checked by hand in the view, not through @throttle_classes: an
    over-limit view is dropped quietly (still 204) rather than answered 429,
    because the client fires it and forgets."""

    scope = "gallery_view"


class GallerySaveThrottle(GalleryThrottle):
    """Saving and un-saving, at the vote's rate: clicking around a feed is
    honest use, a script filling the table is capped (by benefits.SAVED_POSTS too)."""

    scope = "gallery_save"


class GalleryCopyThrottle(GalleryThrottle):
    """The public_plan_copy figure: nobody copies thirty teams in an hour, and
    a script inflating a copy count is capped, not stopped."""

    scope = "gallery_copy"


def refused(refusal):
    """A GalleryRefused as a response: one sentence the client shows, and the
    field at fault when the refusal names one."""
    body = {"error": refusal.message}
    if refusal.field:
        body["field"] = refusal.field
    return Response(body, status=refusal.status)


def known_ids(posts):
    """The uma and card ids in these posts' snapshots that are still in the
    catalogue: two queries for a whole page, for snapshot_for_display's rule."""
    uma_ids, card_ids = set(), set()
    for post in posts:
        for member in post.team_snapshot:
            uma_ids.add(member["uma"])
            uma_ids.update(gallery_parents.uma_ids(member))
            card_ids.update(card["support_card"] for card in member["cards"])
    return (
        set(Uma.objects.filter(id__in=uma_ids).values_list("id", flat=True)),
        set(SupportCard.objects.filter(id__in=card_ids).values_list("id", flat=True)),
    )


def _comment_counts(posts):
    """{post id: comments a reader can see}. Hidden, deleted and blocked
    authors' comments are not counted, matching what the thread shows."""
    return dict(
        GalleryComment.objects.filter(post__in=posts, is_hidden=False, is_deleted=False)
        .exclude(author__publishing_blocked=True)
        .values("post")
        .annotate(count=Count("id"))
        .values_list("post", "count")
    )


_VOTE_NAMES = {VoteValue.UP: "up", VoteValue.DOWN: "down"}
_VOTE_VALUES = {name: value for value, name in _VOTE_NAMES.items()}


def vote_fields(ups, downs, mine, viewer):
    """The score, the viewer's vote and (staff only) the split, for a post or
    a comment. `mine` is the viewer's VoteValue, or None."""
    signed_in = viewer is not None and viewer.is_authenticated
    fields = {
        "score": max(ups - downs, 0),
        "my_vote": _VOTE_NAMES.get(mine, "none") if signed_in else None,
    }
    if signed_in and viewer.is_staff:
        fields["split"] = {"up": ups, "down": downs}
    return fields


def vote_value(request):
    """The PUT body's vote: {"value": "up"} or {"value": "down"}. No body
    means up, so a tab still on the old page keeps working. None for
    anything else."""
    return _VOTE_VALUES.get(request.data.get("value", "up"))


def _win_rates(record, known_umas):
    """A post's run_record on the wire, without an uma who left the catalogue
    (`umas` and `team` drop her too), or null when none are shown."""
    if record is None:
        return None
    return {**record, "umas": [entry for entry in record["umas"] if entry["uma"] in known_umas]}


def _team_fields(post, full, known):
    """A team post's own fields: its umas on a feed row, and the whole team
    and its event once the post is opened. `known["team"]` is known_ids'
    pair, so an uma or card that left the catalogue is dropped
    (snapshot_for_display's rule)."""
    umas, cards = known["team"]
    # The uma who won the Finals says so, when the player shows it, in the row
    # and in the open team; added here and never stored in the snapshot.
    team = [
        {
            **{key: value for key, value in member.items() if key != "parents"},
            "cards": [card for card in member["cards"] if card["support_card"] in cards],
            # Only where the open post shows them: rows below list their own keys.
            **({"parents": parents} if full and (parents := gallery_parents.shown(member, umas)) else {}),
            **({"won": True} if member["uma"] == post.winning_uma_id else {}),
        }
        for member in post.team_snapshot
        if member["uma"] in umas
    ]
    # A debuffer's row says so (the feed draws her "D"); this key and `won` are
    # there only when true, as in the snapshot (gallery.snapshot_from_team).
    fields = {
        "umas": [
            {
                "uma": member["uma"],
                "style": member["style"],
                **({"is_debuffer": True} if member.get("is_debuffer") else {}),
                **({"won": True} if member.get("won") else {}),
            }
            for member in team
        ],
        # The group is null when the player didn't log one.
        "win": {"group": post.winning_group or None} if post.winning_uma_id else None,
        "win_rates": _win_rates(post.run_record, umas),
    }
    if full:
        fields["team"] = team
        fields["event"] = _event_field(post)
    return fields


def _plan_fields(post, full, known):
    """A plan post's own fields. A feed row carries enough to draw the whole
    row: its totals, the banners it leads with, whether it has notes, income,
    balances or purchases, and its filter values. Opened, the post adds
    every row (each with its note, when the author posted notes), the income
    block and the balances (`resources`), each or null, and the purchases, step-up picks and campaign notes, or null
    (plan_gallery.purchases_for_display). A feed row says it has purchases
    from the snapshot alone, so the feed never looks a product up.
    `known["plan"]` is plan_gallery.known_banners' answer, so a banner taken
    out of the catalogue is dropped as a team's uma is. "label", never "name",
    for the range: every gallery test forbids a "name" key."""
    snapshot = post.plan_snapshot or {}
    rows = plan_gallery.rows_for_display(snapshot, known["plan"])
    row_count, pulls, steps, scouts = plan_gallery.summary(rows, known["plan"])
    fields = {
        "plan": {
            "row_count": row_count,
            "pull_count": pulls,
            "step_count": steps,
            "scout_count": scouts,
            "lead": plan_gallery.lead_rows(snapshot, known["plan"]),
            "has_notes": any(row.get("note") for row in rows) or "campaign_notes" in snapshot,
            "has_income": "income" in snapshot,
            "has_purchases": "purchases" in snapshot,
            "has_resources": "resources" in snapshot,
        },
        # Replaces the row's caption: an untitled link-only or private post
        # reads "Pull plan, 12 banners". `untitled` tells the author's own
        # dialog to start the title box empty rather than with those words.
        "caption": plan_gallery.title_of(post, row_count),
        "untitled": not post.caption,
        "visibility": post.visibility,
        # The amount its author typed, in whole US dollars. 0 is an answer; null
        # is "didn't say".
        "yearly_spend": post.plan_yearly_spend,
        "sweat": post.plan_sweat or None,
        # What the post is for (models.PlanSticker), its author's pick.
        "sticker": post.plan_sticker or None,
        "strategies": plan_gallery.strategies_of(post),
        "range": {"id": post.plan_range_id, "label": post.plan_range.name} if post.plan_range_id else None,
    }
    if full:
        fields["rows"] = rows
        fields["income"] = snapshot.get("income")
        # What the author held when they posted it, only if they ticked that box.
        fields["resources"] = snapshot.get("resources")
        fields.update(plan_gallery.purchases_for_display(snapshot, known["purchases"]))
    return fields


def _event_field(post):
    """A team's or guide's event, for an open post and the account page's
    "Your posts", which has no event list. "label", not "name": every gallery
    test forbids a "name" key anywhere, so a team's private name can never
    slip into a payload unnoticed."""
    return {
        "kind": post.event_kind,
        "id": post.champions_meeting_id or post.league_of_heroes_id,
        "label": post.event.name,
    }


def _guide_fields(post, full, known):  # pylint: disable=unused-argument
    """A community guide post's own fields: its event, always, since a guide
    is read on its event's page, and the umas its list row draws (most stars
    first, `known["guide"]` dropping any that left the catalogue). The guide
    itself, drawn for the reader, is the detail route's alone
    (guide_gallery.render_post): a list or "Your posts" never carries it."""
    return {
        "event": _event_field(post),
        "umas": [{"uma": uma} for uma in guide_gallery.lead_umas(post.guide_snapshot, known["guide"])],
    }


# Each kind's own fields, by kind. A kind missing here is a KeyError on the
# first post of it, loudly, rather than a post served without its content.
_KIND_FIELDS = {
    GalleryPostKind.PVP_TEAM: _team_fields,
    GalleryPostKind.PLAN: _plan_fields,
    GalleryPostKind.PVP_GUIDE: _guide_fields,
}


def serialize_posts(posts, viewer, *, full=False):
    """Posts on the wire, in the order given. `posts` must carry
    `ups` and `downs` (gallery_ranking.with_points or ranked). `full` adds the
    long text, the copy count and each kind's full content (a team's team and
    event), for the open post."""
    signed_in = viewer is not None and viewer.is_authenticated
    voted = dict(
        GalleryVote.objects.filter(user=viewer, post__in=posts).values_list("post_id", "value")
    ) if signed_in else {}
    # The viewer's own saves among these posts, one query for the batch.
    saved = set(
        GallerySave.objects.filter(user=viewer, post__in=posts).values_list("post_id", flat=True)
    ) if signed_in else set()
    blocks = public_identity.poster_blocks([post.author for post in posts])
    comments = _comment_counts(posts)
    known = {
        "team": known_ids([post for post in posts if post.is_team]),
        "plan": plan_gallery.known_banners([post.plan_snapshot for post in posts if post.is_plan]),
        # Only an open post lists purchases.
        "purchases": plan_gallery.known_purchases([post.plan_snapshot for post in posts if full and post.is_plan]),
        "guide": guide_gallery.known_umas([post.guide_snapshot for post in posts if post.is_guide]),
    }
    rows = []
    for post in posts:
        votes = vote_fields(post.ups, post.downs, voted.get(post.pk), viewer)
        row = {
            "public_id": post.public_id,
            "kind": post.kind,
            "caption": post.caption,
            "published_at": post.published_at,
            "content_updated_at": post.content_updated_at,
            "is_mine": signed_in and viewer.pk == post.author_id,
            "stats": {
                "views": post.view_count,
                "score": votes["score"],
                **({"split": votes["split"]} if "split" in votes else {}),
                "comments": comments.get(post.pk, 0),
            },
            # null for a guest: "not voted" and "cannot vote" are different
            # things to draw.
            "my_vote": votes["my_vote"],
            # Whether the viewer saved it; null for a guest, like my_vote.
            "my_save": (post.pk in saved) if signed_in else None,
            "poster": blocks[post.author_id],
        }
        if full or post.is_plan:
            # Community plans' list has a Copies column, so a plan's row
            # carries the count; a team's feed has no use for it.
            row["stats"]["copies"] = post.copy_count
        if full:
            # The long text is the open post's alone: a feed of rows each
            # carrying up to 2,000 characters nobody sees there is waste.
            row["strategy"] = post.strategy
            row["hidden"] = post.is_hidden or post.author.publishing_blocked
            if post.is_plan:
                # The author's Edit button. A key of its own, because an API
                # without set_words says `is_mine` too.
                row["can_edit"] = row["is_mine"]
        row.update(_KIND_FIELDS[post.kind](post, full, known))
        rows.append(row)
    return rows


def _post_or_404(public_id, viewer, *, gated=True):
    """The post if `viewer` may reach it, else None. `gated` adds
    gallery_access.can_open: a plan or guide post is early access first on
    every route. Only the detail turns it off, to answer that case with its
    own 403."""
    try:
        post = gallery.get_post(public_id, viewer)
    except GalleryPost.DoesNotExist:
        return None
    return post if not gated or gallery_access.can_open(post, viewer) else None


def post_payload(post, viewer):
    """One post in full, with fresh counts."""
    annotated = gallery_ranking.with_points(GalleryPost.objects.filter(pk=post.pk)).select_related(
        "author", "champions_meeting", "league_of_heroes", "plan_range"
    )
    return serialize_posts(list(annotated), viewer, full=True)[0]


class _LevelThrottle(GalleryThrottle):
    """A change to a post that is up (a plan's level, sticker or yearly
    spend, a team's win or win rates) counts as a publish: the same scope, so the same rate
    and the same bucket as posting (views/pvp_gallery.GalleryPublishThrottle,
    which can't be imported here without a cycle). The detail view itself is
    throttled as a read, and a throttle class applies to a whole view."""

    scope = "gallery_publish"


_TOO_MANY_CHANGES = {"error": "Too many changes. Try again in a while."}


def _show_or_hide(request, post):
    """The author's PATCH on a team post: `show_win` (their Finals win) and
    `show_win_rates`, either or both, each true or false, answered with the
    post in full. The results themselves are never in the request
    (gallery_wins.py)."""
    if not _LevelThrottle().allow_request(request, None):
        return Response(_TOO_MANY_CHANGES, status=status.HTTP_429_TOO_MANY_REQUESTS)
    try:
        post = gallery_wins.set_shown(request.user, post, **show_flags(request.data))
    except (BadShowFlag, gallery_wins.WinRefused) as refusal:
        return Response({"error": str(refusal)}, status=status.HTTP_400_BAD_REQUEST)
    return Response(post_payload(post, request.user))


def _move_level(request, post):
    """The author's PATCH: a plan post's level (plan_gallery.set_visibility),
    its sticker (set_sticker), its yearly spend (set_spend) and its words
    (set_words), any of them, answered with the post in full. All or nothing:
    one refusal changes none of them. A body with none of the keys is refused
    as a level change with no level, as it always was."""
    if not _LevelThrottle().allow_request(request, None):
        return Response(_TOO_MANY_CHANGES, status=status.HTTP_429_TOO_MANY_REQUESTS)
    data = request.data
    words = {key: data[key] for key in plan_gallery.WORD_KEYS if key in data}
    try:
        with transaction.atomic():
            if "sticker" in data:
                post = plan_gallery.set_sticker(request.user, post, data.get("sticker"))
            if "yearly_spend" in data:
                post = plan_gallery.set_spend(request.user, post, data.get("yearly_spend"))
            if words:
                # Before the level: joining the Library asks for the title.
                post = plan_gallery.set_words(request.user, post, words, visibility=data.get("visibility"))
            if "visibility" in data or not (words or "sticker" in data or "yearly_spend" in data):
                post = plan_gallery.set_visibility(
                    request.user,
                    post,
                    data.get("visibility"),
                    confirm_public_identity=data.get("confirm_public_identity", False),
                )
    except gallery.GalleryRefused as refusal:
        return refused(refusal)
    return Response(post_payload(post, request.user))


@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([permissions.AllowAny])
@throttle_classes([GalleryReadThrottle])
def gallery_post_detail(request, public_id):
    """GET the post; its author may PATCH `visibility` (a plan's level, with
    `confirm_public_identity` when it starts showing their name), `sticker` (a
    plan's, "" to remove it), `yearly_spend` (a plan's, null to remove it) and
    its words (plan_gallery.WORD_KEYS), or `show_win` and `show_win_rates` (a
    team's), or DELETE it (take it down)."""
    post = _post_or_404(public_id, request.user, gated=False)
    if post is None:
        return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    if request.method == "GET" and not gallery_access.can_open(post, request.user):
        return Response({"error": gallery_access.refused_text(post)}, status=status.HTTP_403_FORBIDDEN)
    if request.method in ("PATCH", "DELETE"):
        if not request.user.is_authenticated or request.user.pk != post.author_id:
            # Somebody else's post reads as no post at all.
            return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    if request.method == "DELETE":
        gallery.take_down(post)
        return Response(status=status.HTTP_204_NO_CONTENT)
    if request.method == "PATCH":
        shows = post.is_team and any(key in request.data for key in _SHOW_FLAGS)
        change = _show_or_hide if shows else _move_level
        return change(request, post)
    payload = post_payload(post, request.user)
    if post.is_guide:
        # The guide itself, in the reader's own shape, drawn for this reader
        # (JP-only skills follow sees_jp_only_skills).
        payload["guide"] = guide_gallery.render_post(post, request)
    return Response(payload)


@api_view(["PUT", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([GalleryVoteThrottle])
def gallery_post_vote(request, public_id):
    post = _post_or_404(public_id, request.user)
    if post is None:
        return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    value = vote_value(request)
    if value is None:
        return Response({"error": "A vote is up or down."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        if request.method == "PUT":
            gallery.vote(request.user, post, value)
        else:
            gallery.unvote(request.user, post)
    except gallery.GalleryRefused as refusal:
        return refused(refusal)
    ups, downs = gallery.tally(post.votes)
    return Response(vote_fields(ups, downs, value if request.method == "PUT" else None, request.user))


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
def gallery_post_view(request, public_id):
    """Always 204, counted or not: the client has nothing to do with the
    answer, and a 404 or 429 here would only be noise in its console."""
    post = _post_or_404(public_id, request.user)
    if post is not None and GalleryViewThrottle().allow_request(request, None):
        gallery.record_view(request, post)
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
@permission_classes([permissions.AllowAny])
@throttle_classes([GalleryCopyThrottle])
def gallery_post_copy(request, public_id):
    """The team for "Copy to my teams". Reading it never creates anything:
    the client adds the team through its own path (see gallery.copy_snapshot),
    so this is safe for a guest and changes only the count.

    A team's route. A community guide's "Use this deck" counts here too (the
    client already has the deck, so it answers 204 with nothing to copy).
    Any other kind answers the same 404 as a missing post; a plan is copied
    through its own route, which makes a plan rather than a team."""
    post = _post_or_404(public_id, request.user)
    if post is not None and post.is_guide:
        gallery.count_post_copy(request, post)
        return Response(status=status.HTTP_204_NO_CONTENT)
    if post is None or not post.is_team:
        return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    return Response({
        "kind": post.event_kind,
        "event": post.champions_meeting_id or post.league_of_heroes_id,
        "members": gallery.copy_snapshot(request, post),
    })


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def gallery_my_posts(request):
    """GET /gallery/my-posts: the caller's own posts, hidden ones included,
    newest first, for the account page's "Your posts": teams and plans,
    each saying its `kind`."""
    posts = gallery_ranking.with_points(
        GalleryPost.objects.filter(author=request.user).select_related(
            "author", "champions_meeting", "league_of_heroes", "plan_range"
        )
    ).order_by("-content_updated_at", "-id")
    return Response(serialize_posts(list(posts), request.user, full=True))


# ── Saved and upvoted ───────────────────────────────────────────────────────

# The account page's two lists grow by "Load more" (a longer limit), never by
# a page: the gallery's rule.
SAVED_PAGE_SIZE = 20


@api_view(["PUT", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([GallerySaveThrottle])
def gallery_post_save(request, public_id):
    """Save the post, or take it out of the saved list. Reached through the
    same gate as a vote, so a post the caller cannot open is a 404."""
    post = _post_or_404(public_id, request.user)
    if post is None:
        return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    try:
        if request.method == "PUT":
            gallery.save_post(request.user, post)
        else:
            gallery.unsave_post(request.user, post)
    except gallery.GalleryRefused as refusal:
        return refused(refusal)
    return Response({"my_save": request.method == "PUT"})


def _own_list(request, posts):
    """One of the caller's lists, as {results, has_more}: the posts they may
    open, the first `limit` of them, in full (the account page draws a
    team's umas and a plan's banners). Nothing says how many were left out:
    that would tell the reader a private post still exists."""
    try:
        limit = int(request.query_params.get("limit", SAVED_PAGE_SIZE))
    except ValueError:
        limit = SAVED_PAGE_SIZE
    # The most anyone keeps, not the caller's own number: a pledge that ended
    # leaves saves past it, and they stay on the list.
    limit = min(max(limit, 1), benefits.highest_limit(benefits.SAVED_POSTS))
    opened = [post for post in posts if gallery_access.can_open(post, request.user)]
    shown = [post.pk for post in opened[:limit]]
    annotated = gallery_ranking.with_points(GalleryPost.objects.filter(pk__in=shown)).select_related(
        "author", "champions_meeting", "league_of_heroes", "plan_range"
    )
    by_id = {post.pk: post for post in annotated}
    rows = serialize_posts([by_id[pk] for pk in shown if pk in by_id], request.user, full=True)
    return Response({"results": rows, "has_more": len(opened) > limit})


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([GalleryReadThrottle])
def gallery_saved(request):
    """GET /gallery/saved?limit=N: the caller's saved posts, newest save
    first, every kind, link-only plans included."""
    return _own_list(request, gallery.saved_posts(request.user))


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([GalleryReadThrottle])
def gallery_upvoted(request):
    """GET /gallery/upvoted?limit=N: the posts the caller upvoted, newest
    vote first. Taking one off the list is taking the vote back (DELETE
    /gallery/posts/<id>/vote)."""
    return _own_list(request, gallery.upvoted_posts(request.user))


# ── Comments ────────────────────────────────────────────────────────────────

COMMENT_PAGE_SIZE = 50
# How old an account must be before it comments at the ordinary rate.
NEW_ACCOUNT_AGE = datetime.timedelta(days=1)


class GalleryCommentThrottle(GalleryThrottle):
    """Reading a thread counts as a read; writing counts as a comment, at a
    lower rate for accounts younger than a day. One class switching scope per
    request, because DRF throttles a view, not a method."""

    scope = "gallery_comment"

    def allow_request(self, request, view):
        if request.method == "GET":
            # The same budget as the feed and the post, so opening a team
            # spends one budget, not two.
            scope = read_scope(request)
        elif request.user.is_authenticated and (
            request.user.date_joined > timezone.now() - NEW_ACCOUNT_AGE
        ):
            scope = "gallery_comment_new"
        else:
            scope = "gallery_comment"
        use_scope(self, scope)
        return super().allow_request(request, view)


class GalleryReportThrottle(GalleryThrottle):
    scope = "gallery_report"


def _serialize_comment(comment, state, post, viewer, blocks, flairs, votes=None):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """One comment. A deleted or removed one keeps its place and its id (so
    replies stay under it) but carries no text and no person. `post` is None
    for a guide's comment, which has no author to mark and no re-post to be
    "earlier" than. `flairs` is comment_flair.flairs_for() and `votes` is
    gallery.comment_votes(), both for the whole page."""
    shown = state in ("visible", "under_review")
    tallies, mine = votes or ({}, {})
    ups, downs = tallies.get(comment.pk, (0, 0)) if shown else (0, 0)
    return {
        "id": comment.pk,
        "state": state,
        "body": comment.body if shown else "",
        "created_at": comment.created_at,
        "edited": shown and comment.edited_at is not None,
        # Written about the team before its author last re-posted it.
        "earlier_version": post is not None and comment.created_at < post.content_updated_at,
        "is_author": shown and post is not None and comment.author_id == post.author_id,
        "is_mine": viewer is not None and viewer.is_authenticated and comment.author_id == viewer.pk,
        "poster": blocks.get(comment.author_id) if shown else None,
        # The author's title and look, or null (comment_flair.py).
        "flair": flairs.get(comment.author_id) if shown else None,
        # Thumbs up and down: the score, the viewer's vote. Never who.
        **vote_fields(ups, downs, mine.get(comment.pk) if shown else None, viewer),
    }


def serialize_thread(post, viewer, entries):
    """gallery.thread() / guide_thread() entries on the wire, each with its
    replies. `post` is None for a guide's thread."""
    people = []
    ids = []
    for comment, _, replies in entries:
        people.append(comment.author)
        people.extend(reply.author for reply, _ in replies)
        ids.append(comment.pk)
        ids.extend(reply.pk for reply, _ in replies)
    blocks = public_identity.poster_blocks(people)
    flairs = comment_flair.flairs_for(people)
    votes = gallery.comment_votes(ids, viewer)
    return [
        {
            **_serialize_comment(comment, state, post, viewer, blocks, flairs, votes),
            "replies": [
                _serialize_comment(reply, reply_state, post, viewer, blocks, flairs, votes)
                for reply, reply_state in replies
            ],
        }
        for comment, state, replies in entries
    ]


def _thread_page(request, post, entries):
    """One page of a thread, the shape both kinds of thread answer with."""
    try:
        page = max(int(request.query_params.get("page", 1)), 1)
    except ValueError:
        page = 1
    start = (page - 1) * COMMENT_PAGE_SIZE
    window = entries[start:start + COMMENT_PAGE_SIZE]
    return Response({
        "count": len(entries),
        "page": page,
        "has_more": start + COMMENT_PAGE_SIZE < len(entries),
        "results": serialize_thread(post, request.user, window),
    })


def _new_comment(request, *, post=None, guide=None, section=""):
    """POST {"body", "parent"?}: the shared half of commenting on a post or a guide."""
    if not request.user.is_authenticated:
        return Response({"error": "Sign in to comment."}, status=status.HTTP_401_UNAUTHORIZED)
    body = request.data.get("body", "")
    if not isinstance(body, str):
        return Response({"error": "Write something first."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        comment = gallery.add_comment(
            request.user, post, body, request.data.get("parent"), guide=guide, section=section
        )
    except gallery.GalleryRefused as refusal:
        return refused(refusal)
    blocks = public_identity.poster_blocks([comment.author])
    flairs = comment_flair.flairs_for([comment.author])
    return Response(
        {**_serialize_comment(comment, "visible", post, request.user, blocks, flairs), "replies": []},
        status=status.HTTP_201_CREATED,
    )


@api_view(["GET", "POST"])
@permission_classes([permissions.AllowAny])
@throttle_classes([GalleryCommentThrottle])
def gallery_post_comments(request, public_id):
    """GET: the thread, a page of top comments at a time, oldest first.
    POST {"body", "parent"?}: comment, signed in."""
    post = _post_or_404(public_id, request.user)
    if post is None:
        return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    if request.method == "POST":
        return _new_comment(request, post=post)
    return _thread_page(request, post, gallery.thread(post, request.user))


# A guide's comment sections: the whole guide ("", the side column), or a
# running style. Never "everyone", which is not a tab.
GUIDE_SECTIONS = frozenset({""} | {style.value for style in PvpStyle if style != PvpStyle.EVERYONE})


def _visible_guide(kind, event_id, viewer):
    """The event's guide if the viewer may read it (guide_access.can_read:
    its visibility, or a draft its editors preview), else None: the rule the
    guide's own route keeps, so a Supporters guide's comments are closed to
    a reader without early access too."""
    field = EVENT_FIELD_FOR_KIND.get(kind)
    if field is None:
        return None
    guide = PvpGuide.objects.filter(**{field: event_id}).first()
    if guide is None or not guide_access.can_read(viewer, guide):
        return None
    return guide


@api_view(["GET", "POST"])
@permission_classes([permissions.AllowAny])
@throttle_classes([GalleryCommentThrottle])
def guide_comments(request, kind, event_id):
    """GET ?section=<style or blank>&page=N: one section of a PvP guide's
    comments, the same shape as a post's thread. POST {"body", "parent"?,
    "section"}: comment there, signed in (guide-comments-plan.md)."""
    guide = _visible_guide(kind, event_id, request.user)
    if guide is None:
        return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
    source = request.data if request.method == "POST" else request.query_params
    section = source.get("section", "") or ""
    if section not in GUIDE_SECTIONS:
        return Response({"error": "No such section."}, status=status.HTTP_400_BAD_REQUEST)
    if request.method == "POST":
        return _new_comment(request, guide=guide, section=section)
    return _thread_page(request, None, gallery.guide_thread(guide, section, request.user))


@api_view(["PUT", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([GalleryVoteThrottle])
def gallery_comment_vote(request, comment_id):
    """PUT {"value": "up"|"down"}: vote on a comment you can see. DELETE:
    take it back. Answers the new score and your vote, like a post's vote."""
    comment = _visible_comment(comment_id, request.user)
    if comment is None:
        return Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
    value = vote_value(request)
    if value is None:
        return Response({"error": "A vote is up or down."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        if request.method == "PUT":
            gallery.vote_comment(request.user, comment, value)
        else:
            gallery.unvote_comment(request.user, comment)
    except gallery.GalleryRefused as refusal:
        return refused(refusal)
    ups, downs = gallery.tally(comment.votes)
    return Response(vote_fields(ups, downs, value if request.method == "PUT" else None, request.user))


@api_view(["PATCH", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([GalleryCommentThrottle])
def gallery_comment_detail(request, comment_id):
    """PATCH {"body"}: edit your comment. DELETE: delete it. Somebody else's
    comment reads as missing."""
    try:
        comment = gallery.get_own_comment(request.user, comment_id)
    except GalleryComment.DoesNotExist:
        return Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
    if request.method == "DELETE":
        gallery.delete_comment(comment)
        return Response(status=status.HTTP_204_NO_CONTENT)
    body = request.data.get("body", "")
    if not isinstance(body, str):
        return Response({"error": "Write something first."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        gallery.edit_comment(comment, body)
    except gallery.GalleryRefused as refusal:
        return refused(refusal)
    blocks = public_identity.poster_blocks([comment.author])
    flairs = comment_flair.flairs_for([comment.author])
    state = "under_review" if comment.is_hidden else "visible"
    votes = gallery.comment_votes([comment.pk], request.user)
    return Response(
        {**_serialize_comment(comment, state, comment.post, request.user, blocks, flairs, votes), "replies": []}
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([GalleryReportThrottle])
def gallery_report(request):
    """POST {"post": public_id} or {"comment": id}, with "reason" and an
    optional "note". 201 with no body: the reporter learns nothing about what
    happens next, which is the point."""
    reason = request.data.get("reason", "")
    note = request.data.get("note", "")
    if not isinstance(note, str) or not isinstance(reason, str):
        return Response({"error": "Pick a reason."}, status=status.HTTP_400_BAD_REQUEST)
    target = {}
    if request.data.get("post"):
        post = _post_or_404(str(request.data["post"]), request.user)
        if post is None:
            return Response(NOT_FOUND, status=status.HTTP_404_NOT_FOUND)
        target["post"] = post
    elif request.data.get("comment"):
        comment = _visible_comment(request.data["comment"], request.user)
        if comment is None:
            return Response({"error": "Comment not found"}, status=status.HTTP_404_NOT_FOUND)
        target["comment"] = comment
    else:
        return Response({"error": "Say what you're reporting."}, status=status.HTTP_400_BAD_REQUEST)
    try:
        gallery.report(request.user, reason=reason, note=note, **target)
    except gallery.GalleryRefused as refusal:
        return refused(refusal)
    return Response(status=status.HTTP_201_CREATED)


def _visible_comment(comment_id, viewer):
    """A comment the viewer can see (and so can report), or None."""
    try:
        comment = GalleryComment.objects.select_related("post", "author", "guide").get(
            pk=int(comment_id), is_hidden=False, is_deleted=False
        )
    except (TypeError, ValueError, GalleryComment.DoesNotExist):
        return None
    if comment.author is not None and comment.author.publishing_blocked:
        return None
    if comment.guide_id:
        guide = comment.guide
        visible = guide_access.can_read(viewer, guide)
        return comment if visible else None
    return comment if _post_or_404(comment.post.public_id, viewer) else None
