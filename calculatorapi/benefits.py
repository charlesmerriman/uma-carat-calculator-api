"""
What a Patreon supporter is entitled to, and how a request finds out.

ENTITLEMENT IS DERIVED, NEVER STORED
------------------------------------
    is_supporter = a PatreonSupporter row points at this user
                   AND that row is_active
                   AND that row has a tier

There is deliberately NO boolean on CustomUser. A copied flag is a second truth,
and it drifts the moment a pledge lapses or resumes — invisibly, in the
direction nobody notices: someone cancels and keeps their benefits, or renews
and silently does not get them back. The daily Patreon sync already keeps the
supporter row honest, so deriving from it costs one indexed query and cannot go
stale.

THE PAID FEATURES WITHOUT A PLEDGE
----------------------------------
Staff and content creators hold every paid feature with no pledge. That is ONE
question, is_complimentary(user), and the four `*_for` functions below take its
answer as `complimentary=`. Nothing about Patreon is read or written by it, so
a creator who also pledges keeps everything when either one ends.

A content creator is a field on the account (CustomUser.content_creator) and
never a made-up PatreonSupporter row: the daily sync would switch the row off,
and the home page and the analytics would count somebody who doesn't pay. What
says "this person pays" stays with the pledge alone: `supporter` on GET
/account, the tier pill and look, and the supporter list.

WHY THE BENEFIT MAP LIVES IN CODE AND NOT IN THE ADMIN
------------------------------------------------------
A paywall boundary should move through a reviewable diff. As an admin form it is
one mis-typed number away from giving everything away, or from taking a feature
off people who are paying for it, with no record of who changed what.

TIER ORDER IS A THRESHOLD, AND LOWER MEANS HIGHER
-------------------------------------------------
PatreonTier.order is the display rank: 0 is the top tier, and the numbers grow
downwards (see the model). So "you need at least tier X" is `order <= X.order`,
and ANY_PAID_TIER is the loosest check there is. Gating a future benefit on a
specific tier is then a one-line change here and needs no schema work.

WHY NOT CHECK PATREON ON DEMAND INSTEAD
---------------------------------------
Storing each user's own Patreon token would mean owning refresh and revocation
per user, and a cancelled pledge would still read as active until they happened
to re-link. The creator-side daily sync means zero per-user Patreon tokens are
stored anywhere and entitlement stays current through machinery already
deployed.
"""

import logging

from django.db import IntegrityError, transaction
from rest_framework import permissions

from calculatorapi.models import (
    GALLERY_COMMENT_MAX_LENGTH,
    OSHI_SLOT_CAP,
    PVP_NOTE_MAX_LENGTH,
    VETERAN_NOTE_MAX_LENGTH,
    PatreonSupporter,
    SocialAccount,
)

logger = logging.getLogger(__name__)

# A benefit that any paid tier unlocks. Spelled as a name rather than as a bare
# None at each call site, because "no minimum" and "not configured" would
# otherwise look identical in the map below.
ANY_PAID_TIER = None

# ── Benefit keys ─────────────────────────────────────────────────────────────
# One per gated capability. The string is what the API sends the client, which
# names each one on the Account page, so it is part of the contract: rename one
# and it silently disappears from there.
AD_FREE = "ad_free"
# The supporter half of the favourites ("oshi") feature: extra slots (the
# ladder below says how many) and the costume variants ("Special Week
# (Summer)") as picks. Every account has the base umas and one slot without
# this key.
OSHI = "oshi"
# The account picture (first favourite uma) beside the person's name on the
# public supporter list (GET /supporters, built by
# public_identity.supporter_list_portraits). Top tier only: Champion Class,
# order 0 on prod since 2026-12-21. The client reads the key from GET /account
# to word the Account page's supporter-list switch; the list itself never
# learns a tier order from it, only a picture or null.
SUPPORTER_LIST_PICTURE = "supporter_list_picture"

# The raised limits (LIMITS below). These keys are only how the Account page
# names them; the limits themselves are numbers.
LONGER_NOTES = "longer_notes"
LONGER_COMMENTS = "longer_comments"
MORE_PLANS = "more_plans"
MORE_SAVED_POSTS = "more_saved_posts"

