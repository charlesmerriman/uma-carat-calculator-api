"""
The game account's secret: what it looks like, and reading it.

THE FORMAT (the PARTNER_LOOKUP_ACCOUNT setting)
-----------------------------------------------
One line of base64. Inside it is JSON with three keys, all copied unchanged
from ONE decrypted capture of the account's normal login (`tool/start_session`):

    {
      "native_header_hex": "<328 hex characters: the 164-byte header>",
      "request":           {<the login request's body, every field>},
      "forwarded_headers": {<the login request's HTTP headers>}
    }

In Python, with `capture` being that decrypted JSON:

    keys = ("native_header_hex", "request", "forwarded_headers")
    kept = {key: capture[key] for key in keys}
    print(base64.b64encode(json.dumps(kept).encode()).decode())

- The capture's `response` is not needed and should be left out.
- `request.steam_session_ticket` is ignored: every login gets a fresh one.
- `forwarded_headers` names start with "x-hachimi-" in a capture. That prefix
  is optional here, and headers other than HEADER_NAMES are ignored.
- A bytes value is written {"bytes_hex": "..."}, as the capture tool does.

It is a login. It belongs in DigitalOcean's encrypted settings and nowhere
else: never a repo, a log line or Discord. Every error below names the part
that is wrong and never shows its value.
"""

import base64
import json
from dataclasses import dataclass, field

from partner_lookup.codec import HEADER_BYTES, SID_AT

# The HTTP headers the game reads besides `sid`. It refused requests without
# the first three (code 501); the last two were in every request that worked.
HEADER_NAMES = ("app-ver", "res-ver", "device", "device-subtype", "viewerid")
CAPTURE_PREFIX = "x-hachimi-"

# In the login's body and in no other request's.
START_ONLY = ("attestation_type", "device_token")


class BadSecret(Exception):
    """A secret that can't be used. The message is safe to log."""


@dataclass(frozen=True)
class Account:
    """The parsed secret. repr=False on every field: a dataclass prints its
    values by default, and a traceback or a log line must not."""

    native_header: bytes = field(repr=False)
    request: dict = field(repr=False)
    http_headers: dict = field(repr=False)

    @property
    def steam_id(self):
        return self.request["steam_id"]

    @property
    def first_sid(self):
        """The key a login starts from: the one in the captured header."""
        return self.native_header[SID_AT]

    def start_body(self, ticket):
        return {**self.request, "steam_session_ticket": ticket}

    def lookup_body(self, partner_id, ticket):
        common = {key: value for key, value in self.request.items() if key not in START_ONLY}
        return {
            **common,
            "steam_session_ticket": ticket,
            # The game's own client sends a number here. Everywhere else in
            # our code an id is text, because one can start with a 0.
            "partner_id": int(partner_id),
            # Must be present and empty: leaving it out is code 102.
            "register_time": "",
        }


def _restore(value):
    """Undo the capture tool's {"bytes_hex": ...} for bytes JSON can't hold."""
    if isinstance(value, dict):
        if set(value) == {"bytes_hex"}:
            return bytes.fromhex(value["bytes_hex"])
        return {key: _restore(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_restore(item) for item in value]
    return value


def _headers(raw):
    lowered = {str(name).lower().removeprefix(CAPTURE_PREFIX): value for name, value in raw.items()}
    kept = {}
    for name in HEADER_NAMES:
        value = lowered.get(name)
        if not isinstance(value, str) or not value.isprintable() or not value:
            raise BadSecret(f"forwarded_headers has no usable {name}")
        kept[name] = value
    return kept, lowered.get("sid")


def read_account(text):
    """The Account in the setting's text, or BadSecret."""
    try:
        # "".join(split()): a pasted value often picks up line breaks.
        secret = json.loads(base64.b64decode("".join(text.split()), validate=True))
        header = bytes.fromhex(secret["native_header_hex"])
        request = _restore(secret["request"])
        raw_headers = dict(secret["forwarded_headers"])
    except Exception as error:
        # `from None`: the original can quote the secret.
        raise BadSecret(f"not base64 of the three expected keys ({type(error).__name__})") from None

    if len(header) != HEADER_BYTES:
        raise BadSecret(f"native_header_hex is {len(header)} bytes, not {HEADER_BYTES}")
    if not isinstance(request, dict):
        raise BadSecret("request is not an object")
    if not isinstance(request.get("viewer_id"), int) or not request["viewer_id"]:
        raise BadSecret("request has no viewer_id")
    steam_id = request.get("steam_id")
    if not isinstance(steam_id, str) or not steam_id.isdecimal() or len(steam_id) != 17:
        raise BadSecret("request has no 17-digit steam_id")
    headers, captured_sid = _headers(raw_headers)
    # Both came from one request, so they match unless two captures got mixed.
    if captured_sid is not None and captured_sid != header[SID_AT].hex():
        raise BadSecret("native_header_hex and forwarded_headers are from different captures")
    return Account(native_header=header, request=request, http_headers=headers)


def read_steam_token(token):
    """(steam id, end date as a Unix time) from a Steam refresh token.

    A Steam token is a JWT: three base64 parts, the middle one readable JSON.
    Its signature is not checked, because only Steam can: this reads our own
    token to see whose it is and when it stops working.
    """
    try:
        middle = token.strip().split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(middle + "=" * (-len(middle) % 4)))
        return str(claims["sub"]), int(claims["exp"])
    except Exception as error:
        raise BadSecret(f"the Steam refresh token can't be read ({type(error).__name__})") from None
