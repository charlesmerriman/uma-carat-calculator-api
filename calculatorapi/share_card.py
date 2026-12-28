"""
The drawing kit for link-preview pictures: the large-card size Discord and X
use, the site's dark background, the brand strip along the top, text in the
site's own face, and an uma in the site's frame. Used by gallery_preview.py (a
gallery post's team), plan_preview.py (a shared plan), guide_preview.py (a PvP
guide) and banner_preview.py (a Timeline banner).

THE BRAND STRIP (owner, 2026-10-19, design polish item 26b)
-----------------------------------------------------------
Every picture opens with the site's name, "Uma" in the brand gold and the rest
in white as the wordmark is drawn on the site, and optionally a short line at
the other end (the event's name on a post). Before it, a post's picture was
three umas on navy with nothing to say where it came from.

FONTS (calculatorapi/fonts/README.md)
-------------------------------------
Outfit, the wordmark's face, for everything it covers, and a small cut of
DejaVu Sans Bold for the few characters catalogue names use that it does not
(★ in the ★3 step-ups, ♡ in some support banners). Which font draws a
character is decided from Outfit's published ranges, OUTFIT_RANGES: Pillow
has no per-glyph fallback, and a missing glyph draws a blank box.

EACH UMA AS THE SITE DRAWS HER (draw_uma)
-----------------------------------------
In the site's silver frame, with her layered art when she has it
(notes/layered-uma-art-plan.md; the owner, 2026-11-18: the link previews get
it in the same release as the site). Base, then the frame, then the foreground,
which reaches a sixth of the tile above it and 16/360 of it each side, the way
FramedUma draws it. Without layered art she is her portrait inside the same
frame. The frame is a PNG copy of the site's SVG (images/README.md); silver,
never the rainbow: a public picture has no viewer whose favorites it could
mark.

Every picture file is read from storage once per drawing: a read is a request
to the bucket, and it costs far more than drawing what it returns.
"""

import io
import logging
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

logger = logging.getLogger(__name__)

# The large-card size both Discord and X use (1.91:1).
WIDTH, HEIGHT = 1200, 630
JPEG_QUALITY = 85

# The site's dark surfaces (gray-800 to gray-900), top to bottom.
BACKGROUND_TOP = (31, 41, 55)
BACKGROUND_BOTTOM = (17, 24, 39)
BRAND = (230, 210, 138)  # --color-brand, #E6D28A
INK = (243, 244, 246)
MUTED = (163, 170, 184)
EMPTY = (55, 65, 81)  # gray-700: the site's tile for a missing picture
SILHOUETTE_COLOUR = (75, 85, 99)
# Hakuraku's running-style colours, the dark-theme values the site uses
# (frontend/src/index.css, --color-style-*).
STYLE_COLOURS = {
    "runaway": (178, 102, 255),
    "front": (94, 152, 231),
    "pace": (164, 219, 34),
    "late": (253, 222, 52),
    "end": (255, 178, 49),
}

# The strip: a darker band the full width of the card.
STRIP_HEIGHT = 84
STRIP_FILL = (10, 12, 18, 200)
MARGIN = 56
WORDMARK_SIZE = 34

FONTS = Path(__file__).resolve().parent / "fonts"
OUTFIT = FONTS / "Outfit-latin-wght.woff2"
FALLBACK = FONTS / "DejaVuSans-Bold-symbols.ttf"
UMA_FRAME = Path(__file__).resolve().parent / "images" / "uma-frame.png"

# The code points Outfit's Latin file covers, from the fontsource package's
# unicode.json ("latin"). Anything else is drawn with FALLBACK.
OUTFIT_RANGES = (
    (0x0000, 0x00FF), (0x0131, 0x0131), (0x0152, 0x0153), (0x02BB, 0x02BC),
    (0x02C6, 0x02C6), (0x02DA, 0x02DA), (0x02DC, 0x02DC), (0x0304, 0x0304),
    (0x0308, 0x0308), (0x0329, 0x0329), (0x2000, 0x206F), (0x20AC, 0x20AC),
    (0x2122, 0x2122), (0x2191, 0x2191), (0x2193, 0x2193), (0x2212, 0x2212),
    (0x2215, 0x2215), (0xFEFF, 0xFEFF), (0xFFFD, 0xFFFD),
)


