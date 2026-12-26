"""
The team board's order and its echoes (discord-bot-plan.md, Step 6b): the
ordered queue (read privately with /queue show), the Monday summary, and the
status mirror back to the public post a team copy came from.

THE QUEUE FOLLOWS THE TAGS
--------------------------
The order lives on the site (TeamQueueEntry); WHAT is in it comes from the
board's status tags, so the team never maintains two lists:

    tagged Planned or In progress    -> in the queue (new ones join the bottom)
    tagged Done or Won't do, or none -> out of it (the rest close up)

The worker sees each tag change as it happens (on_thread_update). Because a
restart or an outage can miss one, it also repairs the queue against the
board on start and every hour (`reconcile`), keeping every post's place.

NO PINNED "UP NEXT" (owner, 2026-10-21)
--------------------------------------
This worker used to keep an "Up next" message pinned in #calc-ops, rebuilt
from the tags on every change. It was dropped: the board's own pinned post,
the Priority list, already gives the order of everything with reasons (it is
written by hand, not by this worker), and a second, tag-sorted copy in another
channel only repeated it and drifted from it. `/queue show` still prints the
queue privately to whoever asks: Now (In progress), Next (numbered), then one
line counting the rest and linking the Priority list.

The old message (site record `upnext:<channel>`) is no longer touched; delete
it by hand once this is live.

THE MIRROR
----------
A team copy made by "Send to team board" carries the public post it came from
(the site's `promote:<public post>` record, whose message is the copy). When
the copy's status changes, the public post takes the same one (Planned, In
progress, Done or Won't do) and keeps its other tags, with one short reply when
that is news (Planned to In progress changes the tag alone). Not Done stays beside Planned and In
progress, and goes when the post becomes Done or Won't do.
"""

import datetime
import logging
import time

import discord
from discord import app_commands

from bot import format as fmt
from bot.api import SiteUnavailable
from bot.team import NO_MENTIONS, NOT_DONE, PRIORITY_TAGS, STATUS_TAGS, TYPE_TAGS, fit_tags, resolve_tags, tag_names

logger = logging.getLogger(__name__)

QUEUED = ("Planned", "In progress")
FINISHED = ("Done", "Won't do")
# In progress says what Planned does, so a post that goes through both is told once.
PUBLIC_REPLY = {
    "Planned": fmt.PUBLIC_PLANNED,
    "In progress": fmt.PUBLIC_PLANNED,
    "Done": fmt.PUBLIC_DONE,
    "Won't do": fmt.PUBLIC_WONT,
}
DESCRIPTION_LIMIT = 4096
NEW_POST_DAYS = 7
TITLES_CACHE_SECONDS = 60


def status_of(thread):
    """The post's status tag, or None for a new post. Not Done is no status:
    it's on every open post, planned or not."""
    return next((name for name in tag_names(thread) if name in (*QUEUED, *FINISHED)), None)


def priority_of(thread):
    return next((name for name in tag_names(thread) if name in PRIORITY_TAGS), None)


def is_task(thread):
    """A post with a type tag. Notes like "How this board works" have none."""
    return any(name in TYPE_TAGS for name in tag_names(thread))


def created(thread):
    return discord.utils.snowflake_time(thread.id)


def link(thread):
    """A markdown link to the post. Brackets in a title would end the link
    text early, so they become parentheses."""
    title = thread.name.replace("[", "(").replace("]", ")")
    return f"[{title}]({thread.jump_url})"


def queue_order(threads):
    """The posts that belong in the queue, oldest first: the order new ones
    join in when the queue is rebuilt."""
    return [thread.id for thread in sorted(threads, key=lambda t: t.id) if status_of(thread) in QUEUED]


def fit(lines, limit=DESCRIPTION_LIMIT):
    """Join lines, dropping from the end until it fits, with a closing note."""
    text = "\n".join(lines)
    if len(text) <= limit:
        return text
    for keep in range(len(lines) - 1, -1, -1):
        text = "\n".join([*lines[:keep], f"…and {len(lines) - keep} more lines on the board"])
        if len(text) <= limit:
            return text
    return text[:limit]


def pinned_post(threads):
    """The board's pinned post (the Priority list), or None. A forum pins at
    most one post; a thread without flags (an old cache entry) counts as not
    pinned."""
    return next((t for t in threads if getattr(getattr(t, "flags", None), "pinned", False)), None)


def backlog_line(threads):
    """One line for everything not yet queued: a count per priority, and a link
    to the Priority list for the actual order. e.g.
    "Backlog: 27 posts (2 high, 14 normal, 11 low). Full order: [📌 Priority list](...)" """
    backlog = [thread for thread in threads if status_of(thread) is None and is_task(thread)]
    counts = {priority: 0 for priority in PRIORITY_TAGS}
    for thread in backlog:
        if priority_of(thread):
            counts[priority_of(thread)] += 1
    split = ", ".join(f"{count} {priority.lower()}" for priority, count in counts.items() if count)
    text = f"Backlog: {len(backlog)} posts" + (f" ({split})" if split else "") + "."
    pinned = pinned_post(threads)
    if pinned:
        text += f" Full order: {link(pinned)}"
    return f"*{text}*"


