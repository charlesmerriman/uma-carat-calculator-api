"""
What a player shows from their CM Runs on their gallery post: a Champions
Meeting Finals win, and their umas' win rates. Two choices, one without the
other if they like.

WHAT COUNTS AS A WIN. The Finals race, won by one of the player's umas, in either
group. Not a ticket won (thousands of players win those), and nothing from a
League of Heroes, whose final has a placement and no race. A placement of 2nd
or 3rd beside a winner contradicts it, so that is no win either; a blank one
does not.

WHAT A WIN RATE COUNTS. Every race logged for that meeting, tickets and Finals
alike, by the same team as the post's. All three umas share one number of
races, and each has the ones she won. One race, one row (PvpRunRace):

    winner is a spot    a race, and a win for the uma who stood there
    winner is empty     a race lost to an opponent: a race, and nobody's win
    no row              not logged, or skipped: not a race at all

So a ticket won, lost, won and left there is 2 wins of 3. `winner` is the one
fact read, as in every other win rate on the site: the Finals placement isn't.
Sent as numbers, never a percentage: "100%" of one race would mislead.
A stand-in (Uma.is_placeholder) has no wins on show, a Finals' included: a team
may hold her twice, and a post names its winner by uma. The races still count.

NOTHING IS EVER SHOWN BUT BY ITS PLAYER'S CHOICE. CM Runs are private
(models/pvp_run.py), so the split is:

    set_shown()   the player's tap on a post that is up (the boxes in the post
                  dialog are the other way: gallery.publish_team). The results
                  are read from their own log here on the server; the browser
                  only ever says "show" or "hide".
    sync()        what a later save of their runs does to what is already on
                  show: keeps it, corrects it, or takes it off. It never adds
                  a win, or win rates to a post that shows none.

The post keeps its own copy (GalleryPost.winning_uma and winning_group, and
run_record), so no public page reads the private tables. A win is "shown" when
winning_uma is set, and nothing else: deleting an uma from the catalogue
empties it by itself and may leave the group behind, which means nothing on
its own. Win rates are shown when run_record is not None.

SAME TEAM means the same umas in the same styles, in any order. A run holds no
support cards, so the site can't know which decks raced, and a changed card, veteran
or debuffer mark does not break the match.

LOCKS. Whoever reads the Finals to decide about a post holds the run's row
first and the post's second, always in that order (finals_win locks the run).
A save of the Finals holds the run's row too, so a tap on "show" and a
correction made in another tab happen one after the other, and the post can't
keep a result its owner has just taken back. So everything here that reads the
Finals must run inside a transaction.

Win rates read many runs, some of which another tab may be creating, so there
is no row of theirs to lock. The post's own lock does the job: run_record() is
called only while holding it, and sync() takes it on every save, whatever the
post shows. Whichever comes second reads what the first one committed. That is
also why a ticket's save must not touch the Finals (`finals_saved`): post
first and Finals second is the order that can deadlock with show(). A post
being created has no lock to take, so a ticket saved in that same instant is
counted from the next save on.

A leaf module: gallery.py and pvp_runs.py both import it, so it imports
neither.
"""

import collections
import dataclasses
import datetime

from django.db import transaction
from django.utils import timezone

from calculatorapi import predictions
from calculatorapi.models import (
    PVP_WINNER_NOT_SAID,
    CalculationConstants,
    ChampionsMeeting,
    GalleryPost,
    GalleryPostKind,
    PvpRun,
    PvpRunStage,
    Uma,
)


class WinRefused(Exception):
    """A win, or win rates, that can't be shown. The message is one sentence for the player,
    shown as is (.claude/rules/copy.md)."""


# Each is said in two places: a League of Heroes team, and a post that is no team.
WIN_NOT_CM = "Only a Champions Meeting team can show a Finals win."
RATES_NOT_CM = "Only a Champions Meeting team can show win rates."


@dataclasses.dataclass(frozen=True)
class FinalsWin:
    """What one player's log says about a Finals they won."""

    uma_id: int
    # "", "A" or "B", as logged. "" is a win in a group they didn't name.
    group: str
    # lineup_of's key for the team that raced.
    lineup: tuple


