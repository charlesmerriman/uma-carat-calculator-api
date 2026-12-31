"""The operations on a player's logged CM / LoH results. Every /pvp-runs view goes through these.

The pvp_teams.py split: the ownership scoping and the write rules live here, so
the CM Runs view, a later Collection "CM history" tab and a replay import all
write through the same checks.

A run is addressed by its SLOT (event, then day and ticket, or "the final"),
never by a row id. The CM Runs view auto-saves a ticket on every dropdown
change, and the first save creates the row: keyed by slot, two quick saves
write the same row instead of racing to create two.

What a run is: models/pvp_run.py. The wire shape and input validation:
views/pvp_run.py.
"""

from django.db import IntegrityError, transaction

from calculatorapi import gallery_wins, pvp_teams, trained_umas
from calculatorapi.models import (
    PVP_FINAL_PLACEMENTS,
    PVP_FINAL_RACES,
    PVP_LOH_MAX_PLACEMENT,
    PVP_RACE_RUNNERS,
    PVP_RUN_DAYS,
    PVP_RUN_RACES,
    PVP_RUN_TICKETS,
    PVP_WINNER_NOT_SAID,
    PvpRun,
    PvpRunRace,
    PvpRunRacePlace,
    PvpRunRunner,
    PvpRunStage,
    PvpTeam,
    PvpTeamMember,
    Uma,
)

# Refusals share pvp_teams' exception (the lineup rules raise it), so a view
# catches one class. Its message is shown to the player as is (copy.md).
RunRefused = pvp_teams.TeamRefused


# What the player says about the whole Champions Meeting, kept on its final's
# row (models/pvp_run.py). A save that leaves one out keeps it, and so does
# clearing the final: only sending it blank takes an answer back.
_KEPT_ANSWERS = ("finals_league", "round_two_group", "missed_finals")


class NoSuchSlot(Exception):
    """A day, ticket or final the event kind does not have. A 404: the client
    never builds one, so it is a wrong URL, not a player's mistake."""


def check_slot(kind, day=None, ticket=None):
    """NoSuchSlot unless (day, ticket) exists for `kind`; both None means the
    final (LoH's Top 96)."""
    if kind not in PVP_RUN_DAYS:
        raise NoSuchSlot()
    if day is None and ticket is None:
        return
    # Half a slot (a day with no ticket) can only come from a bulk write's
    # body: the single routes' URLs always carry both.
    if day is None or ticket is None:
        raise NoSuchSlot()
    if not 1 <= day <= PVP_RUN_DAYS[kind] or not 1 <= ticket <= PVP_RUN_TICKETS[kind]:
        raise NoSuchSlot()


def _slot_filter(user, event, day, ticket):
    """The lookup for one slot's row. `event` is resolve_event()'s {fk: event}."""
    if day is None:
        return {"user": user, "stage": PvpRunStage.FINAL, **event}
    return {"user": user, "stage": PvpRunStage.DAY, "day": day, "ticket": ticket, **event}


def runs_for_event(user, kind, event_id):
    """Every run `user` logged for the event, with runners and races, in two
    prefetches. TeamRefused for an event that does not exist."""
    return _event_runs(user, pvp_teams.resolve_event(kind, event_id))


def _event_runs(user, event):
    """runs_for_event for an event already resolved ({fk: event})."""
    return PvpRun.objects.filter(user=user, **event).prefetch_related("runners", "races__places")


def all_runs(user):
    """Every run `user` logged, in every event, with runners and races: the
    Collection's CM history. A player logs a few hundred a year at most, so
    one unpaged list is fine. Grouped by event (by id, not by date: the client
puts the events in date order from /calculator-data)."""
    return (
        PvpRun.objects.filter(user=user)
        .prefetch_related("runners", "races__places")
        .order_by("champions_meeting_id", "league_of_heroes_id", "stage", "day", "ticket")
    )


