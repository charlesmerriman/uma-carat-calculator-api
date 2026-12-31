"""
The pictures of a changelog entry: files in calculatorapi/static/changelog/.

An entry's `notes` name one by its file name, `![what it shows](name.webp)`, on a
line of its own (changelog_notes.py says where that line may stand). This module
is the half that needs the files: are they there, are they small enough, and
what do the page and Discord need to know about them.

WHY THE FILES LIVE HERE
-----------------------
* **Beside changelog.yaml**, so one commit holds the entry and its picture, and
  the check of the one can see the other. Nobody uploads anything.
* **Not in the website's repo.** Its address answers a file it doesn't have with
  the site's own page and a 200, which the edge then keeps for a day. A picture
  asked for a moment too early would stay broken. /static answers with a 404.
* **Not in the Space.** Nothing loads content into production.

`collectstatic` gives each file a name with its fingerprint in it, and browsers
keep that for good. DISCORD NEVER GETS THIS ADDRESS: `sync_changelog` posts
before the new release answers requests, so the release that is still up would be
asked for a file it doesn't have. The post carries the file itself
(changelog_discord.py).

A SHIPPED FILE IS NEVER CHANGED: a better picture gets a new name. The notes
would read the same otherwise, so the sync would see no change and Discord would
keep the old one.
"""

from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.templatetags.static import static
from PIL import Image

from calculatorapi import changelog_notes

DIRECTORY = Path(settings.BASE_DIR) / "calculatorapi" / "static" / "changelog"

# These files are public and in git for good. The page draws a picture at most
# about 700 px wide, so this is sharp on any screen and still worth opening.
MAX_SIDE = 2000
MAX_BYTES = 300 * 1024

_FORMATS = {".webp": "WEBP", ".png": "PNG", ".jpg": "JPEG"}


@lru_cache(maxsize=256)
def _read(path):
    """(format, width, height) of the picture at `path`, from its first bytes.
    Raises when there is none; a failure is not remembered."""
    with Image.open(path) as image:
        return image.format, image.width, image.height


def file_problem(name):
    """What is wrong with the file `name`, or None."""
    path = DIRECTORY / name
    try:
        size = path.stat().st_size
        kind, width, height = _read(path)
    except FileNotFoundError:
        return f'there is no picture "{name}" in calculatorapi/static/changelog/'
    except (OSError, Image.DecompressionBombError):  # one that isn't a picture is an OSError
        return f'the picture "{name}" can\'t be read'
    if kind != _FORMATS[path.suffix]:
        return f'the picture "{name}" is really a {kind} file'
    if size > MAX_BYTES:
        return f'the picture "{name}" is over {MAX_BYTES // 1024} KB'
    if max(width, height) > MAX_SIDE:
        return f'the picture "{name}" is over {MAX_SIDE} px on its long side'
    return None


def notes_problems(notes):
    """Everything wrong with an entry's `notes`, words and picture files: the
    one check of changelog.yaml, the Django admin and Admin mode."""
    problems = changelog_notes.parse(notes)[1]
    for picture in changelog_notes.pictures(notes):
        problem = file_problem(picture.name)
        if problem:
            problems.append(f"notes line {picture.line}: {problem}")
    return problems


def for_page(notes):
    """{file name: its address and size} for the pictures in `notes`. The size
    lets the page keep a picture's room before it loads.

    A picture whose file isn't here is left out, and the page draws nothing for
    it: in the minutes of a deploy, the release before this one already reads the
    new entry from the database."""
    found = {}
    for picture in changelog_notes.pictures(notes):
        try:
            _, width, height = _read(DIRECTORY / picture.name)
            # Raises ValueError for a file collectstatic hasn't seen.
            src = static(f"changelog/{picture.name}")
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
        found[picture.name] = {"src": src, "width": width, "height": height}
    return found


def first(notes):
    """The first picture in `notes` whose file can be read, as (name, words, its
    bytes), or None."""
    for picture in changelog_notes.pictures(notes):
        try:
            return picture.name, picture.words, (DIRECTORY / picture.name).read_bytes()
        except OSError:
            continue
    return None
