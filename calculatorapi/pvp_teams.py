"""The operations on a player's PvP teams. Every /pvp-teams view goes through these.

The plans.py split, for the same reasons: the ownership check lives here so a
team cannot be reached by id without passing through it, and the write rules
(the cap, the replace, the character rule, the pin) live here so R2b's drawer
and R3's "copy to my teams" reuse them rather than re-deriving them in a view.

What a team is: models/pvp_team.py. The wire shape and the input validation:
views/pvp_team.py.
"""

from django.db import transaction
from django.utils import timezone

from calculatorapi import note_limits, parents as parent_rules, trained_umas

from calculatorapi.models import (
    ChampionsMeeting,
    CustomUser,
    LeagueOfHeroes,
    PVP_DECK_SIZE,
    PVP_TEAM_CAP_PER_EVENT,
    SupportCard,
    PvpTeam,
    PvpTeamCard,
    PvpRun,
    PvpRunRunner,
    PvpTeamMember,
    PvpTeamParent,
    Uma,
    UmaKind,
)

# The URL's / body's kind -> (the event model, the team's FK to it).
EVENT_FOR_KIND = {
    "cm": (ChampionsMeeting, "champions_meeting"),
    "loh": (LeagueOfHeroes, "league_of_heroes"),
}


class TeamRefused(Exception):
    """A write the rules refuse. The message is shown to the player as is, so
    it is written as copy (.claude/rules/copy.md), not as a developer error."""


# Everything a team save can raise for the player to read.
REFUSALS = (TeamRefused, parent_rules.ParentRefused, trained_umas.VeteranRefused)


def get_owned_team(user, team_id):
    """The team with this id IF it belongs to `user`, else PvpTeam.DoesNotExist.

    THE ownership check, as plans.get_owned_plan() is for plans. Somebody
    else's team and a team that does not exist are the same error, so a caller
    cannot probe which ids are taken. A non-numeric id is the same error too.
    """
    try:
        return PvpTeam.objects.get(id=int(team_id), user=user)
    except (TypeError, ValueError) as exc:
        raise PvpTeam.DoesNotExist from exc


def owned_teams(user):
    """Every team `user` holds, with members, cards, parents and any gallery
    post copied from it, in four prefetches."""
    return (
        PvpTeam.objects.filter(user=user)
        .prefetch_related("members__cards", "members__parents", "gallery_posts")
    )


def resolve_event(kind, event_id):
    """{fk_name: event} for a team's event, or TeamRefused when there is no
    such event. `kind` is "cm" or "loh"."""
    if kind not in EVENT_FOR_KIND:
        raise TeamRefused("Pick a Champions Meeting or League of Heroes event.")
    model, field = EVENT_FOR_KIND[kind]
    try:
        return {field: model.objects.get(id=int(event_id))}
    except (TypeError, ValueError, model.DoesNotExist) as exc:
        raise TeamRefused("That event isn't on the site any more.") from exc


def create_team(user, *, kind, event_id, name="", members=(), notes=(), note_pass=None):  # pylint: disable=too-many-arguments
    """A new team for one event. Raises TeamRefused at the per-event cap, and
    any of REFUSALS when `members` break a rule.

    The cap is checked HERE and only here, on creation, as a plan's is: a save
    to a team that already exists is never refused for it. `note_pass` is the
    pass of the team this one is a duplicate of (note_limits.py).
    """
    event = resolve_event(kind, event_id)
    _check_notes(user, notes, note_limits.held_lengths(user.pk, [], note_pass))
    with transaction.atomic():
        # Locks the account row for the count-then-create, so two quick
        # "New team" clicks cannot both read 4 and both make a fifth.
        # PostgreSQL honours it; SQLite serialises writes anyway.
        CustomUser.objects.select_for_update().get(pk=user.pk)
        if PvpTeam.objects.filter(user=user, **event).count() >= PVP_TEAM_CAP_PER_EVENT:
            raise TeamRefused(
                f"You can keep up to {PVP_TEAM_CAP_PER_EVENT} teams for one event."
            )
        team = PvpTeam.objects.create(user=user, name=name, notes=list(notes), **event)
        _write_members(team, members)
    return team


def _check_notes(user, notes, held):
    """Raise TeamRefused for a note longer than `user` may write, unless the
    team already `held` one as long (note_limits.py)."""
    limit = note_limits.team_notes_over(user, notes, held)
    if limit is not None:
        raise TeamRefused(f"Keep notes to {limit:,} characters.")


