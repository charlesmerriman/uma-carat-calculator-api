"""
The /partner-lookups routes (views/partner_lookup.py) and the bot's health block.

Nothing here reaches the game or Steam. Most tests hand the routes a real worker
(partner_lookup/worker.py) over a made-up session, so the waiting list, the
threads and the locks are the ones production runs; the privacy test goes through
test_partner_lookup_client's fake game server, real packets and all. Every id,
name and number is made up.
"""
# pylint: disable=protected-access

import asyncio
import json
import threading
import time
from unittest import mock

from django.http import HttpResponse
from django.test import RequestFactory, override_settings
from rest_framework.test import APIClient

import partner_lookup
from calculatorapi import rate_limit
from calculatorapi.models import TrainedUma
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import auth_client, make_user
from calculatorapi.tests.test_partner_lookup_client import DATA, HER, OTHER, FakeClock, FakeGame, needs_libraries
from calculatorapi.tests.test_pvp_teams import make_uma
from calculatorapi.views.partner_lookup import PartnerLookupThrottle
from partner_lookup import worker
from partner_lookup.session import Answer, LoginFailed

URL = "/partner-lookups"
ZERO = "012345678"
CARD = 100601

# One veteran as partner_lookup answers: her raw game object, her owner gone.
VETERAN = {
    "trained_chara_id": 501, "card_id": CARD, "create_time": "2026-05-04 03:02:01", "rank_score": 12000,
    "speed": 1200, "stamina": 800, "power": 1000, "guts": 400, "wiz": 900, "running_style": 3,
}
# The same five numbers as the site names them.
STATS = {"speed": 1200, "stamina": 800, "power": 1000, "guts": 400, "wit": 900}


class FakeSession:
    """A login that answers with whatever `answers` holds for an ID: a code, an
    Answer, or "hang". Anything else is found."""

    def __init__(self, answers):
        self.answers = answers
        self.is_open = False

    async def open(self):
        if self.answers.get("login") == "hang":
            await asyncio.Event().wait()
        if self.answers.get("login") == "refuse":
            raise LoginFailed("steam_refused")
        self.is_open = True

    async def lookup(self, partner_id):
        answer = self.answers.get(partner_id, Answer(1, VETERAN))
        if answer == "hang":
            await asyncio.Event().wait()
        return Answer(answer) if isinstance(answer, int) else answer

    async def close(self):
        self.is_open = False


class LookupFixture(CalculatorTestCase):

    def setUp(self):
        self.user = make_user("player")
        self.user.early_access = True
        self.user.save(update_fields=["early_access"])
        self.client, self.token = auth_client(self.user)
        self.uma = make_uma("Oguri Cap", game_id=CARD)
        quiet = mock.patch.object(worker, "logger")
        quiet.start()
        self.addCleanup(quiet.stop)

    def lookups_on(self, make_session=None, **answers):
        """Lookups switched on, over FakeSession. `answers` by ID, or login="hang"."""
        self.use(worker.Worker(make_session or (lambda: FakeSession(answers)), FakeClock()))

    def use(self, new_worker):
        # What configure() would set, without needing its libraries or secrets.
        setup = mock.patch.multiple(partner_lookup._Setup, state="ready", worker=new_worker)
        setup.start()
        self.addCleanup(setup.stop)
        self.addCleanup(new_worker.stop)

    def ask(self, partner_id=HER, client=None):
        return (client or self.client).post(URL, {"partner_id": partner_id}, format="json")

    def poll(self, partner_id=HER, client=None):
        return (client or self.client).get(f"{URL}/{partner_id}")

    def settled(self, partner_id=HER, client=None):
        """Ask, then poll until it isn't waiting: what the page does, faster."""
        response = self.ask(partner_id, client)
        self.assertEqual(response.status_code, 202, response.content)
        give_up_at = time.monotonic() + 5
        while True:
            response = self.poll(partner_id, client)
            self.assertEqual(response.status_code, 200, response.content)
            if response.json()["status"] != "waiting":
                return response.json()
            self.assertLess(time.monotonic(), give_up_at, "the lookup never settled")
            time.sleep(0.002)

    def assert_refused(self, response, code, message):
        self.assertEqual((response.status_code, response.json()), (code, {"error": message}))