# feature key -> the tier order a supporter must be at or above, or
# ANY_PAID_TIER. Nothing but the keys defined above belongs here; an unknown key
# raises rather than returning False, so a typo in a gate is a loud failure at
# the first request instead of a feature that quietly refuses everyone.
BENEFITS = {
    AD_FREE: ANY_PAID_TIER,
    OSHI: ANY_PAID_TIER,
    LONGER_NOTES: ANY_PAID_TIER,
    LONGER_COMMENTS: ANY_PAID_TIER,
    MORE_PLANS: ANY_PAID_TIER,
    MORE_SAVED_POSTS: ANY_PAID_TIER,
    # 0, not 1: Champion Class alone. The only other things it has over Senior
    # Class are the plan numbers in LIMITS (the owner, 2026-12-28).
    SUPPORTER_LIST_PICTURE: 0,
}

# ── Oshi slots ───────────────────────────────────────────────────────────────
# The one benefit that is a COUNT rather than a yes/no. Every signed-in account
# holds FREE_OSHI_SLOTS (one favourite, which is their picture); a pledge adds
# more on top: +2 on any paid tier, +4 on the next, +6 on the top tier, so the
# rungs below are 3 / 5 / 7. Rungs are (tier order threshold, slots), read top
# down, and the first rung the supporter clears wins -- the same
# `order <= threshold` test BENEFITS uses, so a tier added below the current
# bottom gets 3 and a tier renumbered above the top gets 7. The thresholds are
# the prod tiers' orders as of 2026-09-13: Senior Class 1, Classic Class 2,
# Junior Class 3.
#
# Until 2026-10-07 the free count was 0 and the picture itself was the perk;
# now the perk is the extra slots. The lapse rule is unchanged (a lapse keeps
# every row and refuses only an ADD past the count), it just leaves the first
# row covered, so a lapsed supporter keeps their picture.
#
# In code and not on PatreonTier for the same reason BENEFITS is: a paywall
# boundary should move through a reviewable diff, not an admin form.
FREE_OSHI_SLOTS = 1
OSHI_SLOT_LADDER = (
    (1, FREE_OSHI_SLOTS + 6),
    (2, FREE_OSHI_SLOTS + 4),
    (ANY_PAID_TIER, FREE_OSHI_SLOTS + 2),
)

# The model caps `position` at OSHI_SLOT_CAP - 1, so the ladder must never
# grant more than the table can hold.
assert max(slots for _, slots in OSHI_SLOT_LADDER) == OSHI_SLOT_CAP


def entitled_supporter(user):
    """The supporter row backing this user's entitlement, or None.

    Returns None — not a row — for a linked patron whose pledge has lapsed or
    who sits on no tier, because every caller wants the same three conditions
    and splitting them up is how one of them gets forgotten at a call site.
    """
    if user is None or not user.is_authenticated:
        return None
    return (
        PatreonSupporter.objects.select_related("tier")
        .filter(linked_user=user, is_active=True, tier__isnull=False)
        .first()
    )


def is_supporter(user):
    """True when this user has a live pledge on some paid tier."""
    return entitled_supporter(user) is not None


def _meets(supporter, required_order):
    """Whether `supporter`'s tier clears a benefit's threshold.

    A row on no tier clears nothing, the same as no row: that is the third
    condition of entitlement (module docstring). Rows from entitled_supporter
    never lack a tier, but GET /supporters hands in the rows it lists, and the
    supporter list names an active, linked row whether or not it has a tier,
    so the guard lives here, in the one test, rather than at that call site.
    `tier_id`, not `tier`, so a row loaded without its tier costs no query.
    """
    if supporter is None or supporter.tier_id is None:
        return False
    if required_order is ANY_PAID_TIER:
        return True
    return supporter.tier.order <= required_order


def has_benefit(user, key):
    """Whether `user` is entitled to the benefit named `key`.

    KeyError on an unknown key is deliberate — see BENEFITS.
    """
    return _meets(entitled_supporter(user), BENEFITS[key])


def has_benefit_for(supporter, key):
    """has_benefit for an already-resolved supporter row (or None).

    For a caller holding many rows at once (GET /supporters), where asking per
    user would cost a query each. The caller vouches that the row is active
    and linked; a row with no tier is refused by _meets. KeyError on an
    unknown key, as in has_benefit.
    """
    return _meets(supporter, BENEFITS[key])


def benefit_keys_for(supporter):
    """Every benefit key an already-resolved supporter row holds, sorted.

    Takes the row rather than the user because callers that render a supporter
    block need the tier anyway — one query, and the tier shown is guaranteed to
    be the tier the list was derived from.
    """
    if supporter is None:
        return []
    return sorted(key for key, order in BENEFITS.items() if _meets(supporter, order))