def _in_outfit(char):
    point = ord(char)
    return any(low <= point <= high for low, high in OUTFIT_RANGES)


@lru_cache(maxsize=32)
def _font(size, weight, fallback):
    """A font at a size, cached: loading a font file is the slow part. Outfit
    is a variable font, so the weight is an axis setting on the one file."""
    if fallback:
        return ImageFont.truetype(str(FALLBACK), size)
    font = ImageFont.truetype(str(OUTFIT), size)
    font.set_variation_by_axes([weight])
    return font


def _runs(text):
    """The text cut into runs that one font can draw: [(run, fallback?)]."""
    runs = []
    for char in text:
        fallback = not _in_outfit(char)
        if runs and runs[-1][1] == fallback:
            runs[-1] = (runs[-1][0] + char, fallback)
        else:
            runs.append((char, fallback))
    return runs


def text_width(text, size, weight=600):
    """How wide `text` draws, in pixels, across however many fonts it needs."""
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    return sum(
        probe.textlength(run, font=_font(size, weight, fallback)) for run, fallback in _runs(text)
    )


def draw_text(draw, xy, text, size, fill, *, weight=600):  # pylint: disable=too-many-arguments
    """Draw `text` with its top-left at `xy`, switching fonts per run. Returns
    the width drawn, so a caller can place what follows it."""
    x, y = xy
    for run, fallback in _runs(text):
        font = _font(size, weight, fallback)
        draw.text((x, y), run, font=font, fill=fill)
        x += draw.textlength(run, font=font)
    return x - xy[0]


def fit(text, size, max_width, weight=600):
    """`text`, cut at a word and given an ellipsis if it would draw wider than
    `max_width`. A name is never cut mid-word unless it is one long word."""
    if text_width(text, size, weight) <= max_width:
        return text
    words = text.split(" ")
    while len(words) > 1:
        words.pop()
        candidate = " ".join(words).rstrip(",") + "…"
        if text_width(candidate, size, weight) <= max_width:
            return candidate
    cut = text
    while cut and text_width(cut + "…", size, weight) > max_width:
        cut = cut[:-1]
    return cut + "…"


def _lines(text, size, max_width, weight):
    """`text` broken at words into as many lines as it needs. A single word
    wider than `max_width` keeps a line of its own and runs past it."""
    lines, current = [], ""
    for word in text.split(" "):
        candidate = f"{current} {word}".strip()
        if current and text_width(candidate, size, weight) > max_width:
            lines.append(current)
            current = word
        else:
            current = candidate
    return [*lines, current]


def whole_lines(text, size, max_width, max_lines, weight=600):
    """`text` in at most `max_lines` lines with nothing cut, or None when it
    doesn't fit: how a caller tries less text, or a smaller size, first."""
    lines = _lines(text, size, max_width, weight)
    if len(lines) > max_lines or any(text_width(line, size, weight) > max_width for line in lines):
        return None
    return lines


def wrap(text, size, max_width, max_lines, weight=600, tail=""):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """`text` broken into at most `max_lines` lines that fit `max_width`, the
    last one ellipsized if the text runs past it. `tail` (" and 8 more") ends
    the text and is never what gets cut: the ellipsis goes before it."""
    whole = whole_lines(text + tail, size, max_width, max_lines, weight)
    if whole is not None:
        return whole
    lines = _lines(text, size, max_width, weight)
    # The last line takes all that is left, so fit() sees that there is more.
    # Fewer lines than allowed is one word too wide for the room.
    final = min(max_lines, len(lines)) - 1
    room = max_width - (text_width(tail, size, weight) if tail else 0)
    return [
        *(fit(line, size, max_width, weight) for line in lines[:final]),
        fit(" ".join(lines[final:]), size, room, weight) + tail,
    ]


