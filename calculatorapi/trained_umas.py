"""The operations on a player's veterans. Every /trained-umas view goes through these,
and so do the team and run saves that link one.

The pvp_teams.py split: ownership and the write rules live here, so the
Collection page, the import and the links from My team and CM Runs share one
set of checks. What a veteran is: models/trained_uma.py. The wire shape and
input validation: views/trained_uma.py.
"""

from datetime import datetime, timezone as dt_timezone

from django.db import transaction
from django.db.models import BooleanField, Case, IntegerField, Value, When
from django.db.models.fields.json import KeyTransform
from django.utils import timezone

from calculatorapi import benefits, game_account
from calculatorapi.models import (
    APTITUDE_KEYS,
    STAT_FIELDS,
    TRAINED_UMA_MEMO_MAX_LENGTH,
    CustomUser,
    PvpRunRunner,
    Skill,
    Spark,
    TrainedUma,
    TrainedUmaSkill,
    TrainedUmaSource,
    Uma,
)


class VeteranRefused(Exception):
    """A write the rules refuse. The message is shown to the player as is
    (.claude/rules/copy.md)."""


def _held_by(user):
    """THE ACCESS RULE, in one place: the veterans `user` may read or change
    are the ones `user` holds, and nobody else's.

    Every lookup of somebody's veterans in this module starts from this
    queryset (the list, one veteran, a batch, a team's or run's link, the
    import's own), so the rule cannot be right on one route and wrong on
    another. A new one builds on it too, in place of another `filter(user=...)`.
    """
    return TrainedUma.objects.filter(user=user)


# The lock a player puts on a veteran in the game (`is_locked` in umadump's
# export, 0 or 1), read by the database out of `game_data`. In SQL so the list keeps deferring the 7 KB object: in
# Python, reading it would load every row's game_data one query at a time.
# Strictly true or false, whatever the JSON holds: a hand entry (no
# game_data) and a key the file lacks are both false. The Team Trials parent
# picker filters on it (notes/team-trials-plan-3.md, item 6). A real column
# is the upgrade if a feature ever needs to query or index it.
_GAME_LOCKED = Case(
    When(game_data__is_locked=1, then=Value(True)),
    default=Value(False),
    output_field=BooleanField(),
)

# The lock IS the game's favorite (confirmed against in-game favorites,
# 2026-12-20), and a favorite wears one of the game's fifteen icons, chosen
# by the player: `icon_type` 0 to 14 in the export picks asset 01 to 15
# (asset 00, a grey carrot, is how the game draws a veteran that is no
# favorite, so it is never sent). Sent as the ASSET number, 1 to 15, so the
# page names the file directly (frontend public/team-trials/favorite/).
#
# Fifteen exact matches, not arithmetic on the JSON value: game_data is the
# player's file, so `icon_type` may be anything, and a cast of a non-number
# would be an error on PostgreSQL (SQLite would let it through, so no test
# would see it). An unlocked veteran, a number out of range, a string, a
# missing key and a hand entry (no game_data) all read as null.
FAVORITE_ICON_COUNT = 15
_GAME_FAVORITE_ICON = Case(
    *(
        When(game_data__is_locked=1, game_data__icon_type=icon_type, then=Value(icon_type + 1))
        for icon_type in range(FAVORITE_ICON_COUNT)
    ),
    default=Value(None),
    output_field=IntegerField(),
)


def _with_game_marks(veterans):
    """`veterans` with what the list says about a veteran out of game_data, read
    in SQL: `game_locked`, `game_favorite_icon` and `game_spark_upgrades` (the
    raw list, a few short rows or none; see spark_upgrades). Every read that
    views/trained_uma.serialize_veteran serves goes through this."""
    return veterans.annotate(
        game_locked=_GAME_LOCKED,
        game_favorite_icon=_GAME_FAVORITE_ICON,
        game_spark_upgrades=KeyTransform("factor_extend_array", "game_data"),
    )


