"""
The Partner ID client (partner_lookup/), against a fake game server and a fake
Steam. Nothing here reaches either one, and every id, name, key and packet is
made up.

The fake game server reads the real packets and keeps its own copy of the key
chain, so a client that gets the chain wrong is refused with 217, as it would
be for real.
"""
# pylint: disable=protected-access

import asyncio
import base64
import contextlib
import importlib.util
import json
import os
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock, skipUnless

from django.conf import settings
from django.urls import reverse

import partner_lookup
from calculatorapi.models import CustomUser
from calculatorapi.tests.base import CalculatorTestCase
from partner_lookup import account as account_module
from partner_lookup import codec, session, strip, worker

HAS_LIBRARIES = all(importlib.util.find_spec(name) for name in partner_lookup._LIBRARIES)
needs_libraries = skipUnless(HAS_LIBRARIES, "pip install -r requirements.txt for the Partner ID client")

STEAM_ID = "76561190000000001"
TICKET = "aa" * 40
HEADER = bytes(range(52)) + b"\x11" * 16 + b"\x22" * 16 + b"\x33" * 32 + b"\x44" * 48
TOKEN_ENDS = 1_900_000_000

HER = "100000001"
OTHER = "100000002"

DATA = {
    "practice_partner_info": {
        "viewer_id": 111,
        "owner_viewer_id": 111,
        "card_id": 100101,
        "speed": 1200,
        "succession_chara_array": [
            {"card_id": 100201, "owner_viewer_id": 222, "factor_info_array": [{"factor_id": 101}]},
        ],
    },
    "practice_partner_owner_info": {"owner_viewer_id": 111, "owner_name": "Made Up Trainer"},
}


def jwt(**claims):
    middle = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"head.{middle}.signature"


def capture(**changes):
    """An account's capture, in the shape partner_lookup/account.py documents."""
    return {
        "native_header_hex": HEADER.hex(),
        "request": {
            "viewer_id": 333, "steam_id": STEAM_ID, "steam_session_ticket": "stale",
            "device": 4, "attestation_type": 0, "device_token": None,
        },
        "forwarded_headers": {
            "X-Hachimi-App-Ver": "1.0.0", "X-Hachimi-Res-Ver": "100", "X-Hachimi-Device": "4",
            "X-Hachimi-Device-Subtype": "1", "X-Hachimi-Viewerid": "333",
            "X-Hachimi-Sid": HEADER[52:68].hex(), "X-Hachimi-Request-Id": "ignored",
        },
        **changes,
    }


def secret(**changes):
    return base64.b64encode(json.dumps(capture(**changes)).encode()).decode()


class FakeClock:
    """Time that moves only when something sleeps or a test calls advance()."""

    def __init__(self):
        self.time = 1000.0

    def now(self):
        return self.time

    wall = staticmethod(worker.Clock.wall)

    def advance(self, seconds):
        self.time += seconds

    async def sleep(self, seconds):
        self.advance(seconds)
        await asyncio.sleep(0)

    async def wait(self, event, seconds):
        until = self.time + seconds
        while not event.is_set() and self.time < until:
            await asyncio.sleep(0.001)


class FakeSteam:
    """Stands in for SteamSignIn. `game` counts its logins."""

    def __init__(self, game):
        self.game = game
        self.alive = False

    async def open(self):
        self.game.steam_logins += 1
        if self.game.steam_refuses:
            raise session.LoginFailed("steam_refused")
        self.alive = True
        self.game.signed_in += 1
        self.game.most_signed_in = max(self.game.most_signed_in, self.game.signed_in)
        return TICKET

    async def close(self):
        if self.alive:
            self.alive = False
            self.game.while_leaving()
            await asyncio.sleep(0.01)
            self.game.signed_in -= 1
            self.game.steam_logouts += 1


