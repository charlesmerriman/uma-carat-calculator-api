"""Posts that closed by themselves come back while they are open work, quietly. One that
someone closed never does, nor a finished one: not from a stale list, not after a tag is
renamed or remade, not when the audit log can't say."""

import datetime
import unittest
from types import SimpleNamespace
from unittest import mock

import discord

from bot import keep_open
from bot.client import SiteBot
from bot.keep_open import KeepOpen
from tests.fakes import CONFIG, FEEDBACK, FEEDBACK_TAGS, TEAM_BOARD, FakeForum, FakeThread, tag

NOW = datetime.datetime(2026, 12, 28, 12, tzinfo=datetime.timezone.utc)
CLOSED_AT = NOW - datetime.timedelta(days=2)


def refused(status=400, code=0):
    response = SimpleNamespace(status=status, reason="no")
    return discord.HTTPException(response, {"code": code, "message": "no"})


def entry(target_id, when, **after):
    """An audit log entry: what a thread changed to."""
    return SimpleNamespace(target=SimpleNamespace(id=target_id), created_at=when, after=SimpleNamespace(**after))


class FakeGuild:
    """The server's open threads and its audit log, newest entry first. The log starts
    with an old, unrelated entry: it reaches back past every post unless a test says so."""

    def __init__(self):
        self.threads = []
        self.log = [entry(9, NOW - datetime.timedelta(days=44), name="Renamed")]
        self.reads = 0
        self.failure = None

    async def audit_logs(self, *, limit, action):
        assert action is discord.AuditLogAction.thread_update
        self.reads += 1
        if self.failure:
            raise self.failure
        for item in sorted(self.log, key=lambda item: item.created_at, reverse=True)[:limit]:
            yield item


class ClosedForum(FakeForum):
    """A forum whose archived posts are `closed`, listed as Discord lists them."""

    def __init__(self, forum_id, guild):
        super().__init__(forum_id, FEEDBACK_TAGS)
        self.closed = []
        self.guild = guild

    async def archived_threads(self, *, limit):
        assert limit is None
        for thread in self.closed:
            yield thread