def write_run(user, kind, event_id, *, day=None, ticket=None, data):  # pylint: disable=too-many-arguments
    """Write one slot whole, creating the row on the first save. `data` is the
    view's validated body: runners, races, finals_group, placement, note,
    skipped, and `team` when the client names the team it filled the ticket
    from (left out: the link stays as it is, so an older client's race saves
    never drop it; null: no team). `finals_league`, `round_two_group` and
    `missed_finals` left out are kept the same way.

    The link lasts while the ticket holds that team's lineup (models/pvp_run.py).
    A veteran picked on an unraced ticket that otherwise holds its team goes
    back to the team, and from there to its other unraced tickets (a tester,
    2026-11-05: an edit made in Runs should reach that team). Any other
    difference means the ticket no longer holds the team, so the link goes.

    Delete-then-create for the runners and races, in one transaction, like
    pvp_teams.replace_team: the client sends the ticket as it should be. A
    refused write leaves the slot exactly as it was.
    """
    check_slot(kind, day, ticket)
    event = pvp_teams.resolve_event(kind, event_id)
    with transaction.atomic():
        pvp_teams.lock_account(user.pk)
        run = _write_slot(user, kind, event, day, ticket, data)
        _update_gallery_post(user, event, finals_saved=day is None)
    return run


def _write_slot(user, kind, event, day, ticket, data):  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals
    """write_run for a slot already checked, in an event already resolved
    (`event` is resolve_event()'s {fk: event}). THE rules and the save for one
    ticket: write_run and write_slots both end here, so a ticket saved in a
    bulk write passes exactly what a ticket saved on its own passes. The caller
    ends its own transaction with _update_gallery_post."""
    is_final = day is None
    runners, races = data["runners"], data["races"]

    positions = {runner["position"] for runner in runners}
    _check_races(races, is_final, positions, kind)
    _check_places(races, positions, kind)
    lost_to = _lost_to_umas(races)
    umas = pvp_teams.check_lineup([runner["uma"] for runner in runners], placeholders=True)
    veterans = trained_umas.check_links(user, runners)
    cm_only = [key for key in ("finals_group", *_KEPT_ANSWERS) if data.get(key)]
    if not is_final and (cm_only or data.get("placement") is not None):
        raise RunRefused("Only the final has a league, a group and a placement.")
    placement = data.get("placement")
    if is_final and kind == "loh":
        if races or cm_only:
            raise RunRefused("A League of Heroes placement keeps your team, the placement and a note.")
        if placement is not None and not 1 <= placement <= PVP_LOH_MAX_PLACEMENT:
            raise RunRefused(f"A League of Heroes placement is 1st to {PVP_LOH_MAX_PLACEMENT:,}th.")
    elif placement is not None and not 1 <= placement <= PVP_FINAL_PLACEMENTS:
        raise RunRefused("A final places you 1st, 2nd or 3rd.")
    # Skipped means "the races not listed were never run" (models/pvp_run.py),
    # so a ticket with every race listed has nothing left to skip. Un-skipping
    # is the client's: a PUT without the flag (the player logged a race after
    # all, or undid it).
    skipped = data.get("skipped", False)
    if skipped and is_final:
        raise RunRefused("Only a day's ticket can be skipped.")
    if skipped and len(races) >= PVP_RUN_RACES:
        raise RunRefused(f"All {PVP_RUN_RACES} races are logged, so none were skipped.")
    named_team = _named_team(user, event, data)

    with transaction.atomic():
        run = _get_or_create(_slot_filter(user, event, day, ticket))
        if named_team is not _KEEP:
            run.team = named_team
        stored = {race.race: race for race in run.races.prefetch_related("places")}
        run.runners.all().delete()
        run.races.all().delete()
        PvpRunRunner.objects.bulk_create(
            PvpRunRunner(
                run=run,
                position=runner["position"],
                uma=umas[runner["uma"]],
                style=runner["style"],
                is_debuffer=runner.get("is_debuffer", False),
                trained_uma=veterans.get(runner.get("trained_uma")),
            )
            for runner in runners
        )
        _write_races(run, races, stored, lost_to, positions)
        run.finals_group = data.get("finals_group", "")
        # Left out = kept, so a tab opened before the field existed can't
        # blank it with its next save. An explicit "" (or false) clears it.
        for key in _KEPT_ANSWERS:
            if key in data:
                setattr(run, key, data[key])
        _check_missed(run, races, placement, said_now="missed_finals" in data)
        run.placement = placement
        run.note = data.get("note", "")
        run.skipped = skipped
        # The run's answer, not the body's: a kept one counts as logged too.
        # The same rule as pvp_teams.unraced_runs, which says why the league
        # and the Round 2 group aren't in it.
        unraced = (
            not races and not skipped and placement is None and not run.finals_group and not run.missed_finals
        )
        _follow_or_unlink(run, runners, unraced)
        # Saved even with no column changed, so updated_at says "edited now".
        run.save(update_fields=[
            "finals_group", *_KEPT_ANSWERS, "placement", "note", "skipped", "team", "updated_at",
        ])
    return run


