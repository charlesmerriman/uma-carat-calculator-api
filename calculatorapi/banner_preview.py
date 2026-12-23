"""
The picture Discord and X show when a Timeline banner's link is pasted:
GET /banner/<id>/preview.jpg (views/banner_share.py).

WHAT IT SHOWS (owner, 2026-11-25 and 2026-12-23)
------------------------------------------------
A branded card in the family of the plan's and the guide's pictures: the
brand strip, who the banner features and its dates, over the banner's own art
blurred and shaded as the backdrop. Unlike those two, the art is ALSO drawn
sharp at the right: the art is the banner, and the team asked to see it (board
post 1574926713618432050). Banner art is 16:9 (1024x576), so the box is 16:9
and nothing is cropped from it.

2026-12-23: the art grew by about a fifth, and the "Timeline banner" label over
the names went, since the strip above it says "Banner Timeline".

A banner with no art shows who it features instead: the umas in the site's
frame, then the support cards, as many as fit up to five (FACES_SHOWN).

banner_share.py decides what goes on it, as a Card, from catalogue data only:
the same title and dates as the page's tags.

RENDERED ON REQUEST, NEVER STORED
---------------------------------
As the other pictures (plan_preview.py, guide_preview.py): drawn when a
crawler first asks, kept in the "gallery-previews" cache, never written to
storage (default storage is the production Spaces bucket even locally). The
URL carries Card.version, a hash of everything drawn plus LAYOUT, so a banner
whose names, dates or art change gets a new address and the old one can stay
`immutable`. Art that can't be read counts as no art, never an error.
"""

import hashlib
from dataclasses import dataclass

from django.core.cache import caches
from PIL import ImageDraw

from calculatorapi import share_card
from calculatorapi.share_card import HEIGHT, MARGIN, STRIP_HEIGHT, WIDTH

# Which drawing this is; part of Card.version. Raise it when the drawing changes.
# 2: larger art, no label, and the umas and cards of a banner with no art
# (2026-12-23).
LAYOUT = "2"
CACHE_SECONDS = 7 * 24 * 60 * 60

# The names step down in size before any of them is cut: beside the art their
# column is narrow, and the last thing cut would be "and 2 more".
HEADLINE_SIZES_BESIDE_ART = range(44, 33, -2)
HEADLINE_LINES_BESIDE_ART = 4
HEADLINE_SIZES_ALONE = range(50, 33, -2)
HEADLINE_LINES_ALONE = 2
WHEN_SIZE = 30
WHEN_GAP = 22
NOTE_SIZE = 26
NOTE_GAP = 8
# The sharp art at the right, 16:9 like the banner art itself.
ART_WIDTH = 616
ART_HEIGHT = ART_WIDTH * 9 // 16
ART_GAP = 36
# The words' column: what the art leaves, or the whole width with no art.
TEXT_WIDTH_ALONE = WIDTH - MARGIN * 2
TEXT_WIDTH_BESIDE_ART = TEXT_WIDTH_ALONE - ART_WIDTH - ART_GAP
# The umas and cards of a banner with no art: five umas fill the row.
FACES_SHOWN = 5
FACE_HEIGHT = 200
FACE_GAP = 22
FACES_GAP_BELOW = 38
# The backdrop as the plan's and the guide's: blurred, then shaded nearly
# solid behind the words at the left. A little lighter at the right, where
# the sharp art covers most of it anyway.
ART_BLUR = 6
SHADE_COLOUR = (12, 14, 20)
SHADE_LEFT, SHADE_RIGHT = 242, 200


@dataclass(frozen=True)
class Card:
    """What a banner's picture says. Built by views/banner_share.card()."""

    headline: str  # "Taiki Shuttle (Camping), Yamanin Zephyr and TM Opera O"
    when: str = ""  # "2027/2/12 through 2027/2/22"
    estimated: bool = False  # dates predicted from the JP schedule
    art: object = None  # the BannerTimeline's image FieldFile, or None
    # Who it features, drawn when there is no art: (Uma or SupportCard, ...).
    umas: tuple = ()
    cards: tuple = ()

    @property
    def version(self):
        art_name = getattr(self.art, "name", "") or ""
        faces = (
            tuple(share_card.uma_art(uma) for uma in self.umas),
            tuple((card.pk, str(card.image or "")) for card in self.cards),
        )
        drawn = repr((LAYOUT, self.headline, self.when, self.estimated, art_name, faces))
        return hashlib.sha1(drawn.encode()).hexdigest()[:10]


