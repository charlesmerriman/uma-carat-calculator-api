"""
One login to the game: Steam's ticket, the game's session, and the chain of
keys that ties each request to the answer before it.

    SteamSignIn   signs in to Steam and holds a ticket for the game open
    GameSession   starts a game session with that ticket, then asks for
                  partners one at a time

THE CHAIN
---------
Every answer carries the key for the next request, errors included. Two
requests at once, or a second login to the same account, breaks it (code 217).
So one GameSession belongs to one worker, which never asks two things at once.

A LOST ANSWER ENDS THE SESSION. If a request times out we can't know whether
the game moved the chain on, so neither the request nor its key is used again:
the session closes itself, and the worker decides whether to log in afresh.

NOTHING HERE RETRIES. Both classes do one thing once and report how it went.
Every retry rule is in worker.py, where the limits on them can be read in one
place.

Errors carry a short reason such as "timeout" or "217", never a value from a
packet: reasons are logged and shown in health().
"""

import asyncio
import logging
import os
import struct
from dataclasses import dataclass

from partner_lookup.codec import BadPacket, decode_answer, encode_request, next_sid
from partner_lookup.strip import veteran_from

# aiohttp reads answers with compiled C code unless this is set before it is
# imported (both imports below are inside functions, so it always is). A bug in C
# can take the whole process down, and this process is the whole site: one did
# (CVE-2026-69244, fixed in 3.14.3). The Python version can only raise an error,
# which ends one lookup. Slower, which a few small answers a minute never notice.
os.environ.setdefault("AIOHTTP_NO_EXTENSIONS", "1")

GAME_URL = "https://api.games.umamusume.com/umamusume"
START_ROUTE = "/tool/start_session"
LOOKUP_ROUTE = "/practice_race/get_partner_info"
STEAM_APP_ID = 3224770

FOUND = 1


@dataclass(frozen=True)
class Limits:
    """The most time or data any one step may take. Real seconds, so tests of
    a server that hangs pass tiny ones."""

    steam_seconds: float = 45
    game_seconds: float = 20
    close_seconds: float = 5
    # A lookup's answer is about 8 KB. The research client used the same cap
    # for the login's answer, whose size was never written down.
    answer_bytes: int = 1024 * 1024


class SessionError(Exception):
    """Something ended the session. `reason` is short and safe to log."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class LoginFailed(SessionError):
    """Steam or the game refused the login, or it took too long."""


class LostAnswer(SessionError):
    """A request was sent and no readable answer came back."""


@dataclass(frozen=True)
class Answer:
    """The game's reply to one lookup. `veteran` is already stripped."""

    code: int | None
    veteran: dict | None = None


# ── Steam ──────────────────────────────────────────────────────────────────

def wire_ticket(raw, steam_id):
    """The ticket as the game takes it: hex, with our SteamID at byte 12.

    steam.py's bytes(ticket) puts the ticket's first 4 bytes in twice, so the
    SteamID lands at 16. Its own verify() sends the ticket without the extra 4,
    and so did every login that worked. Looking for the SteamID handles both,
    whether or not the library is fixed, and proves whose ticket this is.
    """
    ours = struct.pack("<Q", int(steam_id))
    for extra in (0, 4):
        if raw[extra + 12:extra + 20] == ours:
            return raw[extra:].hex()
    raise LoginFailed("steam_wrong_ticket")


def one_login_client(steam):
    """steam.Client, changed to log in ONCE.

    The library's client reconnects for ever: after a dropped connection, and
    also after Steam REFUSES the login, so a token that has run out would be
    tried every few seconds until the API restarts. Here a second attempt
    raises instead. A session that loses Steam ends, and the worker's own rules
    decide when to try again.
    """

    class SecondLogin(Exception):
        """Not one of the errors the library catches and retries on."""

    class OneLoginClient(steam.Client):
        def __init__(self, **options):
            super().__init__(**options)
            self.signed_in = asyncio.Event()
            self.lost = False

        async def on_login(self):
            self.signed_in.set()

        async def on_disconnect(self):
            self.lost = True

        async def _login(self, login_func, *args, **kwargs):
            tried = False

            async def once(*inner, **options):
                nonlocal tried
                if tried:
                    raise SecondLogin
                tried = True
                try:
                    return await login_func(*inner, **options)
                except Exception as error:
                    # Without this the library waits, then tries again.
                    raise SecondLogin from error

            await super()._login(once, *args, **kwargs)

    return OneLoginClient