def benefit_keys(user):
    """Every benefit key this user currently holds, sorted for a stable body."""
    return benefit_keys_for(entitled_supporter(user))


def is_complimentary(user):
    """Whether `user` holds the paid features without a pledge: staff, or a
    content creator (module docstring).

    Both are CustomUser's own fields and not copies of Patreon's, so reading
    them creates no second truth to drift. For a signed-in account: the callers
    answer for a guest before they ask.
    """
    return user.is_staff or user.content_creator


def oshi_slots_for(supporter, *, complimentary=False):
    """How many oshis an already-resolved supporter row is entitled to.

    FREE_OSHI_SLOTS for None: a signed-in account with no pledge (or a lapsed
    one) still holds its one favourite.

    `complimentary` (is_complimentary above) is a full bypass of the ladder,
    capped at OSHI_SLOT_CAP rather than at a number of its own for the same
    reason the ladder asserts against the cap on import: if the top rung ever
    grows, this grows with it.
    """
    if complimentary:
        return OSHI_SLOT_CAP
    for threshold, slots in OSHI_SLOT_LADDER:
        if _meets(supporter, threshold):
            return slots
    return FREE_OSHI_SLOTS


def oshi_slots(user):
    """How many oshis `user` may hold right now: the free slot for any
    signed-in account, more for supporters, creators and staff. 0 only for nobody at
    all (anonymous), who has no account to hold one on."""
    if user is None or not user.is_authenticated:
        return 0
    return oshi_slots_for(entitled_supporter(user), complimentary=is_complimentary(user))


def oshi_variants_for(supporter, *, complimentary=False):
    """Whether an already-resolved supporter row may ADD a costume variant
    ("Special Week (Summer)") as a favourite: any paid tier, or the
    `complimentary` bypass oshi_slots_for has.

    A base uma needs no entitlement at all, and a variant already held is
    never refused (the serializer tests only what a save adds).
    """
    return complimentary or _meets(supporter, BENEFITS[OSHI])


def oshi_variants(user):
    """Whether `user` may add a costume variant as a favourite right now."""
    if user is None or not user.is_authenticated:
        return False
    return oshi_variants_for(entitled_supporter(user), complimentary=is_complimentary(user))


def ad_free_for(supporter, *, complimentary=False):
    """Whether the ad script should load no ads for this account: a supporter
    on any paid tier (the AD_FREE key), or the `complimentary` bypass.

    Sent as `ad_free` on GET /account; the client turns it into a body class
    that Raptive's ad layout is configured to honour
    (notes/raptive-install-plan.md). A client gate, and so spoofable, which is
    fine: the worst a spoof buys is fewer ads for the spoofer.
    """
    return complimentary or _meets(supporter, BENEFITS[AD_FREE])


def early_access_for(supporter, *, complimentary=False, granted=False):
    """Whether an already-resolved supporter row, staff, a content creator, or
    an account the owner granted it gets the features that open to supporters
    first: any paid tier, the `complimentary` bypass, or
    `CustomUser.early_access` ticked in the admin.

    `granted` is the last way in (2026-10-15), so a tester can try early
    features without being made staff, which opens the admin login and every
    ladder in this module. Like the other two it is CustomUser's own field, not a
    copy of Patreon's, so reading it creates no second truth to drift. And it
    opens THIS and nothing else: not the oshi ladder, not the gallery look.
    Those stay with the pledge.

    WHO, not WHAT: this says who is early, and the client decides which
    features are still early access. So opening a feature to everyone is a
    change there (the planner's Careers, 2026-12-28), and the next early-access
    feature needs no change here. A client gate, and so spoofable: nothing that must be
    enforced rests on it.
    """
    return granted or complimentary or supporter is not None


def early_access(user):
    """Whether `user` gets early-access features right now. False for a guest."""
    if user is None or not user.is_authenticated:
        return False
    return early_access_for(
        entitled_supporter(user), complimentary=is_complimentary(user), granted=user.early_access
    )


class IsSupporter(permissions.BasePermission):
    """DRF permission for a whole endpoint that only supporters may reach.

    For a field or a row INSIDE an otherwise-free endpoint this is the wrong
    tool — refusing the request would take the user's unrelated data down with
    it. See the lapse rule in views/calculator.py.
    """

    message = "This feature is available to Patreon supporters."

    def has_permission(self, request, view):
        return is_supporter(request.user)