def wrap_shrinking(text, sizes, max_width, max_lines, weight=600):
    """(size, lines) at the first of `sizes` (largest first) where nothing is
    cut, else at the last of them with an ellipsis."""
    for size in sizes:
        lines = whole_lines(text, size, max_width, max_lines, weight)
        if lines is not None:
            return size, lines
    return sizes[-1], wrap(text, sizes[-1], max_width, max_lines, weight)


def background():
    """The site's dark gradient, top to bottom."""
    image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND_BOTTOM)
    draw = ImageDraw.Draw(image)
    for y in range(HEIGHT):
        mix = y / (HEIGHT - 1)
        colour = tuple(
            round(top + (bottom - top) * mix)
            for top, bottom in zip(BACKGROUND_TOP, BACKGROUND_BOTTOM)
        )
        draw.line([(0, y), (WIDTH, y)], fill=colour)
    return image


def brand_strip(image, right=""):
    """The band along the top: the wordmark at the left and `right` (the
    event, on a post) at the other end, cut to the room it has."""
    band = Image.new("RGBA", (WIDTH, STRIP_HEIGHT), STRIP_FILL)
    image.paste(band, (0, 0), band)
    draw = ImageDraw.Draw(image)
    top = (STRIP_HEIGHT - WORDMARK_SIZE) // 2 - 4
    width = draw_text(draw, (MARGIN, top), "Uma", WORDMARK_SIZE, BRAND)
    width += draw_text(draw, (MARGIN + width, top), " Carat Calculator", WORDMARK_SIZE, INK)
    if right:
        room = WIDTH - MARGIN * 2 - width - 48
        label = fit(right, 26, room, weight=500)
        label_width = text_width(label, 26, weight=500)
        draw_text(draw, (WIDTH - MARGIN - label_width, top + 6), label, 26, MUTED, weight=500)


def read_picture(art):
    """An uploaded picture (a FieldFile) from storage, or None when there is
    none or it can't be read."""
    if not art:
        return None
    try:
        with art.open("rb") as handle:
            picture = Image.open(io.BytesIO(handle.read()))
            picture.load()
    except Exception as error:  # pylint: disable=broad-exception-caught
        # Any storage or decoding failure: a crawler must never get a 500.
        # One line, not a traceback: the cause is in the message.
        logger.warning("Preview art %s could not be read: %r", getattr(art, "name", art), error)
        return None
    return picture


def tile(picture, width, height):
    """A picture scaled to cover a width x height box and cropped to its
    centre, unblurred: a Community plan's banners (plan_preview.py), a
    banner's own art (banner_preview.py), a support card (draw_card)."""
    picture = picture.convert("RGB")
    scale = max(width / picture.width, height / picture.height)
    size = (round(picture.width * scale), round(picture.height * scale))
    picture = picture.resize(size, Image.Resampling.LANCZOS)
    left, top = (size[0] - width) // 2, (size[1] - height) // 2
    return picture.crop((left, top, left + width, top + height))


def cover(picture, blur):
    """A picture filling the whole card, blurred by `blur`, for a backdrop: a
    plan's first banner, a guide's event, a banner's own art."""
    return tile(picture, WIDTH, HEIGHT).filter(ImageFilter.GaussianBlur(blur))


@lru_cache(maxsize=4)
def _uma_frame(size):
    """The site's silver frame at a tile's size, read once per process and
    size: one size per picture that draws umas."""
    return Image.open(UMA_FRAME).convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)