def owned(user):
    """Every veteran `user` holds, newest first, with skills in one prefetch.
    `game_data` is deferred: about 7 KB each, and only one veteran's page reads it.
    The game's lock and favorite icon are read in SQL (_with_game_marks)."""
    return _with_game_marks(_held_by(user).defer("game_data")).prefetch_related("skills")


def owned_in_full(user, veteran_ids):
    """`user`'s veterans among `veteran_ids`, newest first, each WHOLE: her
    `game_data` loaded (not deferred, or reading it would cost a query a row)
    and her skills in one prefetch. Two queries however many ids.

    An id that is somebody else's, or that does not exist, is simply not in
    the result. The two look the same from outside, as in get_owned().
    GET /trained-umas/<id> and GET /trained-umas/details both read through
    this, so one veteran and a batch are served by the same rows.
    """
    return _with_game_marks(_held_by(user).filter(id__in=veteran_ids)).prefetch_related("skills")


def strip_other_players(game_data):
    """(cleaned copy, is_borrowed) of one veteran's raw game object.

    Keeps everything the game gave, the player's own account id and memo
    included (owner, 2026-10-26), but removes OTHER players' account ids at
    any depth: a key ending in `viewer_id` whose value is another account
    (the borrowed veteran's owner, a borrowed parent's owner). Any trainer
    name goes too; the veteran file carries none today, but a name is never
    stored. The browser strips the same before upload; this is the server's
    own guarantee, whatever the client sent.
    """
    own = game_data.get("viewer_id")

    def clean(value):
        if isinstance(value, dict):
            return {
                key: clean(item)
                for key, item in value.items()
                if "trainer_name" not in key
                and not (key.endswith("viewer_id") and item not in (0, None, own))
            }
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value

    owner = game_data.get("owner_viewer_id")
    borrowed = game_data.get("use_type") == 1 or owner not in (0, None, own)
    return clean(game_data), borrowed


# On a looked-up veteran, what her owner put on her: their words, their lock and
# favorite icon. Kept, they would read as the player's own.
_OWNER_MARKS = ("memo", "is_locked", "icon_type")


def strip_owner(game_data):
    """A copy of a LOOKED-UP veteran's raw game object with nobody left in it.

    Not strip_other_players: that one takes the object's own `viewer_id` for the
    player's and keeps it, and here it is her owner's, who may be a stranger. So
    no account counts as "own": every key ending in `viewer_id` goes whatever it
    holds, at any depth, with every trainer name (the lookup's answer calls it
    `owner_name`, inside `practice_partner_owner_info`) and _OWNER_MARKS.
    """
    def clean(value):
        if isinstance(value, dict):
            return {
                key: clean(item)
                for key, item in value.items()
                if not key.endswith(("viewer_id", "owner_info"))
                and "trainer_name" not in key and "owner_name" not in key
            }
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value

    return {key: item for key, item in clean(game_data).items() if key not in _OWNER_MARKS}


# Where `factor_extend_array` puts the veteran herself. Her lineage goes by its
# own `position_id` (10 and 20 her parents, 11, 12, 21 and 22 theirs).
HERSELF = 1
HER_PARENTS = (10, 20)

# The parts of a veteran's game object that say who holds which spark: hers, her
# lineage's, and what the Agnes Tachyon event raised.
_SPARK_KEYS = ("factor_info_array", "succession_chara_array", "factor_extend_array")


def _whole(value):
    """A whole number. True is an int in Python."""
    return isinstance(value, int) and not isinstance(value, bool)


