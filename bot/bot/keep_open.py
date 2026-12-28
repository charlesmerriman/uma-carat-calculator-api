"""
Reopens the forum posts Discord closed by itself while they are still open work,
on the team board and the public feedback forum. Nothing is posted and nobody is
pinged: the post only moves back among the open ones.

THE RULE
--------
A post is reopened when it is archived ("closed" in Discord's app), not locked, carries a
tag but neither Done nor Won't do, and nobody closed it. A post without any tag is from
before the forums had them.

WHO CLOSED IT
-------------
The server's audit log has an entry for every post a person or a bot closes, a member
closing their own included, stamped within a second of the post's `archive_timestamp`.
Discord closing a quiet post leaves none. So no entry at that time means nobody did it,
but only as far back as the log was read: a post closed before that stays closed, and so
does everything when the log can't be read. A wrong reopening is worse than a missed one.
Discord keeps the log for 45 days. The first run reads back as far as its posts need;
after that a post someone closed is remembered, so a later run reads the last hour, or
nothing at all.

NEVER A FINISHED POST
---------------------
Whoever finishes a post tags it first and archives it after (Discord takes no tag
change on an archived post), so a finished post always carries its tag by the time it
is archived. What could still go wrong, and what stops it:

* The list of archived posts is seconds old by the time a post's turn comes: the post
  is read again right before it is reopened.
* Someone closes a post and tags it a moment later: a post archived in the last ten
  minutes waits for the next hour.
* discord.py silently leaves out a tag it can't match to the forum, so a Done post can
  look untagged. A forum without both tags by name (one was renamed) is skipped whole,
  and so is a post carrying a tag the forum no longer has (one was deleted and remade:
  the old posts keep the old id).

WHY NOT A LONGER AUTO-ARCHIVE TIME
----------------------------------
`auto_archive_duration` (at most a week) only decides how long a post stays in the
channel list. Both forums' posts, set to one or three days, were seen to close after
about 30 days without a message (Discord documents no figure), so raising it would save
no reopening. A reopening counts as activity, so a quiet post needs one about once a
month.
"""

import datetime
import logging

import discord

from bot.board import FINISHED
from bot.team import tag_names

logger = logging.getLogger(__name__)

# Per forum and run. A backlog clears over a few hours, and discord.py waits out any
# rate limit on the way.
REOPEN_LIMIT = 5
# Failures count here, so posts that always fail can't turn a run into a long list of
# refused requests, and don't use up the places of the ones behind them.
ATTEMPT_LIMIT = 10
JUST_CLOSED = datetime.timedelta(minutes=10)
# Discord caps a server's open threads (1,000 by most accounts; its documentation gives
# no number) and then refuses to open any more, new posts included. Stop well before.
ACTIVE_CEILING = 800
# One read of the audit log per run, back to the oldest post in question and never
# further than this many thread changes (100 to a request). The full 45 days were about
# 1,500 on a busy month, a day of retagging alone several hundred.
AUDIT_LIMIT = 3000
AUDIT_KEPT = datetime.timedelta(days=45)
# How far apart a post's archive time and its audit entry may be. Seen: 0.2 seconds.
SAME_MOMENT = datetime.timedelta(minutes=1)
TOO_MANY_THREADS = 160006
AUDIT_REASON = "Closed by itself while still open"


def is_finished(thread):
    return any(name in FINISHED for name in tag_names(thread))


def has_unknown_tag(thread):
    """Whether the post carries a tag its forum no longer has. Only the raw ids tell:
    `applied_tags` leaves an unmatched one out."""
    return len(thread._applied_tags) > len(thread.applied_tags)  # pylint: disable=protected-access


def should_reopen(thread, now):
    """Everything the post itself can tell. Who closed it is the audit log's part."""
    return bool(
        thread.archived
        and not thread.locked
        and thread.applied_tags
        and not is_finished(thread)
        and not has_unknown_tag(thread)
        and JUST_CLOSED <= now - thread.archive_timestamp <= AUDIT_KEPT
    )


def closed_itself(thread, closings, reach):
    """Whether the audit log shows that nobody closed the post. `closings` and `reach`
    come from KeepOpen._closings."""
    closed = thread.archive_timestamp - SAME_MOMENT
    if closed < reach:
        return False  # before what was read: unknown, so it stays closed
    by_hand = closings.get(thread.id)
    return by_hand is None or by_hand < closed