def _faces(card):
    """[(draw function, uma or card, width)] for the row, as many as fit."""
    row = [
        *((share_card.draw_uma, uma, FACE_HEIGHT) for uma in card.umas),
        *((share_card.draw_card, support, share_card.card_width(FACE_HEIGHT)) for support in card.cards),
    ][:FACES_SHOWN]
    while sum(width + FACE_GAP for _, _, width in row) - FACE_GAP > TEXT_WIDTH_ALONE:
        row.pop()
    return row


def _draw_faces(image, row, top):
    left = MARGIN
    for draw_face, face, width in row:
        draw_face(image, face, left, top, FACE_HEIGHT)
        left += width + FACE_GAP


def render(card):  # pylint: disable=too-many-locals
    """JPEG bytes for a banner's card. Pure: no cache, no request."""
    art = share_card.read_picture(card.art)
    if art is None:
        image = share_card.background()
        faces = _faces(card)
        text_width, sizes, max_lines = TEXT_WIDTH_ALONE, HEADLINE_SIZES_ALONE, HEADLINE_LINES_ALONE
    else:
        image = share_card.cover(art, ART_BLUR)
        share_card.shade(image, SHADE_COLOUR, SHADE_LEFT, SHADE_RIGHT)
        faces = []
        text_width, sizes, max_lines = TEXT_WIDTH_BESIDE_ART, HEADLINE_SIZES_BESIDE_ART, HEADLINE_LINES_BESIDE_ART
    share_card.brand_strip(image, right="Banner Timeline")
    draw = ImageDraw.Draw(image)

    room = HEIGHT - STRIP_HEIGHT
    if art is not None:
        # Centred in the room under the strip, against the right margin.
        sharp = share_card.tile(art, ART_WIDTH, ART_HEIGHT)
        image.paste(sharp, (WIDTH - MARGIN - ART_WIDTH, STRIP_HEIGHT + (room - ART_HEIGHT) // 2))

    size, headline = share_card.wrap_shrinking(card.headline, sizes, text_width, max_lines, weight=700)
    when = share_card.wrap(card.when, WHEN_SIZE, text_width, 2) if card.when else []
    # The block's height, so it can sit centred in the room under the strip.
    headroom = share_card.uma_headroom(FACE_HEIGHT)
    height = headroom + FACE_HEIGHT + FACES_GAP_BELOW if faces else 0
    height += len(headline) * round(size * 1.15)
    height += WHEN_GAP + len(when) * round(WHEN_SIZE * 1.3) if when else 0
    height += NOTE_GAP + NOTE_SIZE if when and card.estimated else 0
    y = STRIP_HEIGHT + (room - height) // 2

    if faces:
        _draw_faces(image, faces, y + headroom)
        y += headroom + FACE_HEIGHT + FACES_GAP_BELOW
    for line in headline:
        share_card.draw_text(draw, (MARGIN, y), line, size, share_card.INK, weight=700)
        y += round(size * 1.15)
    if when:
        y += WHEN_GAP
        for line in when:
            share_card.draw_text(draw, (MARGIN, y), line, WHEN_SIZE, share_card.BRAND, weight=500)
            y += round(WHEN_SIZE * 1.3)
        if card.estimated:
            # The Timeline's "Estimated" badge, in words (frontend PredictedBadge.tsx).
            y += NOTE_GAP
            share_card.draw_text(draw, (MARGIN, y), "Estimated from the JP schedule", NOTE_SIZE, share_card.MUTED)
    return share_card.to_jpeg(image)


def preview_bytes(banner_id, card):
    """The banner's picture, from the cache or freshly drawn."""
    key = f"banner-preview:{banner_id}:{card.version}"
    previews = caches["gallery-previews"]
    image = previews.get(key)
    if image is None:
        image = render(card)
        previews.set(key, image, CACHE_SECONDS)
    return image