# ── Attaching a patron to an account ─────────────────────────────────────────
# The same edge, reachable from both ends, because the two tables fill up
# independently: the sync learns about patrons, the sign-in and link flows learn
# about accounts, and whichever arrives second closes the gap.


def _attach(supporter, user):
    """Point `supporter` at `user`, unless something already owns either end."""
    if supporter.linked_user_id == user.pk:
        return supporter
    if supporter.linked_user_id is not None:
        # Another account already claims this patron. Only reachable if an
        # unlink failed to clear the field, since SocialAccount is unique on
        # (provider, subject_id) — so it is worth a log line rather than a
        # silent no-op, but never worth overwriting: reassigning entitlement
        # away from an account is not something a link request may do.
        logger.warning(
            "PatreonSupporter %s is already linked to a different account", supporter.pk
        )
        return None
    try:
        with transaction.atomic():
            supporter.linked_user = user
            supporter.save(update_fields=["linked_user"])
    except IntegrityError:
        # linked_user is OneToOne, so this means the user already has a
        # different supporter row — a race, or a stale link an unlink missed.
        logger.warning("Could not link PatreonSupporter %s: account already linked", supporter.pk)
        return None
    return supporter


def link_supporter_to_user(user, patreon_user_id):
    """ACCOUNT SIDE: someone just signed in with, or linked, this Patreon id.

    Returns the supporter row if one was already known, else None — in which
    case they either do not pledge, or pledged so recently that the sync has
    not seen them yet. Purely local; the caller decides whether that second
    possibility is worth a request to Patreon.
    """
    if not patreon_user_id:
        return None
    supporter = PatreonSupporter.objects.filter(patreon_user_id=patreon_user_id).first()
    if supporter is None:
        return None
    return _attach(supporter, user)


def link_user_to_supporter(supporter):
    """SYNC SIDE: this patron may already have an account here.

    Called from the reconcile for every row carrying a Patreon id, so a patron
    who linked before they pledged is picked up by the next sync with no second
    action from them.
    """
    if not supporter.patreon_user_id or supporter.linked_user_id is not None:
        return None
    link = SocialAccount.objects.filter(
        provider=SocialAccount.PROVIDER_PATREON, subject_id=supporter.patreon_user_id
    ).first()
    if link is None:
        return None
    return _attach(supporter, link.user)


def unlink_supporter(user):
    """Detach whatever supporter row points at `user`. Returns True if one did.

    Called when a Patreon login is removed from an account. The ROW SURVIVES,
    with its tier and `patron_since` intact — they are still a
    patron, they just have no account here to be entitled through. Identical
    treatment to a lapse, and for the same reason: this table is not ours to
    delete from.
    """
    supporter = PatreonSupporter.objects.filter(linked_user=user).first()
    if supporter is None:
        return False
    supporter.linked_user = None
    supporter.save(update_fields=["linked_user"])
    return True


def _ladder_value(supporter, ladder, default):
    """The value of the first rung `supporter` clears, top down, or `default`.

    Shared by every ladder below so they read tiers the same way OSHI_SLOT_LADDER
    does: thresholds are tier ORDERS (lower is higher), ANY_PAID_TIER catches a
    tier added below the current bottom, and no entitlement gets the default.
    """
    for threshold, value in ladder:
        if _meets(supporter, threshold):
            return value
    return default


# ── Limits ───────────────────────────────────────────────────────────────────
# Limits everyone has and a pledge raises, by name: what an account without one
# gets, then a ladder read like OSHI_SLOT_LADDER. Its first rung is the most
# anyone gets, and what a creator or staff gets. GET /account sends them all
# resolved, as `limits`, so the client only ever sees numbers.
#
# A LIMIT IS ASKED ONLY WHEN SOMETHING IS ADDED OR LENGTHENED. A lapse never
# deletes, hides, cuts or refuses what exists: 40 plans stay open and editable
# and only a 41st is refused, a long text can be kept or shortened. So whatever
# reads a list, checks a body that resends stored text or sizes a column uses
# highest_limit(), never the person's own number.
#
# NOTE_LENGTH: the characters a note on a planned banner or a campaign holds,
# and so a note on a posted plan. note_limits.py applies it.
NOTE_LENGTH = "note_length"
# The notes on a PvP team and on a veteran. Team Trials' own notes (a planned
# uma's, a week's) are not among them: models.PLAYER_NOTE_MAX_LENGTH, for everyone.
PVP_NOTE_LENGTH = "pvp_note_length"
# Every comment: on a post, and on a site guide.
COMMENT_LENGTH = "comment_length"
# Saved plans, and plan posts in the Library. POSTED_PLANS counts posts at every
# level (link-only and private too) and is twice the Library's number, so it is
# never what stops somebody filling the Library.
PLANS = "plans"
LIBRARY_PLANS = "library_plans"
POSTED_PLANS = "posted_plans"
SAVED_POSTS = "saved_posts"