def spark_upgrades(game_data):
    """{position: {the spark she was trained with: the spark it is now}}. No query.

    The Agnes Tachyon event raises a spark's stars. The game leaves the old id in
    `factor_info_array` and writes the change beside it, on the veteran's own
    object, for her (HERSELF) and for the parents she was trained from:

        "factor_extend_array": [
          {"position_id": 1, "base_factor_id": 1201, "factor_id": 1203, "register_time": "2026-12-21 08:28:33"},
          {"position_id": 1, "base_factor_id": 1201, "factor_id": 1202, "register_time": "2026-12-20 23:39:04"}]

    A spark raised twice is there twice, always from the first id and in no
    promised order, so the LATEST wins: 1201 above is 1203 now.

    A parent's upgrade counts only for a veteran trained after it, and the game
    has settled that already: one trained before it has no row for that parent
    (checked in a player's file, 2026-12-27: 10 before with none, 15 after with
    one). So each veteran is read by her OWN list, never by her parent's.
    """
    rows = game_data.get("factor_extend_array") if isinstance(game_data, dict) else None
    latest = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        place, base, spark = row.get("position_id"), row.get("base_factor_id"), row.get("factor_id")
        if not (_whole(place) and _whole(base) and _whole(spark)):
            continue
        # Text the game writes as year to second, so it sorts as time does.
        when = (str(row.get("register_time") or ""), spark)
        if when > latest.get((place, base), ("", 0)):
            latest[(place, base)] = when
    upgrades = {}
    for (place, base), (_time, spark) in latest.items():
        upgrades.setdefault(place, {})[base] = spark
    return upgrades


def sparks_of(row, upgrades=None):
    """The spark ids in one row of a veteran's game object (hers, or one of her
    lineage's), in the game's order, each as it is NOW: `upgrades` is that row's
    share of spark_upgrades(). THE ONE READER of `factor_info_array`."""
    factors = row.get("factor_info_array") if isinstance(row, dict) else None
    ids = [
        factor.get("factor_id")
        for factor in (factors if isinstance(factors, list) else [])
        if isinstance(factor, dict)
    ]
    return [(upgrades or {}).get(spark_id, spark_id) for spark_id in ids if _whole(spark_id)]


def spark_ids(game_data):
    """The id of every spark in a veteran's raw game object, as a set: hers
    (`factor_info_array`) and each parent's and grandparent's
    (`succession_chara_array[].factor_info_array`), before and after any
    upgrade. Both, because a page loaded before the site knew of upgrades still
    looks up the old id. No query.

    `game_data` came from the player's file, so nothing about its shape is
    trusted: anything that isn't a list of objects with a whole `factor_id`
    is passed over.
    """
    if not isinstance(game_data, dict):
        return set()
    lineage = game_data.get("succession_chara_array")
    ids = set(sparks_of(game_data))
    for relative in lineage if isinstance(lineage, list) else []:
        ids.update(sparks_of(relative))
    for raised in spark_upgrades(game_data).values():
        ids.update(raised.values())
    return ids


def name_sparks(ids):
    """{id: {name, kind, stars}} for these spark ids. ONE query, none when
    there are no ids. An id the Spark table doesn't know is left out."""
    # The ids came from players' files: one past the column's range would be a
    # database error, not a spark nobody knows.
    ids = {spark_id for spark_id in ids if 0 < spark_id < 2**31}
    if not ids:
        return {}
    return {
        spark.id: {"name": spark.name, "kind": spark.kind, "stars": spark.stars}
        for spark in Spark.objects.filter(id__in=ids)
    }


def spark_names(game_data, named=None):
    """{"<factor_id>": {name, kind, stars}} for every spark in a veteran's
    raw game object (spark_ids). An id the Spark table doesn't know is left
    out, and the page doesn't draw it.

    One query on its own. A read of MANY veterans names all of their sparks
    once (name_sparks over the union of their ids) and passes the answer in as
    `named`, so this picks out one veteran's share and asks the database
    nothing: without that, every veteran in a batch would cost a query.
    """
    ids = spark_ids(game_data)
    if named is None:
        named = name_sparks(ids)
    # Sorted so the answer reads the same whichever path named the sparks.
    return {str(spark_id): named[spark_id] for spark_id in sorted(ids) if spark_id in named}


