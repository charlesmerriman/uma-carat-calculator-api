"""The game's rules about parents, for every place a player plans them: a Team
Trials planned runner (team_trials_plans.py) and an uma on a PvP team
(pvp_teams.py; notes/pvp-parents-plan.md).

A PARENT is one of three things: the player's own veteran (a link, whose sparks
are in her game file), an outfit with the sparks the player typed, or a bare
outfit. As the views validated her she is a plain row:

    {"position": n, "uma": id, "trained_uma": id or None, "sparks": [ids]}

POSITIONS. 1 and 2 are the two parents. A PvP team's uma may have grandparents
too: 11 and 12 are parent 1's own two, 21 and 22 parent 2's. Team Trials takes
1 and 2 only (its serializer says so), and the rules below are the same for both.

ONE LEVEL DOWN THE RULES REPEAT. A parent is never her own parent, and her two
parents are never one character. Nothing else is refused, since the game allows
it: a grandparent may be the trainee's own character, or the same uma as the
other parent, the same veteran included.
"""

from calculatorapi import trained_umas
from calculatorapi.models import Spark, SparkKind, Uma, UmaKind

# {a parent's place: her own two parents' places}.
GRANDPARENTS = {1: (11, 12), 2: (21, 22)}

# Kinds an uma carries at most one of (a blue, a pink, a green). Every other
# kind is white, and she can carry several.
_ONE_EACH = {
    SparkKind.STAT: "A parent has one blue spark.",
    SparkKind.APTITUDE: "A parent has one pink spark.",
    SparkKind.UNIQUE: "A parent has one green spark.",
}


class ParentRefused(Exception):
    """A parent the rules refuse. The message is shown to the player as is, so
    it is written as copy (.claude/rules/copy.md)."""


def check_families(user, families):
    """{id: TrainedUma} for every veteran the parents link, or a refusal
    (ParentRefused, trained_umas.VeteranRefused).

    `families` is [(uma, parents)]: each uma being trained (a Uma row) and her
    parents as the views validated them (positions in range, each once). A Team
    Trials plan passes one, a PvP team up to three. Three queries at most
    whatever the number: the outfits, the typed sparks, the veterans.

      * one veteran is never both parents;
      * each is an outfit on the site that can be trained (a trainee: no casual
        outfit, no NPC);
      * a stand-in (Uma.is_placeholder) has no parents: she is nobody's outfit,
        and a team may hold her twice, which everything keyed by uma relies on;
      * a grandparent stands under a parent;
      * no uma is her own parent, and no two parents are one character
        (_check_pair, for the uma and again for each of her parents);
      * typed sparks follow sparks_refusal, and a veteran takes none: hers come
        from her game file;
      * a linked veteran is the player's own and of that outfit
        (trained_umas.check_links);
      * nobody stands under a veteran from the game: her file names her parents.
    """
    rows = [parent for _, parents in families for parent in parents]
    if not rows:
        return {}
    if any(uma.is_placeholder and parents for uma, parents in families):
        raise ParentRefused("A placeholder uma has no parents.")
    for _, parents in families:
        linked = [
            parent["trained_uma"] for parent in parents
            if parent["position"] in GRANDPARENTS and parent.get("trained_uma")
        ]
        if len(set(linked)) != len(linked):
            raise ParentRefused("A veteran can only be one of the two parents.")

    wanted = {parent["uma"] for parent in rows}
    umas = Uma.objects.in_bulk(wanted)
    if len(umas) != len(wanted):
        raise ParentRefused("One of those umas isn't on the site any more.")
    if not all(can_be_parent(uma) for uma in umas.values()):
        raise ParentRefused("Casual outfits and NPCs can't be parents.")

    for uma, parents in families:
        by_position = {parent["position"]: umas[parent["uma"]] for parent in parents}
        _check_pair(uma, [by_position[position] for position in GRANDPARENTS if position in by_position])
        for position, places in GRANDPARENTS.items():
            hers = [by_position[place] for place in places if place in by_position]
            if hers and position not in by_position:
                raise ParentRefused("Pick the parent before her own parents.")
            if hers:
                _check_pair(by_position[position], hers)

    _check_typed_sparks(rows, umas)
    veterans = trained_umas.check_links(user, rows)
    for _, parents in families:
        _check_nobody_under_a_game_veteran(parents, veterans)
    return veterans


