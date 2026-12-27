"""What a gallery post says about its umas' parents (notes/pvp-parents-plan.md),
when its player ticked "Show parents".

THE ALLOW-LIST. A posted parent is exactly

    {"position": n, "uma": id, "sparks": [ids]}

and nothing else, ever: which outfit she is and the sparks she passes on. Every
dict below is built key by key from those three; no row and no part of a game
file is copied and trimmed. So a post can't say whose she is, that she was
borrowed or read from a Partner ID, that she is one of the player's veterans,
or what she is called, scored or won. A parent from a file and a typed one come
out alike, sparks in one order.

ONLY THE DATABASE IS READ. The publish request says yes or no; it never names a
parent. Every posted parent comes from the player's own team as it is saved.

NOTHING HERE MAY MAKE A COPY OF THE TEAM FAIL. Somebody else saves the copy
through pvp_teams.py, whose rules (parents.check_families) refuse a bad family
whole. A game file can hold what those rules don't allow (an outfit the site
doesn't have, a spark it doesn't know), so each parent passes the same checks
here, and what fails is LEFT OUT, never refused: a parent takes her two with her.
"""

from calculatorapi import parents as parent_rules, trained_umas
from calculatorapi.models import TEAM_TRIALS_TYPED_SPARKS_MAX, Spark, SparkKind, Uma

# The game file's places for a lineage, and ours.
_FROM_FILE = {10: 1, 20: 2, 11: 11, 12: 12, 21: 21, 22: 22}

# {a grandparent's place: her parent's}.
_ABOVE = {place: parent for parent, places in parent_rules.GRANDPARENTS.items() for place in places}

# The coloured sparks come first, then the whites in the game's order: past the
# most a typed parent may carry, whites are what goes.
_COLOURED = (SparkKind.STAT, SparkKind.APTITUDE, SparkKind.UNIQUE)


def for_team(members):
    """{member's uma id: her posted parents} for a team's PvpTeamMember rows
    (`uma` loaded). An uma with nobody to show isn't in it. At most five queries,
    whatever the team holds.

    A veteran linked on the uma herself wins over the parents planned for her,
    as on My team: her real ones, from her file, or nobody if she was typed by
    hand. The planned ones are the player's private plan then, and stay it.
    """
    drafts = {member.uma_id: _draft(member) for member in members}
    # A file names outfits by the game's id; a planned parent by the site's.
    game_ids = {row["card_id"] for rows in drafts.values() for row in rows if "card_id" in row}
    by_game_id = dict(Uma.objects.filter(game_id__in=game_ids).values_list("game_id", "id")) if game_ids else {}
    families = {
        uma_id: [
            {"position": row["position"], "uma": row.get("uma") or by_game_id.get(row.get("card_id")),
             "sparks": row["sparks"]}
            for row in rows
        ]
        for uma_id, rows in drafts.items()
    }
    return _allowed({member.uma_id: member.uma for member in members}, families)


def for_copy(snapshot, umas):
    """{uma id: parents} of a stored snapshot, as somebody else's team can save
    them TODAY: the same checks again, since an outfit or a spark may have left
    the site since the post. `umas` is {id: Uma} for the snapshot's own umas."""
    return _allowed(umas, {
        member["uma"]: member["parents"] for member in snapshot if member.get("parents") and member["uma"] in umas
    })


def shown(member, umas):
    """A snapshot member's parents for the open post, less any whose outfit has
    left the site (`umas`: the ids still on it), and her own two with her. No query."""
    kept = {}
    for parent in member.get("parents", ()):
        above = _ABOVE.get(parent["position"])
        if parent["uma"] in umas and (above is None or above in kept):
            kept[parent["position"]] = _posted(parent["position"], parent["uma"], parent["sparks"])
    return list(kept.values())


def uma_ids(member):
    """The outfits a snapshot member's parents name."""
    return {parent["uma"] for parent in member.get("parents", ())}


def same_team(one, other):
    """Whether two snapshots are the same team to a reader who voted on it.

    Showing or hiding the parents is not a change to the team, as showing a
    Finals win isn't: the post doesn't read "Edited" for it, and its comments
    stay on this version. OTHER parents are a change, when both show them.
    """
    if _without_parents(one) != _without_parents(other):
        return False
    return one == other or not (_shows_parents(one) and _shows_parents(other))


def _without_parents(snapshot):
    return [{key: value for key, value in member.items() if key != "parents"} for member in snapshot]


def _shows_parents(snapshot):
    return any(member.get("parents") for member in snapshot)


def _posted(position, uma_id, sparks):
    """The allow-list. The one place a posted parent is made."""
    return {"position": position, "uma": uma_id, "sparks": list(sparks)}