def _parent_rows(game):
    """Her two parents' rows out of `succession_chara_array`, in HER_PARENTS'
    order, None for one the file doesn't have."""
    lineage = game.get("succession_chara_array")
    found = {}
    for row in lineage if isinstance(lineage, list) else []:
        if isinstance(row, dict) and _whole(row.get("position_id")):
            found.setdefault(row["position_id"], row)
    return [found.get(place) for place in HER_PARENTS]


def sparks_held(user):
    """Who holds which spark, for every veteran of `user`'s at once: what a filter
    on sparks needs (notes/veteran-pickers-plan.md).

        {"sparks": {"1103": {"name": "Dirt", "kind": "aptitude", "stars": 3}},
         "veterans": {"7": [[1103], [1103], []]}}

    Each veteran is three lists of ids: hers, then the parent's at position 10,
    then the one's at 20 (HER_PARENTS), each spark as it is NOW (sparks_of). Her
    grandparents are left out: nothing of theirs reaches whoever she is a parent of.
    A veteran with no game object isn't in it, which is how the page tells "not
    known" from "none". An id the Spark table doesn't know is in neither part.

    Two queries however many veterans. Only _SPARK_KEYS leave the database, never
    the whole 7 KB object, and the rows stream: parsed they are several times
    their size, and only the ids are kept.
    """
    rows = (
        _held_by(user)
        .filter(game_data__isnull=False)
        # The answer is keyed by id, so the model's own ordering would be a sort for nothing.
        .order_by()
        .values_list("id", *(KeyTransform(key, "game_data") for key in _SPARK_KEYS))
    )
    held = {}
    for veteran_id, *parts in rows.iterator(chunk_size=500):
        game = dict(zip(_SPARK_KEYS, parts))
        upgrades = spark_upgrades(game)
        held[veteran_id] = [
            sparks_of(row, upgrades.get(place))
            for place, row in zip((HERSELF, *HER_PARENTS), (game, *_parent_rows(game)))
        ]
    named = name_sparks({spark_id for lists in held.values() for ids in lists for spark_id in ids})
    return {
        "sparks": {str(spark_id): named[spark_id] for spark_id in sorted(named)},
        "veterans": {
            str(veteran_id): [[spark_id for spark_id in ids if spark_id in named] for ids in lists]
            for veteran_id, lists in held.items()
        },
    }


def get_owned(user, veteran_id):
    """The veteran with this id IF it is `user`'s, else TrainedUma.DoesNotExist.
    Somebody else's and one that does not exist are the same error."""
    try:
        return _held_by(user).get(id=int(veteran_id))
    except (TypeError, ValueError) as exc:
        raise TrainedUma.DoesNotExist from exc


def check_links(user, rows):
    """{id: TrainedUma} for the veterans `rows` link, or VeteranRefused.

    `rows` are team members or run runners as the views validated them, each
    {"uma": id, "trained_uma": id or None}. A link must be the player's own
    veteran (somebody else's id reads as gone, the same as a deleted one) and
    of the row's own outfit: a veteran is one outfit, so an Oguri Cap
    (Christmas) veteran cannot stand in for the original.
    """
    wanted = {row["trained_uma"] for row in rows if row.get("trained_uma")}
    if not wanted:
        return {}
    found = {veteran.id: veteran for veteran in _held_by(user).filter(id__in=wanted)}
    if len(found) != len(wanted):
        raise VeteranRefused("That veteran isn't in your collection any more.")
    for row in rows:
        veteran = found.get(row.get("trained_uma"))
        if veteran is not None and veteran.uma_id != row["uma"]:
            raise VeteranRefused("A veteran can only run as her own outfit.")
    return found


def _check_catalogue(umas, skill_ids):
    """VeteranRefused for an uma or a skill the site does not have."""
    if Uma.objects.filter(id__in=set(umas)).count() != len(set(umas)):
        raise VeteranRefused("One of those umas isn't on the site any more.")
    if Skill.objects.filter(id__in=set(skill_ids)).count() != len(set(skill_ids)):
        raise VeteranRefused("One of those skills isn't on the site any more.")


