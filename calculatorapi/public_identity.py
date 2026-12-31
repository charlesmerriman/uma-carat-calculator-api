"""
The ONE place that puts a person beside public content.

Until the gallery, an account's display name and picture were served to their
owner alone (GET /account). A gallery post or comment is the person choosing to
show them to everyone: posting is the opt-in, and the post dialog and the
comment box both say what will show. poster_block() is how that happens, and
nothing else may build a person's public block. The privacy rule names this
function rather than a route, so a second gallery adds a route that calls it
and needs no new rule (.claude/rules/auth-privacy.md).

WHAT A BLOCK HOLDS, AND WHY NOTHING ELSE
----------------------------------------
    display_name   the name they chose ("" if they have since blanked it;
                   the client shows "Unnamed trainer")
    portrait       their account picture: the first favourite uma with art
    portrait_layers  the same uma's layered art ({"base", "foreground"}) or
                   null: the same picture, drawn in layers where it is framed
    portrait_layers_small  small copies of those two files, or null
    tier_name      their Patreon tier's NAME, or null
    gallery_style  the look key (benefits.GALLERY_STYLE_LADDER), or null
    creator        whether staff marked them a content creator, for the label
                   beside the name

A profile card adds the rest of their favorites (favorite_umas): choosing them
is the person's own, and the Privacy Policy and the post dialog both say so.

It also adds a content creator's channel link (channel_for), which is on the
card alone and never in a block: a feed, a comment, the bell and the supporter
list all send blocks.

Never the generated username, a user id, a Patreon handle, an email, a tier
ORDER. The dict below is the field list, the role
PatreonSupporterSerializer's explicit fields play for the supporter email.

`tier_name` and `gallery_style` are both null when the person turned
`show_supporter_badge` off, and both null without a live pledge (a lapse
takes them away on the next request, like every benefit). `creator` has
nothing to do with either: it is the account's own switch, set by staff.

THE SECOND PUBLIC PLACE: THE SUPPORTER LIST, CHAMPION CLASS ONLY
-----------------------------------------------------------------
The picture is also public on GET /supporters, beside the name the list
already shows, for a supporter whose tier clears
benefits.SUPPORTER_LIST_PICTURE (Champion Class) and nobody else. Being named
there is the existing opt-in (NAMED_ON_SUPPORTER_LIST and the person's
`show_name_on_supporters` switch); the view picks the rows, and
supporter_list_portraits() below builds the picture from the same blocks, so
the list can never show a different uma from the gallery. It takes the
picture and nothing else from a block: the list carries its own name and tier.
"""

from calculatorapi import benefits, channel_links
from calculatorapi.models import PatreonSupporter, UserOshi


def oshi_rows(user):
    """Every stored oshi of `user`, first to last, as GET /account's wire shape.

    All of them, not just the covered ones: the account page greys out what
    the current tier no longer covers rather than pretending it is gone.
    `image` is the storage URL of the uma's portrait (borderless art, else the
    bordered art), like GET /umas, and "" if an editor has since cleared the
    picture: the row is still theirs, the client just has nothing to draw.
    """
    return [_oshi_row(position, row) for position, row in enumerate(
        user.oshis.select_related("uma").order_by("position")
    )]


def _oshi_row(position, row):
    return {
        "position": position,
        "id": row.uma.pk,
        "name": row.uma.name,
        "image": row.uma.portrait.url if row.uma.portrait else "",
        # The same uma's layered art, or None (Uma.portrait_layers): the
        # favorites card and picker frame her, so they draw it.
        "layers": row.uma.portrait_layers,
        "layers_small": row.uma.portrait_layers_small,
    }


def current_avatar_url(oshis, slots):
    """The account picture: the first oshi's art, or None.

    None, not "", when there is nothing to show, so the client draws its
    default rather than loading an empty src. Nothing while `slots` is 0,
    which since the free slot (2026-10-07) no signed-in account hits; the
    guard stays because the count is the server's to decide, not this
    function's to assume. The first row WITH an image, rather than strictly
    position 0, so an editor clearing one uma's picture degrades to the next
    pick instead of to a broken tile.
    """
    if slots < 1:
        return None
    return next((row["image"] for row in oshis if row["image"]), None)


def current_avatar_layers(oshis, slots, key="layers"):
    """The account picture's layered art: the row current_avatar_url picked,
    or None. The same row, so the two can never show different umas. `key` is
    "layers_small" for the small copies."""
    if slots < 1:
        return None
    return next((row[key] for row in oshis if row["image"]), None)