class KeepOpen:
    """`get_forum` returns a forum from the client's cache or None (never a fetched
    one: a post's tags are only readable while its forum is cached). `fetch_thread` is
    a coroutine that always asks Discord."""

    def __init__(self, config, get_forum, fetch_thread):
        self.config = config
        self.get_forum = get_forum
        self.fetch_thread = fetch_thread
        # Posts the audit log settled as staying closed, as (id, archive time): one
        # that opens and closes again has a new time and is looked at afresh.
        self._settled = set()

    async def sweep(self, now):
        """One run over both forums; how many posts were reopened. Never raises: it
        shares its loop with the queue repair, and an exception would end that loop."""
        found = []
        for forum_id in (self.config.team_board_id, self.config.feedback_forum_id):
            try:
                forum = self.get_forum(forum_id)
                posts = await self._closed_posts(forum, forum_id, now)
            except Exception:
                logger.warning("Could not look for closed posts in forum %s", forum_id, exc_info=True)
                continue
            if posts:
                found.append((forum, posts))
        if not found:
            return 0

        oldest = min(post.archive_timestamp for _forum, posts in found for post in posts)
        try:
            closings, reach = await self._closings(found[0][0].guild, oldest)
        except Exception:
            logger.warning("Could not read the audit log, so no post is reopened", exc_info=True)
            return 0
        reopened = 0
        for forum, posts in found:
            quiet = [post for post in posts if closed_itself(post, closings, reach)]
            self._settled.update((post.id, post.archive_timestamp) for post in posts if post not in quiet)
            reopened += await self._reopen_some(forum, quiet, now)
        return reopened

    async def _closed_posts(self, forum, forum_id, now):
        """The forum's closed posts that look like open work, the latest closed first."""
        if forum is None:
            logger.warning("Forum %s is not in the cache; its closed posts wait an hour", forum_id)
            return []
        there = {tag.name.casefold() for tag in forum.available_tags}
        if any(name.casefold() not in there for name in FINISHED):
            logger.warning("Forum %s lacks a %s tag; reopening nothing there", forum_id, " or ".join(FINISHED))
            return []
        return [
            thread async for thread in forum.archived_threads(limit=None)
            if should_reopen(thread, now) and (thread.id, thread.archive_timestamp) not in self._settled
        ]

    async def _closings(self, guild, oldest):
        """When each post was last closed by someone, and how far back that is known:
        ({post id: time}, time)."""
        closings, reach = {}, discord.utils.utcnow()
        async for entry in guild.audit_logs(limit=AUDIT_LIMIT, action=discord.AuditLogAction.thread_update):
            reach = entry.created_at  # newest first
            if getattr(entry.after, "archived", False):
                closings.setdefault(entry.target.id, entry.created_at)
            if reach < oldest - SAME_MOMENT:
                break
        return closings, reach

    async def _reopen_some(self, forum, posts, now):
        reopened = attempts = 0
        for post in posts:
            if reopened >= REOPEN_LIMIT or attempts >= ATTEMPT_LIMIT:
                break
            if len(forum.guild.threads) >= ACTIVE_CEILING:
                logger.warning("The server is near its limit of open threads; reopening nothing more")
                break
            attempts += 1
            try:
                reopened += await self._reopen(post.id, now)
            except discord.HTTPException as exc:
                logger.warning("Could not reopen post %s", post.id, exc_info=True)
                if exc.code == TOO_MANY_THREADS:
                    break
            except Exception:
                logger.warning("Could not reopen post %s", post.id, exc_info=True)
        if reopened:
            logger.info("Reopened %s post(s) in forum %s", reopened, forum.id)
        return reopened

    async def _reopen(self, thread_id, now):
        """Read the post again, and reopen it if the rule still holds."""
        thread = await self.fetch_thread(thread_id)
        if not should_reopen(thread, now):
            return False
        after = await thread.edit(archived=False, reason=AUDIT_REASON)
        if after.locked or is_finished(after):
            # Finished between the read and the edit: put it back as it was.
            await after.edit(archived=True)
            return False
        return True