def lock_account(user_id):
    """Hold the player's account row until the transaction ends, so their team
    and ticket writes run one after the other.

    A save here deletes every member (or runner) and creates them again. Two at
    once (a browser sent the same team save twice, 2026-12-29) each delete what
    they can see and then both create spot 1, which the unique constraint
    refuses: a 500. The ACCOUNT row and not the team's or the ticket's, because
    each writes the other's rows too (sync_followers; pvp_runs._follow_or_unlink):
    with one lock of its own each, a team save and a ticket save could wait on
    each other for ever. create_team takes the same row.

    Must run inside transaction.atomic(), before the first read the write
    depends on. SQLite has no row locks, but it serialises writes anyway.
    """
    CustomUser.objects.select_for_update().get(pk=user_id)


def lock_team(team):
    """lock_account for a write to `team`, which was read before the wait: its
    notes are read again, so a save that leaves them out can't put old ones
    back. Raises PvpTeam.DoesNotExist when the write it waited on deleted the
    team; the view answers that as the 404 it would have been a moment later."""
    lock_account(team.user_id)
    team.refresh_from_db(fields=["notes"])


def delete_team(team):
    """Delete `team`, its members with it, once no other write is under way."""
    with transaction.atomic():
        lock_team(team)
        team.delete()


def replace_team(team, *, members, notes=None, note_pass=None):
    """Replace `team`'s members and cards, and its notes when given.

    Delete-all-then-create in one transaction, with no nested ids on the wire:
    the client sends the whole team as it should be, and nothing about which
    row was which can collide (the lesson of the step-up picks). A refused
    write leaves the team exactly as it was.

    `notes=None` leaves the notes alone, so a client that only edits cards
    cannot wipe them by leaving the key out. A member's PARENTS work the same
    way: one sent without the key keeps the parents that uma has on this team
    (_kept_parents), since a tab opened before the field autosaves whole teams
    and knows nothing about them. `[]` clears them.
    """
    if notes is not None:
        _check_notes(team.user, notes, note_limits.held_lengths(team.user_id, team.notes, note_pass))
    with transaction.atomic():
        lock_team(team)
        kept = _kept_parents(team, members)  # before the delete takes them
        team.members.all().delete()  # CASCADE takes the cards and the parents
        _write_members(team, members, kept)
        if notes is not None:
            team.notes = list(notes)
        # Saved even with no column changed, so updated_at says "edited now".
        team.save(update_fields=["notes", "updated_at"])
        # The tickets that follow it take the new lineup, in the same
        # transaction, so a phone and a desktop never see them disagree.
        team.tickets_followed = sync_followers(team)
    return team


def _kept_parents(team, members):
    """{uma id: [PvpTeamParent]} the team holds for the members sent without a
    `parents` key. By uma, not by place: a team holds none twice but a stand-in,
    who has no parents, and an old tab may have moved her. No query when every member names its parents.
    """
    silent = {member["uma"] for member in members if "parents" not in member}
    if not silent:
        return {}
    held = team.members.filter(uma_id__in=silent).prefetch_related("parents")
    return {member.uma_id: list(member.parents.all()) for member in held}


def unraced_runs():
    """Runs with nothing raced, skipped, placed or grouped, and no missed
    Finals: a lineup at most. Only these follow a team (models/pvp_run.py, "A
    RUN IS A FACT ONCE IT IS RACED"). The league and the Round 2 group don't
    count as logged: the player says both on Day 1, days before the Finals the
    row is for. pvp_runs._write_slot holds the same rule."""
    return PvpRun.objects.filter(
        races__isnull=True, skipped=False, placement__isnull=True, finals_group="", missed_finals=False
    )


