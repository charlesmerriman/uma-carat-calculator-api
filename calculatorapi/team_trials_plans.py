"""The operations on a player's Team Trials planned runners: the bench of
planned umas on each race page (notes/team-trials-plan-2.md, PR 5.2). Every
/team-trials/planned-runners view goes through these.

What a plan is: models/team_trials_planned_runner.py. The wire shape and the
input validation: views/team_trials.py. How a lineup slot links one:
team_trials_lineups.save_lineup.

A PLAN IS SAVED WHOLE, by its key: one PUT creates it or replaces it, deck and
parents included, so a retried autosave can never leave a half-written plan or
a second row. Every write locks the account row first, the same lock the
lineup save takes, so the bench cap, "not while she is on the lineup" and the
style copy onto her slots cannot interleave with an autosave from another tab.
"""

from django.db import transaction
from django.db.models import Max

from calculatorapi import parents as parent_rules
from calculatorapi import pvp_teams, trained_umas
from calculatorapi.models import (
    TEAM_TRIALS_PLANS_PER_RACE,
    CustomUser,
    TeamTrialsPlannedCard,
    TeamTrialsPlannedParent,
    TeamTrialsPlannedRunner,
    TeamTrialsSlot,
)


class PlanRefused(Exception):
    """A write the rules refuse. The message is shown to the player as is, so
    it is written as copy (.claude/rules/copy.md)."""


# Everything a plan save can raise for the player to read: this module's own
# refusals, the PvP deck and uma rules it borrows, the parent rules both share
# (parents.py), and the veteran link checks.
REFUSALS = (PlanRefused, pvp_teams.TeamRefused, parent_rules.ParentRefused, trained_umas.VeteranRefused)

# Shared with the lineup save, which refuses a slot naming a plan of another
# uma or race in the same words.
KEEPS_UMA_AND_RACE = "A plan keeps its uma and race."


def owned(user, race=None):
    """The caller's plans, bench order, each with its deck and parents in one
    prefetch apiece: three queries whatever the number of plans."""
    plans = TeamTrialsPlannedRunner.objects.filter(user=user)
    if race is not None:
        plans = plans.filter(race=race)
    return plans.prefetch_related("cards", "parents")


def save_plan(user, key, data):
    """Create or replace `user`'s plan `key` from `data` (as views/team_trials.py
    validated it: race, uma, style, target_score, cards, parents, and maybe
    note: a save that leaves it out keeps the plan's, see _replace). Returns
    (plan, created), the plan's deck and parents prefetched.

    Refuses (REFUSALS):
      * an uma not on the site, or one that cannot race (pvp_teams.check_lineup);
      * a parent or typed sparks the game's rules refuse (parents.check_families);
      * a card not on the site (pvp_teams.check_cards_on_site; the deck's own
        rules, pvp_teams.check_deck, ran in the serializer);
      * a changed uma or race on an existing plan (KEEPS_UMA_AND_RACE);
      * a new plan on a bench already holding TEAM_TRIALS_PLANS_PER_RACE.

    A new style is copied onto every slot holding her, in the same transaction.
    """
    runner = pvp_teams.check_lineup([data["uma"]])[data["uma"]]
    parents = data["parents"]
    veterans = parent_rules.check_families(user, [(runner, parents)])
    pvp_teams.check_cards_on_site(card["support_card"] for card in data["cards"])

    with transaction.atomic():
        CustomUser.objects.select_for_update().get(pk=user.pk)
        plan = TeamTrialsPlannedRunner.objects.filter(user=user, key=key).first()
        created = plan is None
        kept = {}
        if created:
            plan = _create(user, key, data)
        else:
            kept = _replace(plan, data)
        TeamTrialsPlannedCard.objects.bulk_create(
            TeamTrialsPlannedCard(planned_runner=plan, slot=card["slot"], support_card_id=card["support_card"])
            for card in data["cards"]
        )
        TeamTrialsPlannedParent.objects.bulk_create(
            TeamTrialsPlannedParent(
                planned_runner=plan,
                position=parent["position"],
                uma_id=parent["uma"],
                trained_uma=veterans.get(parent.get("trained_uma")),
                sparks=_sparks_to_write(parent, kept),
            )
            for parent in parents
        )
    return owned(user).get(pk=plan.pk), created