def render_queue(threads, queue_ids):
    """The /queue show embed: Now, Next (numbered by the site's queue), and one
    backlog line. Lines carry the post title only: a priority emoji on each
    one was noise next to an order that already says what comes first."""
    by_id = {thread.id: thread for thread in threads}
    queued = [by_id[int(tid)] for tid in queue_ids if int(tid) in by_id]

    now = [thread for thread in queued if status_of(thread) == "In progress"]
    upcoming = [thread for thread in queued if status_of(thread) == "Planned"]
    lines = ["🔨 **Now**"]
    lines += [f"- {link(thread)}" for thread in now] or ["Nothing in progress."]
    lines += ["", "⏭️ **Next**"]
    lines += [f"{number}. {link(thread)}" for number, thread in enumerate(upcoming, start=1)] or [fmt.NOTHING_NEXT]
    lines += ["", backlog_line(threads)]
    embed = discord.Embed(title="The queue", description=fit(lines), colour=0xE6D28A)
    embed.set_footer(text=fmt.QUEUE_FOOTER)
    embed.timestamp = discord.utils.utcnow()
    return embed


def render_weekly(threads, today):
    """The Monday summary: counts per status, and the posts that arrived in
    the last week."""
    tasks = [thread for thread in threads if is_task(thread)]
    counts = {status: 0 for status in ("New", *QUEUED, *FINISHED)}
    for thread in tasks:
        counts[status_of(thread) or "New"] += 1
    since = datetime.datetime.combine(today, datetime.time(), tzinfo=datetime.timezone.utc) - datetime.timedelta(
        days=NEW_POST_DAYS
    )
    arrived = sorted((t for t in tasks if created(t) >= since), key=lambda t: t.id)
    lines = [" · ".join(f"{status}: {count}" for status, count in counts.items()), ""]
    lines.append(f"**New this week** ({len(arrived)})")
    lines += [f"- {link(thread)}" for thread in arrived] or ["Nothing new."]
    return discord.Embed(title=f"Team board, week of {today.isoformat()}", description=fit(lines), colour=0xE6D28A)