class FakeGame:  # pylint: disable=too-many-instance-attributes
    """The game's server. `script` holds what the next lookups do: a result
    code, "hang", "drop" or "garbage". An empty script means found."""

    def __init__(self, clock=None, script=()):
        self.clock = clock
        self.script = list(script)
        self.start_code = 1
        self.steam_refuses = False
        self.silent_starts = 0  # how many session starts get no answer
        self.steam_logins = self.steam_logouts = self.starts = 0
        self.signed_in = self.most_signed_in = 0
        self.while_leaving = lambda: None
        self.lookups = []  # (partner_id, when, body, HTTP headers)
        self.expected = None
        self.sids = 0

    def session(self, limits=session.Limits(game_seconds=0.05, close_seconds=0.05)):
        return session.GameSession(
            account_module.read_account(secret()), FakeSteam(self), send=self.send, limits=limits,
        )

    def reply(self, code, data=None, with_sid=True):
        head = {"result_code": code}
        if with_sid:
            self.sids += 1
            head["sid"] = f"{self.sids:042x}"  # 42 hex characters, as the game writes them
            self.expected = codec.next_sid(head["sid"])
        answer = {"response_code": code, "data_headers": head, "data": data}
        return 200, base64.b64encode(codec._seal(answer, HEADER))

    async def send(self, url, headers, body, _limits):
        wire = base64.b64decode(body)
        header, sealed = wire[4:168], wire[168:]
        payload = codec._unseal(sealed, header)
        assert headers["sid"] == header[52:68].hex(), "the two copies of the key differ"
        if url.endswith(session.START_ROUTE):
            self.starts += 1
            assert header[52:68] == HEADER[52:68], "a login starts from the captured key"
            assert payload["steam_session_ticket"] == TICKET
            if self.starts <= self.silent_starts:
                await asyncio.Event().wait()
            return self.reply(self.start_code, {"resource_version": "200"})
        self.lookups.append((payload["partner_id"], self.clock and self.clock.now(), payload, headers))
        if header[52:68] != self.expected:
            return self.reply(217, with_sid=False)
        step = self.script.pop(0) if self.script else 1
        if step == "hang":
            await asyncio.Event().wait()
        if step == "drop":
            raise ConnectionResetError
        if step == "garbage":
            return 200, b"not a packet"
        # What the research saw: these two carry no new key.
        return self.reply(step, DATA if step == 1 else None, with_sid=step not in (208, 217))


# ── The packet, the secret, the stripping ──────────────────────────────────

@needs_libraries
class CodecTests(CalculatorTestCase):

    def test_a_request_unpacks_to_the_documented_layout(self):
        # Unpacked by hand rather than with codec's own reverse, so a mistake
        # made the same way in both directions still shows.
        from cryptography.hazmat.primitives.ciphers import (  # pylint: disable=import-outside-toplevel
            Cipher, algorithms, modes,
        )
        import msgpack  # pylint: disable=import-outside-toplevel
        wire = base64.b64decode(codec.encode_request(HEADER, b"\x55" * 16, {"partner_id": 7}))
        self.assertEqual(struct.unpack_from("<I", wire)[0], 164)
        header, sealed, key = wire[4:168], wire[168:-32], wire[-32:]
        self.assertEqual(header[:52], HEADER[:52])
        self.assertEqual(header[52:68], b"\x55" * 16)
        self.assertEqual(header[68:84], HEADER[68:84])
        self.assertNotEqual(header[84:116], HEADER[84:116])
        self.assertEqual(header[116:], HEADER[116:])
        plain = Cipher(algorithms.AES(key), modes.CBC(b"2222222222222222")).decryptor().update(sealed)
        size = struct.unpack_from("<I", plain)[0]
        self.assertEqual(msgpack.unpackb(plain[4:4 + size]), {"partner_id": 7})

    def test_round_trip(self):
        payload = {"text": "ウマ", "none": None, "deep": [{"n": 1}], "bytes": b"\x00\x01"}
        self.assertEqual(codec.decode_answer(base64.b64encode(codec._seal(payload, HEADER)), HEADER), payload)

    def test_no_two_requests_are_alike(self):
        self.assertNotEqual(*(codec.encode_request(HEADER, b"\x55" * 16, {}) for _ in range(2)))

    def test_anything_unreadable_is_a_bad_packet(self):
        good = codec._seal({"a": 1}, HEADER)
        bad = [b"", b"%%%", base64.b64encode(b"short"), base64.b64encode(good[:-1]),
               base64.b64encode(good[:-32] + bytes(32)), base64.b64encode(codec._seal([1], HEADER))]
        for raw in bad:
            with self.subTest(raw=raw[:12]), self.assertRaises(codec.BadPacket):
                codec.decode_answer(raw, HEADER)


class KeyStepTests(CalculatorTestCase):

    def test_the_sid_is_hashed_as_text(self):
        # A made-up sid and its next key, worked out outside this code.
        self.assertEqual(
            codec.next_sid("0123456789abcdef0123456789abcdef0123456789").hex(),
            "7b266beda9bd56348622757ba3de6a38",
        )