def _sparks_to_write(parent, kept):
    """The typed sparks a parent row is written with.

    SENT (a list, `[]` included): that list, as parents.check_families passed it.
    LEFT OUT: a page older than the field (absent is not null). It keeps what
    the row it replaces held when that row was the same outfit in the same
    place and she is still a borrowed parent; anything else starts empty, so
    a parent swapped for another outfit never inherits the last one's sparks.
    """
    if "sparks" in parent:
        return parent["sparks"]
    if parent.get("trained_uma"):
        return []
    return kept.get((parent["position"], parent["uma"]), [])


def _create(user, key, data):
    """A new plan at the foot of its race's bench, or PlanRefused at the cap.
    Counted on creation only: a replace never changes the count, so a full
    bench can still be edited."""
    bench = TeamTrialsPlannedRunner.objects.filter(user=user, race=data["race"])
    if bench.count() >= TEAM_TRIALS_PLANS_PER_RACE:
        raise PlanRefused(f"A race can hold up to {TEAM_TRIALS_PLANS_PER_RACE} plans.")
    last = bench.aggregate(last=Max("order"))["last"]
    return TeamTrialsPlannedRunner.objects.create(
        user=user,
        key=key,
        race=data["race"],
        uma_id=data["uma"],
        style=data["style"],
        target_score=data["target_score"],
        note=data.get("note", ""),
        order=0 if last is None else last + 1,
    )


def _replace(plan, data):
    """Rewrite an existing plan in place: its style, target and note, and a clean
    slate for the deck and parents save_plan writes next. Returns the typed
    sparks the old parents held, {(position, uma): [ids]}, read before the
    delete, for a save that leaves the key out (_sparks_to_write)."""
    if plan.race != data["race"] or plan.uma_id != data["uma"]:
        raise PlanRefused(KEEPS_UMA_AND_RACE)
    if plan.style != data["style"]:
        # The plan owns her style (models/team_trials_planned_runner.py). A
        # queryset update: slots are not in the public payload, so no signal
        # is owed (public_payload_cache._IRRELEVANT_MODELS).
        TeamTrialsSlot.objects.filter(planned_runner=plan).update(style=data["style"])
    plan.style = data["style"]
    plan.target_score = data["target_score"]
    fields = ["style", "target_score", "updated_at"]
    # LEFT OUT is a page older than the field (or a copy that never had one):
    # the plan keeps its note. Sent, "" included, it replaces it.
    if "note" in data:
        plan.note = data["note"]
        fields.append("note")
    plan.save(update_fields=fields)
    kept = {
        (parent.position, parent.uma_id): parent.sparks
        for parent in plan.parents.all()
        if parent.sparks and parent.trained_uma_id is None
    }
    plan.cards.all().delete()
    plan.parents.all().delete()
    return kept


def delete_plan(user, key):
    """Remove `user`'s plan `key` with her deck and parents. A key the account
    does not hold is already gone (a retried delete is not an error). Refused
    while a slot holds her: the player takes her off the lineup first, so a
    delete never empties a place as a side effect."""
    with transaction.atomic():
        CustomUser.objects.select_for_update().get(pk=user.pk)
        plan = TeamTrialsPlannedRunner.objects.filter(user=user, key=key).first()
        if plan is None:
            return
        if plan.slots.exists():
            raise PlanRefused("Take her off the lineup first.")
        plan.delete()


def reorder(user, race, keys):
    """Put `race`'s bench in the order `keys` names. Returns the race's plans,
    in their new order.

    Forgiving, since another tab may have added or removed a plan meanwhile:
    a key the race does not hold is skipped, a repeated key counts once, and
    a plan the list leaves out keeps its place relative to the others, after
    the listed ones."""
    with transaction.atomic():
        CustomUser.objects.select_for_update().get(pk=user.pk)
        bench = list(TeamTrialsPlannedRunner.objects.filter(user=user, race=race))
        by_key = {plan.key: plan for plan in bench}
        listed = [by_key.pop(key) for key in dict.fromkeys(keys) if key in by_key]
        rest = [plan for plan in bench if plan.key in by_key]
        for order, plan in enumerate(listed + rest):
            plan.order = order
        # Only the order: a reorder is not an edit of the plan.
        TeamTrialsPlannedRunner.objects.bulk_update(bench, ["order"])
    return owned(user, race)