def _silhouette(size):
    """The grey head and shoulders the site draws for a missing picture."""
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    head, centre = size // 4, size // 2
    draw.ellipse([centre - head, size // 6, centre + head, size // 6 + 2 * head], fill=SILHOUETTE_COLOUR)
    draw.ellipse([size // 8, size // 2 + head // 2, size - size // 8, size + size // 3], fill=SILHOUETTE_COLOUR)
    return image


def _foreground_size(size):
    """The layered foreground's canvas, the export's 392x420 scaled to the
    tile: the frame's 360 box plus 60 above and 16 each side."""
    return round(size * 392 / 360), round(size * 420 / 360)


def uma_headroom(size):
    """How far a layered uma's ears may reach above a tile of `size`. Leave it
    for every uma, layered or not, so a picture doesn't shift when her art
    arrives."""
    return _foreground_size(size)[1] - size


def draw_uma(image, uma, left, top, size):
    """The uma as the site's framed tile, `size` square with its corner at
    (left, top); a layered one's foreground reaches past it (uma_headroom).

    Half a layered pair, or a pair that can't be read, falls back to the
    portrait: the two layers only line up together. An uma with no readable
    picture, or None, is the silhouette in the frame, and so is one whose
    picture is fully see-through (the stand-in uma, until she has art): an
    empty frame reads as an empty slot.
    """
    base = foreground = None
    if uma is not None and uma.portrait_layers:
        base = read_picture(uma.image_layer_base)
        foreground = read_picture(uma.image_layer_foreground) if base else None
    if foreground is None:
        base = read_picture(uma.portrait) if uma is not None else None
        if base is not None and base.convert("RGBA").getchannel("A").getextrema()[1] == 0:
            base = None
    if base is None:
        square = _silhouette(size)
    else:
        base = base.convert("RGBA")
        base.thumbnail((size, size), Image.Resampling.LANCZOS)
        square = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        square.alpha_composite(base, ((size - base.width) // 2, (size - base.height) // 2))
    square.alpha_composite(_uma_frame(size))
    image.paste(square, (left, top), square)
    if foreground is not None:
        width, height = _foreground_size(size)
        foreground = foreground.convert("RGBA").resize((width, height), Image.Resampling.LANCZOS)
        image.paste(foreground, (left - (width - size) // 2, top - (height - size)), foreground)


def uma_art(uma):
    """What draw_uma reads for her, for a Card's version: new art is a new picture."""
    return (uma.pk, str(uma.image_layer_base or ""), str(uma.image_layer_foreground or ""), str(uma.portrait or ""))


def _smooth(width, height, draw_shape):
    """A mask drawn four times too big and shrunk: Pillow's own shapes have
    jagged edges."""
    mask = Image.new("L", (width * 4, height * 4), 0)
    draw_shape(ImageDraw.Draw(mask), (0, 0, width * 4 - 1, height * 4 - 1))
    return mask.resize((width, height), Image.Resampling.LANCZOS)


def card_width(height):
    """A support card is 3:4 everywhere on the site."""
    return round(height * 3 / 4)


def draw_card(image, card, left, top, height):
    """A support card `height` tall with its corner at (left, top). Its
    bordered `image`, which already carries the rarity frame and the type icon
    the site's FramedCard draws in layers; a grey card when it can't be read."""
    width = card_width(height)
    picture = read_picture(card.image)
    face = tile(picture, width, height) if picture else Image.new("RGB", (width, height), EMPTY)
    # The corner of the site's empty card, 6% of the width.
    corner = round(width * 4 * 0.06)
    image.paste(face, (left, top), _smooth(
        width, height, lambda draw, box: draw.rounded_rectangle(box, radius=corner, fill=255),
    ))


def draw_dot(image, colour, left, top, size):
    """A round dot, a running style's colour beside its name."""
    image.paste(colour, (left, top, left + size, top + size), _smooth(
        size, size, lambda draw, box: draw.ellipse(box, fill=255),
    ))


def shade(image, colour, left, right):
    """Darken a backdrop left to right, from alpha `left` to `right`, so white
    words stay readable on any of it."""
    layer = Image.new("RGBA", (WIDTH, HEIGHT), colour + (0,))
    draw = ImageDraw.Draw(layer)
    for x in range(WIDTH):
        alpha = round(left + (right - left) * x / (WIDTH - 1))
        draw.line([(x, 0), (x, HEIGHT)], fill=colour + (alpha,))
    image.paste(layer, (0, 0), layer)


def to_jpeg(image):
    out = io.BytesIO()
    image.convert("RGB").save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue()