class Board:
    """The queue, the Monday summary and the mirror. `get_channel` returns a
    channel by id; `list_threads` returns every team-board post, open and
    archived. Both are coroutines the client provides."""

    def __init__(self, api, config, get_channel, list_threads):
        self.api = api
        self.config = config
        self.get_channel = get_channel
        self.list_threads = list_threads
        # Titles for /queue autocomplete: (when, titles). None, not 0.0: time.monotonic() counts from boot, so
        # on a machine up for under a minute a 0.0 stamp would look fresh.
        self._titles = (None, {})

    def _on_board(self, thread):
        return getattr(thread, "parent_id", None) == self.config.team_board_id

    # ── Keeping the queue in step with the tags ──

    async def on_thread_create(self, thread):
        if not self._on_board(thread):
            return
        if status_of(thread) in QUEUED:
            await self._queue_call(self.api.queue_add, thread.id)

    async def on_thread_update(self, before, after):
        """A post's tags or title changed. Returns the new status when it moved."""
        if not self._on_board(after):
            return None
        old, new = status_of(before), status_of(after)
        moved = old != new
        if moved:
            if new in QUEUED and old not in QUEUED:
                await self._queue_call(self.api.queue_add, after.id)
            elif old in QUEUED and new not in QUEUED:
                await self._queue_call(self.api.queue_remove, after.id)
            await self.mirror(after, new)
        return new if moved else None

    async def on_thread_delete(self, thread):
        if self._on_board(thread):
            await self._queue_call(self.api.queue_remove, thread.id)

    async def _queue_call(self, call, *args):
        try:
            return await call(*args)
        except SiteUnavailable:
            # The hourly reconcile repairs whatever this missed.
            return None

    async def reconcile(self):
        """Rebuild the queue from the board's tags, keeping every place. On
        start and every hour."""
        threads = await self.list_threads()
        self._titles = (time.monotonic(), {thread.id: thread.name for thread in threads})
        await self._queue_call(self.api.queue_sync, queue_order(threads))

    # ── The Monday summary ──

    async def weekly(self, today):
        """Post the week's summary once, on a Monday. Returns whether it posted."""
        if today.weekday() != 0:
            return False
        key = f"weekly:{today:%Y%m%d}"
        try:
            claim = await self.api.claim(key, self.config.ops_channel_id)
        except SiteUnavailable:
            return False
        if claim.status != 201:
            return False
        threads = await self.list_threads()
        ops = await self.get_channel(self.config.ops_channel_id)
        message = await ops.send(embed=render_weekly(threads, today), allowed_mentions=NO_MENTIONS)
        try:
            await self.api.record(key, message.id)
        except SiteUnavailable:
            logger.error("Weekly summary %s posted but not recorded", message.id)
        return True

    # ── The mirror ──

    async def mirror(self, team_thread, status):
        """Echo a team copy's new status onto the public post it came from.
        Returns the public status set, or None when nothing changed."""
        if status not in STATUS_TAGS:
            return None
        try:
            record = await self.api.find_record(team_thread.id)
        except SiteUnavailable:
            return None
        key = record.data.get("key", "") if record.ok else ""
        if not key.startswith("promote:"):
            return None
        try:
            public = await self.get_channel(int(key.split(":", 1)[1]))
            names = tag_names(public)
            kept = [name for name in names if name not in (*STATUS_TAGS, NOT_DONE)]
            open_mark = [NOT_DONE] if NOT_DONE in names and status in QUEUED else []
            wanted = fit_tags(kept, *open_mark, status)
            if set(wanted) == set(names):
                return None
            forum = await self.get_channel(self.config.feedback_forum_id)
            await public.edit(archived=False, applied_tags=resolve_tags(forum, wanted))
            # Nothing to say when the status it had says the same: Planned before
            # In progress, or one set by hand with Not Done left on.
            reply = PUBLIC_REPLY[status]
            if reply not in {PUBLIC_REPLY.get(name) for name in names}:
                await public.send(reply, allowed_mentions=NO_MENTIONS)
        except discord.HTTPException:
            logger.warning("Could not mirror %s onto %s", status, key, exc_info=True)
            return None
        return status

    # ── /queue ──

    def refusal(self, interaction):
        if interaction.guild_id != self.config.guild_id:
            return fmt.WRONG_PLACE
        roles = getattr(interaction.user, "roles", None) or ()
        if not any(role.id == self.config.team_role_id for role in roles):
            return fmt.NEED_TEAM_ROLE
        return None

    async def _guard(self, interaction):
        reason = self.refusal(interaction)
        if reason:
            await interaction.response.send_message(reason, ephemeral=True)
            return False
        await interaction.response.defer(ephemeral=True, thinking=True)
        return True

    async def show(self, interaction):
        if not await self._guard(interaction):
            return
        try:
            threads = await self.list_threads()
            answer = await self.api.queue()
        except SiteUnavailable:
            await interaction.followup.send(fmt.SITE_DOWN, ephemeral=True)
            return
        embed = render_queue(threads, answer.data.get("thread_ids", []))
        await interaction.followup.send(embed=embed, ephemeral=True)

    async def move(self, interaction, post, position):
        if not await self._guard(interaction):
            return
        if not str(post).isdigit():
            await interaction.followup.send(fmt.NOT_QUEUED, ephemeral=True)
            return
        try:
            answer = await self.api.queue_move(post, position)
        except SiteUnavailable:
            await interaction.followup.send(fmt.SITE_DOWN, ephemeral=True)
            return
        if answer.status == 404:
            await interaction.followup.send(fmt.NOT_QUEUED, ephemeral=True)
            return
        ids = answer.data.get("thread_ids", [])
        await interaction.followup.send(fmt.MOVED.format(position=ids.index(str(post)) + 1), ephemeral=True)

    async def suggest(self, current):
        """Autocomplete: queued posts whose title contains what's typed."""
        stamp, titles = self._titles
        if stamp is None or time.monotonic() - stamp > TITLES_CACHE_SECONDS:
            try:
                titles = {thread.id: thread.name for thread in await self.list_threads()}
            except discord.HTTPException:
                titles = {}
            self._titles = (time.monotonic(), titles)
        try:
            ids = (await self.api.queue()).data.get("thread_ids", [])
        except SiteUnavailable:
            return []
        typed = (current or "").lower()
        return [
            app_commands.Choice(name=f"{number}. {titles.get(int(tid), tid)}"[:100], value=tid)
            for number, tid in enumerate(ids, start=1)
            if typed in titles.get(int(tid), "").lower()
        ][:25]

    def commands(self):
        group = app_commands.Group(name="queue", description="The team board's order (team only)")

        async def autocomplete(interaction: discord.Interaction, current: str):  # pylint: disable=unused-argument
            return await self.suggest(current)

        @group.command(name="show", description="Show the queue: in progress, then the numbered queue")
        async def show(interaction: discord.Interaction):
            await self.show(interaction)

        @group.command(name="move", description="Move a queued post to a position (1 is the top)")
        @app_commands.describe(post="A queued post", position="1 is the top")
        @app_commands.autocomplete(post=autocomplete)
        async def move(interaction: discord.Interaction, post: str, position: app_commands.Range[int, 1, 500]):
            await self.move(interaction, post, position)

        @group.command(name="top", description="Move a queued post to the top")
        @app_commands.describe(post="A queued post")
        @app_commands.autocomplete(post=autocomplete)
        async def top(interaction: discord.Interaction, post: str):
            await self.move(interaction, post, 1)

        return group
