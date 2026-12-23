"""
A Champions Meeting Finals win, shown on the player's gallery post.

WHAT COUNTS. The Finals race, won by one of the player's umas, in either
group. Not a ticket won (thousands of players win those), and nothing from a
League of Heroes, whose final has a placement and no race. A placement of 2nd
or 3rd beside a winner contradicts it, so that is no win either; a blank one
does not.

A WIN IS ONLY EVER SHOWN BECAUSE ITS PLAYER ASKED. CM Runs are private
(models/pvp_run.py), so the split is:

    show()   the player's tap on a post that is up (the box in the post dialog
             is the other way: gallery.publish_team). The result is read from
             their own log here on the server; the browser only ever says
             "show" or "hide".
    sync()   what a later save of the Finals does to a win already on show: it
             keeps it, moves it to the corrected winner, or takes it off.
             It never adds one.

The post keeps its own copy (GalleryPost.winning_uma, winning_group), so no
public page reads the private tables. "Shown" means winning_uma is set, and
nothing else: deleting an uma from the catalogue empties it by itself and may
leave the group behind, which means nothing on its own.

SAME TEAM means the same umas in the same styles, in any order. A run holds no
support cards, so the site can't know which decks raced, and a changed card, veteran
or debuffer mark does not break the match.

LOCKS. Whoever reads the Finals to decide about a post holds the run's row
first and the post's second, always in that order (finals_win locks the run).
A save of the Finals holds the run's row too, so a tap on "show" and a
correction made in another tab happen one after the other, and the post can't
keep a result its owner has just taken back. So everything here that reads the
Finals must run inside a transaction.

A leaf module: gallery.py and pvp_runs.py both import it, so it imports
neither.
"""

import dataclasses
import datetime

from django.db import transaction
from django.utils import timezone

from calculatorapi import predictions
from calculatorapi.models import (
    CalculationConstants,
    ChampionsMeeting,
    GalleryPost,
    GalleryPostKind,
    PvpRun,
    PvpRunStage,
)


class WinRefused(Exception):
    """A win that can't be shown. The message is one sentence for the player,
    shown as is (.claude/rules/copy.md)."""


@dataclasses.dataclass(frozen=True)
class FinalsWin:
    """What one player's log says about a Finals they won."""

    uma_id: int
    # "", "A" or "B", as logged. "" is a win in a group they didn't name.
    group: str
    # {(uma id, style)} of the team that raced.
    lineup: frozenset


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
    runners = {runner.position: runner for runner in run.runners.all()}
    # The winning spot always has a runner when it is saved; it can lose her
    # later, when an uma leaves the catalogue.
    if race.winner not in runners:
        return None
    return FinalsWin(
        uma_id=runners[race.winner].uma_id,
        group=run.finals_group,
        lineup=frozenset((runner.uma_id, runner.style) for runner in runners.values()),
    )


def same_lineup(snapshot, win):
    """Whether a post's frozen team is the one that won: the same umas in the
    same styles, wherever each stands."""
    return {(member["uma"], member["style"]) for member in snapshot} == win.lineup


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
        raise WinRefused("Only a Champions Meeting team can show a Finals win.")
    if not finals_begun(meeting_id):
        raise WinRefused("The Finals haven't started yet.")
    if win is None:
        raise WinRefused("Log your Finals win in CM Runs first.")
    if not same_lineup(snapshot, win):
        raise WinRefused("You won the Finals with different umas or styles.")


def still_shown(post, win, snapshot):
    """What a post that may already show a win shows next: `win` while its
    player had one on show and it still belongs to the team in `snapshot`,
    else None. THE rule that nothing but the player adds a win."""
    if post.winning_uma_id is None or win is None or not same_lineup(snapshot, win):
        return None
    return win


def win_fields(win):
    """A post's two columns for `win`, or for no win. Always written together,
    so a post never keeps the group of a win that went."""
    return {
        "winning_uma_id": win.uma_id if win else None,
        "winning_group": win.group if win else "",
    }


def _write(post, win):
    """Put `win` (or None) on `post`, writing only a real change. Moves no
    date: readers still see the same team, so it is neither a bump nor an
    edit (plan_gallery.set_sticker's rule)."""
    changed = {name: value for name, value in win_fields(win).items() if getattr(post, name) != value}
    for name, value in changed.items():
        setattr(post, name, value)
    if changed:
        post.save(update_fields=list(changed))
    return post


def _locked(user, post):
    """`post` read again under its lock, once it is known to be a team of
    `user`'s."""
    if post.author_id != user.pk:
        # The view answers someone else's post as a missing one; this is the
        # backstop for any other caller.
        raise WinRefused("That post isn't yours.")
    if not post.is_team:
        raise WinRefused("Only a Champions Meeting team can show a Finals win.")
    return GalleryPost.objects.select_for_update().get(pk=post.pk)


def show(user, post):
    """Show `user`'s Finals win on their own post. Returns the post, or raises
    WinRefused and leaves it as it was."""
    with transaction.atomic():
        win = finals_win(user, post.champions_meeting_id)
        post = _locked(user, post)
        check_showable(win, post.champions_meeting_id, post.team_snapshot)
        return _write(post, win)


def hide(user, post):
    """Take the win off `user`'s own post. Fine when none is shown."""
    with transaction.atomic():
        return _write(_locked(user, post), None)


def sync(user, meeting_id):
    """Bring a win already on show in line with the Finals just saved or
    cleared: the same, moved to another uma or group, or gone. Never adds one.

    Called by pvp_runs at the end of a save of the Finals, inside its
    transaction, and never from a signal: each save deletes and recreates the
    runners and races, so a signal would read a half-written run.

    Hidden posts too, so one that comes back from review doesn't come back
    with a result its owner has taken back. One query when no win is on show,
    which is nearly every save.
    """
    post = (
        GalleryPost.objects.select_for_update()
        .filter(
            author=user, kind=GalleryPostKind.PVP_TEAM, champions_meeting_id=meeting_id, winning_uma__isnull=False,
        )
        .first()
    )
    if post is not None:
        _write(post, still_shown(post, finals_win(user, meeting_id), post.team_snapshot))
