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

from calculatorapi import pvp_teams, trained_umas
from calculatorapi.models import (
    TEAM_TRIALS_PLANS_PER_RACE,
    CustomUser,
    TeamTrialsPlannedCard,
    TeamTrialsPlannedParent,
    TeamTrialsPlannedRunner,
    TeamTrialsSlot,
    Uma,
    UmaKind,
)


class PlanRefused(Exception):
    """A write the rules refuse. The message is shown to the player as is, so
    it is written as copy (.claude/rules/copy.md)."""


# Everything a plan save can raise for the player to read: this module's own
# refusals, the PvP deck and uma rules it borrows, and the veteran link checks.
REFUSALS = (PlanRefused, pvp_teams.TeamRefused, trained_umas.VeteranRefused)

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
    validated it: race, uma, style, target_score, cards, parents). Returns
    (plan, created), the plan's deck and parents prefetched.

    Refuses (REFUSALS):
      * an uma not on the site, or one that cannot race (pvp_teams.check_lineup);
      * a parent who breaks _check_parents' rules;
      * a card not on the site (pvp_teams.check_cards_on_site; the deck's own
        rules, pvp_teams.check_deck, ran in the serializer);
      * a changed uma or race on an existing plan (KEEPS_UMA_AND_RACE);
      * a new plan on a bench already holding TEAM_TRIALS_PLANS_PER_RACE.

    A new style is copied onto every slot holding her, in the same transaction.
    """
    runner = pvp_teams.check_lineup([data["uma"]])[data["uma"]]
    parents = data["parents"]
    veterans = _check_parents(user, runner, parents)
    pvp_teams.check_cards_on_site(card["support_card"] for card in data["cards"])

    with transaction.atomic():
        CustomUser.objects.select_for_update().get(pk=user.pk)
        plan = TeamTrialsPlannedRunner.objects.filter(user=user, key=key).first()
        created = plan is None
        if created:
            plan = _create(user, key, data)
        else:
            _replace(plan, data)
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
            )
            for parent in parents
        )
    return owned(user).get(pk=plan.pk), created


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
        order=0 if last is None else last + 1,
    )


def _replace(plan, data):
    """Rewrite an existing plan in place: its style and target, and a clean
    slate for the deck and parents save_plan writes next."""
    if plan.race != data["race"] or plan.uma_id != data["uma"]:
        raise PlanRefused(KEEPS_UMA_AND_RACE)
    if plan.style != data["style"]:
        # The plan owns her style (models/team_trials_planned_runner.py). A
        # queryset update: slots are not in the public payload, so no signal
        # is owed (public_payload_cache._IRRELEVANT_MODELS).
        TeamTrialsSlot.objects.filter(planned_runner=plan).update(style=data["style"])
    plan.style = data["style"]
    plan.target_score = data["target_score"]
    plan.save(update_fields=["style", "target_score", "updated_at"])
    plan.cards.all().delete()
    plan.parents.all().delete()


def _check_parents(user, runner, parents):
    """{id: TrainedUma} for the veterans the parents link, or a refusal.

    The serializer has checked positions (1 or 2, each once). Here:
      * one veteran is never both parents;
      * each parent is an outfit on the site that can be trained (a trainee:
        no casual outfit, no NPC);
      * no parent is the runner's own character, in any outfit (the game's
        rule, by Uma.character_id; an uma with no game id is matched by
        herself alone, the way pvp_teams.check_lineup reads it). Two parents
        of one character ARE allowed;
      * a linked veteran is the player's own and of that parent's outfit
        (trained_umas.check_links).
    """
    linked = [parent["trained_uma"] for parent in parents if parent.get("trained_uma")]
    if len(set(linked)) != len(linked):
        raise PlanRefused("A veteran can only be one of the two parents.")
    umas = Uma.objects.in_bulk({parent["uma"] for parent in parents})
    if len(umas) != len({parent["uma"] for parent in parents}):
        raise PlanRefused("One of those umas isn't on the site any more.")
    if any(uma.kind != UmaKind.TRAINEE for uma in umas.values()):
        raise PlanRefused("Casual outfits and NPCs can't be parents.")
    for uma in umas.values():
        same = uma.id == runner.id or (uma.character_id is not None and uma.character_id == runner.character_id)
        if same:
            raise PlanRefused("An uma can't be her own parent.")
    return trained_umas.check_links(user, parents)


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