def _check_missed(run, races, placement, *, said_now):
    """RunRefused when a final that was missed also has a result. `said_now`:
    this save says it was missed. Otherwise it was said before, and the save
    comes from a tab too old to know the field: refused as well, since taking
    the race would throw the answer away, and that tab can't show it."""
    if not run.missed_finals or not (races or placement is not None or run.finals_group):
        return
    if not said_now:
        raise RunRefused("You marked that you did not qualify for the Finals. Reload the page to change it.")
    raise RunRefused(
        "You logged a Finals race, so you qualified." if races
        else "You logged a Finals group or placement, so you qualified."
    )


def _update_gallery_post(user, event, *, finals_saved):
    """After runs of a Champions Meeting are saved or cleared, the win and the
    win rates the player shows on their gallery post are brought in line, in
    the same transaction. Nothing is ever added (gallery_wins.sync).

    Once per request, after its last slot, and never from _write_slot: a bulk
    write would count the same runs up to 17 times, could drop win rates
    halfway through a list that puts the races back, and would hold the post's
    lock while still waiting for a run's (gallery_wins.py, "LOCKS")."""
    if "champions_meeting" in event:
        gallery_wins.sync(user, event["champions_meeting"].id, finals_saved=finals_saved)


# `team` left out of a PUT: the link stays as it is.
_KEEP = object()


def _named_team(user, event, data):
    """The PvpTeam a PUT names, None for an explicit null, or _KEEP when the
    key is left out. Refused unless it is the player's own team for this event."""
    if "team" not in data:
        return _KEEP
    if data["team"] is None:
        return None
    team = PvpTeam.objects.filter(id=data["team"], user=user, **event).first()
    if team is None:
        raise RunRefused("That team isn't one of yours for this event.")
    return team


def _follow_or_unlink(run, runners, unraced):
    """Keep `run.team` only while the ticket holds the team's lineup. On an
    unraced ticket that differs from it ONLY in its veterans, the veterans go
    to the team and its other unraced tickets instead (the ticket was edited
    in Runs, where only a veteran can be picked)."""
    if run.team_id is None:
        return
    team = run.team
    mine = sorted(
        (r["position"], r["uma"], r["style"], r.get("is_debuffer", False), r.get("trained_uma")) for r in runners
    )
    theirs = pvp_teams.team_lineup(team)
    if mine == theirs:
        return
    # The veteran is the entry's last item (pvp_teams._lineup_entry). A changed
    # debuffer flag unlinks, as a changed style does.
    same_but_veterans = [entry[:-1] for entry in mine] == [entry[:-1] for entry in theirs]
    if not (unraced and same_but_veterans):
        run.team = None
        return
    for position, *_rest, veteran in mine:
        PvpTeamMember.objects.filter(team=team, position=position).update(trained_uma_id=veteran)
    team.save(update_fields=["updated_at"])
    pvp_teams.sync_followers(team, exclude_run=run)


