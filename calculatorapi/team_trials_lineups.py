"""The operations on a player's Team Trials lineups. Every /team-trials/lineups
view goes through these.

The pvp_teams.py split, for the same reasons: what a save may hold is decided
here, once, so the page, a match-file import and anything later that writes a
lineup share one set of rules. What a lineup is: models/team_trials.py. The
wire shape and the input validation: views/team_trials.py.

A LINEUP IS SAVED WHOLE. The client sends every race as it should be, position
by order (the first runner of a race is its Ace), and the save replaces every
slot in one transaction: delete, then create, with no slot ids on the wire, so
nothing about which row was which can collide. A refused save leaves the
lineup exactly as it was.
"""

from django.db import transaction

from calculatorapi import pvp_teams, trained_umas
from calculatorapi.models import (
    CustomUser,
    TeamTrialsLineup,
    TeamTrialsLineupKind,
    TeamTrialsRace,
    TeamTrialsSlot,
)

RACES = tuple(TeamTrialsRace.values)
KINDS = tuple(TeamTrialsLineupKind.values)
TARGET_FIELDS = ("target_score", "target_distance", "target_surface", "target_style")


class LineupRefused(Exception):
    """A write the rules refuse. The message is shown to the player as is, so
    it is written as copy (.claude/rules/copy.md)."""


# Everything a save can raise for the player to read: this module's own
# refusals, the lineup rules it borrows from PvP teams (one character once),
# and the veteran link checks.
REFUSALS = (LineupRefused, pvp_teams.TeamRefused, trained_umas.VeteranRefused)


def owned(user):
    """{kind: lineup} for the lineups `user` has saved, each with its slots in
    one prefetch. A kind never saved is simply absent."""
    lineups = TeamTrialsLineup.objects.filter(user=user).prefetch_related("slots")
    return {lineup.kind: lineup for lineup in lineups}


def _rows(races):
    """The validated document as flat rows: one dict per FILLED slot, with its
    race and its position (1 is the Ace). An empty place is skipped, so the
    places after it keep their position."""
    return [
        {**slot, "race": race, "position": index + 1}
        for race in RACES
        for index, slot in enumerate(races.get(race) or [])
        if slot is not None
    ]


def save_lineup(user, kind, races):
    """Replace `user`'s `kind` lineup with `races` ({race: [slot or None, ...]},
    as views/team_trials.py validated it), creating the lineup on its first
    save. Returns the lineup, slots prefetched.

    Refuses what the game refuses (REFUSALS):
      * one veteran in two places;
      * one character twice across the whole team, whatever the outfit
        (pvp_teams.check_lineup, the PvP team's own rule, which also turns
        away an uma not on the site, a casual outfit and an NPC);
      * a veteran that is not the player's own, or not of the slot's outfit
        (trained_umas.check_links).

    And drops, without refusing, what the lineup never reads: a target on a
    current-lineup veteran (_targets) and `retrain` anywhere but a goal-lineup
    veteran (_retrain, which also reads an old tab's save the old way).
    """
    if kind not in KINDS:
        raise LineupRefused("Pick the current lineup or the goal lineup.")
    rows = _rows(races)
    linked = [row["trained_uma"] for row in rows if row.get("trained_uma")]
    if len(set(linked)) != len(linked):
        raise LineupRefused("A veteran can only run in one place on the team.")
    umas = pvp_teams.check_lineup([row["uma"] for row in rows])
    veterans = trained_umas.check_links(user, rows)

    with transaction.atomic():
        # Locks the account row, so two saves at once (a phone and a desktop)
        # run one after the other instead of interleaving their deletes and
        # creates. PostgreSQL honours it; SQLite serialises writes anyway.
        CustomUser.objects.select_for_update().get(pk=user.pk)
        lineup, _ = TeamTrialsLineup.objects.get_or_create(user=user, kind=kind)
        lineup.slots.all().delete()
        TeamTrialsSlot.objects.bulk_create(
            TeamTrialsSlot(
                lineup=lineup,
                race=row["race"],
                position=row["position"],
                uma=umas[row["uma"]],
                trained_uma=veterans.get(row.get("trained_uma")),
                style=row["style"],
                retrain=_retrain(kind, row),
                **_targets(kind, row),
            )
            for row in rows
        )
        # Saved even with no column changed, so updated_at says "edited now".
        lineup.save(update_fields=["updated_at"])
    return TeamTrialsLineup.objects.prefetch_related("slots").get(pk=lineup.pk)


def _targets(kind, row):
    """The slot's four target columns. On the CURRENT lineup a slot with a
    veteran aims for nothing: she counts as she is, and a target left behind
    would come alive the day the lineup is copied into the goal."""
    if kind == TeamTrialsLineupKind.CURRENT and row.get("trained_uma"):
        return {field: None for field in TARGET_FIELDS}
    return {field: row.get(field) for field in TARGET_FIELDS}


def _retrain(kind, row):
    """The slot's `retrain`: "the same uma, stronger".

    It means something only on the GOAL lineup with a veteran, so anywhere
    else it is saved false, silently, the way _targets drops a target the
    current lineup never reads (a page that keeps the flag on a slot it moved
    is not wrong enough to refuse a whole autosave over).

    AN OLD TAB sends no `retrain` key at all (absent is not null: the input
    keeps the key out rather than defaulting it). Such a tab still means
    "stronger" the old way, a target evaluation on a Goal veteran, so that is
    how its save is read: the same rule as 0181's fill. Not a carry-over of
    the stored flag (the owner's choice, 2026-12-17): the old page builds a
    "make stronger" slot fresh, with no key, so a carried `false` would lose
    the player's click. The cost is that an old tab's save clears a stronger
    with no target, which only the new page can make; the web ships in the
    same release, so only a tab left open across the deploy does it
    (notes/team-trials-plan-2.md, PR 5.1).
    """
    if kind != TeamTrialsLineupKind.GOAL or not row.get("trained_uma"):
        return False
    if "retrain" in row:
        return row["retrain"]
    return row.get("target_score") is not None