class AccountTests(CalculatorTestCase):

    def test_reads_a_capture(self):
        account = account_module.read_account(secret())
        self.assertEqual(account.steam_id, STEAM_ID)
        self.assertEqual(account.first_sid, HEADER[52:68])
        self.assertEqual(account.http_headers, {
            "app-ver": "1.0.0", "res-ver": "100", "device": "4", "device-subtype": "1", "viewerid": "333",
        })

    def test_line_breaks_from_pasting_are_fine(self):
        text = secret()
        self.assertEqual(account_module.read_account(f" {text[:50]}\n{text[50:]}\n").steam_id, STEAM_ID)

    def test_bodies(self):
        account = account_module.read_account(secret())
        start = account.start_body("fresh")
        self.assertEqual(start["steam_session_ticket"], "fresh")
        self.assertIn("device_token", start)
        lookup = account.lookup_body("012345678", "fresh")
        self.assertEqual(lookup["partner_id"], 12345678)
        self.assertEqual(lookup["register_time"], "")
        self.assertNotIn("device_token", lookup)
        self.assertNotIn("attestation_type", lookup)

    def test_a_bad_secret_is_named_and_never_quoted(self):
        good = capture()
        cases = {
            "not base64": "%%%",
            "native_header_hex is": secret(native_header_hex="00" * 10),
            "viewer_id": secret(request={**good["request"], "viewer_id": 0}),
            "steam_id": secret(request={**good["request"], "steam_id": "12"}),
            "app-ver": secret(forwarded_headers={}),
            "different captures": secret(
                forwarded_headers={**good["forwarded_headers"], "X-Hachimi-Sid": "00" * 16}),
        }
        for expected, text in cases.items():
            with self.subTest(expected):
                with self.assertRaises(account_module.BadSecret) as caught:
                    account_module.read_account(text)
                self.assertIn(expected, str(caught.exception))
                self.assertNotIn(STEAM_ID, str(caught.exception))

    def test_printing_an_account_shows_nothing(self):
        self.assertNotIn(STEAM_ID, repr(account_module.read_account(secret())))

    def test_steam_token(self):
        self.assertEqual(
            account_module.read_steam_token(jwt(sub=STEAM_ID, exp=TOKEN_ENDS)), (STEAM_ID, TOKEN_ENDS))
        for bad in ("", "a.b", "a.b.c", jwt(sub=STEAM_ID)):
            with self.subTest(bad), self.assertRaises(account_module.BadSecret):
                account_module.read_steam_token(bad)


class StripTests(CalculatorTestCase):

    def test_nobody_is_left_at_any_depth(self):
        veteran = strip.veteran_from(DATA)
        self.assertEqual(veteran, {
            "card_id": 100101,
            "speed": 1200,
            "succession_chara_array": [{"card_id": 100201, "factor_info_array": [{"factor_id": 101}]}],
        })

    def test_her_owners_name_goes_wherever_the_game_puts_it(self):
        named = {
            "card_id": 100101,
            "owner_name": "Made Up Trainer",
            "practice_partner_owner_info": {"owner_name": "Made Up Trainer", "friend_state": 0},
            "deep": [{"last_trainer_name": "Made Up Trainer", "last_viewer_id": 1, 5: 6}],
        }
        veteran = strip.veteran_from({**DATA, "practice_partner_info": named})
        # The 5 is a key that is a number, which the game's format allows.
        self.assertEqual(veteran, {"card_id": 100101, "deep": [{5: 6}]})

    def test_fields_about_her_are_left_for_the_save_to_decide(self):
        hers = {"memo": "", "is_locked": 1, "icon_type": 2}
        self.assertEqual(strip.veteran_from({"practice_partner_info": hers}), hers)

    def test_no_veteran(self):
        for data in (None, [], {}, {"practice_partner_info": None}, {"practice_partner_info": {}}):
            self.assertIsNone(strip.veteran_from(data))


# ── One session ────────────────────────────────────────────────────────────

@needs_libraries
class GameSessionTests(CalculatorTestCase):

    def run_with(self, game, *partner_ids):
        async def go():
            one = game.session()
            await one.open()
            return [await one.lookup(partner_id) for partner_id in partner_ids]
        return asyncio.run(go())

    def test_the_key_moves_on_after_errors_too(self):
        game = FakeGame(script=[5200, 5201, 1])
        codes = [answer.code for answer in self.run_with(game, HER, OTHER, HER)]
        self.assertEqual(codes, [5200, 5201, 1])

    def test_an_answer_without_a_sid_keeps_the_last_key(self):
        game = FakeGame(script=[208, 1])
        self.assertEqual([answer.code for answer in self.run_with(game, HER, HER)], [208, 1])

    def test_lookups_use_the_data_version_the_login_gave(self):
        game = FakeGame()
        self.run_with(game, HER)
        _, _, _, headers = game.lookups[0]
        self.assertEqual(headers["res-ver"], "200")
        self.assertEqual(headers["app-ver"], "1.0.0")

    def test_a_result_code_that_is_no_number_is_no_answer(self):
        game = FakeGame(script=[["odd"]])
        self.assertIsNone(self.run_with(game, HER)[0].code)

    def test_a_lost_answer_ends_the_session(self):
        async def go(step):
            one = FakeGame(script=[step]).session()
            await one.open()
            with self.assertRaises(session.LostAnswer) as caught:
                await one.lookup(HER)
            return caught.exception.reason, one.is_open
        for step, reason in (("hang", "timeout"), ("drop", "network_ConnectionResetError"),
                             ("garbage", "unreadable")):
            with self.subTest(step):
                self.assertEqual(asyncio.run(go(step)), (reason, False))