def _get_or_create(lookup):
    """The slot's row, created if it is new.

    The account lock (pvp_teams.lock_account) already keeps two first saves of
    one ticket apart; this is what is left if a caller ever forgets it. The
    loser of the insert hits the slot's unique constraint; the savepoint keeps
    the surrounding transaction usable, and it reads the winner's row instead.
    """
    try:
        with transaction.atomic():
            run, _ = PvpRun.objects.get_or_create(**lookup)
    except IntegrityError:
        run = PvpRun.objects.get(**lookup)
    return run


def _check_places(races, positions, kind):
    """The place rules (notes/cm-runs-plan-2.md), for the places a PUT sends:
    each is within the kind's field (1st to 9th in a CM, 1st to 12th in a
    LoH), names a spot with a runner, no two share a place, the winner is 1st
    when placed, a loss has nobody of yours 1st, and only a loss has a Won by.
    A win with nobody named is one of yours who isn't placed yet, so nobody of
    yours is 1st there and they aren't all placed (_places_name_the_winner).

    The same rules hold for a LoH (notes/loh-places-plan.md): `winner` keeps its
    meaning there, "one of yours finished 1st", even though a LoH race is
    scored by points (the client adds them up from the places)."""
    runners = PVP_RACE_RUNNERS[kind]
    for race in races:
        places = race.get("places") or []
        if any(entry["place"] > runners for entry in places):
            field = "A League of Heroes race" if kind == "loh" else "A Champions Meeting race"
            raise RunRefused(f"{field} has {runners} runners, so a place is 1st to {runners}th.")
        spots = [entry["position"] for entry in places]
        numbers = [entry["place"] for entry in places]
        if any(spot not in positions for spot in spots) or len(set(spots)) != len(spots):
            raise RunRefused("A place was given to an empty spot. Pick the uma first.")
        if len(set(numbers)) != len(numbers):
            raise RunRefused("Two of your umas can't finish in the same place.")
        winner = race["winner"]
        firsts = [entry["position"] for entry in places if entry["place"] == 1]
        if winner == PVP_WINNER_NOT_SAID:
            # The site never sends this. A tab from before the value can, when a
            # place is typed on such a race there, so say what helps.
            if _places_name_the_winner(places, positions):
                raise RunRefused("This race was logged as won without saying who. Reload the page to change it.")
        elif winner is not None and (firsts not in ([], [winner]) or any(
            entry["position"] == winner and entry["place"] != 1 for entry in places
        )):
            raise RunRefused("The uma that won finished 1st.")
        if winner is None and firsts:
            raise RunRefused("On a loss, none of yours finished 1st.")
        if winner is not None and (race.get("lost_to") or race.get("lost_to_style")):
            raise RunRefused("Only a loss has a winner from another team.")


def _places_name_the_winner(places, positions):
    """Whether a race's places leave no room for "won, not sure who": one of
    yours is 1st, or all of them are placed."""
    return any(entry["place"] == 1 for entry in places) or len(places) >= len(positions)


def _lost_to_umas(races):
    """{uma id: Uma} for every Won by a PUT names, in one query. An unknown id is
    refused, and so is a stand-in: nobody lost to her."""
    wanted = {race["lost_to"] for race in races if race.get("lost_to")}
    found = {uma.id: uma for uma in Uma.objects.filter(id__in=wanted, is_placeholder=False)}
    if len(found) != len(wanted):
        raise RunRefused("That uma isn't in the catalogue.")
    return found


