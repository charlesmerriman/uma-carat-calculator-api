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

A SLOT MAY NAME A PLANNED RUNNER by its key (team_trials_plans.py), and the
plan outlives every save: the slot only points at it. _plans says which plan
each slot holds, including for a tab loaded before plans existed, which sends
no key at all.
"""

from django.db import transaction
from django.db.models import Prefetch

from calculatorapi import pvp_teams, team_trials_plans, trained_umas
from calculatorapi.models import (
    CustomUser,
    TeamTrialsLineup,
    TeamTrialsLineupKind,
    TeamTrialsPlannedRunner,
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


def _slots():
    """The slots prefetch every lineup read uses: each slot with its plan
    joined in, so the wire's plan key costs no query per slot."""
    return Prefetch("slots", queryset=TeamTrialsSlot.objects.select_related("planned_runner"))


def owned(user):
    """{kind: lineup} for the lineups `user` has saved, each with its slots in
    one prefetch. A kind never saved is simply absent."""
    lineups = TeamTrialsLineup.objects.filter(user=user).prefetch_related(_slots())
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
        (trained_umas.check_links);
      * a plan named twice, a plan key the player does not hold, or a plan of
        another uma or race than its slot's (_plans).

    And drops, without refusing, what the lineup never reads: a target on a
    current-lineup veteran (_targets), `retrain` anywhere but a goal-lineup
    veteran (_retrain, which also reads an old tab's save the old way), and a
    plan on a plain veteran, who runs as she is.

    A slot holding a plan takes the plan's style, and its own target_score
    stays NULL: the plan holds it (models/team_trials_planned_runner.py).
    """
    if kind not in KINDS:
        raise LineupRefused("Pick the current lineup or the goal lineup.")
    rows = _rows(races)
    linked = [row["trained_uma"] for row in rows if row.get("trained_uma")]
    if len(set(linked)) != len(linked):
        raise LineupRefused("A veteran can only run in one place on the team.")
    named = [row["planned_runner"] for row in rows if row.get("planned_runner")]
    if len(set(named)) != len(named):
        raise LineupRefused("A plan can only run in one place on the team.")
    umas = pvp_teams.check_lineup([row["uma"] for row in rows])
    veterans = trained_umas.check_links(user, rows)

    with transaction.atomic():
        # Locks the account row, so two saves at once (a phone and a desktop)
        # run one after the other instead of interleaving their deletes and
        # creates. PostgreSQL honours it; SQLite serialises writes anyway.
        CustomUser.objects.select_for_update().get(pk=user.pk)
        lineup, _ = TeamTrialsLineup.objects.get_or_create(user=user, kind=kind)
        # Read after the lock and before the delete: an old tab's save keeps
        # the plans its slots held (_plans).
        plans = _plans(user, lineup, rows)
        lineup.slots.all().delete()
        slots = []
        for row, plan in zip(rows, plans):
            retrain = _retrain(kind, row, plan)
            if row.get("trained_uma") and not retrain:
                # A plain veteran runs as she is: no plan, silently (an old
                # tab's kept link lands here too when she is no longer
                # stronger; an old tab could not act on a refusal).
                plan = None
            if plan is not None and "planned_runner" not in row:
                _old_tab_target(plan, row)
            slots.append(TeamTrialsSlot(
                lineup=lineup,
                race=row["race"],
                position=row["position"],
                uma=umas[row["uma"]],
                trained_uma=veterans.get(row.get("trained_uma")),
                planned_runner=plan,
                style=plan.style if plan is not None else row["style"],
                retrain=retrain,
                **_targets(kind, row, plan),
            ))
        TeamTrialsSlot.objects.bulk_create(slots)
        # Saved even with no column changed, so updated_at says "edited now".
        lineup.save(update_fields=["updated_at"])
    return TeamTrialsLineup.objects.prefetch_related(_slots()).get(pk=lineup.pk)


def _plans(user, lineup, rows):
    """The plan each row holds, or None, in row order.

    A row WITH a `planned_runner` key says it outright: a key, or null for
    none. The key must be one of the player's own plans, of the row's race and
    uma (LineupRefused otherwise: the page that sent it can fix it).

    A row WITHOUT the key comes from AN OLD TAB, one loaded before plans
    existed (absent is not null: the input keeps the key out rather than
    defaulting it). Such a tab cannot see a plan, so its save must not unlink
    one. The row keeps the plan the lineup's old slot held in the same race,
    matched by the same veteran for a veteran's slot and the same uma for a
    plan slot (one character once means at most one old slot fits). Nothing
    is refused on this path; save_lineup still drops the link from a slot
    that is now a plain veteran.
    """
    wanted = {row["planned_runner"] for row in rows if row.get("planned_runner")}
    found = {plan.key: plan for plan in TeamTrialsPlannedRunner.objects.filter(user=user, key__in=wanted)}
    if len(found) != len(wanted):
        raise LineupRefused("That plan isn't on your list any more.")
    kept = {}
    if any("planned_runner" not in row for row in rows):
        old = lineup.slots.filter(planned_runner__isnull=False).select_related("planned_runner")
        kept = {_place(slot.race, slot.trained_uma_id, slot.uma_id): slot.planned_runner for slot in old}

    plans = []
    for row in rows:
        if "planned_runner" in row:
            plan = found.get(row["planned_runner"])
            if plan is not None and (plan.race != row["race"] or plan.uma_id != row["uma"]):
                raise LineupRefused(team_trials_plans.KEEPS_UMA_AND_RACE)
        else:
            plan = kept.get(_place(row["race"], row.get("trained_uma"), row["uma"]))
        plans.append(plan)
    return plans


def _place(race, veteran, uma):
    """Where an old slot's plan is kept: a veteran by herself, a plan slot by
    her uma, both within one race."""
    return (race, "veteran", veteran) if veteran else (race, "uma", uma)


def _old_tab_target(plan, row):
    """An old tab's target for a slot that keeps its plan goes to the plan,
    which owns it (a linked slot's own stays NULL, a CHECK), so what the
    player typed there is not lost.

    Only a number is written. An old tab sends null both when the player
    cleared the target and when it is simply showing the NULL a linked slot
    reads back after its first save; it cannot tell the two apart, and
    wiping the plan's target on every later autosave would be the worse
    mistake."""
    target = row.get("target_score")
    if target is not None and target != plan.target_score:
        plan.target_score = target
        plan.save(update_fields=["target_score", "updated_at"])


def _targets(kind, row, plan=None):
    """The slot's four target columns. On the CURRENT lineup a slot with a
    veteran aims for nothing: she counts as she is, and a target left behind
    would come alive the day the lineup is copied into the goal. A slot
    holding a plan leaves `target_score` to the plan."""
    if kind == TeamTrialsLineupKind.CURRENT and row.get("trained_uma"):
        return {field: None for field in TARGET_FIELDS}
    targets = {field: row.get(field) for field in TARGET_FIELDS}
    if plan is not None:
        targets["target_score"] = None
    return targets


def _retrain(kind, row, plan=None):
    """The slot's `retrain`: "the same uma, stronger".

    It means something only on the GOAL lineup with a veteran, so anywhere
    else it is saved false, silently, the way _targets drops a target the
    current lineup never reads (a page that keeps the flag on a slot it moved
    is not wrong enough to refuse a whole autosave over).

    AN OLD TAB sends no `retrain` key at all (absent is not null: the input
    keeps the key out rather than defaulting it). Such a tab still means
    "stronger" the old way, a target evaluation on a Goal veteran, so that is
    how its save is read: the same rule as 0181's fill. Not a carry-over of
    the stored flag (chosen 2026-12-17): the old page builds a
    "make stronger" slot fresh, with no key, so a carried `false` would lose
    the player's click. The cost is that an old tab's save clears a stronger
    with no target, which only the new page can make; the web ships in the
    same release, so only a tab left open across the deploy does it
    (notes/team-trials-plan-2.md, PR 5.1).

    `plan` is the plan the slot would hold (_plans). An old tab's veteran
    that KEEPS a plan is stronger, whatever the targets say: only a stronger
    veteran holds one, and her target lives on the plan (her slot reads back
    NULL, and a plan may have a deck and no target at all), so reading the
    sent target would unlink a plan the tab cannot see (PR 5.2).
    """
    if kind != TeamTrialsLineupKind.GOAL or not row.get("trained_uma"):
        return False
    if "retrain" in row:
        return row["retrain"]
    if plan is not None and "planned_runner" not in row:
        return True
    return row.get("target_score") is not None
