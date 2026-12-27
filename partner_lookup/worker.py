"""
The one background thread that talks to the game, and the waiting list in
front of it.

    a request -> submit() puts the ID on the list and returns at once
    the thread -> takes the next ID, asks the game, keeps the answer
    a request -> read() says how that ID is getting on

submit(), read() and health() only ever hold a lock for a few dictionary
steps. The API has 4 threads for the whole site (gunicorn.conf.py), so no
request may wait on the game, even when the game hangs.

ONE PROCESS. The game allows one login per account, so a second gunicorn
worker, or this running on a developer's machine as well, would break the
other's session over and over.

THE RETRY RULES
---------------
    found, 5200, 5201     an answer: kept for 10 minutes
    208 (too fast)        wait 2 seconds, ask once more on the same session;
                          again 208: this lookup is unavailable, nothing else
    214, 217, 390, 391,   one fresh login, ask once more; again: give up
    394, a lost answer,
    a start that got no
    answer in time
    a login refused       give up
    any other code        give up (a login wouldn't change the game's mind)

"Give up" means everyone waiting is told "unavailable", the account signs out,
and nobody is let in for 1 minute, then 5, then 15 for each time after that. An
answer from the game resets it. Nothing logs in when the wait ends: the next
person to ask does. So one lookup causes at most two logins, and a game that is
down sees at most one or two every 15 minutes.

"One fresh login" means all of it, Steam included: a new ticket is the only
known cure for some of these codes, and one way of starting is easier to trust
than two.
"""

import asyncio
import collections
import copy
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from partner_lookup.session import FOUND, LoginFailed, LostAnswer

logger = logging.getLogger(__name__)

# ── The words a lookup's status can be ─────────────────────────────────────
WAITING = "waiting"
FOUND_HER = "found"
NOT_FOUND = "not_found"
EXPIRED = "expired"
UNAVAILABLE = "unavailable"
UNKNOWN = "unknown"

SECONDS_APART = 2
MOST_WAITING = 15
KEEP_SECONDS = 10 * 60
IDLE_SECONDS = 30 * 60
BACK_OFF_SECONDS = (60, 5 * 60, 15 * 60)

TOO_FAST = 208
NO_SUCH_ID = 5200
EXPIRED_ID = 5201
# Old data version, a broken chain, and three kinds of login trouble.
NEEDS_FRESH_LOGIN = frozenset({214, 217, 390, 391, 394})
# Steam let us in, then the game never answered the start of the session. It
# happened on the first try from the owner's PC and on the first from the live
# server (2026-12-27); on the PC a second sign-in was all it took. Only the
# timeout: a login that was REFUSED would be refused again.
START_TIMED_OUT = "start_timeout"

# [0-9], not \d: \d also matches digits from other alphabets.
_PARTNER_ID = re.compile(r"[0-9]{9}")


class Unavailable(Exception):
    """Lookups are off, or resting after a failure."""


class QueueFull(Exception):
    """As many people are waiting as the list holds."""


@dataclass(frozen=True)
class Lookup:
    """How one Partner ID is getting on. `veteran` is her raw game object
    without anything about her owner, and None unless `status` is "found"."""

    partner_id: str
    status: str
    veteran: dict | None = None


class Clock:
    """Time, in one place so tests can bring their own."""

    @staticmethod
    def now():
        """Seconds that never jump, for measuring waits."""
        return time.monotonic()

    @staticmethod
    def wall():
        return datetime.now(timezone.utc)

    @staticmethod
    async def sleep(seconds):
        await asyncio.sleep(seconds)

    @staticmethod
    async def wait(event, seconds):
        """Until `event` is set or `seconds` have passed."""
        try:
            async with asyncio.timeout(seconds):
                await event.wait()
        except TimeoutError:
            pass


def process_memory_mb():
    """This process's memory in MB, or None where /proc doesn't exist."""
    try:
        with open("/proc/self/statm", encoding="ascii") as statm:
            pages = int(statm.read().split()[1])
        return round(pages * os.sysconf("SC_PAGE_SIZE") / 1024 / 1024, 1)
    except (OSError, ValueError, IndexError):
        return None


