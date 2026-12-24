"""Partner ID lookups in #calc-ops: one line when they stop, one when they
work again, one warning per Steam token, and the note on a resource warning.
Every state, code and date here is made up."""

import datetime
import unittest

import discord

from bot import lookups
from bot.api import Answer, SiteUnavailable
from bot.ops import Ops
from tests.test_ops import OPS_CONFIG, OPS_ID, FakeChannel

NOW = datetime.datetime(2026, 12, 22, 12, 0, tzinfo=datetime.timezone.utc)
FIRST = "2026-12-22T11:00:00+00:00"
LATER = "2026-12-22T12:30:00+00:00"
LATEST = "2026-12-22T13:00:00+00:00"


def block(state, last_success=FIRST, **extra):
    """GET bot/health's partner_lookup, the shape partner_lookup.health() returns."""
    return {
        "state": state, "waiting": 0, "last_success": last_success, "failures": {},
        "memory_mb": {"before": None, "after": None}, "steam_token_expires": None, **extra,
    }


class FakeSite:
    """The two things Ops asks of the site here: its health, and the
    never-twice records with the rules views/bot_api.py gives them."""

    def __init__(self):
        self.lookup = None  # the partner_lookup block, "down", or None for an API without one
        self.records = {}   # key -> message id, "" while unrecorded
        self.calls = []

    def _call(self, *call):
        self.calls.append(call)
        if self.lookup == "down":
            raise SiteUnavailable

    async def health(self, minutes=5):
        self._call("health", minutes)
        return Answer(200, {"routes": []} if self.lookup is None else {"partner_lookup": self.lookup})

    async def claim(self, key, channel_id):
        self._call("claim", key, channel_id)
        if key in self.records:
            return Answer(409, {"message_id": self.records[key]})
        self.records[key] = ""
        return Answer(201, {})

    async def record(self, key, message_id):
        self._call("record", key, message_id)
        self.records[key] = str(message_id)
        return Answer(200, {})

    async def release(self, key):
        self._call("release", key)
        if key not in self.records:
            return Answer(404, {})
        if self.records[key]:
            return Answer(409, {})
        del self.records[key]
        return Answer(204, {})


class RefusingChannel(FakeChannel):
    """Discord turning the next post down."""

    def __init__(self):
        super().__init__()
        self.refuse = False

    async def send(self, content=None, **kwargs):
        if self.refuse:
            self.refuse = False
            response = type("Response", (), {"status": 500, "reason": "made up"})()
            raise discord.HTTPException(response, "made up")
        return await super().send(content, **kwargs)