def can_be_parent(uma):
    """Whether an outfit can be trained, so can pass sparks on."""
    return uma.kind == UmaKind.TRAINEE


def same_character(one, other):
    """The game's test, in any outfit (Uma.character_id). An uma with no game
    id is matched by herself alone, the way pvp_teams.check_lineup reads it."""
    return one.id == other.id or (one.character_id is not None and one.character_id == other.character_id)


def may_be_parent_of(uma, parent, *, beside=None):
    """Whether a save would take `parent` as one of `uma`'s two, next to the
    other one (`beside`, or None): _check_pair's rules and can_be_parent, as a
    yes or no, for a caller that leaves a bad parent out (gallery_parents.py)."""
    try:
        _check_pair(uma, [parent] if beside is None else [beside, parent])
    except ParentRefused:
        return False
    return can_be_parent(parent)


def _check_pair(uma, parents):
    """`parents` (at most two Uma rows) as the parents of `uma`."""
    if any(same_character(uma, parent) for parent in parents):
        raise ParentRefused("An uma can't be her own parent.")
    if len(parents) == 2 and same_character(*parents):
        raise ParentRefused("The two parents can't be the same uma.")


def _check_nobody_under_a_game_veteran(parents, veterans):
    placed = {parent["position"] for parent in parents}
    for parent in parents:
        veteran = veterans.get(parent.get("trained_uma"))
        if veteran is None or not veteran.from_game:
            continue
        if placed.intersection(GRANDPARENTS.get(parent["position"], ())):
            raise ParentRefused("A veteran's parents come from your game file.")


def _check_typed_sparks(rows, umas):
    """Every parent's typed sparks (`sparks`, the game's factor ids). One query
    for all of them, none when no parent sends any."""
    typed = [parent for parent in rows if parent.get("sparks")]
    if not typed:
        return
    if any(parent.get("trained_uma") for parent in typed):
        raise ParentRefused("A veteran's sparks come from your game file.")
    sparks = Spark.objects.in_bulk({spark for parent in typed for spark in parent["sparks"]})
    for parent in typed:
        if any(spark not in sparks for spark in parent["sparks"]):
            raise ParentRefused("One of those sparks isn't in the game.")
        message = sparks_refusal(umas[parent["uma"]], [sparks[spark] for spark in parent["sparks"]])
        if message:
            raise ParentRefused(message)


def sparks_refusal(uma, sparks):
    """Why `sparks` (Spark rows) can't be one uma's as the game hands them out,
    or None:

      * each spark once, at one star level (Speed 2 and Speed 3 on one uma is a
        typing slip). The id carries its stars, so "1 to 3 stars" holds by
        being a spark the game has;
      * at most one blue, one pink and one green. The owner's 1,788 umas
        (2026-12-17) carried exactly one blue and one pink each, and a green
        on all but 35; typing fewer is fine;
      * a green spark is her own unique skill's: the game numbers it from her
        outfit's game id (Special Week's 100101 gives 10010101..03). An outfit
        with no game id can't be checked, so it takes none.
    """
    if len({(spark.kind, spark.name) for spark in sparks}) != len(sparks):
        return "A parent has each spark once."
    for kind, message in _ONE_EACH.items():
        if sum(spark.kind == kind for spark in sparks) > 1:
            return message
    if any(
        spark.kind == SparkKind.UNIQUE and (uma.game_id is None or spark.id // 100 != uma.game_id)
        for spark in sparks
    ):
        return "A green spark is her own unique skill."
    return None