def _apply(veteran, data):
    """The validated stats, aptitudes and (by hand) rank score onto the row (not saved)."""
    if "rank_score" in data:
        veteran.rank_score = data["rank_score"]
    for stat in STAT_FIELDS:
        if stat in data:
            setattr(veteran, stat, data[stat])
    if "apt" in data:
        for key in APTITUDE_KEYS:
            setattr(veteran, f"apt_{key}", data["apt"].get(key))


def _skill_rows(veteran, skills):
    return [TrainedUmaSkill(trained_uma=veteran, skill_id=entry["skill"], level=entry["level"]) for entry in skills]


def _check_note(user, note, stored=""):
    """VeteranRefused for a note longer than `user` may write, unless it takes the
    place of a `stored` one at least as long (benefits.too_long)."""
    limit = benefits.too_long(user, benefits.PVP_NOTE_LENGTH, note, stored)
    if limit is not None:
        raise VeteranRefused(f"Keep notes to {limit:,} characters.")


def create_manual(user, data):
    """A hand-entered veteran. VeteranRefused for an unknown uma or skill."""
    _check_catalogue([data["uma"]], [entry["skill"] for entry in data["skills"]])
    _check_note(user, data.get("note", ""))
    with transaction.atomic():
        veteran = TrainedUma(
            user=user, uma_id=data["uma"], label=data["label"], note=data.get("note", ""),
            source=TrainedUmaSource.MANUAL,
        )
        _apply(veteran, data)
        veteran.save()
        TrainedUmaSkill.objects.bulk_create(_skill_rows(veteran, data["skills"]))
    return veteran


# What a player may change on a veteran from the game: the site's own words
# about her, never the game's numbers.
_PLAYER_FIELDS = {"label", "note"}


def update(veteran, data):
    """Change a veteran. A veteran from the game keeps the game's numbers, so
    only its label and note may change; a hand-entered one may change anything
    but its uma (a different uma is a different veteran: add a new one)."""
    if veteran.from_game and set(data) - _PLAYER_FIELDS:
        raise VeteranRefused("A veteran from the game keeps the game's numbers. You can change its label and note.")
    if "uma" in data and data["uma"] != veteran.uma_id:
        raise VeteranRefused("A veteran can't change uma. Add a new one instead.")
    if "note" in data:
        _check_note(veteran.user, data["note"], veteran.note)
    if "skills" in data:
        _check_catalogue([], [entry["skill"] for entry in data["skills"]])
    with transaction.atomic():
        for field in _PLAYER_FIELDS & set(data):
            setattr(veteran, field, data[field])
        _apply(veteran, data)
        veteran.save()
        if "skills" in data:
            veteran.skills.all().delete()
            TrainedUmaSkill.objects.bulk_create(_skill_rows(veteran, data["skills"]))
    return veteran


def game_time(value):
    """The game's "2025-07-10 03:21:45" (UTC) as an aware datetime, or None."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt_timezone.utc)
    except ValueError:
        return None


def trained_style(raw):
    """The strategy a veteran's raw game object says she was trained on, as
    the game's own 1..4 (Front Runner, Pace Chaser, Late Surger, End Closer),
    or None. The file is the player's, so anything else in that key is not a
    strategy: a missing key, a string, a true/false, a number out of range."""
    style = raw.get("running_style") if isinstance(raw, dict) else None
    if isinstance(style, int) and not isinstance(style, bool) and 1 <= style <= 4:
        return style
    return None


def _game_id(game_data):
    """The game's own id for the veteran in this raw object, or None."""
    key = game_data.get("trained_chara_id") if isinstance(game_data, dict) else None
    return key if isinstance(key, int) and not isinstance(key, bool) else None


