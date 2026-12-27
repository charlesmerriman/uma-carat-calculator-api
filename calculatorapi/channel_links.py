"""
A content creator's one link: a YouTube or Twitch channel, and nothing else.

THE PASTED TEXT IS NEVER KEPT
-----------------------------
clean() reads the address somebody pasted, takes the channel's name out of it,
and builds a NEW address from that name. What comes out is one of exactly three
shapes, each a constant followed by a name made only of allowed characters:

    https://www.youtube.com/@<handle>
    https://www.youtube.com/channel/UC<22 characters>
    https://www.twitch.tv/<name>

So a trick in the pasted text has nowhere to survive to: not a look-alike host,
a user name before an @, a port, a redirect in the query, a second address after
a line break. describe() holds the other end to the same rule: it answers for a
stored address only when clean() would give that address back unchanged, so a
row changed by hand in the database shows nothing instead of whatever is in it.

Written as one strict pattern and not with urllib, which forgives what this must
refuse (it drops tabs and line breaks inside an address, for one).

The site never contacts YouTube or Twitch. Whether the channel exists, and whose
it is, is checked by staff before they mark somebody a creator.
"""

import re
import unicodedata
from urllib.parse import unquote

YOUTUBE = "youtube"
TWITCH = "twitch"

NOT_A_CHANNEL = "Use your YouTube or Twitch channel link, like youtube.com/@name or twitch.tv/name."

# Longer than any real channel link, a percent-encoded name and tracking
# parameters included.
_LONGEST_PASTE = 2000

_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
_TWITCH_HOSTS = {"twitch.tv", "www.twitch.tv", "m.twitch.tv"}

# An optional scheme, a host of plain letters, digits, dots and hyphens, then a
# path. There is no room in it for a user name, a password or a port, and
# re.ASCII keeps case folding from accepting a look-alike letter.
_ADDRESS = re.compile(r"(?:https?://)?([a-z0-9.-]+)/([^?#]*)(?:[?#].*)?", re.IGNORECASE | re.ASCII)

_YOUTUBE_CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}", re.ASCII)
# YouTube's own longest handle. It may use letters and digits of any script.
_LONGEST_HANDLE = 30
_HANDLE_PUNCTUATION = "_-.\u00b7"
# Letters and marks, as Unicode sorts them, that draw nothing: Hangul fillers,
# variation selectors and the like. Two names that differ only by one would
# look the same.
_INVISIBLE = {
    0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F, 0x3164, 0xFFA0,
    *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0),
}

# Twitch gives no official rule for the shortest name, so only the longest and
# the characters are held to.
_TWITCH_NAME = re.compile(r"[A-Za-z0-9_]{1,25}", re.ASCII)
# Twitch's own pages, which sit where a channel's name would.
_TWITCH_PAGES = {
    "activate", "affiliate", "bits", "broadcast", "clip", "clips", "collection", "collections", "dashboard",
    "directory", "downloads", "drops", "embed", "event", "events", "following", "friends", "inventory", "jobs",
    "legal", "login", "logout", "messages", "moderator", "p", "partner", "payments", "popout", "prime", "privacy",
    "products", "redeem", "search", "settings", "signup", "store", "subs", "subscriptions", "team", "teams",
    "turbo", "u", "user", "video", "videos", "wallet",
}
# twitch.tv/<name>/clip/<id> is a clip, and /v/ and /video/ one recording.
_TWITCH_NOT_THE_CHANNEL = {"clip", "v", "video"}


class NotAChannel(ValueError):
    """What was pasted isn't a YouTube or Twitch channel. The message is shown
    to the person as is, and is the same whatever was wrong."""

    def __init__(self):
        super().__init__(NOT_A_CHANNEL)


def clean(text):
    """The channel `text` points at, as an address built here. "" for blank.
    Raises NotAChannel for anything else. Cleaning a cleaned address gives it
    back unchanged."""
    text = text.strip()
    if not text:
        return ""
    if len(text) > _LONGEST_PASTE or any(_never_in_an_address(char) for char in text):
        raise NotAChannel()
    match = _ADDRESS.fullmatch(text)
    if match is None:
        raise NotAChannel()
    host, parts = match[1].lower(), match[2].split("/")
    if host in _YOUTUBE_HOSTS:
        return _youtube(parts)
    if host in _TWITCH_HOSTS:
        return _twitch(parts)
    raise NotAChannel()


def describe(url):
    """{"platform", "label", "url"} for a stored address, or None when there is
    none, or it isn't one clean() makes. `label` is the name as the platform
    writes it, blank for a YouTube address that carries only an id. Never
    "handle", which in this API means the account's private username."""
    try:
        if not url or clean(url) != url:
            return None
    except NotAChannel:
        return None
    name = url.rsplit("/", 1)[1]
    if url.startswith("https://www.twitch.tv/"):
        return {"platform": TWITCH, "label": name, "url": url}
    return {"platform": YOUTUBE, "label": name if name.startswith("@") else "", "url": url}


def _never_in_an_address(char):
    """A backslash (browsers read it as a slash), any space, and every control,
    invisible or unassigned character."""
    return char == "\\" or unicodedata.category(char)[0] in "CZ"


def _youtube(parts):
    if parts[0] == "channel" and len(parts) > 1 and _YOUTUBE_CHANNEL_ID.fullmatch(parts[1]):
        return f"https://www.youtube.com/channel/{parts[1]}"
    try:
        # Once: a name that still holds a % afterwards fails the check below.
        name = unquote(parts[0], errors="strict")
    except UnicodeDecodeError as error:
        raise NotAChannel() from error
    # NFC so the same name typed on two devices is stored the same way.
    handle = unicodedata.normalize("NFC", name[1:])
    if not name.startswith("@") or not _is_handle(handle):
        raise NotAChannel()
    return f"https://www.youtube.com/@{handle}"


def _is_handle(handle):
    """Letters, marks and digits of any script, and the few signs YouTube
    allows, with at least one letter or digit."""
    if not handle or len(handle) > _LONGEST_HANDLE:
        return False
    kinds = {unicodedata.category(char)[0] for char in handle if char not in _HANDLE_PUNCTUATION}
    return (
        kinds <= {"L", "M", "N"}
        and bool(kinds & {"L", "N"})
        and not any(ord(char) in _INVISIBLE for char in handle)
    )


def _twitch(parts):
    name = parts[0].lower()
    if not _TWITCH_NAME.fullmatch(name) or name in _TWITCH_PAGES:
        raise NotAChannel()
    if len(parts) > 1 and parts[1].lower() in _TWITCH_NOT_THE_CHANNEL:
        raise NotAChannel()
    return f"https://www.twitch.tv/{name}"
