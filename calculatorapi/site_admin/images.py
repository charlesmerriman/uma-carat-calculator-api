"""
The picture library on the site: list a folder of the media bucket, and
upload a new picture into one, so an editor can pick it.

The Django admin's own picker (admin_image_picker.py, image_library.py) is
the model: the same folder allow-list (every ImageField's `upload_to`), the
same cached listing, and a picked picture is saved onto a record by its
storage key, through the record's own form (engine.py sends the
`<field>-library-key` the admin's picker form reads).

AN UPLOAD
---------
Goes straight into the folder, the way the Django admin stores an upload, and
comes back as a key to pick. Checked first: a folder this account may use (it
can add or change a table with a picture in that folder), at most 8 MB, a real
image that Pillow can open, and an image file ending. The layered uma art is
stored as lossless WebP, as the model does for a Django admin upload
(webp_upload.py): a foreground PNG is ~18 times the size for the same pixels.
An event's picture is stored as it came, with light copies beside it
(light_pictures.py).
"""

import io
import os
from pathlib import PurePosixPath

from django.apps import apps
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import models
from django.utils.text import get_valid_filename
from PIL import Image

from ..light_pictures import store_light_copies
from ..small_uma_art import store_small_copy
from ..image_library import (
    IMAGE_EXTENSIONS, image_prefixes, invalidate, list_images, listing_is_cached, normalize_prefix,
)
from . import access
from .engine import EngineError

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
# The folders whose pictures are stored as lossless WebP (models/uma.py).
WEBP_FOLDERS = frozenset({"umas_layered/base/", "umas_layered/foreground/"})


def _models_using(prefix):
    found = []
    for model in apps.get_app_config("calculatorapi").get_models():
        for field in model._meta.get_fields():  # pylint: disable=protected-access
            if (isinstance(field, models.ImageField) and isinstance(field.upload_to, str)
                    and normalize_prefix(field.upload_to) == prefix):
                found.append(model)
                break
    return found


def _folder(request, raw):
    """The folder, normalised, if it is a picture folder this account may use."""
    prefix = normalize_prefix(raw)
    if prefix not in image_prefixes():
        raise EngineError(400, "That isn't a picture folder.", folders=sorted(image_prefixes()))
    if not any(
        access.can(request, model, access.CHANGE) or access.can(request, model, access.ADD)
        for model in _models_using(prefix)
    ):
        raise EngineError(404, "Not found.")
    return prefix


def listing(request, raw_prefix, refresh=False):
    prefix = _folder(request, raw_prefix)
    pictures = list_images(prefix, force_refresh=refresh)
    return {
        "prefix": prefix,
        "images": pictures,
        "available": bool(pictures) or listing_is_cached(prefix),
    }


def upload(request, raw_prefix, upload_file):
    prefix = _folder(request, raw_prefix)
    if upload_file is None:
        raise EngineError(400, "Choose a picture to upload.")
    if upload_file.size > MAX_UPLOAD_BYTES:
        raise EngineError(400, "That picture is over 8 MB.")
    name = get_valid_filename(os.path.basename(upload_file.name or ""))
    if not name.lower().endswith(IMAGE_EXTENSIONS):
        raise EngineError(400, "That file isn't a picture (png, jpg, webp, gif or avif).")
    content = upload_file.read()
    try:
        picture = Image.open(io.BytesIO(content))
        picture.load()
    except (OSError, ValueError) as exc:
        raise EngineError(400, "That file isn't a picture we can read.") from exc
    if prefix in WEBP_FOLDERS and not name.lower().endswith(".webp"):
        buffer = io.BytesIO()
        picture.convert("RGBA").save(buffer, "WEBP", lossless=True)
        content = buffer.getvalue()
        name = PurePosixPath(name).with_suffix(".webp").name
    key = default_storage.save(f"{prefix}{name}", ContentFile(content))
    if prefix in WEBP_FOLDERS:
        # The uma this is picked for is linked to it by the next deploy.
        store_small_copy(key)
    # An event's picture. The record it is picked for names the copies as it is
    # saved (LightPicture.use_copy_in_storage).
    store_light_copies(key)
    invalidate(prefix)
    return {"key": key, "url": default_storage.url(key)}
