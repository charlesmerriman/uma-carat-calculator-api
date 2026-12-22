"""
Which teams an event's gallery shows, and what its filters offer.

Four filters, and a team must match every one that is set:

    uma         one of its umas is this one
    card        this support card is in one of its decks (the borrowed slot too)
    styles      it runs at least this many of each style: "front,front,late"
                is two Front and one Late, the third uma running anything
    supporters  its poster shows a tier: "all", or one tier by its name

THE CHOICES. Each filter's choices are counted over the teams that match the
OTHER filters, so a choice on screen always finds something: with an uma
picked, the card filter offers only cards on her teams. A filter is left out
of its own count, or it would offer nothing but what is already picked.

Everything is read from the event's ranked list the view already holds
(gallery.visible_teams), so a filter costs no query, and a hidden or blocked
post is in no count and offers no choice. What has left the catalogue is not
matched or counted either, the rule the rows are drawn by.

SUPPORTERS. The tier comes from public_identity.shown_tier, the same rule that
draws the chip on the row: a person who hides their badge, or whose pledge has
lapsed, is not matched, counted or hinted at. The tiers are offered by how
many teams have them, never by PatreonTier.order, which no gallery payload
carries.
"""

import dataclasses
from collections import Counter

from calculatorapi import public_identity
from calculatorapi.models.pvp_guide import PvpStyle

# The styles an uma can run: "everyone" is only ever a guide's row.
MEMBER_STYLES = tuple(style.value for style in PvpStyle if style != PvpStyle.EVERYONE)

# `supporters=all`: any tier at all. Anything else is a tier's name.
ANY_SUPPORTER = "all"


@dataclasses.dataclass(frozen=True)
class TeamFilters:
    """The filters one request sets. An unset one is None, or no styles."""

    uma: int | None = None
    card: int | None = None
    # {style: at least this many}, only the styles asked for.
    styles: Counter = dataclasses.field(default_factory=Counter)
    supporters: str | None = None


def parse_styles(raw):
    """"front,front,late" as {front: 2, late: 1}. A word that is no style is
    ignored, like an unreadable uma."""
    return Counter(word for word in (raw or "").split(",") if word in MEMBER_STYLES)


class _Team:  # pylint: disable=too-few-public-methods
    """What the filters read off one post, once."""

    def __init__(self, post, known_umas, known_cards):
        members = [member for member in post.team_snapshot if member["uma"] in known_umas]
        self.post = post
        self.umas = {member["uma"] for member in members}
        self.cards = {card["support_card"] for member in members for card in member["cards"]} & known_cards
        self.styles = Counter(member["style"] for member in members)
        self.tier, self.look = public_identity.shown_tier(post.author)

    def misses(self, filters):
        """The names of the filters this team does not match."""
        missed = set()
        if filters.uma is not None and filters.uma not in self.umas:
            missed.add("uma")
        if filters.card is not None and filters.card not in self.cards:
            missed.add("card")
        if any(self.styles[style] < count for style, count in filters.styles.items()):
            missed.add("styles")
        if filters.supporters is not None and (
            self.tier is None or filters.supporters not in (ANY_SUPPORTER, self.tier)
        ):
            missed.add("supporters")
        return missed

    def style_choices(self, mix):
        """The (style, at least) pairs that would still find this team if one
        style of `mix` were changed to them and the rest kept."""
        return [
            (style, count)
            for style, runs in self.styles.items()
            if all(self.styles[other] >= wanted for other, wanted in mix.items() if other != style)
            for count in range(1, runs + 1)
        ]


def apply(posts, filters, known):
    """(the posts that match, the choices to offer) for one event's ranked
    posts, in the order given. `known` is views.gallery.known_ids of them;
    their authors must be loaded with public_identity.SHOWN_TIER_JOIN.

    One pass: a team missing nothing is in the list and counts for every
    filter's choices; one missing a single filter counts for that filter's
    alone; one missing two counts for none.
    """
    matching = []
    umas, cards, styles, tiers, looks = Counter(), Counter(), Counter(), Counter(), {}
    for post in posts:
        team = _Team(post, *known)
        missed = team.misses(filters)
        if not missed:
            matching.append(post)
        if missed <= {"uma"}:
            umas.update(team.umas)
        if missed <= {"card"}:
            cards.update(team.cards)
        if missed <= {"styles"}:
            styles.update(team.style_choices(filters.styles))
        if missed <= {"supporters"} and team.tier is not None:
            tiers[team.tier] += 1
            looks[team.tier] = team.look
    return matching, {
        "umas": [{"uma": uma, "count": count} for uma, count in _most_first(umas)],
        "cards": [{"support_card": card, "count": count} for card, count in _most_first(cards)],
        "styles": [
            {"style": style, "at_least": count, "count": styles[style, count]}
            for style in MEMBER_STYLES
            for count in range(1, max((n for s, n in styles if s == style), default=0) + 1)
        ],
        "supporters": {
            "count": tiers.total(),
            "tiers": [
                {"tier_name": tier, "gallery_style": looks[tier], "count": count}
                for tier, count in _most_first(tiers)
            ],
        },
    }


def _most_first(counts):
    """A Counter's (key, count) pairs, the biggest count first, then by key."""
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))
