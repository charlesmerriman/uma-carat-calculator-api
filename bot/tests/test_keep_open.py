"""Closed posts come back while they are open work, quietly, and a finished one never
does: not from a stale list, not after a tag is renamed or remade."""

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


def refused(status=400, code=0):
    response = SimpleNamespace(status=status, reason="no")
    return discord.HTTPException(response, {"code": code, "message": "no"})


class ClosedForum(FakeForum):
    """A forum whose archived posts are `closed`, listed as Discord lists them."""

    def __init__(self, forum_id, closed=(), tags=FEEDBACK_TAGS):
        super().__init__(forum_id, tags)
        self.closed = list(closed)
        self.guild = SimpleNamespace(threads=[])

    async def archived_threads(self, *, limit):
        assert limit is None
        for thread in self.closed:
            yield thread


class KeepOpenTests(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.team = ClosedForum(TEAM_BOARD)
        self.feedback = ClosedForum(FEEDBACK)
        self.forums = {TEAM_BOARD: self.team, FEEDBACK: self.feedback}
        # What Discord answers when a post is read again: itself unless a test says so.
        self.fresh = {}
        self.fetched = []

    def closed(self, thread_id, *tags, forum=None, **state):
        """A closed post in the feedback forum (or `forum`)."""
        forum = forum or self.feedback
        thread = FakeThread(thread_id, forum.id, tags)
        thread.archived = True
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

        return await KeepOpen(CONFIG, self.forums.get, fetch).sweep(NOW)

    async def test_open_work_comes_back_on_both_forums_without_a_word(self):
        posts = [
            self.closed(1, "Bug", "Planned", forum=self.team),
            self.closed(2, "Feature", forum=self.team),
            self.closed(3, "Feature", "Not Done"),
            self.closed(4, "Feature", "In Progress"),
            self.closed(5),
        ]
        self.assertEqual(await self.sweep(), 5)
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
        # Not even read a second time.
        self.assertEqual(self.fetched, [])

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
        self.feedback.guild.threads = [None] * keep_open.ACTIVE_CEILING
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


class DiscordPyTests(unittest.TestCase):
    """The one private attribute the rule leans on, against the real library."""

    def test_a_real_thread_keeps_the_ids_it_cannot_name(self):
        guild = SimpleNamespace(id=1, get_channel=lambda _id: None)
        thread = discord.Thread(guild=guild, state=None, data={
            "id": "2", "parent_id": "3", "owner_id": "4", "name": "A post", "type": 11,
            "message_count": 0, "member_count": 0, "applied_tags": ["5"],
            "thread_metadata": {
                "archived": True, "auto_archive_duration": 1440, "archive_timestamp": "2026-10-01T00:00:00+00:00",
            },
        })
        self.assertEqual(thread.applied_tags, [])
        self.assertTrue(keep_open.has_unknown_tag(thread))
        self.assertFalse(keep_open.should_reopen(thread, NOW))
