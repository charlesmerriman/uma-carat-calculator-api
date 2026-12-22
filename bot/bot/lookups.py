"""
Partner ID lookups, watched from GET bot/health's `partner_lookup` block: ONE
line in #calc-ops when they stop, ONE when they work again, never one per
failure, and one warning before the Steam token runs out
(notes/partner-lookup-plan.md).

WHAT COUNTS AS STOPPED
----------------------
`backing_off` (the client gave up and lets nobody in for a while) and
`incomplete` (switched on, but a secret or a library is missing or wrong).
Everything else is fine or on purpose: `off`, `ready` and `asleep` (nobody has
looked anyone up lately), `signing_in`, `running`.

WHAT COUNTS AS WORKING AGAIN
----------------------------
The game answering a lookup, and nothing else. A rest ENDS BY ITSELF: after 1,
5 or 15 minutes the state goes back to `asleep` with nothing tried and nothing
fixed. So the state is never the evidence. `last_success` is: they work again
when it is newer than it was at the last look that found them stopped. The two
times compared are both the API's, so the bot's clock doesn't matter.

An API restart empties `last_success`. That isn't newer than anything, so an
episode stays open over a deploy until a lookup works.

WHO REMEMBERS
-------------
The site, not this process. A deploy restarts the bot together with the API, so
state kept in memory (as health.py's is) would lose the "working again" line for
any stop that a deploy fixed, and `incomplete` would post again on every deploy.
The claim STOPPED_KEY on the site's never-twice records is held while a stop has
been posted and nothing has worked since: taking it is the right to say
"stopped", giving it back is the right to say "working again" (Ops, in ops.py).

HOW OFTEN IT LOOKS
------------------
Every 45 seconds: the shortest rest is a minute, so none falls between two looks.
"""

import datetime

LOOK_EVERY_SECONDS = 45

STOPPED = frozenset({"backing_off", "incomplete"})
# Signed in to the game, or on the way there.
RUNNING = frozenset({"running", "signing_in"})

STOPPED_KEY = "lookups:stopped"
# A new token has to be made by hand, so there is time to do it.
TOKEN_WARNING = datetime.timedelta(days=30)
# How many kinds of failure the stopped line names.
REASONS_SHOWN = 5

RECOVERED = "Partner ID lookups are working again."


def _time(value):
    """An ISO 8601 time as an aware datetime, or None for anything else."""
    try:
        parsed = datetime.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.timezone.utc)


class LookupWatch:
    """What the last looks found. Ops does the posting, and settles `open`."""

    def __init__(self):
        # The newest block, for the memory and CPU warnings.
        self.last = None
        # Whether a posted stop is waiting for its "working again" line. None
        # until the site's record has been asked: a restart starts there.
        self.open = None
        # Which token's warning is settled, by its end date.
        self.token_said = None
        self._looked = False
        # `last_success` at the newest look that found them stopped, or at the
        # first look of all.
        self._before = None

    def feed(self, block):
        """One look. Returns "stopped", "recovered" or "off" when Ops has
        something to settle, else None. Says the same again on the next look
        until `open` is set, so a failed post or a site that didn't answer is
        tried again."""
        self.last = block
        state, success = block.get("state"), _time(block.get("last_success"))
        if state in STOPPED:
            # Moved on EVERY such look, not only the first: a success and a new
            # failure can both fall between two looks, and that success came
            # before the stop, so it is no recovery from it.
            self._before, self._looked = success, True
            return None if self.open else "stopped"
        if not self._looked:
            self._before, self._looked = success, True
        if self.open is False:
            return None
        if state == "off":
            return "off"
        if success and (self._before is None or success > self._before):
            return "recovered"
        return None

    def token_due(self, block, now):
        """When the Steam token runs out, if that is close and not said yet."""
        ends = _time(block.get("steam_token_expires"))
        if ends is None or ends == self.token_said or ends - now >= TOKEN_WARNING:
            return None
        return ends


def token_key(ends):
    """One key per token: a new one ends on another day."""
    return f"lookups:token-{ends.astimezone(datetime.timezone.utc):%Y%m%d}"


def _failures(block):
    """The sentence naming what went wrong ("`217` x2, `timeout` x1"), the most
    frequent first, or "" when nothing is counted."""
    counts = block.get("failures")
    if not isinstance(counts, dict) or not counts:
        return ""
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:REASONS_SHOWN]
    return " Failures since the API started: " + ", ".join(f"`{code}` x{count}" for code, count in ordered) + "."


def render_stopped(block):
    if block.get("state") == "incomplete":
        return (
            "Partner ID lookups can't start: they are switched on, but a secret or a library is missing or wrong. "
            "The API's log says which."
        )
    return (
        "Partner ID lookups have stopped working. After a short rest, the next player to look one up tries again."
        + _failures(block)
    )


def render_token(ends, now):
    stamp = int(ends.timestamp())
    # Discord time tags: each reader's own time zone, and "in 29 days".
    if ends <= now:
        return (
            f"The Steam token for Partner ID lookups ran out on <t:{stamp}:D>. "
            "Lookups need a new one: `PARTNER_LOOKUP_STEAM_REFRESH_TOKEN` on the API."
        )
    return (
        f"The Steam token for Partner ID lookups runs out on <t:{stamp}:D> (<t:{stamp}:R>). "
        "Lookups stop then unless `PARTNER_LOOKUP_STEAM_REFRESH_TOKEN` on the API has a new one."
    )


def running_line(block):
    """For a memory or CPU warning: whether the lookup client was running at the
    last look, and what starting it cost in memory. None when nothing is known."""
    if not isinstance(block, dict) or not block.get("state"):
        return None
    if block["state"] == "off":
        return "Partner ID lookups are switched off."
    line = "The Partner ID lookup client " + ("was running." if block["state"] in RUNNING else "wasn't running.")
    memory = block.get("memory_mb") or {}
    before, after = memory.get("before"), memory.get("after")
    if before is not None and after is not None:
        # Worth saying when it isn't running too: the process keeps that memory.
        line += f" When it first started, the API went from {before:.0f} MB to {after:.0f} MB."
    return line