class GateTests(LookupFixture):

    def every_route(self, client):
        return [client.get(URL), self.ask(client=client), self.poll(client=client), self.poll("nope", client)]

    def test_signed_out(self):
        self.lookups_on()
        for response in self.every_route(APIClient()):
            self.assertEqual(response.status_code, 401)

    def test_signed_in_without_early_access(self):
        self.lookups_on()
        client, _ = auth_client(make_user("free"))
        # Eleven more asks: still "early access", never "slow down".
        for response in self.every_route(client) + [self.ask(client=client) for _ in range(11)]:
            self.assert_refused(
                response, 403, "Partner ID lookups are in early access for supporters right now.",
            )
        self.assertEqual(partner_lookup.health()["waiting"], 0)


class AskTests(LookupFixture):

    def test_available_says_whether_lookups_are_set_up(self):
        self.assertEqual(self.client.get(URL).json(), {"available": False})
        with mock.patch.object(partner_lookup._Setup, "state", "incomplete"):
            self.assertEqual(self.client.get(URL).json(), {"available": False})
        self.lookups_on(login="refuse")
        self.assertEqual(self.client.get(URL).json(), {"available": True})
        self.settled()
        # Resting after a failure: the box stays, and asking says why.
        self.assertFalse(partner_lookup.is_available())
        self.assertEqual(self.client.get(URL).json(), {"available": True})

    def test_a_bad_id(self):
        self.lookups_on()
        for bad in ("", "12345678", "1234567890", "12345678a", " 12345678", "123 456 789", "１２３４５６７８９",
                    123456789, None, ["123456789"], {"a": 1}):
            with self.subTest(bad):
                self.assert_refused(self.ask(bad), 400, "A Partner ID is 9 digits.")
        for body in ([], ["123456789"], "123456789", {}, None):
            with self.subTest(body):
                self.assert_refused(self.client.post(URL, body, format="json"), 400, "A Partner ID is 9 digits.")
        self.assert_refused(self.poll("12345678"), 400, "A Partner ID is 9 digits.")
        # None of them cost the player one of their ten.
        self.assertEqual(self.ask().status_code, 202)

    def test_waiting(self):
        self.lookups_on(**{ZERO: "hang"})
        # The leading 0 survives the body, the list and the URL.
        waiting = {"partner_id": ZERO, "status": "waiting", "veteran": None, "owned": None}
        response = self.ask(ZERO)
        self.assertEqual((response.status_code, response.json()), (202, waiting))
        self.assertEqual(self.poll(ZERO).json(), waiting)

    def test_found(self):
        self.lookups_on()
        found = {"partner_id": HER, "status": "found", "veteran": VETERAN, "owned": None}
        self.assertEqual(self.settled(), found)
        # Asked for again within ten minutes: the POST already carries her.
        again = self.ask()
        self.assertEqual((again.status_code, again.json()), (202, found))
        for response in (again, self.poll()):
            self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_not_found_and_expired(self):
        self.lookups_on(**{HER: 5200, OTHER: 5201})
        for partner_id, status in ((HER, "not_found"), (OTHER, "expired")):
            self.assertEqual(
                self.settled(partner_id),
                {"partner_id": partner_id, "status": status, "veteran": None, "owned": None},
            )

    def test_unavailable_then_refused_while_it_rests(self):
        self.lookups_on(login="refuse")
        self.assertEqual(self.settled()["status"], "unavailable")
        self.assert_refused(
            self.ask(OTHER), 503, "Lookups aren't available right now. You can still add her by hand.",
        )

    def test_unknown(self):
        self.lookups_on()
        unknown = {"partner_id": ZERO, "status": "unknown", "veteran": None, "owned": None}
        self.assertEqual(self.poll(ZERO).json(), unknown)
        with mock.patch.multiple(partner_lookup._Setup, state="off", worker=None):
            self.assertEqual(self.poll(ZERO).json(), unknown)

    def test_switched_off(self):
        self.assert_refused(self.ask(), 503, "Lookups aren't available right now. You can still add her by hand.")

    def test_the_list_is_full(self):
        self.lookups_on(login="hang")
        for number in range(worker.MOST_WAITING):
            partner_lookup.submit(f"2000000{number:02d}")
        self.assert_refused(self.ask(), 503, "A lot of people are looking right now. Try again in a minute.")