async def _settle(task, seconds):
    """Wait for a task to end, cancelling it if it won't. The library catches
    a first cancel to close itself politely, so this may need a second."""
    done, _ = await asyncio.wait({task}, timeout=seconds)
    for _ in range(3):
        if done:
            break
        task.cancel()
        done, _ = await asyncio.wait({task}, timeout=seconds)
    # Reading the error marks it as seen; otherwise asyncio prints it later,
    # with whatever values the library put in it.
    if done and not task.cancelled():
        task.exception()


class SteamSignIn:
    """A Steam login with a ticket for the game, both open until close().

    The ticket is valid only inside the library's `async with` block: outside
    it the account no longer counts as playing. So one task sits inside that
    block for as long as the session lasts, and close() lets it out.
    """

    def __init__(self, refresh_token, steam_id, limits=Limits()):
        self._refresh_token = refresh_token
        self._steam_id = steam_id
        self._limits = limits
        self._client = None
        self._login = None
        self._holder = None
        self._leave = None

    @property
    def alive(self):
        return (
            self._holder is not None
            and not self._client.lost
            and not self._login.done()
            and not self._holder.done()
        )

    async def open(self):
        """Sign in and return the ticket, as hex."""
        import steam  # pylint: disable=import-outside-toplevel

        # The library logs whole messages, and Python prints warnings nobody
        # handles. Ours carry a login, so none of its lines go anywhere.
        library_log = logging.getLogger("steam")
        library_log.propagate = False
        if not library_log.handlers:
            library_log.addHandler(logging.NullHandler())

        # NONE: no chats, friends or trades, which this account has no use for.
        self._client = one_login_client(steam)(intents=steam.Intents.NONE)
        self._leave = asyncio.Event()
        issued = asyncio.get_running_loop().create_future()
        self._login = asyncio.create_task(self._stay_signed_in())
        self._holder = asyncio.create_task(self._hold_ticket(issued))
        await asyncio.wait(
            {issued, self._login, self._holder},
            timeout=self._limits.steam_seconds,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if issued.done():
            return wire_ticket(issued.result(), self._steam_id)
        ended = self._login.done() or self._holder.done()
        raise LoginFailed("steam_refused" if ended else "steam_timeout")

    async def _stay_signed_in(self):
        async with self._client:
            await self._client.login(refresh_token=self._refresh_token)

    async def _hold_ticket(self, issued):
        client = self._client
        await client.signed_in.wait()
        # Steam sends the tokens a ticket is built from just after the login,
        # and the library takes the first without checking there is one.
        while not client._state._game_connect_bytes:  # pylint: disable=protected-access
            await asyncio.sleep(0.1)
        async with client.get_app(STEAM_APP_ID).create_authentication_ticket() as ticket:
            issued.set_result(bytes(ticket))
            await self._leave.wait()

    async def close(self):
        """Hand the ticket back and sign out. Never raises and always ends,
        even when Steam has already gone."""
        if self._client is None:
            return
        self._leave.set()
        # A login that never finished has no ticket to hand back.
        if not self._client.signed_in.is_set():
            self._holder.cancel()
        await _settle(self._holder, self._limits.close_seconds)
        for step in (self._client.close, self._client.http.close):
            try:
                async with asyncio.timeout(self._limits.close_seconds):
                    await step()
            except Exception:
                # Already gone, which is what was wanted.
                pass
        await _settle(self._login, self._limits.close_seconds)


# ── The game ───────────────────────────────────────────────────────────────

async def post(url, headers, body, limits):
    """One POST to the game: (HTTP status, body bytes).

    A new connection each time. A kept one can be closed by the server between
    lookups, which would look like a lost answer and cost a whole login.
    Cookies, redirects and compression are off: the game needs none of them,
    and each is a way for an answer to do something unexpected.
    """
    import aiohttp  # pylint: disable=import-outside-toplevel

    async with aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(force_close=True),
        cookie_jar=aiohttp.DummyCookieJar(),
        auto_decompress=False,
        timeout=aiohttp.ClientTimeout(total=limits.game_seconds),
    ) as http:
        async with http.post(
            url,
            data=body,
            headers=headers,
            allow_redirects=False,
            # The requests that worked carried neither.
            skip_auto_headers=("User-Agent", "Accept"),
        ) as response:
            received = bytearray()
            async for chunk in response.content.iter_chunked(64 * 1024):
                received += chunk
                if len(received) > limits.answer_bytes:
                    raise LostAnswer("too_big")
            return response.status, bytes(received)