# Prod's tiers are Champion 0, Senior 1, Classic 2, Junior 3. A tier added below
# Junior gets Junior's numbers, one moved above Champion gets Champion's.
LIMITS = {
    NOTE_LENGTH: (1000, ((ANY_PAID_TIER, 2000),)),
    PVP_NOTE_LENGTH: (1000, ((ANY_PAID_TIER, 2000),)),
    COMMENT_LENGTH: (500, ((ANY_PAID_TIER, 1000),)),
    PLANS: (5, ((0, 60), (1, 30), (2, 15), (ANY_PAID_TIER, 10))),
    LIBRARY_PLANS: (5, ((0, 20), (1, 15), (2, 10), (ANY_PAID_TIER, 8))),
    POSTED_PLANS: (10, ((0, 40), (1, 30), (2, 20), (ANY_PAID_TIER, 16))),
    SAVED_POSTS: (200, ((ANY_PAID_TIER, 500),)),
}


def free_limit(name):
    """The limit `name` for a guest, and for an account with no pledge."""
    return LIMITS[name][0]


def highest_limit(name):
    """The most anyone gets of `name`."""
    return LIMITS[name][1][0][1]


# The columns and the serializers hold the most anyone may write.
assert highest_limit(COMMENT_LENGTH) == GALLERY_COMMENT_MAX_LENGTH
assert highest_limit(PVP_NOTE_LENGTH) == PVP_NOTE_MAX_LENGTH == VETERAN_NOTE_MAX_LENGTH


def highest_limits():
    """{name: number}, the most anyone gets of each: what a pledge can raise a
    limit to, so the client can say so and knows when there is no more to get."""
    return {name: highest_limit(name) for name in LIMITS}


def limits_for(supporter, *, complimentary=False):
    """{name: number} for an already-resolved supporter row (or None).
    `complimentary` (is_complimentary above) gets the most of everything."""
    return {
        name: highest_limit(name) if complimentary else _ladder_value(supporter, ladder, free)
        for name, (free, ladder) in LIMITS.items()
    }


def limit(user, name):
    """The limit `name` for a signed-in `user` right now."""
    return limits_for(entitled_supporter(user), complimentary=is_complimentary(user))[name]


def full_at(user, name, count):
    """The limit `name` when `user`, who holds `count` of them, may add no more,
    else None. Nobody's number is under the free one, so the pledge is only
    looked up from there."""
    if count < free_limit(name):
        return None
    allowed = limit(user, name)
    return allowed if count >= allowed else None


def too_long(user, name, text, stored=""):
    """How long `text` may be when it is longer than `user` may write, else None.

    `stored` is the text it replaces: over the limit it can be kept or shortened,
    not lengthened, so what is there already is allowed however long it is. The
    pledge is only looked up for a text over the free limit and over that.
    """
    if len(text) <= max(free_limit(name), len(stored)):
        return None
    allowed = max(limit(user, name), len(stored))
    return allowed if len(text) > allowed else None


# ── Gallery looks ────────────────────────────────────────────────────────────
# How a supporter's gallery post looks, as a KEY the client styles by
# (`data-gallery-style`). The game's rarity ladder for the top two (an SSR
# rainbow foil, then SR gold) and a rose edge with a heart for the first paid
# tier. Not gold / silver / bronze (owner, 2026-10-14): bronze is the default
# light theme's own brand colour and reads as last place, and silver is the
# game's R, the rarity players throw away.
#
# A key, never an order: the client must not learn tier ranks from it. Staff get
# no look of their own; a look says "supports the site".
GALLERY_STYLE_SSR = "ssr"
GALLERY_STYLE_SR = "sr"
GALLERY_STYLE_ROSE = "rose"
GALLERY_STYLE_LADDER = (
    (1, GALLERY_STYLE_SSR),
    (2, GALLERY_STYLE_SR),
    (ANY_PAID_TIER, GALLERY_STYLE_ROSE),
)


def gallery_style_for(supporter):
    """The look key for an already-resolved supporter row, or None."""
    return _ladder_value(supporter, GALLERY_STYLE_LADDER, None)
