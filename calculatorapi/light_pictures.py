"""
Light copies of the event pictures: Champions Meetings, Leagues of Heroes,
campaigns (the anniversaries) and scenarios.

An editor uploads what the game or the team made: a 1280 px PNG of about 1.1 MB,
an anniversary of up to 2560 px. Each gets two WebP copies, in folders of their
own under the picture's whole name (a .png and a .jpg of one name can be two
drawings):

    champions_meetings/cm-19.png                       953 KB, never touched
    light_pictures/1280/champions_meetings/cm-19.png.webp     119 KB
    light_pictures/480/champions_meetings/cm-19.png.webp       35 KB

1280 is wider than anywhere draws one, a phone's 3x screen included, so
nothing looks softer. 480 is for the small ones: a Compact row on the Timeline,
a closed campaign on the Selectors page, the scenario beside a guide's name.

The quality is what the Timeline's own event art has always had
(scripts/upload_event_art.py). The uma art is different: it stays lossless
(webp_upload.py says why).

`light_image` (models/light_picture.py) holds the 1280 copy's name once BOTH are
in storage; until then every route sends the picture itself.

WHO MAKES THEM: an upload in either admin, and `manage.py make_light_pictures`
for pictures already in storage. `link_event_art`, on every deploy, finds the
ones no row names yet.
"""

import io
import logging

from django.apps import apps
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from PIL import Image

from .image_library import IMAGE_EXTENSIONS
from .small_uma_art import files_in

logger = logging.getLogger(__name__)

ROOT = "light_pictures"
WIDTHS = (1280, 480)
QUALITY = 88
FOLDERS = ("champions_meetings", "league_of_heroes", "anniversary_events", "scenarios")
# .jfif is a JPEG by another name: what Windows saves one from a browser as.
EXTENSIONS = (*IMAGE_EXTENSIONS, ".jfif")
MODELS = ("ChampionsMeeting", "LeagueOfHeroes", "AnniversaryEvent", "Scenario")


def light_name(full_name, width=WIDTHS[0]):
    """Where a picture's copy lives, or "" for a picture that gets none."""
    folder, _, name = (full_name or "").rpartition("/")
    if folder not in FOLDERS or not name.lower().endswith(EXTENSIONS):
        return ""
    return f"{ROOT}/{width}/{folder}/{name}.webp"


def light_copy(content, width):
    """The bytes of a picture's copy `width` px wide. Never enlarged."""
    picture = Image.open(io.BytesIO(content))
    # Kept, or a picture made in another colour space comes out duller.
    profile = picture.info.get("icc_profile")
    picture = picture.convert("RGBA" if picture.has_transparency_data else "RGB")
    if picture.width > width:
        height = round(picture.height * width / picture.width)
        picture = picture.resize((width, height), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    picture.save(buffer, "WEBP", quality=QUALITY, icc_profile=profile)
    return buffer.getvalue()


def store_light_copies(full_name):
    """Make the copies of a picture that was JUST uploaded. Returns the 1280
    one's name, or "" when there is none to make or it failed: a copy is an
    extra, and the upload it follows has already worked."""
    if not light_name(full_name):
        return ""
    try:
        with default_storage.open(full_name, "rb") as handle:
            content = handle.read()
        for width in WIDTHS:
            name = light_name(full_name, width)
            copy = ContentFile(light_copy(content, width))
            # The picture is new, so a copy already under its name is of an
            # older one since deleted.
            if default_storage.exists(name):
                default_storage.delete(name)
            default_storage.save(name, copy)
        return light_name(full_name)
    except Exception:  # pylint: disable=broad-except
        logger.exception("No light copies made of %s", full_name)
        return ""


def copies_in_storage():
    """The names of every copy there is."""
    return {name for width in WIDTHS for folder in FOLDERS for name in files_in(f"{ROOT}/{width}/{folder}")}


def missing_copies():
    """[(picture, [widths it has no copy of])], from listings alone."""
    copies = copies_in_storage()
    missing = []
    for folder in FOLDERS:
        for full in sorted(files_in(folder)):
            widths = [width for width in WIDTHS if light_name(full, width) not in copies]
            if light_name(full) and widths:
                missing.append((full, widths))
    return missing


def unlinked_rows():
    """([(row, name)] to set, how many pictures have no copies yet)."""
    copies = copies_in_storage()
    planned, without = [], 0
    for model in MODELS:
        for row in apps.get_model("calculatorapi", model).objects.exclude(image="").exclude(image__isnull=True):
            names = {light_name(row.image.name, width) for width in WIDTHS}
            if not copies.issuperset(names):
                without += 1
            elif row.light_image != light_name(row.image.name):
                planned.append((row, light_name(row.image.name)))
    return planned, without


def link_light_pictures(dry_run, stdout):
    """Name the copies on every row whose picture has both."""
    planned, without = unlinked_rows()
    verb = "Would link" if dry_run else "Linking"
    stdout.write(f"{verb} {len(planned)} event(s) to their light copies. {without} have none in storage.")
    if dry_run:
        return
    for row, name in planned:
        # save(), not update(): the public payload hangs off the signal.
        row.light_image = name
        row.save(update_fields=["light_image"])