class Worker:  # pylint: disable=too-many-instance-attributes
    """The waiting list, the answers, and the thread between them.

    `make_session` returns a new, unopened GameSession (or a test's fake).
    Everything named under "shared" below is read and written holding the lock;
    the rest belongs to the thread alone.
    """

    def __init__(self, make_session, clock=None):
        self._make_session = make_session
        self._clock = clock or Clock()

        # Shared, under the lock.
        self._lock = threading.Lock()
        self._waiting = collections.OrderedDict()  # ids, the one being asked first
        self._answers = collections.OrderedDict()  # id -> (Lookup, when to forget it)
        self._thread = None
        self._loop = None
        self._main = None
        self._stopping = False
        self._blocked_until = None
        self._give_ups = 0
        self._phase = "asleep"
        self._failures = collections.Counter()
        self._last_success = None
        self._memory_before = None
        self._memory_after = None

        # The thread's own.
        self._wake = None
        self._session = None
        self._last_asked = None

    # ── Called by requests: never wait on the game ─────────────────────────

    def submit(self, partner_id):
        """Put an ID on the list, or say how it is already getting on."""
        if not isinstance(partner_id, str) or not _PARTNER_ID.fullmatch(partner_id):
            raise ValueError("A Partner ID is exactly 9 digits.")
        with self._lock:
            self._forget_old()
            if partner_id in self._waiting:
                return Lookup(partner_id, WAITING)
            held = self._answers.get(partner_id)
            # "unavailable" says nothing about the ID, so it is asked again.
            if held and held[0].status != UNAVAILABLE:
                return self._copy(held[0])
            if self._resting():
                raise Unavailable
            if len(self._waiting) >= MOST_WAITING:
                raise QueueFull
            self._waiting[partner_id] = None
            try:
                self._start_or_wake()
            except RuntimeError as error:
                # The system would not start a thread.
                del self._waiting[partner_id]
                raise Unavailable from error
            self._answers.pop(partner_id, None)
            return Lookup(partner_id, WAITING)

    def read(self, partner_id):
        """How an ID is getting on. Never puts it on the list."""
        with self._lock:
            self._forget_old()
            if partner_id in self._waiting:
                return Lookup(partner_id, WAITING)
            held = self._answers.get(partner_id)
            return self._copy(held[0]) if held else Lookup(partner_id, UNKNOWN)

    def is_available(self):
        with self._lock:
            return not self._resting()

    def health(self):
        """Counts, codes and dates. Nothing about a person or an ID."""
        with self._lock:
            return {
                "state": "backing_off" if self._resting() else self._phase,
                "waiting": len(self._waiting),
                "last_success": self._last_success and self._last_success.isoformat(),
                "failures": dict(self._failures),
                "memory_mb": {"before": self._memory_before, "after": self._memory_after},
            }

    def stop(self, seconds=5):
        """Sign out and end the thread. The site never calls it (a deploy ends
        the process, and the thread with it); tests do."""
        with self._lock:
            thread = self._thread
            # Read by a thread that is still starting and can't be cancelled yet.
            self._stopping = True
            if self._loop is not None:
                self._loop.call_soon_threadsafe(self._main.cancel)
        if thread is not None:
            thread.join(seconds)

    # ── Helpers that expect the lock to be held ────────────────────────────

    def _resting(self):
        return self._blocked_until is not None and self._clock.now() < self._blocked_until

    def _forget_old(self):
        # Every answer is kept equally long, so the oldest is always first.
        now = self._clock.now()
        while self._answers:
            partner_id, (_, forget_at) = next(iter(self._answers.items()))
            if forget_at > now:
                break
            del self._answers[partner_id]

    @staticmethod
    def _copy(lookup):
        # The kept veteran is handed to several requests; none may change it.
        return replace(lookup, veteran=copy.deepcopy(lookup.veteran))

    def _keep(self, lookup):
        self._waiting.pop(lookup.partner_id, None)
        self._answers.pop(lookup.partner_id, None)
        self._answers[lookup.partner_id] = (lookup, self._clock.now() + KEEP_SECONDS)

    def _start_or_wake(self):
        if self._thread is None:
            if self._memory_before is None:
                self._memory_before = process_memory_mb()
            self._stopping = False
            # daemon: a deploy must not wait for it.
            thread = threading.Thread(target=self._thread_main, name="partner-lookup", daemon=True)
            thread.start()
            self._thread = thread
        elif self._loop is not None:
            self._loop.call_soon_threadsafe(self._wake.set)
        # A thread still starting has no loop yet. It reads the list first.

    # ── The thread ─────────────────────────────────────────────────────────

    def _thread_main(self):
        try:
            asyncio.run(self._run())
        except asyncio.CancelledError:
            pass  # stop()
        except Exception as error:
            # A bug, not a failed lookup: _look_up handles those. The type
            # only, because the message could hold anything.
            logger.error("Partner lookups stopped: %s", type(error).__name__)
        finally:
            with self._lock:
                # Still set only when _run() ended some other way than
                # _retire(), so nobody is left waiting for a thread that died.
                if self._thread is threading.current_thread():
                    self._thread = self._loop = self._main = None
                    self._phase = "asleep"
                    if self._waiting:
                        self._turn_everyone_away("thread_died")

    async def _run(self):
        wake = asyncio.Event()
        with self._lock:
            self._wake = wake
            self._loop = asyncio.get_running_loop()
            self._main = asyncio.current_task()
            if self._stopping:
                return
        stop_at = self._clock.now() + IDLE_SECONDS
        try:
            while True:
                # Cleared BEFORE the list is read: an ID added after the read
                # sets it again, so the wait below can't miss one.
                wake.clear()
                partner_id = self._next()
                if partner_id is not None:
                    await self._look_up(partner_id)
                    stop_at = self._clock.now() + IDLE_SECONDS
                elif self._clock.now() < stop_at:
                    await self._clock.wait(wake, self._until_next_chore(stop_at))
                else:
                    # Sign out FIRST, then decide to stop. The other way round,
                    # a new thread could log in while this one is still leaving.
                    await self._sign_out()
                    if self._retire():
                        return
        finally:
            await self._sign_out()

    def _next(self):
        with self._lock:
            self._forget_old()
            return next(iter(self._waiting), None)

    def _until_next_chore(self, stop_at):
        """Seconds until there is something to do besides a lookup: stopping,
        or forgetting the oldest answer. A found veteran is kept 10 minutes and
        no longer, even when nobody asks for anything again."""
        with self._lock:
            oldest = next(iter(self._answers.values()), None)
            soonest = min(stop_at, oldest[1]) if oldest else stop_at
            return max(0, soonest - self._clock.now())

    def _retire(self):
        """End the thread, unless an ID arrived while it was signing out. One
        lock covers the check and the change, so submit() either sees a live
        thread that will read the list, or none and starts one."""
        with self._lock:
            if self._waiting:
                return False
            self._thread = self._loop = self._main = None
            self._phase = "asleep"
            return True

    async def _sign_out(self):
        session, self._session = self._session, None
        if session is None:
            return
        try:
            await session.close()
        except Exception as error:
            logger.warning("Partner lookup sign-out failed: %s", type(error).__name__)

    async def _sign_in(self):
        await self._sign_out()
        self._set_phase("signing_in")
        self._session = self._make_session()
        await self._session.open()
        with self._lock:
            self._phase = "running"
            if self._memory_after is None:
                self._memory_after = process_memory_mb()

    def _set_phase(self, phase):
        with self._lock:
            self._phase = phase

    async def _wait_our_turn(self):
        """At least SECONDS_APART between the starts of two lookups."""
        if self._last_asked is not None:
            left = self._last_asked + SECONDS_APART - self._clock.now()
            if left > 0:
                await self._clock.sleep(left)
        self._last_asked = self._clock.now()

    async def _look_up(self, partner_id):
        """Ask for one ID, following the retry rules at the top of this file.
        Always leaves an answer, or tells everyone waiting it is unavailable."""
        waited = logged_in_again = False
        while True:
            try:
                if self._session is None or not self._session.is_open:
                    await self._sign_in()
                await self._wait_our_turn()
                answer = await self._session.lookup(partner_id)
            except LoginFailed as error:
                reason, fresh_login_helps = error.reason, error.reason == START_TIMED_OUT
            except LostAnswer as error:
                reason, fresh_login_helps = error.reason, True
            except Exception as error:
                await self._give_up(f"bug_{type(error).__name__}")
                return
            else:
                if self._is_answer(partner_id, answer):
                    return
                reason = str(answer.code) if answer.code != FOUND else "no_veteran"
                fresh_login_helps = answer.code in NEEDS_FRESH_LOGIN
                if answer.code == TOO_FAST:
                    self._count(reason)
                    if waited:
                        with self._lock:
                            self._keep(Lookup(partner_id, UNAVAILABLE))
                        return
                    waited = True
                    await self._clock.sleep(SECONDS_APART)
                    continue

            if logged_in_again or not fresh_login_helps:
                await self._give_up(reason)
                return
            self._count(reason)
            logged_in_again = True
            await self._sign_out()

    def _is_answer(self, partner_id, answer):
        """Keep the game's answer, if it is one."""
        if answer.code == FOUND and answer.veteran:
            lookup = Lookup(partner_id, FOUND_HER, answer.veteran)
        elif answer.code == NO_SUCH_ID:
            lookup = Lookup(partner_id, NOT_FOUND)
        elif answer.code == EXPIRED_ID:
            lookup = Lookup(partner_id, EXPIRED)
        else:
            return False
        with self._lock:
            self._keep(lookup)
            self._last_success = self._clock.wall()
            self._give_ups = 0
            self._blocked_until = None
        return True

    def _count(self, reason):
        with self._lock:
            self._failures[reason] += 1

    async def _give_up(self, reason):
        # People are told before the sign-out, which can take a few seconds.
        with self._lock:
            self._turn_everyone_away(reason)
        await self._sign_out()
        self._set_phase("asleep")

    def _turn_everyone_away(self, reason):
        """Everyone waiting is unavailable, and nobody is let in for a while.
        Expects the lock to be held."""
        self._failures[reason] += 1
        rest = BACK_OFF_SECONDS[min(self._give_ups, len(BACK_OFF_SECONDS) - 1)]
        self._give_ups += 1
        self._blocked_until = self._clock.now() + rest
        for partner_id in list(self._waiting):
            self._keep(Lookup(partner_id, UNAVAILABLE))
        logger.warning("Partner lookups resting for %d s: %s", rest, reason)