@needs_libraries
class PostTests(CalculatorTestCase):
    """session.post against a server on this machine."""

    def ask(self, respond, limits):
        seen = []

        async def go():
            async def serve(reader, writer):
                seen.append(await reader.readuntil(b"\r\n\r\n"))
                await respond(writer)
                writer.close()

            server = await asyncio.start_server(serve, "127.0.0.1", 0)
            url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/x"
            try:
                return await session.post(url, {"app-ver": "1", "Accept-Encoding": "identity"}, b"abc", limits)
            finally:
                server.close()
        return asyncio.run(go()), seen[0].decode()

    @staticmethod
    async def big(writer):
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 5000\r\n\r\n" + b"x" * 5000)
        await writer.drain()

    def test_sends_only_what_it_was_given(self):
        (status, body), request = self.ask(self.big, session.Limits())
        self.assertEqual((status, len(body)), (200, 5000))
        self.assertIn("app-ver: 1", request)
        self.assertNotIn("user-agent", request.lower())
        self.assertNotIn("accept:", request.lower())

    def test_an_answer_that_is_too_big_is_dropped(self):
        with self.assertRaises(session.LostAnswer) as caught:
            self.ask(self.big, session.Limits(answer_bytes=1000))
        self.assertEqual(caught.exception.reason, "too_big")

    def test_a_silent_server_is_given_up_on(self):
        async def silent(_writer):
            await asyncio.sleep(1)
        with self.assertRaises(TimeoutError):
            self.ask(silent, session.Limits(game_seconds=0.05))


@needs_libraries
class SteamTests(CalculatorTestCase):
    """The parts of the real library this depends on, with no connection."""
    # pylint reads the library's typing stubs in place of its modules.
    # pylint: disable=no-member

    def ticket(self):
        """A real library ticket object, made from made-up bytes."""
        from steam import app, utils  # pylint: disable=import-outside-toplevel
        owned = struct.pack("<IQIIIIII", 4, int(STEAM_ID), session.STEAM_APP_ID, 0, 0, 0, 0, 2 ** 31)
        owned = struct.pack("<I", len(owned) + 10) + owned + struct.pack("<HHH", 0, 0, 0)
        raw = struct.pack("<IQQI", 20, 9, int(STEAM_ID), 0)
        raw += struct.pack("<7I", 24, 1, 2, 0, 0, 5, 1) + struct.pack("<I", len(owned)) + owned
        stream = utils.StructIO(raw)
        stream.read_u32()
        return raw, app.AuthenticationTicket(mock.Mock(), stream)

    def test_the_ticket_goes_out_without_the_librarys_extra_bytes(self):
        raw, ticket = self.ticket()
        # The library's quirk itself. If this fails it has been fixed there,
        # and wire_ticket() already copes: delete the assertion.
        self.assertEqual(bytes(ticket)[4:], raw)
        self.assertEqual(session.wire_ticket(bytes(ticket), STEAM_ID), raw.hex())
        self.assertEqual(session.wire_ticket(raw, STEAM_ID), raw.hex())

    def test_someone_elses_ticket_is_refused(self):
        _, ticket = self.ticket()
        with self.assertRaises(session.LoginFailed):
            session.wire_ticket(bytes(ticket), "76561190000000002")

    def sign_in(self, from_client):
        """Open a SteamSignIn whose connection is `from_client`."""
        import steam.client  # pylint: disable=import-outside-toplevel
        limits = session.Limits(steam_seconds=0.3, close_seconds=0.05)

        async def go():
            one = session.SteamSignIn(jwt(sub=STEAM_ID, exp=TOKEN_ENDS), STEAM_ID, limits)
            reason = None
            try:
                await one.open()
            except session.LoginFailed as error:
                reason = error.reason
            await one.close()
            return reason, one.alive

        with mock.patch.object(steam.client.SteamWebSocket, "from_client", from_client):
            return asyncio.run(go())

    def test_a_refused_login_is_tried_once(self):
        calls = []

        async def refuse(*_args, **_options):
            calls.append(1)
            raise OSError("refused")
        self.assertEqual(self.sign_in(refuse), ("steam_refused", False))
        self.assertEqual(len(calls), 1)

    def test_a_dropped_connection_is_not_picked_up_again(self):
        calls = []

        class Dropped:
            """A connection that was made and then went away."""
            cm_list = None
            closed = True

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_error):
                return None

            async def poll_event(self):
                raise OSError("gone")

        async def connect(client, *_args, **_options):
            calls.append(1)
            client.ws = Dropped()
            return client.ws
        # No throttle: the library would otherwise wait before trying again,
        # and the test would end before the attempt it is looking for.
        with mock.patch("steam.client.random.random", return_value=0), \
                mock.patch("steam.client.min", return_value=0, create=True):
            self.assertEqual(self.sign_in(connect), ("steam_refused", False))
        self.assertEqual(len(calls), 1)

    def test_the_ticket_is_held_open_until_the_sign_out(self):
        import steam.app  # pylint: disable=import-outside-toplevel
        import steam.client  # pylint: disable=import-outside-toplevel
        raw, ticket = self.ticket()
        log = []

        class Connected(mock.AsyncMock):  # pylint: disable=too-many-ancestors
            """A connection that stays up and says nothing."""
            async def poll_event(self):
                await asyncio.Event().wait()

        async def connect(client, *_args, **_options):
            client.ws = Connected(cm_list=None)
            client._state._game_connect_bytes.append(b"token")
            client.dispatch("login")
            return client.ws

        @contextlib.asynccontextmanager
        async def issue(_app):
            log.append("ticket out")
            yield ticket
            log.append("ticket back")

        async def go():
            one = session.SteamSignIn("token", STEAM_ID, session.Limits(steam_seconds=2, close_seconds=0.05))
            self.assertEqual(await one.open(), raw.hex())
            await asyncio.sleep(0.02)
            self.assertTrue(one.alive)
            self.assertEqual(log, ["ticket out"])
            await one.close()
            self.assertFalse(one.alive)
            self.assertEqual(log, ["ticket out", "ticket back"])
            # Nothing of the library's is left running in the loop.
            self.assertEqual(asyncio.all_tasks(), {asyncio.current_task()})

        with mock.patch.object(steam.client.SteamWebSocket, "from_client", connect), \
                mock.patch.object(steam.app.PartialApp, "create_authentication_ticket", issue):
            asyncio.run(go())

    def test_a_silent_steam_is_given_up_on(self):
        async def silent(*_args, **_options):
            await asyncio.Event().wait()
        self.assertEqual(self.sign_in(silent), ("steam_timeout", False))