def sync_followers(team, exclude_run=None):
    """Give every unraced ticket that follows `team` the team's lineup (uma,
    style, debuffer flag and veteran per spot; no deck). Returns how many it rewrote, for the
    client's toast. A raced follower keeps the lineup it ran with.

    Only a ticket whose lineup differs is touched, so the count is what
    changed: the team autosaves on every edit, a card swap included, and the
    client toasts a non-zero count. Delete-then-create on the runners, like
    write_run: the lineup is the team's, whole. A spot the team has emptied
    empties on the tickets too.
    """
    members = list(team.members.all())
    wanted = sorted(_lineup_entry(m) for m in members)
    followers = (
        unraced_runs().filter(team=team).exclude(id=getattr(exclude_run, "id", None))
        .distinct().prefetch_related("runners")
    )
    ids = [
        run.id for run in followers
        if sorted(_lineup_entry(r) for r in run.runners.all()) != wanted
    ]
    if not ids:
        return 0
    PvpRunRunner.objects.filter(run_id__in=ids).delete()
    PvpRunRunner.objects.bulk_create(
        PvpRunRunner(
            run_id=run_id, position=member.position, uma_id=member.uma_id,
            style=member.style, is_debuffer=member.is_debuffer, trained_uma_id=member.trained_uma_id,
        )
        for run_id in ids
        for member in members
    )
    PvpRun.objects.filter(id__in=ids).update(updated_at=timezone.now())
    return len(ids)


def _lineup_entry(row):
    """A team member or a ticket's runner as a lineup entry: (position, uma,
    style, is_debuffer, veteran). The veteran is LAST, so `entry[:-1]` is
    "everything but the veteran" (pvp_runs._follow_or_unlink). Her planned
    parents are NOT part of it: they are how she will be trained, and a ticket
    that followed them would be rewritten, with a toast, on every parent edit."""
    return (row.position, row.uma_id, row.style, row.is_debuffer, row.trained_uma_id)


def team_lineup(team):
    """The team's lineup as sorted (position, uma, style, is_debuffer, veteran)
    tuples, the shape write_run compares a ticket's runners against."""
    return sorted(_lineup_entry(member) for member in team.members.all())


def check_lineup(uma_ids, *, placeholders=False):
    """{id: Uma} for a lineup's umas, or TeamRefused for one the game refuses:
    an uma not on the site, the same uma twice, a casual outfit or an NPC, or
    two outfits of one character.

    Shared with pvp_runs.py, so a logged ticket's lineup obeys the same rules
    as the team it was copied from. Those two pass `placeholders=True`: a
    stand-in (Uma.is_placeholder) is no one uma, so she may fill any number of
    spots. Team Trials, which scores and trains its umas, refuses her.
    """
    umas = Uma.objects.in_bulk(uma_ids)
    if len(umas) != len(set(uma_ids)):
        raise TeamRefused("One of those umas isn't on the site any more.")
    if placeholders:
        uma_ids = [uma_id for uma_id in uma_ids if not umas[uma_id].is_placeholder]
    if len(set(uma_ids)) != len(uma_ids):
        raise TeamRefused("A team can't have the same uma twice.")
    # The pickers offer trainees only (Uma.trainees); this is the same rule for
    # a request that didn't come from them.
    if any(umas[uma_id].kind != UmaKind.TRAINEE for uma_id in uma_ids):
        raise TeamRefused("Casual outfits and NPCs can't race in a team.")
    characters = [umas[uma_id].character_id for uma_id in uma_ids]
    known = [character for character in characters if character is not None]
    if len(set(known)) != len(known):
        raise TeamRefused("A team can't have two outfits of the same uma.")
    return umas


# ── One deck ─────────────────────────────────────────────────────────────────
#
# THE deck rules, for every deck the site saves: a PvP team member's (via
# views/pvp_team.py _MemberInput.validate_cards) and, from Team Trials PR 5, a
# planned runner's (notes/team-trials-plan-2.md). Two functions, not one,
# because the two halves run at different moments of a team save and must keep
# doing so (moving either would change which sentence a broken save gets):
#
#   check_deck           what one deck can say about itself. Runs per member,
#                        inside the serializer, before any lineup rule.
#   check_cards_on_site  that every card still exists. ONE query for the whole
#                        request, however many decks it carries, after the
#                        lineup and veteran rules (_write_members).
#
# A caller with a single deck calls both, in that order. The cards are the
# plain wire rows, [{"slot": 1..PVP_DECK_SIZE, "support_card": id}, ...], with
# each row's own field bounds already checked by the caller's serializer
# (_CardInput: slot in range, id >= 1); these rules are about the deck as a
# whole. A deck may be empty, and may be partly filled.


