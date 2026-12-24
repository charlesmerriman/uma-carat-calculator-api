"""
Looks up another player's veteran by her 9-digit Partner ID, by asking the
game's own server (notes/partner-lookup-plan.md).

THE WHOLE INTERFACE, none of which ever waits on the game:

    submit(partner_id) -> Lookup    ask for an ID; raises Unavailable, QueueFull
    read(partner_id)   -> Lookup    how it is getting on (.status, .veteran)
    is_available()     -> bool      would submit() take a new ID now?
    health()           -> dict      ready for JSON; nothing about a person

    configure(...)                  called once, by CalculatorapiConfig.ready()

INSIDE
    account.py  the account's secret      codec.py   the packet format
    session.py  one login to the game     strip.py   takes her owner off her
    worker.py   the thread, the list and every retry rule

NOTHING HERE IMPORTS DJANGO, and nothing may: if lookups ever trouble the site,
this folder moves to the Discord bot as it is. Settings are passed in.

NOTHING STARTS UNTIL SOMEONE LOOKS SOMEONE UP. configure() only reads the
settings, so a management command, a migration or a test never logs in. The
Steam library, msgpack and cryptography are imported on that first lookup too,
so everything else runs where they aren't installed.
"""

import importlib.util
import logging
from datetime import datetime, timezone

from partner_lookup.account import BadSecret, read_account, read_steam_token
from partner_lookup.session import GameSession, SteamSignIn
from partner_lookup.worker import Lookup, QueueFull, Unavailable, UNKNOWN, Worker

__all__ = [
    "Lookup", "QueueFull", "Unavailable", "configure", "health", "is_available", "read", "submit",
]

logger = logging.getLogger(__name__)

_LIBRARIES = ("steam", "aiohttp", "msgpack", "cryptography")


class _Setup:  # pylint: disable=too-few-public-methods
    """What configure() worked out. `worker` is None while lookups are off
    ("off") or can't run ("incomplete")."""

    state = "off"
    worker = None
    token_ends = None


def configure(*, enabled, refresh_token="", account="", make_session=None, clock=None):
    """Read the settings. Starts nothing, and never raises: a mistyped secret
    turns lookups off, it doesn't stop the site from booting.

    `make_session` and `clock` are for tests.
    """
    _Setup.state, _Setup.worker, _Setup.token_ends = "off", None, None
    if not enabled:
        return
    _Setup.state = "incomplete"
    try:
        missing = [name for name in _LIBRARIES if importlib.util.find_spec(name) is None]
        if missing:
            raise BadSecret(f"not installed: {', '.join(missing)}")
        if not refresh_token or not account:
            raise BadSecret("the Steam refresh token or the account is blank")
        token_owner, ends = read_steam_token(refresh_token)
        _Setup.token_ends = datetime.fromtimestamp(ends, timezone.utc)
        game_account = read_account(account)
        if token_owner != game_account.steam_id:
            raise BadSecret("the Steam token and the account are from different Steam accounts")
    except BadSecret as error:
        logger.error("Partner lookups are off: %s", error)
        return

    def new_session():
        return GameSession(game_account, SteamSignIn(refresh_token.strip(), game_account.steam_id))

    _Setup.worker = Worker(make_session or new_session, clock)
    _Setup.state = "ready"


def is_available():
    """Whether submit() would take a new ID now, the list being full aside.
    False while off, incomplete, or resting after a failure."""
    return _Setup.worker is not None and _Setup.worker.is_available()


def submit(partner_id):
    """Ask for a Partner ID (a string of exactly 9 digits; anything else is a
    ValueError). Asking again while it waits, or within 10 minutes of its
    answer, shares the one lookup."""
    if _Setup.worker is None:
        raise Unavailable
    return _Setup.worker.submit(partner_id)


def read(partner_id):
    """How a Partner ID is getting on. "unknown" if it was never asked for or
    has been forgotten. `veteran` is a copy, so the caller may change it."""
    if _Setup.worker is None:
        return Lookup(partner_id, UNKNOWN)
    return _Setup.worker.read(partner_id)


def health():
    """state          off, incomplete, asleep, signing_in, running, backing_off
    waiting        how many are on the list, the one being asked included
    last_success   when the game last gave an answer, or None
    failures       {"217": 2, "timeout": 1}, since the process started
    memory_mb      the process before the client first started and just after it
                   first signed in
    steam_token_expires   when someone has to make a new Steam token
    """
    report = _Setup.worker.health() if _Setup.worker else {
        "state": _Setup.state,
        "waiting": 0,
        "last_success": None,
        "failures": {},
        "memory_mb": {"before": None, "after": None},
    }
    report["steam_token_expires"] = _Setup.token_ends and _Setup.token_ends.isoformat()
    return report