# ── The worker's rules ─────────────────────────────────────────────────────

class WorkerCase(CalculatorTestCase):

    def setUp(self):
        # Half of these tests fail on purpose; keep the log lines out of the run.
        quiet = mock.patch.object(worker, "logger")
        quiet.start()
        self.addCleanup(quiet.stop)

    def start(self, *script, **game_settings):
        self.clock = FakeClock()
        self.game = FakeGame(self.clock, script)
        for name, value in game_settings.items():
            setattr(self.game, name, value)
        self.worker = worker.Worker(self.game.session, self.clock)
        self.addCleanup(self.worker.stop)

    def until(self, check):
        """Wait for the thread to get somewhere. Real time, normally a few ms."""
        give_up_at = time.monotonic() + 5
        while not check():
            self.assertLess(time.monotonic(), give_up_at, "the worker never got there")
            time.sleep(0.001)

    def answer(self, partner_id=HER):
        self.worker.submit(partner_id)
        self.until(lambda: self.worker.read(partner_id).status != worker.WAITING)
        return self.worker.read(partner_id).status

    def failures(self):
        return self.worker.health()["failures"]


@needs_libraries
class ResultCodeTests(WorkerCase):

    def test_found(self):
        self.start()
        self.assertEqual(self.answer(), "found")
        self.assertEqual(self.worker.read(HER).veteran, strip.veteran_from(DATA))
        self.assertEqual((self.game.steam_logins, self.game.starts), (1, 1))

    def test_no_such_id_and_expired_are_answers(self):
        self.start(5200, 5201)
        self.assertEqual(self.answer(HER), "not_found")
        self.assertEqual(self.answer(OTHER), "expired")
        self.assertIsNone(self.worker.read(HER).veteran)
        self.assertEqual(self.game.steam_logins, 1)
        self.assertEqual(self.failures(), {})

    def test_too_fast_waits_and_asks_once_more_on_the_same_login(self):
        self.start(208)
        self.assertEqual(self.answer(), "found")
        self.assertEqual(len(self.game.lookups), 2)
        self.assertEqual(self.game.steam_logins, 1)
        self.assertGreaterEqual(self.game.lookups[1][1] - self.game.lookups[0][1], 2)

    def test_too_fast_twice_costs_only_that_lookup(self):
        self.start(208, 208)
        self.assertEqual(self.answer(HER), "unavailable")
        self.assertTrue(self.worker.is_available())
        self.assertEqual(self.answer(OTHER), "found")
        self.assertEqual(self.game.steam_logins, 1)

    def test_login_trouble_gets_one_fresh_login(self):
        for code in (214, 217, 390, 391, 394):
            with self.subTest(code):
                self.start(code)
                self.assertEqual(self.answer(), "found")
                self.assertEqual((self.game.steam_logins, self.game.steam_logouts), (2, 1))
                self.assertEqual(self.failures(), {str(code): 1})

    def test_login_trouble_twice_gives_up(self):
        for code in (214, 217, 390, 391, 394):
            with self.subTest(code):
                self.start(code, code)
                self.assertEqual(self.answer(), "unavailable")
                self.assertEqual((self.game.steam_logins, len(self.game.lookups)), (2, 2))
                self.assertFalse(self.worker.is_available())

    def test_a_lost_answer_is_asked_again_only_after_a_fresh_login(self):
        for step in ("hang", "drop", "garbage"):
            with self.subTest(step):
                self.start(step)
                self.assertEqual(self.answer(), "found")
                self.assertEqual((self.game.starts, len(self.game.lookups)), (2, 2))
                first, second = (headers["sid"] for *_, headers in self.game.lookups)
                self.assertNotEqual(first, second)

    def test_an_unknown_code_gives_up_without_another_login(self):
        for code in (102, 201, 501, 99999, None):
            with self.subTest(code):
                self.start(code)
                self.assertEqual(self.answer(), "unavailable")
                self.assertEqual((self.game.steam_logins, len(self.game.lookups)), (1, 1))
                self.assertFalse(self.worker.is_available())

    def test_a_login_that_fails_is_not_tried_again(self):
        for failing in ({"start_code": 217}, {"steam_refuses": True}):
            with self.subTest(failing):
                self.start(**failing)
                self.assertEqual(self.answer(), "unavailable")
                self.assertEqual((self.game.steam_logins, len(self.game.lookups)), (1, 0))

    def test_a_start_with_no_answer_gets_one_fresh_login(self):
        self.start(silent_starts=1)
        self.assertEqual(self.answer(), "found")
        self.assertEqual((self.game.steam_logins, self.game.steam_logouts, self.game.starts), (2, 1, 2))
        self.assertEqual(self.failures(), {"start_timeout": 1})
        self.assertTrue(self.worker.is_available())

    def test_two_starts_with_no_answer_give_up(self):
        self.start(silent_starts=2)
        self.assertEqual(self.answer(), "unavailable")
        self.assertEqual((self.game.steam_logins, len(self.game.lookups)), (2, 0))
        self.assertFalse(self.worker.is_available())

    def test_one_lookup_never_costs_a_third_login(self):
        # The one fresh login is spent on the lost answer, so its own silent
        # start is the end of it.
        self.start("hang")
        real_send = self.game.send

        async def second_start_is_silent(url, *rest):
            if url.endswith(session.START_ROUTE) and self.game.starts == 1:
                self.game.silent_starts = 2
            return await real_send(url, *rest)

        self.game.send = second_start_is_silent
        self.assertEqual(self.answer(), "unavailable")
        self.assertEqual((self.game.steam_logins, len(self.game.lookups)), (2, 1))