def finals_win(user, meeting_id):
    """The FinalsWin `user` logged for this Champions Meeting, or None.

    Locks the run's row, so it must be called inside a transaction and before
    the post is locked (module docstring, "LOCKS"). `meeting_id` is None for
    a League of Heroes team, which has no win to find.
    """
    if meeting_id is None:
        return None
    run = (
        PvpRun.objects.select_for_update()
        .filter(user=user, champions_meeting_id=meeting_id, stage=PvpRunStage.FINAL)
        .first()
    )
    # Blank is fine: a player may tap the winner and never fill in the place.
    if run is None or run.placement not in (None, 1):
        return None
    race = run.races.first()
    if race is None or race.winner is None:
        return None
    runners = {runner.position: runner for runner in run.runners.select_related("uma")}
    # The winning spot always has a runner when it is saved; it can lose her
    # later, when an uma leaves the catalogue.
    if race.winner not in runners or runners[race.winner].uma.is_placeholder:
        return None
    return FinalsWin(
        uma_id=runners[race.winner].uma_id,
        group=run.finals_group,
        lineup=_lineup_key((runner.uma_id, runner.style) for runner in runners.values()),
    )


def _lineup_key(pairs):
    """(uma id, style) pairs in one fixed order. Not a set: a stand-in may be on
    a team twice in one style."""
    return tuple(sorted(pairs))


def lineup_of(snapshot):
    """The (uma id, style) pairs of a post's frozen team, for same_lineup."""
    return _lineup_key((member["uma"], member["style"]) for member in snapshot)


def same_lineup(snapshot, lineup):
    """Whether a post's frozen team is the one that raced as `lineup`: the same
    umas in the same styles, wherever each stands."""
    return lineup_of(snapshot) == lineup


def run_record(user, meeting_id, snapshot):
    """What `user` logged for this Champions Meeting with the team in
    `snapshot`, as the post stores it, or None when that team has no logged
    race (or `meeting_id` is None: a League of Heroes team).

        {"races": 20, "umas": [{"uma": 41, "wins": 12}, ...]}

    in the team's order, a stand-in left out. A list and not {uma: wins}: JSON
    turns number keys into text, and the stored copy would never equal a fresh
    one. Call it while holding the post's lock (module docstring, "LOCKS").

    A ticket with a win nobody was named for (PVP_WINNER_NOT_SAID) is left out
    whole: the post can't show that win, so counting it would lower every rate.
    """
    if meeting_id is None:
        return None
    races, wins = 0, collections.Counter()
    runs = PvpRun.objects.filter(user=user, champions_meeting_id=meeting_id).prefetch_related("runners", "races")
    for run in runs:
        # Spots differ between tickets, so a winning spot is read through the
        # runners of its own ticket.
        runners = {runner.position: runner for runner in run.runners.all()}
        if not same_lineup(snapshot, _lineup_key((runner.uma_id, runner.style) for runner in runners.values())):
            continue
        winners = [race.winner for race in run.races.all()]
        if PVP_WINNER_NOT_SAID in winners:
            continue
        races += len(winners)
        wins.update(runners[winner].uma_id for winner in winners if winner is not None)
    if not races:
        return None
    team = [member["uma"] for member in snapshot]
    stand_ins = set(Uma.objects.filter(id__in=team, is_placeholder=True).values_list("id", flat=True))
    return {"races": races, "umas": [
        {"uma": uma, "wins": wins[uma]} for uma in team if uma not in stand_ins
    ]}


def finals_begun(meeting_id):
    """Whether this meeting's Finals have started: its start plus
    cm_finals_hours, dated as every other race date on the site is. A
    predicted or missing start answers no: that meeting hasn't been run."""
    entry = predictions.build_effective_date_maps()[ChampionsMeeting].get(meeting_id)
    if not entry or entry["start_date"] is None or entry["is_predicted"]:
        return False
    hours = CalculationConstants.load().cm_finals_hours
    return timezone.now() >= entry["start_date"] + datetime.timedelta(hours=hours)


def check_showable(win, meeting_id, snapshot):
    """WinRefused, saying why, unless `win` (finals_win's answer) may be shown
    beside the team in `snapshot`."""
    if meeting_id is None:
        raise WinRefused(WIN_NOT_CM)
    if not finals_begun(meeting_id):
        raise WinRefused("The Finals haven't started yet.")
    if win is None:
        raise WinRefused("Log your Finals win in CM Runs first.")
    if not same_lineup(snapshot, win.lineup):
        raise WinRefused("You won the Finals with different umas or styles.")


def still_shown(post, win, snapshot):
    """What a post that may already show a win shows next: `win` while its
    player had one on show and it still belongs to the team in `snapshot`,
    else None. THE rule that nothing but the player adds a win."""
    if post.winning_uma_id is None or win is None or not same_lineup(snapshot, win.lineup):
        return None
    return win