class ThrottleTests(LookupFixture):

    def test_ten_in_ten_minutes_each(self):
        self.lookups_on()
        now = 1_800_000_000
        with mock.patch.object(PartnerLookupThrottle, "timer", lambda _self: now):
            for _ in range(10):
                self.assertEqual(self.ask().status_code, 202)
                now += 30
            refused = self.ask()
            self.assert_refused(refused, 429, "That's a lot of lookups. Try again in a few minutes.")
            # The first of the ten was 300 seconds ago.
            self.assertEqual(refused["Retry-After"], "300")
            # Asking how one is getting on is not a lookup.
            self.assertEqual(self.poll().status_code, 200)
            self.assertEqual(self.client.get(URL).status_code, 200)
            # Another account has its own ten.
            other = make_user("other", is_staff=True)
            self.assertEqual(self.ask(client=auth_client(other)[0]).status_code, 202)
            now += 300
            self.assertEqual(self.ask().status_code, 202)
            self.assertEqual(self.ask().status_code, 429)


@override_settings(RATE_LIMIT_ACCOUNT_MODE="enforce", RATE_LIMIT_ADDRESS_MODE="enforce")
class PollTests(LookupFixture):
    """The page asks once a second for up to a minute. The site's own limit
    (rate_limit.py) is on here, with production's numbers."""

    def setUp(self):
        super().setUp()
        self.now = 1_800_000_000  # the start of a minute and of a ten-minute window
        clock = mock.patch.object(rate_limit, "_now", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        # Its own summary: the process-wide one would log about the clock's jump.
        summary = mock.patch.object(rate_limit, "SUMMARY", rate_limit.Summary())
        summary.start()
        self.addCleanup(summary.stop)

    def test_a_full_minutes_wait_is_never_refused(self):
        self.lookups_on(**{HER: "hang"})
        address = {"HTTP_DO_CONNECTING_IP": "203.0.113.7"}
        self.assertEqual(self.client.post(URL, {"partner_id": HER}, format="json", **address).status_code, 202)
        for _ in range(60):
            self.now += 1
            response = self.client.get(f"{URL}/{HER}", **address)
            self.assertEqual((response.status_code, response.json()["status"]), (200, "waiting"))

    def test_nor_are_ten_of_them_in_a_row(self):
        # Every lookup the throttle allows, each waited on to the end: 610
        # requests in ten minutes. Straight at the limit, not through the route.
        limit = rate_limit.RateLimitMiddleware(lambda _request: HttpResponse())
        headers = {"HTTP_AUTHORIZATION": f"Token {self.token.key}", "HTTP_DO_CONNECTING_IP": "203.0.113.7"}
        for _ in range(10):
            requests = [RequestFactory().post(URL, **headers)]
            requests += [RequestFactory().get(f"{URL}/{HER}", **headers) for _ in range(60)]
            for request in requests:
                self.assertEqual(limit(request).status_code, 200)
            self.now += 60

    def test_a_poll_costs_two_queries(self):
        self.lookups_on(**{HER: "hang"})
        self.ask()
        # The token with its account, then the supporter row (benefits.early_access).
        with self.assertNumQueries(2):
            self.poll()


class HangingTests(LookupFixture):
    """No request waits on the game: the API has 4 threads for the whole site."""

    def test_nobody_waits_on_a_game_that_hangs(self):
        for answers in ({"login": "hang"}, {HER: "hang"}):
            with self.subTest(answers):
                self.lookups_on(**answers)
                began = time.monotonic()
                self.assertEqual(self.ask(HER).json()["status"], "waiting")
                # The thread has really got to the part that hangs.
                stuck = "signing_in" if "login" in answers else "running"
                while partner_lookup.health()["state"] != stuck:
                    self.assertLess(time.monotonic() - began, 5)
                    time.sleep(0.001)
                began = time.monotonic()
                self.assertEqual(self.ask(OTHER).json()["status"], "waiting")
                self.assertEqual(self.poll(HER).json()["status"], "waiting")
                self.assertEqual(self.client.get(URL).json(), {"available": True})
                self.assertLess(time.monotonic() - began, 1)
                self.assertTrue(any(thread.name == "partner-lookup" for thread in threading.enumerate()))


class OwnedTests(LookupFixture):

    def add(self, client=None, **changes):
        """Saves her as the page does, from what the lookup answered."""
        item = {"import_key": VETERAN["trained_chara_id"], "uma": self.uma.id, **STATS,
                "rank_score": 12000, "game_data": VETERAN, **changes}
        response = (client or self.client).post("/trained-umas/lookup", item, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()["id"]

    def test_the_one_already_in_the_collection(self):
        self.lookups_on()
        veteran_id = self.add()
        self.assertEqual(self.settled()["owned"], veteran_id)
        self.assertEqual(self.ask().json()["owned"], veteran_id)

    def test_the_one_a_file_brought(self):
        self.lookups_on()
        item = {"import_key": 501, "uma": self.uma.id, **STATS, "rank_score": 12000, "game_data": VETERAN}
        self.assertEqual(
            self.client.post("/trained-umas/import", {"items": [item]}, format="json").status_code, 200,
        )
        self.assertEqual(self.settled()["owned"], TrainedUma.objects.get().id)

    def test_never_somebody_elses(self):
        self.lookups_on()
        other = make_user("other", is_staff=True)
        self.add(client=auth_client(other)[0])
        # One shared answer, and `owned` is each caller's own.
        self.assertIsNone(self.settled()["owned"])
        self.assertIsNotNone(self.settled(client=auth_client(other)[0])["owned"])

    def test_another_veteran_with_the_same_game_id(self):
        self.lookups_on()
        self.add(speed=1199)
        self.assertIsNone(self.settled()["owned"])

    def test_what_the_site_cannot_place_is_null_and_never_an_error(self):
        self.add()
        cases = {
            "an outfit the site lacks": {"card_id": 999999}, "a text outfit": {"card_id": str(CARD)},
            "an outfit past the column": {"card_id": 10 ** 30}, "no outfit": {"card_id": None},
            "no id": {"trained_chara_id": None}, "no date": {"create_time": None}, "a stat missing": {"wiz": None},
        }
        for name, change in cases.items():
            with self.subTest(name):
                veteran = {key: value for key, value in {**VETERAN, **change}.items() if value is not None}
                self.lookups_on(**{HER: Answer(1, veteran)})
                body = self.settled()
                self.assertEqual((body["status"], body["veteran"], body["owned"]), ("found", veteran, None))


@needs_libraries
class PrivacyTests(LookupFixture):
    """From the game's own packet to the page, with her owner all over it."""

    def test_nothing_of_her_owner_leaves(self):
        clock = FakeClock()
        game = FakeGame(clock)
        self.assertIn("Made Up Trainer", json.dumps(DATA))
        self.use(worker.Worker(game.session, clock))
        answers = [json.dumps(self.settled()), self.ask().content.decode()]
        self.assertEqual(len(game.lookups), 1)
        for answer in answers:
            self.assertIn('"factor_id"', answer)  # she arrived whole
            for gone in ("viewer_id", "owner_info", "owner_name", "trainer_name", "Made Up Trainer", "111", "222"):
                self.assertNotIn(gone, answer)


@override_settings(BOT_API_SECRET="made-up-bot-key")
class BotHealthTests(LookupFixture):

    def health(self):
        response = self.client.get("/bot/health", HTTP_X_BOT_KEY="made-up-bot-key")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_off(self):
        self.assertEqual(self.health()["partner_lookup"], {
            "state": "off", "waiting": 0, "last_success": None, "failures": {},
            "memory_mb": {"before": None, "after": None}, "steam_token_expires": None,
        })

    def test_after_a_success_and_a_failure(self):
        self.lookups_on(**{OTHER: 102})
        self.settled()
        self.assertEqual(self.settled(OTHER)["status"], "unavailable")
        block = self.health()["partner_lookup"]
        self.assertEqual((block["state"], block["failures"]), ("backing_off", {"102": 1}))
        self.assertIsNotNone(block["last_success"])
        self.assertNotIn(HER, json.dumps(block))

    def test_a_failure_here_costs_the_block_and_nothing_else(self):
        with mock.patch.object(partner_lookup, "health", side_effect=RuntimeError("made up")), \
                self.assertLogs("calculatorapi.views.bot_api", "WARNING") as logs:
            body = self.health()
        self.assertIsNone(body["partner_lookup"])
        self.assertIn("routes", body)
        self.assertNotIn("made up", logs.output[0])
