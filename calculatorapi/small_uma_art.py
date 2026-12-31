"""
Small copies of the layered uma art, for the places that draw an uma small.

An uma's two layers are 360 and 392 px wide and about 130 KB together, and most
of the site draws her at 22 to 130 px. Two copies, the base 192 px wide, are
about 50 KB. They are lossless like the full files (webp_upload.py says why):
only smaller.

192 is 64 px on a phone's 3x screen, the biggest face in a list there. The
foreground is drawn 392/360 as wide as the base, so its copy is as much wider,
and the two run out of pixels at the same size. The site asks for a copy only
where it has enough of them (frontend utils/smallArt.ts, which holds the 192).

A copy sits in a folder of its own under the full file's name:

    umas_layered/base/100101-Special-Week.webp
    umas_layered_small/base/100101-Special-Week.webp

Not inside `umas_layered/`, whose folders are what the linker reads and an
editor picks from. `Uma.small_layer_base` and `small_layer_foreground` hold a
copy's name once it is known to be there, and `small_layers_from_names` sends
them only while they still belong to the full files, so a layer an editor
swaps is drawn full until it has a copy.

WHO MAKES THEM: the script that uploads the art (scripts/upload_layered_umas.py),
an upload in either admin, and `manage.py make_small_uma_art` for files already
in storage. `link_borderless_art --kind layers`, on every deploy, finds the ones
no row names yet.
"""

import io
import logging
from pathlib import PurePosixPath

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from PIL import Image

logger = logging.getLogger(__name__)

SMALL_WIDTHS = {"base": 192, "foreground": 209}
FULL_ROOT = "umas_layered"
SMALL_ROOT = "umas_layered_small"
LAYERS = ("base", "foreground")


def small_name(full_name):
    """Where a layer's small copy lives, or "" for a file that isn't one."""
    parts = PurePosixPath(full_name or "").parts
    if len(parts) != 3 or parts[0] != FULL_ROOT or parts[1] not in LAYERS:
        return ""
    return str(PurePosixPath(SMALL_ROOT, parts[1], parts[2]).with_suffix(".webp"))


def layer_of(name):
    """"base" or "foreground", from a layer's name in storage."""
    return PurePosixPath(name).parts[1]


def small_copy(content, layer):
    """The bytes of a layer's small copy, lossless WebP. Never enlarged."""
    width = SMALL_WIDTHS[layer]
    picture = Image.open(io.BytesIO(content)).convert("RGBA")
    if picture.width > width:
        height = round(picture.height * width / picture.width)
        picture = picture.resize((width, height), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    picture.save(buffer, "WEBP", lossless=True)
    return buffer.getvalue()


def small_layers_from_names(base_name, foreground_name, small_base, small_foreground):
    """Uma.portrait_layers_small from the four stored names, or None unless
    both copies are there and are of these two files."""
    if not (small_base and small_foreground):
        return None
    if (small_base, small_foreground) != (small_name(base_name), small_name(foreground_name)):
        return None
    return {"base": default_storage.url(small_base), "foreground": default_storage.url(small_foreground)}


def store_small_copy(full_name):
    """Make the copy of a layer that was JUST uploaded. Returns its name, or ""
    when there is none to make or it failed: a copy is an extra, and the upload
    it follows has already worked.
    """
    name = small_name(full_name)
    if not name:
        return ""
    try:
        with default_storage.open(full_name, "rb") as handle:
            content = small_copy(handle.read(), layer_of(full_name))
        # The full file is new, so a copy already under its name is of an older
        # file since deleted.
        if default_storage.exists(name):
            default_storage.delete(name)
        return default_storage.save(name, ContentFile(content))
    except Exception:  # pylint: disable=broad-except
        logger.exception("No small copy made of %s", full_name)
        return ""


def files_in(folder):
    """The names of the files right inside a storage folder, with the folder."""
    try:
        _folders, names = default_storage.listdir(folder)
    except FileNotFoundError:
        # Local storage raises for a folder never made; the Space lists nothing.
        return set()
    return {f"{folder}/{name}" for name in names if name}


def missing_copies():
    """[(full name, copy name)] for every layer in storage with no small copy.
    Four listings, however many files."""
    missing = []
    for layer in LAYERS:
        copies = files_in(f"{SMALL_ROOT}/{layer}")
        for full in sorted(files_in(f"{FULL_ROOT}/{layer}")):
            name = small_name(full)
            if name not in copies:
                missing.append((full, name))
                # A .png and a .webp of one name share a copy: made once.
                copies.add(name)
    return missing