class LookupFixture(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.site = FakeSite()
        self.channel = RefusingChannel()
        self.start_bot()

    def start_bot(self):
        """A fresh worker: nothing remembered but what the site holds."""
        async def get_channel(channel_id):
            self.assertEqual(channel_id, OPS_ID)
            return self.channel

        self.ops = Ops(self.site, OPS_CONFIG, get_channel, started=NOW)

    async def look(self, *blocks, now=NOW):
        """One look per block. Returns everything posted along the way."""
        posted = []
        for each in blocks:
            self.site.lookup = each
            posted += await self.ops.partner_lookups(now)
        return posted

    def lines(self):
        return [content for content, _ in self.channel.sent]


class LookupLineTests(LookupFixture):

    async def test_nothing_to_say_while_they_work(self):
        self.assertEqual(await self.look(
            block("ready", None), block("signing_in", None), block("running", FIRST),
            block("running", LATER), block("asleep", LATER),
        ), [])
        self.assertEqual(self.lines(), [])

    async def test_one_line_when_they_stop_whatever_fails_after(self):
        posted = await self.look(
            block("running"), block("backing_off", failures={"timeout": 1, "217": 2}),
            block("asleep"), block("signing_in"), block("backing_off", failures={"217": 4}), block("backing_off"),
        )
        self.assertEqual(posted, ["stopped"])
        self.assertEqual(self.lines(), [
            "Partner ID lookups have stopped working. After a short rest, the next player to look one up tries "
            "again. Failures since the API started: `217` x2, `timeout` x1."
        ])
        self.assertEqual(self.channel.sent[0][1]["allowed_mentions"].to_dict()["parse"], [])

    async def test_a_rest_that_ends_by_itself_is_no_recovery(self):
        await self.look(block("running"), block("backing_off"))
        self.assertEqual(await self.look(*[block("asleep")] * 5, block("ready"), block("signing_in")), [])
        self.assertEqual(len(self.lines()), 1)
        # The game answering somebody is.
        self.assertEqual(await self.look(block("running", LATER)), ["recovered"])
        self.assertEqual(self.lines()[-1], "Partner ID lookups are working again.")
        self.assertEqual(await self.look(block("running", LATEST), block("asleep", LATEST)), [])

    async def test_they_can_stop_again_after_recovering(self):
        posted = await self.look(
            block("backing_off"), block("running", LATER), block("backing_off", LATER), block("running", LATEST),
        )
        self.assertEqual(posted, ["stopped", "recovered", "stopped", "recovered"])
        self.assertEqual(self.site.records, {})

    async def test_a_success_before_the_newest_failure_is_no_recovery(self):
        # Between two looks: the rest ended, one lookup worked, the next failed.
        await self.look(block("backing_off"), block("backing_off", LATER))
        self.assertEqual(await self.look(block("asleep", LATER)), [])
        self.assertEqual(await self.look(block("running", LATEST)), ["recovered"])

    async def test_they_never_worked_and_then_do(self):
        self.assertEqual(await self.look(block("backing_off", None), block("asleep", None)), ["stopped"])
        self.assertEqual(await self.look(block("running", FIRST)), ["recovered"])

    async def test_incomplete_counts_as_stopped(self):
        self.assertEqual(await self.look(block("incomplete", None), block("incomplete", None)), ["stopped"])
        self.assertIn("a secret or a library is missing or wrong", self.lines()[0])
        # Fixed, so the API restarted: not proof until someone is answered.
        self.assertEqual(await self.look(block("ready", None)), [])
        self.assertEqual(await self.look(block("running", LATER)), ["recovered"])

    async def test_a_bot_restart_repeats_nothing_and_forgets_nothing(self):
        await self.look(block("backing_off"))
        self.start_bot()
        self.assertEqual(await self.look(block("backing_off"), block("asleep")), [])
        self.start_bot()
        self.assertEqual(await self.look(block("asleep"), block("asleep")), [])
        self.assertEqual(await self.look(block("running", LATER)), ["recovered"])
        self.assertEqual(len(self.lines()), 2)

    async def test_a_deploy_restarts_both_and_the_episode_stays_open(self):
        await self.look(block("backing_off"))
        self.start_bot()
        self.assertEqual(await self.look(block("ready", None), block("backing_off", None)), [])
        self.assertEqual(await self.look(block("running", LATER)), ["recovered"])

    async def test_the_first_success_after_a_restart_says_nothing(self):
        self.assertEqual(await self.look(block("ready", None), block("running", FIRST), block("running", LATER)), [])
        self.assertEqual(self.lines(), [])
        # The site was asked once whether a stop was open.
        self.assertEqual([call[0] for call in self.site.calls if call[0] != "health"], ["release"])

    async def test_switched_off_is_neither_line(self):
        self.assertEqual(await self.look(block("off", None), block("off", None)), [])
        await self.look(block("backing_off"))
        self.assertEqual(await self.look(block("off", None), block("off", None)), [])
        # On again: a clean start.
        self.assertEqual(await self.look(block("ready", None), block("running", LATER)), [])
        self.assertEqual(await self.look(block("backing_off", LATER)), ["stopped"])

    async def test_an_api_without_the_block_and_one_that_is_down(self):
        self.assertEqual(await self.look(None, "down"), [])
        self.site.lookup = "not an object"
        self.assertEqual(await self.ops.partner_lookups(NOW), [])
        self.assertIsNone(self.ops.lookups.last)
        # Gone quiet in the middle of an episode, it neither ends nor repeats.
        self.assertEqual(await self.look(block("backing_off"), None, "down", block("backing_off")), ["stopped"])

    async def test_a_post_discord_refused_is_tried_again(self):
        for state, last_success, expected in (("backing_off", FIRST, "stopped"), ("running", LATER, "recovered")):
            with self.subTest(expected):
                self.channel.refuse = True
                with self.assertRaises(discord.HTTPException):
                    await self.look(block(state, last_success))
                self.assertEqual(await self.look(block(state, last_success)), [expected])
        self.assertEqual(len(self.lines()), 2)


class TokenTests(LookupFixture):

    def token(self, days, state="asleep"):
        return block(state, steam_token_expires=(NOW + datetime.timedelta(days=days)).isoformat())

    async def test_warned_once_under_thirty_days(self):
        self.assertEqual(await self.look(self.token(30)), [])
        self.assertEqual(await self.look(self.token(29), self.token(29)), ["token"])
        stamp = int((NOW + datetime.timedelta(days=29)).timestamp())
        self.assertEqual(self.lines(), [
            f"The Steam token for Partner ID lookups runs out on <t:{stamp}:D> (<t:{stamp}:R>). "
            "Lookups stop then unless `PARTNER_LOOKUP_STEAM_REFRESH_TOKEN` on the API has a new one."
        ])
        self.assertEqual(self.site.records, {"lookups:token-20270120": "880001"})
        self.start_bot()
        self.assertEqual(await self.look(self.token(29)), [])
        # Settled, so it stops asking the site.
        claims = [call for call in self.site.calls if call[0] == "claim"]
        await self.look(self.token(29))
        self.assertEqual([call for call in self.site.calls if call[0] == "claim"], claims)

    async def test_a_new_token_gets_its_own_warning(self):
        await self.look(self.token(10))
        self.assertEqual(await self.look(self.token(200)), [])
        self.assertEqual(await self.look(self.token(20)), ["token"])

    async def test_one_already_out_says_so(self):
        await self.look(self.token(-1))
        self.assertIn("ran out on", self.lines()[0])

    async def test_a_stop_and_the_warning_in_one_look(self):
        self.assertEqual(await self.look(self.token(3, "backing_off")), ["stopped", "token"])

    async def test_a_refused_post_is_tried_again(self):
        self.channel.refuse = True
        with self.assertRaises(discord.HTTPException):
            await self.look(self.token(3))
        self.assertEqual(await self.look(self.token(3)), ["token"])


class RunningLineTests(unittest.TestCase):

    def test_by_state(self):
        for state, expected in (
            ("running", "The Partner ID lookup client was running."),
            ("signing_in", "The Partner ID lookup client was running."),
            ("asleep", "The Partner ID lookup client wasn't running."),
            ("ready", "The Partner ID lookup client wasn't running."),
            ("backing_off", "The Partner ID lookup client wasn't running."),
            ("incomplete", "The Partner ID lookup client wasn't running."),
            ("off", "Partner ID lookups are switched off."),
        ):
            with self.subTest(state):
                self.assertEqual(lookups.running_line(block(state)), expected)

    def test_what_it_cost_in_memory_once_that_is_known(self):
        line = lookups.running_line(block("asleep", memory_mb={"before": 480.4, "after": 529.6}))
        self.assertTrue(line.endswith("When it first started, the API went from 480 MB to 530 MB."), line)

    def test_nothing_known(self):
        self.assertIsNone(lookups.running_line(None))
        self.assertIsNone(lookups.running_line({}))