def check_rates_showable(record, meeting_id):
    """WinRefused, saying why, unless `record` (run_record's answer) may be
    shown. No Finals to wait for: a logged race is enough."""
    if meeting_id is None:
        raise WinRefused(RATES_NOT_CM)
    if record is None:
        raise WinRefused("Log a race with these umas and styles in CM Runs first.")


def keeps_rates(post, snapshot):
    """Whether a post replaced by a page that doesn't ask still shows win
    rates: only while they are on show and the team is the same. Another
    team's rates would be a part of the log its player never chose to show."""
    return post.run_record is not None and same_lineup(snapshot, lineup_of(post.team_snapshot))


def win_fields(win):
    """A post's two columns for `win`, or for no win. Always written together,
    so a post never keeps the group of a win that went."""
    return {
        "winning_uma_id": win.uma_id if win else None,
        "winning_group": win.group if win else "",
    }


def _write(post, fields):
    """Set these columns on `post`, writing only a real change. Moves no
    date: readers still see the same team, so it is neither a bump nor an
    edit (plan_gallery.set_sticker's rule)."""
    changed = {name: value for name, value in fields.items() if getattr(post, name) != value}
    for name, value in changed.items():
        setattr(post, name, value)
    if changed:
        post.save(update_fields=list(changed))
    return post


def _locked(user, post, not_a_team):
    """`post` read again under its lock, once it is known to be a team of
    `user`'s. `not_a_team` is the sentence for a plan or a guide."""
    if post.author_id != user.pk:
        # The view answers someone else's post as a missing one; this is the
        # backstop for any other caller.
        raise WinRefused("That post isn't yours.")
    if not post.is_team:
        raise WinRefused(not_a_team)
    return GalleryPost.objects.select_for_update().get(pk=post.pk)


def show(user, post):
    """Show `user`'s Finals win on their own post. Returns the post, or raises
    WinRefused and leaves it as it was."""
    with transaction.atomic():
        win = finals_win(user, post.champions_meeting_id)
        post = _locked(user, post, WIN_NOT_CM)
        check_showable(win, post.champions_meeting_id, post.team_snapshot)
        return _write(post, win_fields(win))


def hide(user, post):
    """Take the win off `user`'s own post. Fine when none is shown."""
    with transaction.atomic():
        return _write(_locked(user, post, WIN_NOT_CM), win_fields(None))


def show_rates(user, post):
    """Show `user`'s win rates on their own post. Returns the post, or raises
    WinRefused and leaves it as it was."""
    with transaction.atomic():
        post = _locked(user, post, RATES_NOT_CM)
        record = run_record(user, post.champions_meeting_id, post.team_snapshot)
        check_rates_showable(record, post.champions_meeting_id)
        return _write(post, {"run_record": record})


def hide_rates(user, post):
    """Take the win rates off `user`'s own post. Fine when none are shown."""
    with transaction.atomic():
        return _write(_locked(user, post, RATES_NOT_CM), {"run_record": None})


def set_shown(user, post, *, show_win=None, show_win_rates=None):
    """The author's change to a post that is up: True shows, False hides, None
    leaves that one as it is. Both or neither: a refusal of one leaves the
    other as it was too. The win goes first, for the lock order ("LOCKS")."""
    with transaction.atomic():
        if show_win is not None:
            post = (show if show_win else hide)(user, post)
        if show_win_rates is not None:
            post = (show_rates if show_win_rates else hide_rates)(user, post)
    return post


def sync(user, meeting_id, *, finals_saved):
    """Bring what is on show in line with the runs just saved or cleared.
    `finals_saved`: the Finals were among them, so a win on show is kept, moved
    to another uma or group, or taken off; no other save can change one. Win
    rates on show are counted again after any save, and go with the last race
    their team has. Never adds either.

    Called by pvp_runs once at the end of a save, inside its transaction, and
    never from a signal: each save deletes and recreates the runners and races,
    so a signal would read a half-written run.

    Hidden posts too, so one that comes back from review doesn't come back
    with a result its owner has taken back. One query when nothing is on show,
    which is nearly every save. That query finds the post whether or not it
    shows anything: a filter on "shows something" would miss a choice another
    tab is making right now, and leave its numbers one race behind.
    """
    post = (
        GalleryPost.objects.select_for_update()
        .filter(author=user, kind=GalleryPostKind.PVP_TEAM, champions_meeting_id=meeting_id)
        .first()
    )
    if post is None:
        return
    fields = {}
    if finals_saved and post.winning_uma_id is not None:
        fields.update(win_fields(still_shown(post, finals_win(user, meeting_id), post.team_snapshot)))
    if post.run_record is not None:
        fields["run_record"] = run_record(user, meeting_id, post.team_snapshot)
    _write(post, fields)