@needs_libraries
class BackOffTests(WorkerCase):

    def test_the_rest_grows_and_an_answer_resets_it(self):
        self.start(steam_refuses=True)
        for rest in (60, 300, 900, 900):
            self.assertEqual(self.answer(), "unavailable")
            logins = self.game.steam_logins
            self.clock.advance(rest - 1)
            self.assertFalse(self.worker.is_available())
            with self.assertRaises(partner_lookup.Unavailable):
                self.worker.submit(HER)
            self.clock.advance(1)
            self.assertTrue(self.worker.is_available())
            # The rest ending is not a reason to log in. Someone asking is.
            self.assertEqual(self.game.steam_logins, logins)
        self.game.steam_refuses = False
        self.assertEqual(self.answer(), "found")
        self.game.script = [102]
        self.assertEqual(self.answer(OTHER), "unavailable")
        self.clock.advance(60)
        self.assertTrue(self.worker.is_available())

    def test_everyone_waiting_is_told(self):
        self.start("hang", "hang")
        for partner_id in (HER, OTHER):
            self.worker.submit(partner_id)
        self.until(lambda: self.worker.read(OTHER).status == "unavailable")
        self.assertEqual(self.worker.read(HER).status, "unavailable")
        self.assertEqual({asked for asked, *_ in self.game.lookups}, {int(HER)})
        self.assertEqual(self.worker.health()["state"], "backing_off")

    def test_an_answer_already_held_is_still_given(self):
        self.start(1, 102)
        self.answer(HER)
        self.answer(OTHER)
        self.assertEqual(self.worker.submit(HER).status, "found")