class GameSession:  # pylint: disable=too-many-instance-attributes
    """One game session, from login to close. Open it once; a closed or broken
    one is replaced, never reopened."""

    def __init__(self, account, steam, *, send=post, limits=Limits()):
        self._account = account
        self._steam = steam
        self._send = send
        self._limits = limits
        self._ticket = None
        self._sid = account.first_sid
        self._http_headers = {
            **account.http_headers,
            "Content-Type": "application/x-msgpack",
            "Accept-Encoding": "identity",
        }
        self._started = False

    @property
    def is_open(self):
        return self._started and self._steam.alive

    async def open(self):
        """Sign in to Steam, then start a session with the game."""
        self._ticket = await self._steam.open()
        try:
            code, data, stepped = await self._ask(START_ROUTE, self._account.start_body(self._ticket))
        except LostAnswer as error:
            raise LoginFailed(f"start_{error.reason}") from None
        if code != FOUND:
            raise LoginFailed(f"start_{code}")
        if not stepped:
            # No key for the next request: it could only fail.
            raise LoginFailed("start_no_sid")
        # The game says which data version it is on. Going on with the captured
        # one is code 214.
        version = data.get("resource_version") if isinstance(data, dict) else None
        if isinstance(version, (str, int)) and version:
            self._http_headers["res-ver"] = str(version)
        self._started = True

    async def lookup(self, partner_id):
        """Ask for one partner. Raises LostAnswer when no answer came back."""
        body = self._account.lookup_body(partner_id, self._ticket)
        code, data, _ = await self._ask(LOOKUP_ROUTE, body)
        return Answer(code, veteran_from(data) if code == FOUND else None)

    async def close(self):
        self._started = False
        await self._steam.close()

    async def _ask(self, route, payload):
        """(result code, data, whether the key moved on) for one request."""
        try:
            async with asyncio.timeout(self._limits.game_seconds):
                status, raw = await self._send(
                    GAME_URL + route,
                    {**self._http_headers, "sid": self._sid.hex()},
                    encode_request(self._account.native_header, self._sid, payload),
                    self._limits,
                )
            if status != 200:
                raise LostAnswer(f"http_{status}")
            answer = decode_answer(raw, self._account.native_header)
        except Exception as error:
            # Whatever went wrong, the chain can't be trusted any more.
            self._started = False
            if isinstance(error, LostAnswer):
                raise
            if isinstance(error, TimeoutError):
                raise LostAnswer("timeout") from None
            if isinstance(error, BadPacket):
                raise LostAnswer("unreadable") from None
            raise LostAnswer(f"network_{type(error).__name__}") from None

        head = answer.get("data_headers")
        head = head if isinstance(head, dict) else {}
        # Before anything looks at the code: an error answer moves the key on
        # too. One without a sid (208, 217) leaves the last good key in place.
        server_sid = head.get("sid")
        stepped = isinstance(server_sid, str) and server_sid.isascii() and bool(server_sid)
        if stepped:
            self._sid = next_sid(server_sid)
        # HTTP 200 only means an answer came back. The game's verdict is here.
        code = head.get("result_code", answer.get("response_code"))
        return (code if isinstance(code, int) else None), answer.get("data"), stepped