def favorite_umas(user):
    """The favorites on a person's profile card (views/profile_card.py): every
    one their slots cover, in their order, as {"uma", "label", "image"}. A pick
    a lapsed pledge stopped covering stays private, like the account page's
    greyed-out rows, and an uma with no art is left off.
    """
    return [
        {"uma": row["id"], "label": row["name"], "image": row["image"], "layers": row["layers"],
         "layers_small": row["layers_small"]}
        for row in oshi_rows(user)[:benefits.oshi_slots(user)]
        if row["image"]
    ]


def channel_for(user):
    """A content creator's channel as {"platform", "label", "url"}, or None.

    For the profile card and the person's own Account page. The database
    already refuses a link without the switch; asked again here so that taking
    the switch away is enough on its own, whatever is stored.
    """
    return channel_links.describe(user.channel_url) if user.content_creator else None


# What to select_related from a user before shown_tier(), so that asking it of
# a whole event's posters is no query at all.
SHOWN_TIER_JOIN = "patreon_supporter__tier"


def shown_tier(user):
    """(tier name, look key) as this person's block shows them, or (None, None).

    For the PvP Gallery's supporter filter, which asks it of every poster of an
    event: it must match exactly the posts whose chip says a tier, so it goes
    through _tier_fields like the block itself. Load the user with
    SHOWN_TIER_JOIN, or this is a query per person.
    """
    supporter = getattr(user, "patreon_supporter", None)
    # The conditions of benefits.entitled_supporter, on a loaded row.
    if supporter is not None and not (supporter.is_active and supporter.tier):
        supporter = None
    fields = _tier_fields(user, supporter)
    return fields["tier_name"], fields["gallery_style"]


def _tier_fields(user, supporter):
    """The two keys of a block that say somebody supports the site, both None
    with the badge off or no live pledge. `supporter` is an ENTITLED row or
    None."""
    shows_badge = user.show_supporter_badge and supporter is not None
    return {
        "tier_name": supporter.tier.name if shows_badge else None,
        "gallery_style": benefits.gallery_style_for(supporter) if shows_badge else None,
    }


def _block(user, supporter, oshis):
    slots = benefits.oshi_slots_for(supporter, complimentary=benefits.is_complimentary(user))
    return {
        "display_name": user.display_name,
        "portrait": current_avatar_url(oshis, slots),
        "portrait_layers": current_avatar_layers(oshis, slots),
        "portrait_layers_small": current_avatar_layers(oshis, slots, "layers_small"),
        **_tier_fields(user, supporter),
        "creator": user.content_creator,
    }


def poster_block(user):
    """The public block for one person. See the module docstring."""
    return poster_blocks([user])[user.pk]


def poster_blocks(users):
    """{user id: block} for many people in two queries, for a page of posts
    or comments. Duplicates and None are fine (a deleted comment author)."""
    people = {user.pk: user for user in users if user is not None}
    if not people:
        return {}
    supporters = {
        row.linked_user_id: row
        for row in PatreonSupporter.objects.select_related("tier").filter(
            # The three conditions of benefits.entitled_supporter, for many.
            linked_user_id__in=people, is_active=True, tier__isnull=False
        )
    }
    oshis = {user_id: [] for user_id in people}
    for row in (
        UserOshi.objects.select_related("uma")
        .filter(user_id__in=people)
        .order_by("user_id", "position")
    ):
        oshis[row.user_id].append(_oshi_row(len(oshis[row.user_id]), row))
    return {
        user_id: _block(user, supporters.get(user_id), oshis[user_id])
        for user_id, user in people.items()
    }


def supporter_list_portraits(users):
    """{user id: {"portrait", "portrait_layers", "portrait_layers_small"}} for the supporter list.

    The caller (views/patreon_supporters.py) passes only the people the list
    names AND who clear benefits.SUPPORTER_LIST_PICTURE; this decides only
    what the picture is. Two queries for any number of people (poster_blocks),
    none for nobody. The keys are copied out by name, so the block's
    display name, tier name and look never reach the list from here. All
    are None for someone with no favourite that has art.
    """
    return {
        user_id: {key: block[key] for key in ("portrait", "portrait_layers", "portrait_layers_small")}
        for user_id, block in poster_blocks(users).items()
    }