def _draft(member):
    """A member's family as it is saved, unchecked: [{position, uma or card_id,
    sparks}], her parents by the site's outfit id or by a file's."""
    if member.trained_uma is not None:
        return _lineage(member.trained_uma)
    rows, from_files = [], {}
    for parent in member.parents.all():
        veteran = parent.trained_uma
        game = _game_data(veteran)
        rows.append({
            "position": parent.position,
            "uma": parent.uma_id,
            # A linked veteran has no typed sparks: hers are in her file, or nowhere.
            "sparks": parent.sparks if veteran is None else _factors(
                game, trained_umas.spark_upgrades(game).get(trained_umas.HERSELF)
            ),
        })
        if game and parent.position in parent_rules.GRANDPARENTS:
            hers = {row["position"]: row for row in _lineage(veteran)}
            from_files[parent.position] = [
                {**hers[theirs], "position": place}
                for theirs, place in zip((1, 2), parent_rules.GRANDPARENTS[parent.position])
                if theirs in hers
            ]
    # A veteran from the game brings her own two: a row under her can't be saved.
    return [row for row in rows if _ABOVE.get(row["position"]) not in from_files] + [
        row for hers in from_files.values() for row in hers
    ]


def _game_data(veteran):
    """Her raw game object, or None for no veteran and for one typed by hand."""
    if veteran is None or not veteran.from_game or not isinstance(veteran.game_data, dict):
        return None
    return veteran.game_data


def _lineage(veteran):
    """The parents and grandparents in a veteran's file. The file came from the
    player, so its shape isn't trusted (trained_umas.spark_ids), and only two
    things in a row are read: the outfit and the sparks."""
    game = _game_data(veteran)
    lineage = game.get("succession_chara_array") if game else None
    upgrades = trained_umas.spark_upgrades(game)
    found = {}
    for row in lineage if isinstance(lineage, list) else []:
        if not isinstance(row, dict):
            continue
        place, card_id = row.get("position_id"), row.get("card_id")
        if _whole(place) and _whole(card_id) and place in _FROM_FILE:
            position = _FROM_FILE[place]
            found.setdefault(position, {
                "position": position, "card_id": card_id, "sparks": _factors(row, upgrades.get(place)),
            })
    return list(found.values())


def _factors(row, upgrades):
    """The sparks in one row of her file as they are now, without any id the
    database couldn't hold."""
    return [spark_id for spark_id in trained_umas.sparks_of(row, upgrades) if _whole(spark_id)]


def _whole(value):
    """A whole number a database id could be. True is an int in Python, and a
    number past the column's range is an error on PostgreSQL."""
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < 2**31


def _allowed(trainees, families):
    """{trainee's uma id: her parents} with whatever a team save would refuse
    left out (parents.py's own checks). `trainees` is {id: Uma}, `families`
    {id: [{position, uma, sparks}]}. Two queries, none for nobody."""
    rows = [row for family in families.values() for row in family]
    if not rows:
        return {}
    umas = Uma.objects.in_bulk({row["uma"] for row in rows if row["uma"]})
    sparks = Spark.objects.in_bulk({spark for row in rows for spark in row["sparks"]})
    allowed = {}
    for trainee_id, family in families.items():
        kept = {}
        # Parents before grandparents: 1, 2, 11, 12, 21, 22.
        for row in sorted(family, key=lambda row: row["position"]):
            uma, above = umas.get(row["uma"]), _ABOVE.get(row["position"])
            head = trainees[trainee_id] if above is None else kept.get(above)
            sibling = next((kept[place] for place in _siblings(row["position"]) if place in kept), None)
            if uma is None or head is None or not parent_rules.may_be_parent_of(head, uma, beside=sibling):
                continue
            kept[row["position"]] = uma
            allowed.setdefault(trainee_id, []).append(
                _posted(row["position"], uma.id, _allowed_sparks(uma, row["sparks"], sparks))
            )
    return allowed


def _siblings(position):
    """The other place of the same pair."""
    pair = parent_rules.GRANDPARENTS.get(_ABOVE.get(position), tuple(parent_rules.GRANDPARENTS))
    return [place for place in pair if place != position]


def _allowed_sparks(uma, ids, sparks):
    """The ids a save would take for this outfit, coloured ones first and each
    group in the game's order, so the order never tells a file from typing."""
    known = sorted(
        (sparks[spark_id] for spark_id in set(ids) if spark_id in sparks),
        key=lambda spark: (_COLOURED.index(spark.kind) if spark.kind in _COLOURED else len(_COLOURED), spark.id),
    )
    kept = []
    for spark in known:
        if parent_rules.sparks_refusal(uma, [*kept, spark]) is None:
            kept.append(spark)
    return [spark.id for spark in kept[:TEAM_TRIALS_TYPED_SPARKS_MAX]]