def _identity(uma_id, game_id, trained_at, stats):
    """WHAT "THE SAME VETERAN" IS, in one place: the same outfit, the same
    `trained_chara_id`, trained at the same second, with the same five stats.
    Never the id alone: it is unique only inside one game account, so another
    player's veteran can carry the number of one of yours. None when a part is
    missing, and None is never the same as anything."""
    if game_id is None or trained_at is None:
        return None
    return (uma_id, game_id, trained_at, *(stats[stat] for stat in STAT_FIELDS))


def _row_identity(veteran):
    """_identity of a stored row. An import's game id is its import_key; a
    looked-up one's is in game_data. A hand entry has neither: None."""
    game_id = veteran.import_key if veteran.source == TrainedUmaSource.IMPORT else _game_id(veteran.game_data)
    return _identity(
        veteran.uma_id, game_id, veteran.trained_at, {stat: getattr(veteran, stat) for stat in STAT_FIELDS}
    )


def _item_identity(item):
    """_identity of an item as the import route takes it. None too when its
    import_key isn't the id in its own game object."""
    raw = item.get("game_data")
    game_id = _game_id(raw)
    if game_id is None or game_id != item["import_key"]:
        return None
    return _identity(item["uma"], game_id, game_time(raw.get("create_time")), item)


def same_veteran(user, item):
    """The veteran `user` already holds that is this one (_identity), from a file
    or from a lookup, or None. `item` is one import item: only its uma, import_key,
    five stats and game_data are read. One query. When both kinds are held
    (import_veterans says how that can be), the file's is the answer."""
    wanted = _item_identity(item)
    if wanted is None:
        return None
    # The columns narrow it down in SQL; _identity alone decides.
    held = _held_by(user).filter(
        source__in=[TrainedUmaSource.IMPORT, TrainedUmaSource.LOOKUP],
        uma_id=item["uma"], trained_at=game_time(item["game_data"]["create_time"]),
    )
    same = [veteran for veteran in held if _row_identity(veteran) == wanted]
    return min(same, key=lambda veteran: veteran.source != TrainedUmaSource.IMPORT, default=None)


def add_lookup(user, item):
    """Add a veteran found by her Partner ID (models/trained_uma.py, `lookup`).
    `item` is one import item. Returns (veteran, added): the one already held
    when it is the same veteran, and nothing is written.

    Her import_key is compared with the id in her game object and never stored.
    VeteranRefused when they differ, there is no game object, or the site lacks
    her uma or a skill."""
    if _game_id(item.get("game_data")) != item["import_key"]:
        raise VeteranRefused("That veteran couldn't be read. Look her up again.")
    _check_catalogue([item["uma"]], [entry["skill"] for entry in item["skills"]])
    with transaction.atomic():
        # The import's lock: two adds at once (or an add and an import) run one
        # after the other, so the second finds the first one's row.
        CustomUser.objects.select_for_update().get(pk=user.pk)
        held = same_veteran(user, item)
        if held is not None:
            return held, False
        veteran = TrainedUma(user=user, source=TrainedUmaSource.LOOKUP)
        _apply_from_game(veteran, item, timezone.now())
        veteran.save()
        TrainedUmaSkill.objects.bulk_create(_skill_rows(veteran, item["skills"]))
    return veteran, True