def check_deck(cards):
    """Raise TeamRefused if one deck breaks a rule a deck in the game can't:

      * more than PVP_DECK_SIZE cards (five of the player's own plus the
        borrowed one, slot 6);
      * two cards in one slot;
      * the same card twice, the borrow slot included (the game refuses a
        borrowed copy of a card already in the deck). A placeholder ("your best
        SSR Speed card") is no one card, so it may stand in twice.

    Queries: none for a deck without a repeated id; one, only to ask whether
    the repeated ids are placeholders, when there is one. An id that is not on
    the site is NOT refused here, even twice (it matches no non-placeholder
    row): that is check_cards_on_site's sentence, asked once per request.
    """
    if len(cards) > PVP_DECK_SIZE:
        raise TeamRefused(f"A deck holds {PVP_DECK_SIZE} cards.")
    if len({card["slot"] for card in cards}) != len(cards):
        raise TeamRefused("Two cards are in the same slot.")
    ids = [card["support_card"] for card in cards]
    repeated = {card_id for card_id in ids if ids.count(card_id) > 1}
    if repeated and SupportCard.objects.filter(id__in=repeated, is_placeholder=False).exists():
        raise TeamRefused("A deck can't hold the same card twice.")


def check_cards_on_site(card_ids):
    """Raise TeamRefused unless every id in `card_ids` is a SupportCard.

    Pass every card of the request at once (a set or any iterable; repeats are
    fine): it is one count query whatever the number of decks, and none at all
    for no cards (Django answers an empty `__in` without asking the database).
    """
    card_ids = set(card_ids)
    if SupportCard.objects.filter(id__in=card_ids).count() != len(card_ids):
        raise TeamRefused("One of those support cards isn't on the site any more.")


def _write_members(team, members, kept_parents=None):
    """Create the member, card and parent rows for already-shaped `members`.
    `kept_parents` (_kept_parents) serves the members sent without a `parents` key.

    The serializer has checked each row on its own (positions, slots, styles,
    and each deck through check_deck). What only the whole team can say is
    checked here: the same uma twice, two outfits of one character, that a
    linked veteran is the owner's own and of the member's outfit
    (trained_umas.VeteranRefused), that every card in every deck is on the site
    (check_cards_on_site, one query for the team), and each uma's parents
    (parents.check_families). Kept parents passed those rules when they were
    saved, for this same uma, so they are written back unasked: an old tab
    could do nothing about a refusal.
    """
    umas = check_lineup([member["uma"] for member in members], placeholders=True)
    veterans = trained_umas.check_links(team.user, members)
    check_cards_on_site(card["support_card"] for member in members for card in member["cards"])
    parent_veterans = parent_rules.check_families(
        team.user, [(umas[member["uma"]], member["parents"]) for member in members if "parents" in member]
    )

    for member in members:
        row = PvpTeamMember.objects.create(
            team=team,
            position=member["position"],
            uma=umas[member["uma"]],
            style=member["style"],
            is_debuffer=member.get("is_debuffer", False),
            trained_uma=veterans.get(member.get("trained_uma")),
        )
        PvpTeamCard.objects.bulk_create(
            PvpTeamCard(member=row, slot=card["slot"], support_card_id=card["support_card"])
            for card in member["cards"]
        )
        PvpTeamParent.objects.bulk_create(_parent_rows(row, member, parent_veterans, kept_parents or {}))


def _parent_rows(row, member, veterans, kept):
    """The unsaved PvpTeamParent rows for one member: what she was sent with,
    or, sent without the key, copies of the ones she had."""
    if "parents" in member:
        return [
            PvpTeamParent(
                member=row,
                position=parent["position"],
                uma_id=parent["uma"],
                trained_uma=veterans.get(parent["trained_uma"]),
                sparks=parent["sparks"],
            )
            for parent in member["parents"]
        ]
    return [
        PvpTeamParent(
            member=row, position=old.position, uma_id=old.uma_id, trained_uma_id=old.trained_uma_id, sparks=old.sparks
        )
        for old in kept.get(member["uma"], [])
    ]


def set_focus(team, focused):
    """Pin `team` as its owner's drawer focus, or unpin it.

    Pinning clears any other pin FIRST, in the same transaction:
    one_focus_pvp_team_per_user is checked per statement, so setting before
    clearing would trip it (plans.set_active_plan, same idiom). Unpinning
    leaves the account with no pin, which is allowed: the drawer then shows
    the team for the running or next event.
    """
    with transaction.atomic():
        if focused:
            PvpTeam.objects.filter(user=team.user, is_focus=True).exclude(
                id=team.id
            ).update(is_focus=False)
        if team.is_focus != focused:
            team.is_focus = focused
            team.save(update_fields=["is_focus", "updated_at"])
    return team