def _kept_places(race, stored, positions):
    """The places a race keeps from the stored row when the PUT left them out
    (an older client), and only while they still agree with the race as sent:
    a changed winner, or a spot that's gone, drops them."""
    old = stored.get(race["race"])
    if old is None:
        return []
    places = [{"position": p.position, "place": p.place, "loss_reason": p.loss_reason} for p in old.places.all()]
    winner = race["winner"]
    firsts = [entry["position"] for entry in places if entry["place"] == 1]
    agrees = all(entry["position"] in positions for entry in places) and (
        (winner is None and not firsts)
        or (winner == PVP_WINNER_NOT_SAID and not _places_name_the_winner(places, positions))
        or (
            winner not in (None, PVP_WINNER_NOT_SAID)
            and firsts in ([], [winner])
            and all(entry["place"] == 1 for entry in places if entry["position"] == winner)
        )
    )
    return places if agrees else []


def _write_races(run, races, stored, lost_to, positions):
    """The races with their Won by and places, keeping what a PUT left out
    (views/pvp_run.py says why)."""
    rows, places = [], []
    for race in races:
        old = stored.get(race["race"])
        loss = race["winner"] is None
        if "lost_to" in race:
            uma = lost_to.get(race["lost_to"]) if race["lost_to"] else None
        else:
            uma = old.lost_to_uma if loss and old is not None and old.winner is None else None
        style = race.get("lost_to_style", old.lost_to_style if loss and old is not None and old.winner is None else "")
        rows.append(PvpRunRace(
            run=run, race=race["race"], winner=race["winner"], lost_to_uma=uma, lost_to_style=style if loss else "",
        ))
        places.append(race["places"] if "places" in race else _kept_places(race, stored, positions))
    created = PvpRunRace.objects.bulk_create(rows)
    PvpRunRacePlace.objects.bulk_create(
        PvpRunRacePlace(
            race=row, position=entry["position"], place=entry["place"], loss_reason=entry.get("loss_reason", ""),
        )
        for row, entries in zip(created, places)
        for entry in entries
    )


def _check_races(races, is_final, positions, kind):
    """The rules only the whole ticket can check: how many races, each number
    once, and a winner that names a spot somebody ran in.

    PVP_WINNER_NOT_SAID is for a Champions Meeting's day tickets: the Finals
    can say "1st" with no race logged, and a League of Heroes race is scored by
    its places, so neither has a use for it."""
    most = PVP_FINAL_RACES if is_final else PVP_RUN_RACES
    numbers = [race["race"] for race in races]
    if len(races) > most or any(number > most for number in numbers):
        raise RunRefused(
            "A final is one race." if is_final else f"A ticket is {PVP_RUN_RACES} races."
        )
    if len(set(numbers)) != len(numbers):
        raise RunRefused("The same race is in there twice.")
    winners = {race["winner"] for race in races if race["winner"] is not None}
    if PVP_WINNER_NOT_SAID in winners:
        if is_final:
            raise RunRefused("Pick your placement instead.")
        if kind == "loh":
            raise RunRefused("A League of Heroes race needs the uma that won.")
        if not positions:
            raise RunRefused("Pick the umas that ran it first.")
    if not winners - {PVP_WINNER_NOT_SAID} <= positions:
        raise RunRefused("A race was won by an empty spot. Pick the uma first.")


def clear_run(user, kind, event_id, *, day=None, ticket=None):
    """Clear one slot: its row goes, except a final that holds one of the
    player's answers, which is emptied down to them (_clear_slot). Clearing a
    slot that was never logged is fine: the view answers 204 either way, so a
    double tap is harmless."""
    check_slot(kind, day, ticket)
    event = pvp_teams.resolve_event(kind, event_id)
    with transaction.atomic():
        pvp_teams.lock_account(user.pk)
        _clear_slot(user, event, day, ticket)
        _update_gallery_post(user, event, finals_saved=day is None)