def _apply_from_game(veteran, item, now):
    """One import item onto its row (not saved): the numbers, and the raw game
    object with other players stripped, its memo and its borrowed flag. By the
    row's `source`: a looked-up veteran keeps nobody at all (strip_owner), has
    no memo or borrowed flag, and was never imported."""
    veteran.uma_id = item["uma"]
    veteran.rank_score = item["rank_score"]
    raw = item.get("game_data")
    grade = raw.get("rank") if isinstance(raw, dict) else None
    veteran.rank_grade = grade if isinstance(grade, int) and 1 <= grade <= 999 else None
    if raw is not None:
        if veteran.source == TrainedUmaSource.LOOKUP:
            veteran.game_data, veteran.is_borrowed = strip_owner(raw), False
        else:
            veteran.game_data, veteran.is_borrowed = strip_other_players(raw)
        memo = veteran.game_data.get("memo")
        veteran.memo = memo[:TRAINED_UMA_MEMO_MAX_LENGTH] if isinstance(memo, str) else ""
        veteran.trained_at = game_time(raw.get("create_time"))
        veteran.running_style = trained_style(raw)
    if veteran.source == TrainedUmaSource.IMPORT:
        veteran.imported_at = now
    # bulk_update skips auto_now, so updated_at is set by hand.
    veteran.updated_at = now
    veteran.missing_from_import = False
    _apply(veteran, item)


def _pick_held(rows, item):
    """The one of `rows` (held veterans with this item's import_key) that this
    item IS, or None.

    THE SAME VETERAN is the same number, the same outfit and the same `trained_at`.
    Never the number alone: it is unique only inside one game account, so a second
    account's file would turn a held veteran into another uma, under her label and
    in every run that links her. An unknown `trained_at` on either side counts as
    agreeing (an import from before game_data was kept).

    Several rows can share a number: the current one, and any kept for a logged run
    from an account imported before. A `trained_at` that is known and equal decides
    first, then the current row. So when the first account comes back, its kept
    veteran is found again and nothing is duplicated.

    Looser than _identity on purpose: both rows here are the player's own file's,
    where an old import may lack a `trained_at`. _identity decides about a veteran
    that may be anybody's, so there a missing part never matches.
    """
    raw = item.get("game_data")
    trained_at = game_time(raw.get("create_time")) if isinstance(raw, dict) else None
    same = [
        veteran for veteran in rows
        if veteran.uma_id == item["uma"]
        and (trained_at is None or veteran.trained_at is None or veteran.trained_at == trained_at)
    ]
    return max(same, default=None, key=lambda veteran: (
        trained_at is not None and veteran.trained_at == trained_at,
        not veteran.missing_from_import,
        veteran.id,
    ))


def _match_held(held, items):
    """({import_key: the held veteran that item is}, [the held ones no item is]).
    `held` are the account's imported veterans. An item missing from the first is
    a new veteran."""
    by_key, found, gone = {}, {}, []
    for veteran in held:
        by_key.setdefault(veteran.import_key, []).append(veteran)
    for item in items:
        # Popped: the rows of a number no item has are all that is left, below.
        rows = by_key.pop(item["import_key"], [])
        veteran = _pick_held(rows, item)
        if veteran is not None:
            found[item["import_key"]] = veteran
        gone += [row for row in rows if row is not veteran]
    for rows in by_key.values():
        gone += rows
    return found, gone


def _held_from_game(user):
    """([veterans from the file], {_identity: veteran} looked up). Both kinds in one
    read, so a looked-up veteran costs an import no query. The first is a list, since
    two of them can share an import_key (_pick_held). A looked-up one with a part of
    her identity missing is left out: she is never matched."""
    imported, looked_up = [], {}
    for veteran in _held_by(user).filter(source__in=[TrainedUmaSource.IMPORT, TrainedUmaSource.LOOKUP]):
        if veteran.source == TrainedUmaSource.IMPORT:
            imported.append(veteran)
        elif _row_identity(veteran) is not None:
            looked_up[_row_identity(veteran)] = veteran
    return imported, looked_up


def _let_go(gone):
    """Remove the veterans the file no longer has, except any a logged run links:
    those are kept and flagged. Returns {"removed", "kept"} counts."""
    linked = set(
        PvpRunRunner.objects.filter(trained_uma__in=gone).values_list("trained_uma_id", flat=True)
    )
    kept = [veteran.id for veteran in gone if veteran.id in linked]
    removed = [veteran.id for veteran in gone if veteran.id not in linked]
    TrainedUma.objects.filter(id__in=removed).delete()
    TrainedUma.objects.filter(id__in=kept).update(missing_from_import=True)
    return {"removed": len(removed), "kept": len(kept)}


