"""
Reopens the forum posts Discord closed by itself while they are still open work,
on the team board and the public feedback forum. Nothing is posted and nobody is
pinged: the post only moves back among the open ones.

THE RULE
--------
A post is reopened when it is archived ("closed" in Discord's app), not locked, and
tagged neither Done nor Won't do. To keep a post closed, give it one of those two tags
or lock it: a post closed by hand without either looks the same as one that went quiet,
and comes back.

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
TOO_MANY_THREADS = 160006
AUDIT_REASON = "Still open: not tagged Done or Won't do"


def is_finished(thread):
    return any(name in FINISHED for name in tag_names(thread))


def has_unknown_tag(thread):
    """Whether the post carries a tag its forum no longer has. Only the raw ids tell:
    `applied_tags` leaves an unmatched one out."""
    return len(thread._applied_tags) > len(thread.applied_tags)  # pylint: disable=protected-access


def should_reopen(thread, now):
    return (
        thread.archived
        and not thread.locked
        and not is_finished(thread)
        and not has_unknown_tag(thread)
        and now - thread.archive_timestamp >= JUST_CLOSED
    )


class KeepOpen:
    """`get_forum` returns a forum from the client's cache or None (never a fetched
    one: a post's tags are only readable while its forum is cached). `fetch_thread` is
    a coroutine that always asks Discord."""

    def __init__(self, config, get_forum, fetch_thread):
        self.config = config
        self.get_forum = get_forum
        self.fetch_thread = fetch_thread

    async def sweep(self, now):
        """One run over both forums; how many posts were reopened. Never raises: it
        shares its loop with the queue repair, and an exception would end that loop."""
        reopened = 0
        for forum_id in (self.config.team_board_id, self.config.feedback_forum_id):
            try:
                reopened += await self._sweep_forum(forum_id, now)
            except Exception:
                logger.warning("Could not look for closed posts in forum %s", forum_id, exc_info=True)
        return reopened

    async def _sweep_forum(self, forum_id, now):
        forum = self.get_forum(forum_id)
        if forum is None:
            logger.warning("Forum %s is not in the cache; its closed posts wait an hour", forum_id)
            return 0
        there = {tag.name.casefold() for tag in forum.available_tags}
        if any(name.casefold() not in there for name in FINISHED):
            logger.warning("Forum %s lacks a %s tag; reopening nothing there", forum_id, " or ".join(FINISHED))
            return 0

        reopened = attempts = 0
        async for thread in forum.archived_threads(limit=None):  # the latest closed first
            if not should_reopen(thread, now):
                continue
            if reopened >= REOPEN_LIMIT or attempts >= ATTEMPT_LIMIT:
                break
            if len(forum.guild.threads) >= ACTIVE_CEILING:
                logger.warning("The server is near its limit of open threads; reopening nothing more")
                break
            attempts += 1
            try:
                reopened += await self._reopen(thread.id, now)
            except discord.HTTPException as exc:
                logger.warning("Could not reopen post %s", thread.id, exc_info=True)
                if exc.code == TOO_MANY_THREADS:
                    break
            except Exception:
                logger.warning("Could not reopen post %s", thread.id, exc_info=True)
        if reopened:
            logger.info("Reopened %s post(s) in forum %s", reopened, forum_id)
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