@needs_libraries
class WaitingListTests(WorkerCase):

    def hold(self):
        """A worker stuck on its first lookup, with real limits, so the list
        behind it stays put."""
        self.start("hang")
        self.worker._make_session = lambda: self.game.session(session.Limits(close_seconds=0.05))
        self.worker.submit(HER)
        self.until(lambda: self.game.lookups)

    def test_a_hung_game_blocks_no_request(self):
        self.hold()
        began = time.monotonic()
        self.worker.submit(OTHER)
        self.assertEqual(self.worker.read(HER).status, "waiting")
        self.assertTrue(self.worker.is_available())
        self.assertEqual(self.worker.health()["waiting"], 2)
        self.assertLess(time.monotonic() - began, 0.5)

    def test_fifteen_fit_and_the_next_is_turned_away(self):
        self.hold()
        for number in range(14):
            self.worker.submit(f"2000000{number:02d}")
        with self.assertRaises(partner_lookup.QueueFull):
            self.worker.submit("300000000")
        # Someone already on it can still ask.
        self.assertEqual(self.worker.submit(HER).status, "waiting")
        self.assertEqual(self.worker.read("300000000").status, "unknown")

    def test_two_people_share_one_lookup(self):
        self.start()
        self.worker.submit(HER)
        self.answer(HER)
        self.assertEqual(self.worker.submit(HER).status, "found")
        self.assertEqual(len(self.game.lookups), 1)

    def test_an_answer_is_forgotten_after_ten_minutes(self):
        self.start()
        self.answer()
        self.clock.advance(599)
        self.assertEqual(self.worker.read(HER).status, "found")
        self.clock.advance(1)
        # By the thread itself, before anyone asks.
        self.until(lambda: not self.worker._answers)
        self.assertEqual(self.worker.read(HER).status, "unknown")

    def test_changing_a_veteran_does_not_change_the_kept_one(self):
        self.start()
        self.answer()
        self.worker.read(HER).veteran["succession_chara_array"].clear()
        self.assertEqual(self.worker.read(HER).veteran, strip.veteran_from(DATA))

    def test_two_seconds_apart(self):
        self.start()
        for number in range(5):
            self.worker.submit(f"20000000{number}")
        self.until(lambda: self.worker.read("200000004").status == "found")
        times = [when for _, when, *_ in self.game.lookups]
        self.assertTrue(all(b - a >= 2 for a, b in zip(times, times[1:])), times)

    def test_only_nine_digits(self):
        self.start()
        for bad in ("", "12345678", "1234567890", "12345678a", "１２３４５６７８９", " 23456789", 123456789, None):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.worker.submit(bad)
        self.assertIsNone(self.worker._thread)


@needs_libraries
class ThreadTests(WorkerCase):

    def test_signs_out_after_thirty_idle_minutes_and_starts_again(self):
        self.start()
        self.answer(HER)
        first = self.worker._thread
        self.clock.advance(30 * 60 - 1)
        time.sleep(0.02)
        self.assertEqual(self.game.steam_logouts, 0)
        self.clock.advance(1)
        self.until(lambda: self.worker._thread is None)
        self.assertEqual(self.game.steam_logouts, 1)
        self.assertEqual(self.worker.health()["state"], "asleep")
        first.join(5)
        self.assertFalse(first.is_alive())
        self.assertEqual(self.answer(OTHER), "found")
        self.assertEqual(self.game.steam_logins, 2)

    def test_asking_during_the_sign_out_never_makes_two_logins_at_once(self):
        self.start()
        self.answer(HER)
        self.game.while_leaving = lambda: self.worker.submit(OTHER)
        self.clock.advance(30 * 60)
        self.until(lambda: self.worker.read(OTHER).status == "found")
        self.assertEqual((self.game.steam_logins, self.game.most_signed_in), (2, 1))
        self.game.while_leaving = lambda: None

    def test_steam_going_away_between_lookups_means_a_new_login(self):
        self.start()
        self.answer(HER)
        self.worker._session._steam.alive = False
        self.assertEqual(self.answer(OTHER), "found")
        self.assertEqual(self.game.steam_logins, 2)

    def test_a_thread_that_dies_leaves_nobody_waiting(self):
        self.start()
        with mock.patch.object(self.worker, "_look_up", side_effect=RuntimeError):
            self.assertEqual(self.answer(), "unavailable")
        self.clock.advance(60)
        self.assertEqual(self.answer(), "found")

    def test_health(self):
        self.start()
        self.assertEqual(self.worker.health(), {
            "state": "asleep", "waiting": 0, "last_success": None, "failures": {},
            "memory_mb": {"before": None, "after": None},
        })
        self.answer()
        report = self.worker.health()
        self.assertEqual(report["state"], "running")
        self.assertIsNotNone(report["last_success"])
        self.assertGreater(report["memory_mb"]["after"], 0)
        json.dumps(report)


# ── configure(), and Django's side ─────────────────────────────────────────

