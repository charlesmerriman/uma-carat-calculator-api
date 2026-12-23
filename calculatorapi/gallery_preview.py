"""
The picture Discord and X show when a gallery post's link is pasted.

THE TEAM, THE SITE AND THE EVENT
--------------------------------
Three uma portraits from margin to margin, each with its running style and the
site's color dot for it underneath (owner, 2026-12-23), under the site's brand
strip with the event's name (share_card.brand_strip). No names, no poster, no
caption, no cards. The owner chose "the team, and only the team" on 2026-10-14
and added the strip on 2026-10-19 (design polish item 26b): the site's name and
the event are catalogue text, not anything a person wrote.
Keeping the poster off it matters more than it looks: Discord and X copy the
image into their own caches, and those copies outlive a take-down, an account
deletion and a purge. A picture of three umas says nothing about the person
who posted them.

RENDERED ON REQUEST, NEVER STORED
---------------------------------
Pillow draws it when a crawler first asks, in about a tenth of a second plus
the portrait reads (two for a layered uma), and the bytes are kept in the
"gallery-previews" cache (settings.CACHES). Never written to storage: default storage is the production
Spaces bucket even on a developer's machine, and a preview is cheap to draw
again. The URL carries image_version(): GalleryPost.preview_version, a hash
of the umas and their styles, plus LAYOUT, so a re-post that changes the team
gets a new URL, and so does every post when this drawing changes. The picture
is served `immutable`, so a new design never reaches a crawler under an old
address.

A portrait that cannot be read becomes the grey silhouette rather than an
error: a crawler that gets a failure caches a card with no picture at all.

EACH UMA AS THE SITE DRAWS HER (LAYOUT 3, 2026-11-20)
-----------------------------------------------------
In the site's silver frame, with her layered art when she has it:
share_card.draw_uma, which the banner's and the guide's pictures use too.
"""

from django.core.cache import caches
from PIL import ImageDraw

from calculatorapi import share_card
from calculatorapi.models import PVP_TEAM_SIZE, PvpStyle, Uma
from calculatorapi.share_card import HEIGHT, MARGIN, STRIP_HEIGHT, WIDTH

# Which drawing this is. Part of every picture's URL (image_version), so
# raising it sends every crawler to the new picture; raise it whenever the
# drawing changes. 2: the brand strip (2026-10-19). 3: the frame and the
# layered art (2026-11-20). 4: on the card's margins, with the style dots
# (2026-12-23).
LAYOUT = "4"
PORTRAIT = 340
# A full team runs from margin to margin, so its first portrait stands under
# the site's name and its last one ends where the event's name does.
PORTRAIT_GAP = (WIDTH - MARGIN * 2 - PORTRAIT * PVP_TEAM_SIZE) // (PVP_TEAM_SIZE - 1)
LABEL_GAP = 22
LABEL_SIZE = 44
DOT_SIZE = 18
DOT_GAP = 14
# The dot's top below the label's: level with the middle of its letters.
DOT_DROP = 20
HEADROOM = share_card.uma_headroom(PORTRAIT)
# The portraits, the foreground's headroom above them and their labels as one
# block, centred in the room the brand strip leaves. The headroom is kept for
# every team, layered or not, so a post's picture doesn't shift when the art
# for one of its umas arrives.
PORTRAIT_TOP = HEADROOM + STRIP_HEIGHT + (
    HEIGHT - STRIP_HEIGHT - (HEADROOM + PORTRAIT + LABEL_GAP + LABEL_SIZE)
) // 2
CACHE_SECONDS = 7 * 24 * 60 * 60

STYLE_LABELS = dict(PvpStyle.choices)


def image_version(post):
    """The version part of the picture's URL: the team's hash and the layout."""
    return f"{post.preview_version}.{LAYOUT}"


def _draw_style(image, style, centre):
    """Her running style centred under her portrait, after its color dot."""
    draw = ImageDraw.Draw(image)
    label = STYLE_LABELS.get(style, style.title())
    colour = share_card.STYLE_COLOURS.get(style)
    dot = DOT_SIZE + DOT_GAP if colour else 0
    left = centre - (dot + share_card.text_width(label, LABEL_SIZE)) / 2
    top = PORTRAIT_TOP + PORTRAIT + LABEL_GAP
    if colour:
        share_card.draw_dot(image, colour, round(left), top + DOT_DROP, DOT_SIZE)
    share_card.draw_text(draw, (left + dot, top), label, LABEL_SIZE, share_card.INK)


def render(snapshot, event_name=""):
    """JPEG bytes for a post's team snapshot under the brand strip, with the
    event's name in it. Pure: no cache, no request."""
    image = share_card.background()
    share_card.brand_strip(image, right=event_name)
    umas = Uma.objects.in_bulk([member["uma"] for member in snapshot])
    # An uma gone from the catalogue is left out, and the rest stand together
    # in the middle, the same gap apart.
    members = [member for member in snapshot if member["uma"] in umas] or snapshot
    step = PORTRAIT + PORTRAIT_GAP
    first = (WIDTH - (step * len(members) - PORTRAIT_GAP)) // 2
    for index, member in enumerate(members):
        left = first + step * index
        share_card.draw_uma(image, umas.get(member["uma"]), left, PORTRAIT_TOP, PORTRAIT)
        _draw_style(image, member["style"], left + PORTRAIT // 2)
    return share_card.to_jpeg(image)


def preview_bytes(post):
    """The post's preview, from the cache or freshly drawn."""
    key = f"gallery-preview:{post.public_id}:{image_version(post)}"
    previews = caches["gallery-previews"]
    image = previews.get(key)
    if image is None:
        image = render(post.team_snapshot, post.event.name)
        previews.set(key, image, CACHE_SECONDS)
    return image