def _clear_slot(user, event, day, ticket):
    """clear_run for a slot already checked, in an event already resolved.
    Shared with write_slots, like _write_slot.

    A final keeps the league, the Round 2 group and "did not qualify": they
    are about the whole event, and Days 1 to 4 are counted with them. Kept
    here and not by the client, so a tab from before they existed can't lose
    them either."""
    rows = PvpRun.objects.filter(**_slot_filter(user, event, day, ticket))
    run = rows.first() if day is None else None
    if run is None or not any(getattr(run, key) for key in _KEPT_ANSWERS):
        rows.delete()
        return
    run.runners.all().delete()
    run.races.all().delete()
    run.finals_group, run.placement, run.note, run.team = "", None, "", None
    run.save(update_fields=["finals_group", "placement", "note", "team", "updated_at"])


# ── Many slots in one request ────────────────────────────────────────────────

# The most slots one bulk write takes. The largest event is a League of Heroes:
# 30 tickets and the Top 96, so 31 slots (a Champions Meeting has 17). 40 leaves
# room to spare, and a request past it is not something the site sends. The
# view refuses a longer list before reading any of it (views/pvp_run.py,
# _BulkInput); tests/test_pvp_runs_bulk.py checks the cap still covers every
# kind of event if PVP_RUN_DAYS or PVP_RUN_TICKETS grow.
BULK_SLOT_CAP = 40


class SlotRefused(Exception):
    """One slot of a bulk write was refused, so none of them was saved. Carries
    which slot (`day` and `ticket`, both None for the final) and the sentence
    the single route would have answered for it."""

    def __init__(self, day, ticket, message):
        super().__init__(message)
        self.day = day
        self.ticket = ticket


def write_slots(user, kind, event_id, writes):
    """Write or clear many slots of one event, ALL OR NOTHING: what "Use Team 1
    for all of them", its Undo and the replay import's Save send, in place of
    one request per ticket (30 in a League of Heroes; calculatorapi/rate_limit.py
    says why that mattered).

    `writes` is a list of (day, ticket, data), applied in order. `data` is the
    same validated body write_run takes, or None to clear the slot; `day` and
    `ticket` are both None for the final. Returns the event's runs afterwards,
    as runs_for_event does.

    Nothing about a ticket is decided here. Each one goes through _write_slot
    or _clear_slot, the same code the single routes run, one after another, so
    the result is what the same PUTs and DELETEs sent one by one would leave
    (a veteran picked on one ticket still reaches its team and that team's
    other unraced tickets, for example). The two things a list adds are the
    outer transaction and the rule that a slot appears once.

    The outer transaction is what makes it all or nothing: the first refusal
    is raised as SlotRefused, and an exception leaving `transaction.atomic()`
    rolls back every ticket written before it. So the `except` that turns a
    refusal into an answer must sit OUTSIDE this function (views/pvp_run.py);
    catching one in here and carrying on would commit half a list.

    NoSuchSlot for a kind the site doesn't have, TeamRefused for an event that
    doesn't exist: the URL's mistakes, as on the single routes.
    """
    if kind not in PVP_RUN_DAYS:
        raise NoSuchSlot()
    event = pvp_teams.resolve_event(kind, event_id)
    seen = set()
    with transaction.atomic():
        pvp_teams.lock_account(user.pk)
        for day, ticket, data in writes:
            try:
                check_slot(kind, day, ticket)
                # Sent one by one, a slot named twice would be written twice
                # and keep the second. In one list it is a mistake, and
                # refusing it is what keeps the cap a real bound on the work.
                if (day, ticket) in seen:
                    raise RunRefused("The same ticket is in there twice.")
                seen.add((day, ticket))
                if data is None:
                    _clear_slot(user, event, day, ticket)
                else:
                    _write_slot(user, kind, event, day, ticket, data)
            except NoSuchSlot as missing:
                raise SlotRefused(day, ticket, "That ticket isn't in this event.") from missing
            except (RunRefused, trained_umas.VeteranRefused) as refusal:
                raise SlotRefused(day, ticket, str(refusal)) from refusal
        _update_gallery_post(user, event, finals_saved=(None, None) in seen)
    return _event_runs(user, event)