def import_veterans(user, items, replace_account=False):
    """Write a game export's veterans: update the ones already imported
    (_pick_held says who is the same veteran), add the new ones, and remove the
    ones the game no longer has, EXCEPT any a logged run links: those are kept
    and flagged `missing_from_import`, so a re-import never strips stats off CM
    history. A flagged one that is in the file again is updated and unflagged.
    Hand-entered veterans are never touched.

    A LOOKED-UP VETERAN the file has too (_identity) BECOMES the import row, in
    place, and counts as updated: same id, so her label, note and every link
    from a team, a lineup, a plan or a run stay. One the file lacks is never
    removed or flagged. If an import row already has her key as well (an old
    import without game_data can't be matched, so looking her up made a second
    row), both rows stay: the import row is updated as ever and the looked-up
    one is left alone. Joining them would have to choose between two labels,
    two notes and two places in one lineup, and the player made all of those.

    Labels and notes survive a
    re-import: neither is in the bulk_update list below, and a new row starts
    with a blank one (an import item carries no note: views/trained_uma.py). Each
    item's `game_data` (the raw game object) is kept after
    strip_other_players, with its memo and borrowed flag.

    Another game account's file is refused (game_account.DifferentAccount)
    unless `replace_account`: then its veterans take the place of the old ones,
    by the same rules.

    Returns {"created", "updated", "removed", "kept"} counts.
    """
    keys = [item["import_key"] for item in items]
    if len(set(keys)) != len(keys):
        raise VeteranRefused("The same veteran is in that file twice.")
    _check_catalogue(
        [item["uma"] for item in items],
        [entry["skill"] for item in items for entry in item["skills"]],
    )
    now = timezone.now()
    with transaction.atomic():
        # Locks the account row, so two imports at once run one after the other
        # instead of both deleting and re-adding the same veterans.
        CustomUser.objects.select_for_update().get(pk=user.pk)
        game_account.check(user, items, replace_account)
        held, looked_up = _held_from_game(user)
        imported, gone = _match_held(held, items)
        # Before anything is written below: a gone veteran may hold the number a
        # new or a returning one is about to take (one_trained_uma_per_import_key).
        left = _let_go(gone)

        fresh, changed = [], []
        for item in items:
            veteran = imported.get(item["import_key"])
            if veteran is None:
                # Popped, so one row is never adopted twice.
                veteran = looked_up.pop(_item_identity(item), None)
                if veteran is not None:
                    veteran.source, veteran.import_key = TrainedUmaSource.IMPORT, item["import_key"]
            if veteran is None:
                veteran = TrainedUma(user=user, source=TrainedUmaSource.IMPORT, import_key=item["import_key"])
                fresh.append(veteran)
            else:
                changed.append(veteran)
            _apply_from_game(veteran, item, now)
        TrainedUma.objects.bulk_create(fresh)
        # Never `label` or `note`: those are the player's, typed on the site.
        TrainedUma.objects.bulk_update(
            changed,
            # source and import_key: a looked-up row this import adopted.
            ["source", "import_key",
             "uma", "rank_score", "rank_grade", "imported_at", "missing_from_import", "updated_at",
             "game_data", "memo", "is_borrowed", "trained_at", "running_style",
             *STAT_FIELDS, *[f"apt_{key}" for key in APTITUDE_KEYS]],
        )
        # Skills are replaced whole: two queries for the lot, not two per veteran.
        by_key = {veteran.import_key: veteran for veteran in [*fresh, *changed]}
        TrainedUmaSkill.objects.filter(trained_uma__in=changed).delete()
        TrainedUmaSkill.objects.bulk_create(
            row for item in items for row in _skill_rows(by_key[item["import_key"]], item["skills"])
        )
    return {"created": len(fresh), "updated": len(changed), **left}