class KeepOpenFixture(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.guild = FakeGuild()
        self.team = ClosedForum(TEAM_BOARD, self.guild)
        self.feedback = ClosedForum(FEEDBACK, self.guild)
        self.forums = {TEAM_BOARD: self.team, FEEDBACK: self.feedback}
        # What Discord answers when a post is read again: itself unless a test says so.
        self.fresh = {}
        self.fetched = []
        self.keeper = None

    def closed(self, thread_id, *tags, forum=None, **state):
        """A closed post in the feedback forum (or `forum`)."""
        forum = forum or self.feedback
        thread = FakeThread(thread_id, forum.id, tags)
        thread.archived = True
        thread.archive_timestamp = CLOSED_AT
        for name, value in state.items():
            setattr(thread, name, value)
        forum.closed.append(thread)
        return thread

    async def sweep(self):
        async def fetch(thread_id):
            self.fetched.append(thread_id)
            answer = self.fresh.get(thread_id)
            if isinstance(answer, Exception):
                raise answer
            return answer or next(t for f in self.forums.values() for t in f.closed if t.id == thread_id)

        # The same worker from run to run, unless a test restarts it.
        self.keeper = self.keeper or KeepOpen(CONFIG, self.forums.get, fetch)
        return await self.keeper.sweep(NOW)


class RuleTests(KeepOpenFixture):

    async def test_open_work_comes_back_on_both_forums_without_a_word(self):
        posts = [
            self.closed(1, "Bug", "Planned", forum=self.team),
            self.closed(2, "Feature", forum=self.team),
            self.closed(3, "Feature", "Not Done"),
            self.closed(4, "Feature", "In Progress"),
        ]
        self.assertEqual(await self.sweep(), 4)
        # One look at the log for all of them.
        self.assertEqual(self.guild.reads, 1)
        for thread in posts:
            self.assertEqual(thread.changes, [{"archived": False, "reason": keep_open.AUDIT_REASON}])
            self.assertEqual((thread.edits, thread.sent), ([], []))

    async def test_finished_and_locked_posts_stay_closed(self):
        for number, name in enumerate(("Done", "Won't do")):
            self.closed(10 + number, "Bug", name, forum=self.team)
            # Not Done left on by hand beside it changes nothing.
            self.closed(20 + number, "Bug", "Not Done", name)
        self.closed(30, "Feature", "Not Done", locked=True)
        self.assertEqual(await self.sweep(), 0)
        # Not even read a second time, and no log needed.
        self.assertEqual((self.fetched, self.guild.reads), ([], 0))

    async def test_an_untagged_post_stays_closed(self):
        self.closed(35)
        self.assertEqual(await self.sweep(), 0)

    async def test_a_post_that_changed_since_the_list_is_left_alone(self):
        for number, (tags, state) in enumerate((
            (("Bug", "Done"), {"archived": True}),
            (("Bug",), {"archived": True, "locked": True}),
            # Reopened for its tag, not archived again yet.
            (("Bug", "Done"), {"archived": False}),
        )):
            with self.subTest(tags=tags, state=state):
                listed = self.closed(40 + number, "Bug")
                now = FakeThread(listed.id, FEEDBACK, tags)
                now.archive_timestamp = CLOSED_AT
                for name, value in state.items():
                    setattr(now, name, value)
                self.fresh[listed.id] = now
                self.assertEqual(await self.sweep(), 0)
                self.assertEqual((listed.changes, now.changes), ([], []))

    async def test_a_post_finished_during_the_edit_is_closed_again(self):
        thread = self.closed(50, "Bug")
        edit = thread.edit

        async def finished_meanwhile(**kwargs):
            thread.applied_tags = [tag("Bug"), tag("Done")]
            return await edit(**kwargs)

        thread.edit = finished_meanwhile
        self.assertEqual(await self.sweep(), 0)
        self.assertTrue(thread.archived)

    async def test_a_post_closed_moments_ago_waits_for_its_tag(self):
        self.closed(60, "Bug", archive_timestamp=NOW - datetime.timedelta(minutes=9))
        self.assertEqual(await self.sweep(), 0)
        self.closed(61, "Bug", archive_timestamp=NOW - datetime.timedelta(minutes=10))
        self.assertEqual(await self.sweep(), 1)

    async def test_a_renamed_finished_tag_stops_that_forum_only(self):
        self.feedback.available_tags = [t for t in self.feedback.available_tags if t.name != "Done"] + [tag("Shipped")]
        self.closed(70, "Bug", "Shipped")
        self.closed(71, "Bug", forum=self.team)
        with self.assertLogs("bot.keep_open", "WARNING"):
            self.assertEqual(await self.sweep(), 1)
        self.assertEqual(self.fetched, [71])

    async def test_a_post_with_a_tag_the_forum_lost_is_left_alone(self):
        """Done deleted and remade: the old posts keep an id nothing matches."""
        self.closed(80, "Bug", unknown_tags=[123])
        self.assertEqual(await self.sweep(), 0)

    async def test_a_forum_outside_the_cache_is_skipped(self):
        del self.forums[TEAM_BOARD]
        self.closed(81, "Bug")
        with self.assertLogs("bot.keep_open", "WARNING"):
            self.assertEqual(await self.sweep(), 1)

    async def test_a_backlog_goes_a_few_at_a_time(self):
        for number in range(12):
            self.closed(100 + number, "Bug")
            self.closed(200 + number, "Bug", forum=self.team)
        self.assertEqual(await self.sweep(), 2 * keep_open.REOPEN_LIMIT)
        self.assertEqual(await self.sweep(), 2 * keep_open.REOPEN_LIMIT)
        self.assertEqual(await self.sweep(), 4)

    async def test_a_failing_post_does_not_stop_the_rest(self):
        self.closed(300, "Bug")
        self.closed(301, "Bug")
        self.closed(302, "Bug")
        self.fresh = {300: refused(404), 301: TimeoutError()}
        with self.assertLogs("bot.keep_open", "WARNING"):
            self.assertEqual(await self.sweep(), 1)

    async def test_failures_are_bounded(self):
        for number in range(keep_open.ATTEMPT_LIMIT + 5):
            self.closed(400 + number, "Bug")
            self.fresh[400 + number] = refused(403)
        with self.assertLogs("bot.keep_open", "WARNING"):
            await self.sweep()
        self.assertEqual(len(self.fetched), keep_open.ATTEMPT_LIMIT)

    async def test_the_thread_limit_stops_it(self):
        self.closed(500, "Bug")
        self.closed(501, "Bug")
        self.fresh = {500: refused(400, keep_open.TOO_MANY_THREADS)}
        with self.assertLogs("bot.keep_open", "WARNING"):
            self.assertEqual(await self.sweep(), 0)
        self.assertEqual(self.fetched, [500])
        self.fresh = {}
        self.guild.threads = [None] * keep_open.ACTIVE_CEILING
        with self.assertLogs("bot.keep_open", "WARNING"):
            self.assertEqual(await self.sweep(), 0)

    async def test_a_forum_that_cannot_be_listed_does_not_stop_the_other(self):
        self.team.archived_threads = None  # calling it raises a TypeError
        self.closed(600, "Bug")
        with self.assertLogs("bot.keep_open", "WARNING"):
            self.assertEqual(await self.sweep(), 1)

    async def test_the_hourly_loop_repairs_the_queue_first_and_sweeps_either_way(self):
        for failure in (None, refused(500)):
            with self.subTest(failure=failure):
                calls = mock.Mock()
                calls.reconcile = mock.AsyncMock(side_effect=failure)
                calls.sweep = mock.AsyncMock()
                bot = SimpleNamespace(
                    board=SimpleNamespace(reconcile=calls.reconcile), keep_open=SimpleNamespace(sweep=calls.sweep),
                )
                await SiteBot.hourly_reconcile(bot)
                self.assertEqual([call[0] for call in calls.mock_calls], ["reconcile", "sweep"])


class AuditLogTests(KeepOpenFixture):

    async def test_a_post_someone_closed_stays_closed(self):
        second = datetime.timedelta(seconds=1)
        # The two stamps are a moment apart, either way round.
        for number, when in enumerate((CLOSED_AT, CLOSED_AT + second, CLOSED_AT - second)):
            self.closed(36 + number, "Bug", "Not Done")
            self.guild.log.append(entry(36 + number, when, archived=True))
        self.assertEqual(await self.sweep(), 0)
        self.assertEqual(self.fetched, [])

    async def test_a_settled_post_needs_no_second_look(self):
        thread = self.closed(41, "Bug")
        self.guild.log.append(entry(41, CLOSED_AT, archived=True))
        self.assertEqual((await self.sweep(), await self.sweep(), self.guild.reads), (0, 0, 1))
        # Opened again since, and this time it went quiet by itself.
        thread.archive_timestamp = NOW - datetime.timedelta(hours=1)
        self.assertEqual((await self.sweep(), self.guild.reads), (1, 2))

    async def test_only_the_latest_closing_counts(self):
        """Closed by hand once, reopened by a reply, then quiet until Discord closed it."""
        self.closed(39, "Bug")
        self.guild.log += [
            entry(39, CLOSED_AT - datetime.timedelta(days=31), archived=True),
            entry(39, CLOSED_AT - datetime.timedelta(days=30), archived=False),
            entry(8, CLOSED_AT, archived=True),
        ]
        self.assertEqual(await self.sweep(), 1)

    async def test_an_unknown_past_stays_closed(self):
        """The log stops short of the post: by its age, by what is left of it, or at
        the entries read."""
        busy = [entry(8, NOW, name="x")] * keep_open.AUDIT_LIMIT
        for log, closed_at in (
            (self.guild.log, NOW - datetime.timedelta(days=46)),
            ([entry(8, CLOSED_AT + datetime.timedelta(hours=1), name="x")], CLOSED_AT),
            ([], CLOSED_AT),
            (busy + self.guild.log, CLOSED_AT),
        ):
            with self.subTest(entries=len(log), closed_at=closed_at):
                self.keeper = None
                self.guild.log, self.feedback.closed = log, []
                self.closed(45, "Bug", archive_timestamp=closed_at)
                self.assertEqual(await self.sweep(), 0)

    async def test_an_unreadable_log_reopens_nothing(self):
        self.closed(47, "Bug")
        self.guild.failure = refused(403)
        with self.assertLogs("bot.keep_open", "WARNING"):
            self.assertEqual(await self.sweep(), 0)
        self.assertEqual(self.fetched, [])


class DiscordPyTests(unittest.TestCase):
    """What the rule leans on in the real library."""

    def test_a_real_thread_keeps_the_ids_it_cannot_name(self):
        forum = SimpleNamespace(type=discord.ChannelType.forum, get_tag={5: tag("Bug")}.get)
        guild = SimpleNamespace(id=1, get_channel=lambda _id: forum)
        for ids, reopen in ((["5"], True), (["5", "6"], False), ([], False)):
            with self.subTest(ids=ids):
                thread = discord.Thread(guild=guild, state=None, data={
                    "id": "2", "parent_id": "3", "owner_id": "4", "name": "A post", "type": 11,
                    "message_count": 0, "member_count": 0, "applied_tags": ids,
                    "thread_metadata": {
                        "archived": True, "auto_archive_duration": 1440, "archive_timestamp": CLOSED_AT.isoformat(),
                    },
                })
                self.assertEqual(keep_open.should_reopen(thread, NOW), reopen)

    def test_a_real_audit_entry_says_what_was_closed(self):
        guild = SimpleNamespace(id=1, get_thread=lambda _id: None, get_member=lambda _id: None, _state=None)
        closing = discord.AuditLogEntry(
            users={}, integrations={}, app_commands={}, automod_rules={}, webhooks={}, guild=guild, data={
                "id": str(discord.utils.time_snowflake(CLOSED_AT)), "user_id": "4", "target_id": "2",
                "action_type": 111,
                "changes": [{"key": "archived", "old_value": False, "new_value": True}],
            },
        )
        self.assertEqual((closing.target.id, closing.after.archived), (2, True))