class ConfigureTests(CalculatorTestCase):

    GOOD = {"refresh_token": jwt(sub=STEAM_ID, exp=TOKEN_ENDS), "account": secret()}

    def setUp(self):
        self.addCleanup(partner_lookup.configure, enabled=False)

    def assert_off(self, state):
        self.assertFalse(partner_lookup.is_available())
        self.assertEqual(partner_lookup.health()["state"], state)
        self.assertEqual(partner_lookup.read(HER).status, "unknown")
        with self.assertRaises(partner_lookup.Unavailable):
            partner_lookup.submit(HER)
        self.assertNotIn("partner-lookup", [thread.name for thread in threading.enumerate()])

    def test_a_test_run_starts_with_lookups_off(self):
        self.assertFalse(settings.PARTNER_LOOKUP_ENABLED)
        self.assert_off("off")

    def test_off_even_with_good_secrets(self):
        partner_lookup.configure(enabled=False, **self.GOOD)
        self.assert_off("off")

    def test_incomplete_or_mismatched_stays_off_and_says_why_without_values(self):
        for change in ({"refresh_token": ""}, {"account": ""}, {"account": "%%%"}, {"refresh_token": "x"},
                       {"refresh_token": jwt(sub="76561190000000002", exp=TOKEN_ENDS)}):
            with self.subTest(change):
                with self.assertLogs("partner_lookup", "ERROR") as logs:
                    partner_lookup.configure(enabled=True, **{**self.GOOD, **change})
                self.assert_off("incomplete")
                self.assertNotIn(STEAM_ID, "".join(logs.output))

    @needs_libraries
    def test_on_starts_no_thread_until_someone_asks(self):
        game = FakeGame(FakeClock())
        partner_lookup.configure(enabled=True, make_session=game.session, clock=game.clock, **self.GOOD)
        self.addCleanup(partner_lookup._Setup.worker.stop)
        self.assertTrue(partner_lookup.is_available())
        self.assertEqual(partner_lookup.health()["steam_token_expires"], "2030-03-17T17:46:40+00:00")
        self.assertNotIn("partner-lookup", [thread.name for thread in threading.enumerate()])
        self.assertEqual(partner_lookup.submit(HER).status, "waiting")

    def test_django_and_the_package_load_without_the_libraries(self):
        # A fresh interpreter, because this one may have imported them already.
        # None in sys.modules makes an import fail as if it weren't installed.
        code = (
            "import sys\n"
            f"sys.modules.update(dict.fromkeys({partner_lookup._LIBRARIES!r}))\n"
            "import django; django.setup()\n"
            "import calculatorproject.urls\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", code], cwd=Path(settings.BASE_DIR), capture_output=True, text=True,
            env={**os.environ, "DJANGO_SETTINGS_MODULE": "calculatorproject.settings"}, check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_package_imports_no_django(self):
        code = "import sys, partner_lookup; sys.exit(any(m.split('.')[0] == 'django' for m in sys.modules))"
        done = subprocess.run([sys.executable, "-c", code], cwd=Path(settings.BASE_DIR), check=False)
        self.assertEqual(done.returncode, 0)


class CrashProtectionTests(CalculatorTestCase):

    @needs_libraries
    def test_answers_are_read_by_python_never_by_compiled_code(self):
        # A new process, without the setting: this one may have loaded aiohttp already.
        code = (
            "import partner_lookup, steam, aiohttp.http_parser as parser\n"
            "from aiohttp._websocket import reader\n"
            "print(parser.HttpResponseParser.__module__, reader.WebSocketReader.__module__)"
        )
        clean = {name: value for name, value in os.environ.items() if name != "AIOHTTP_NO_EXTENSIONS"}
        done = subprocess.run(
            [sys.executable, "-c", code], cwd=Path(settings.BASE_DIR), env=clean,
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(done.stdout.split(), ["aiohttp.http_parser", "aiohttp._websocket.reader_py"])


class StaffCheckTests(CalculatorTestCase):

    def setUp(self):
        self.url = reverse("admin-partner-lookup-check")

    def sign_in(self, **fields):
        self.client.force_login(CustomUser.objects.create_user("someone", password="x", **fields))

    def test_staff_only(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.sign_in()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_off(self):
        self.sign_in(is_staff=True)
        body = self.client.get(self.url, {"partner_id": HER}).json()
        self.assertEqual((body["status"], body["health"]["state"]), ("unavailable", "off"))

    def test_a_bad_id(self):
        self.sign_in(is_staff=True)
        with mock.patch.object(partner_lookup, "submit", side_effect=ValueError("nine")):
            self.assertEqual(self.client.get(self.url, {"partner_id": "1"}).status_code, 400)

    def test_says_found_and_never_sends_her(self):
        self.sign_in(is_staff=True)
        found = partner_lookup.Lookup(HER, "found", {"card_id": 987654})
        with mock.patch.object(partner_lookup, "submit", return_value=found):
            response = self.client.get(self.url, {"partner_id": HER})
        self.assertEqual(response.json()["status"], "found")
        self.assertNotIn("987654", response.content.decode())
