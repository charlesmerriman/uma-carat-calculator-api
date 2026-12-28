"""
GET    /trained-umas          every veteran the caller holds, newest first.
POST   /trained-umas          add one by hand: {uma, label?, note?, speed..wit, apt?, skills?}.
GET    /trained-umas/<id>     one veteran.
PATCH  /trained-umas/<id>     change it (a game veteran: its label and note only).
DELETE /trained-umas/<id>     delete it; a team or run linking it keeps its uma.
GET    /trained-umas/details?ids=1,2,3   many veterans, each as GET /trained-umas/<id> gives her.
GET    /trained-umas/sparks   who holds which spark, for every veteran the caller has.
POST   /trained-umas/import   write a game export: {items: [...], replace_account?}; 30 an hour.
                              See trained_umas.import_veterans.
POST   /trained-umas/lookup   add one found by her Partner ID: the body is ONE import item, bare.
                              201 her, 200 the one already held; see trained_umas.add_lookup.

All IsAuthenticated, and account only by design: the Collection page shows a
guest a sign-in card. Every id goes through trained_umas.get_owned(), so
somebody else's veteran is a 404 identical to one that does not exist. The
batch has no single id to 404 on, so it LEAVES OUT an id the caller doesn't
hold (somebody else's and a missing one alike); both reads start from the one
ownership queryset in trained_umas.py.

WHY THE BATCH (2026-12-18). The Team Trials page needs every plan's linked
parents and each Stronger runner's veteran: 30 to 50 veterans for a full
lineup, and it asked for them one request each on every reload. That is one
honest page load spending a large share of the per-account request limit
(rate_limit.py). The batch is one request and at most four queries however many ids.

A veteran on the wire (catalogue ids only; the client draws names from
GET /pvp-catalogue):

    {id, uma, label, note, speed, stamina, power, guts, wit,
     apt: {turf, dirt, short, mile, medium, long, front, pace, late, end},
     rank_score, rank_grade, source: "import" | "manual" | "lookup", import_key, missing_from_import,
     memo, is_locked, favorite_icon, spark_upgrades, is_borrowed, trained_at, running_style,
     has_game_data,
     skills: [{skill, level}], created_at, updated_at}

`note` is the SITE's note on her, the player's own text, typed in Team Trials
or the Collection (notes/team-trials-plan-3.md, T13); `memo` is the GAME's,
copied from the file. Only this account's own routes ever carry either. An
import never writes `note`: an import item that sends one has it ignored.

`is_locked` is the game's lock, which the game calls a favorite, and
`favorite_icon` the icon the player gave that favorite: the game's asset
number 1..15, null when she is no favorite (trained_umas._GAME_FAVORITE_ICON).
Both are read in SQL out of game_data, so the list still defers it, as is
`spark_upgrades`, how many rows her `factor_extend_array` has
(trained_umas.spark_upgrades).

plus, on GET /trained-umas/<id> and /trained-umas/details, `game_data` (the raw game object, or
null; about 7 KB a veteran, so the list leaves it out) and `sparks`, the names
of the sparks in it: {"<factor_id>": {name, kind, stars}}, hers and her
lineage's (trained_umas.spark_names; {} for a hand entry).

GET /trained-umas/sparks is what a filter on sparks reads: every spark named
once, and per veteran only ids (trained_umas.sparks_held has the shape). Its own
route, asked for when a filter opens, so the list stays small for everybody else.

`apt` values are the game's 1..8 (G..S), null when not known. An import item is
the same minus id, label, note, source, memo, is_borrowed and the dates, plus
`import_key` (the game's trained_chara_id) and `game_data` (the veteran's whole
game object; the server takes the memo and the borrowed flag from it and strips
other players' account ids again: trained_umas.strip_other_players).

THE IMPORT MAY BE GZIPPED. A long-time account's raw veterans run to megabytes
(256 were 1.9 MB) against Django's 2.5 MB body limit; gzipped they were 90 KB.
The page sends `Content-Encoding: gzip`; GzipJSONParser unpacks it, refusing
anything that unpacks past IMPORT_MAX_BYTES (a zip bomb).

A refusal is a 400 with {"error": "<one sentence for the player>"}. An import
from another game account is a 409 with `code: "different_account"` beside it,
until the page sends it again with `replace_account: true`; one whose items carry
two accounts is a 400, `code: "mixed_accounts"`, whatever it sends (game_account.py).

The lookup route is early access, checked here: 403 with {"error"} without it.
"""

import io
import json
import re
import zlib

from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, parser_classes, permission_classes, throttle_classes
from rest_framework.exceptions import ParseError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from calculatorapi import benefits, game_account, trained_umas
from calculatorapi.models import (
    STAT_FIELDS,
    TRAINED_UMA_GAME_DATA_MAX_BYTES,
    TRAINED_UMA_LABEL_MAX_LENGTH,
    TRAINED_UMA_SKILL_CAP,
    TRAINED_UMA_STAT_MAX,
    VETERAN_NOTE_MAX_LENGTH,
    TrainedUma,
)
from calculatorapi.views.gallery import GalleryThrottle
from calculatorapi.views.pvp_team import _first_error

_NOT_FOUND = {"error": "Veteran not found"}
_LOOKUP_EARLY_ACCESS = {"error": "Adding a veteran by Partner ID is in early access for supporters right now."}

# The most an import may unpack to: a full account of raw veterans with room
# to spare (the owner's 256 were 1.9 MB). Past it the request is refused
# before any JSON is parsed.
IMPORT_MAX_BYTES = 24 * 1024 * 1024

# The most veterans GET /trained-umas/details answers at once. Each carries her
# raw game data (about 7 KB, 64 KB at the very most), so the cap bounds the
# answer's size and the work one request can ask for. A page that needs more
# asks again with the rest.
DETAILS_MAX_IDS = 100

# One id in `?ids=`: digits only. 18 digits is past any id the table will ever
# hold and still fits the database's 64-bit integer, so a silly-long number is
# refused here instead of failing inside the query.
_ID = re.compile(r"\d{1,18}")


class GzipJSONParser(JSONParser):  # pylint: disable=too-few-public-methods
    """JSON, or gzipped JSON when the request says `Content-Encoding: gzip`.

    Unpacked in a bounded step (zlib's max_length), so a few kilobytes that
    would expand to gigabytes stop at IMPORT_MAX_BYTES and never reach memory.
    """

    def parse(self, stream, media_type=None, parser_context=None):
        request = (parser_context or {}).get("request")
        encoding = request.META.get("HTTP_CONTENT_ENCODING", "") if request is not None else ""
        if encoding.lower() != "gzip":
            return super().parse(stream, media_type, parser_context)
        unpacker = zlib.decompressobj(wbits=31)  # 31: a gzip header and trailer
        try:
            raw = unpacker.decompress(stream.read(), IMPORT_MAX_BYTES + 1)
        except zlib.error as exc:
            raise ParseError("That import couldn't be read.") from exc
        if len(raw) > IMPORT_MAX_BYTES or not unpacker.eof:
            raise ParseError("That import is too large.")
        return super().parse(io.BytesIO(raw), media_type, parser_context)


# ── Input ────────────────────────────────────────────────────────────────────

class ImportThrottle(GalleryThrottle):
    """An import is the Collection's one heavy write, so it is counted per
    account (settings, DEFAULT_THROTTLE_RATES). Checked before the body is
    read: a refused import is never unpacked. views/roster.py has its own scope,
    so saving all three files counts once on each."""

    scope = "veteran_import"


def _aptitude_field():
    return serializers.IntegerField(min_value=1, max_value=8, allow_null=True, required=False, default=None)


class _AptInput(serializers.Serializer):  # pylint: disable=abstract-method
    """The ten aptitudes (models.APTITUDE_KEYS), each 1..8 or null."""
    turf = _aptitude_field()
    dirt = _aptitude_field()
    short = _aptitude_field()
    mile = _aptitude_field()
    medium = _aptitude_field()
    long = _aptitude_field()
    front = _aptitude_field()
    pace = _aptitude_field()
    late = _aptitude_field()
    end = _aptitude_field()


class _SkillInput(serializers.Serializer):  # pylint: disable=abstract-method
    skill = serializers.IntegerField(min_value=1)
    level = serializers.IntegerField(min_value=1, max_value=10, required=False, default=1)


def _validate_skills(skills):
    if len(skills) > TRAINED_UMA_SKILL_CAP:
        raise serializers.ValidationError(f"A veteran holds up to {TRAINED_UMA_SKILL_CAP} skills.")
    if len({entry["skill"] for entry in skills}) != len(skills):
        raise serializers.ValidationError("The same skill is in there twice.")
    return skills


def _stat_field(**extra):
    return serializers.IntegerField(min_value=0, max_value=TRAINED_UMA_STAT_MAX, **extra)


def _note_field(**extra):
    # trim_whitespace off: a note's line breaks and spacing are the player's.
    # The length is the most any note holds, so a stored one always passes; how
    # long this person may write is trained_umas._check_note.
    return serializers.CharField(max_length=VETERAN_NOTE_MAX_LENGTH, allow_blank=True, trim_whitespace=False, **extra)


class _VeteranInput(serializers.Serializer):  # pylint: disable=abstract-method
    uma = serializers.IntegerField(min_value=1)
    label = serializers.CharField(
        max_length=TRAINED_UMA_LABEL_MAX_LENGTH, allow_blank=True, required=False, default=""
    )
    note = _note_field(required=False, default="")
    speed = _stat_field()
    stamina = _stat_field()
    power = _stat_field()
    guts = _stat_field()
    wit = _stat_field()
    apt = _AptInput(required=False, default=dict)
    skills = _SkillInput(many=True, required=False, default=list)
    # The evaluation score the game shows on her, typed by hand (optional).
    rank_score = serializers.IntegerField(min_value=0, allow_null=True, required=False, default=None)

    def validate_skills(self, skills):
        return _validate_skills(skills)


class _PatchInput(serializers.Serializer):  # pylint: disable=abstract-method
    """Every field optional; only what is sent changes."""
    uma = serializers.IntegerField(min_value=1, required=False)
    label = serializers.CharField(max_length=TRAINED_UMA_LABEL_MAX_LENGTH, allow_blank=True, required=False)
    note = _note_field(required=False)
    speed = _stat_field(required=False)
    stamina = _stat_field(required=False)
    power = _stat_field(required=False)
    guts = _stat_field(required=False)
    wit = _stat_field(required=False)
    apt = _AptInput(required=False)
    skills = _SkillInput(many=True, required=False)
    rank_score = serializers.IntegerField(min_value=0, allow_null=True, required=False)

    def validate_skills(self, skills):
        return _validate_skills(skills)


class _ImportItem(_VeteranInput):  # pylint: disable=abstract-method
    # Not on an import item: the note is the site's, and an import never
    # writes it (trained_umas.import_veterans). None removes the inherited field,
    # so a `note` in a file's item is ignored like any other unknown key.
    note = None
    import_key = serializers.IntegerField(min_value=1)
    rank_score = serializers.IntegerField(min_value=0, allow_null=True, required=False, default=None)
    # The veteran's whole game object (models/trained_uma.py, "ALL OF IT IS KEPT").
    game_data = serializers.DictField(required=False, allow_null=True, default=None)

    def validate_game_data(self, game_data):
        if game_data is not None and len(json.dumps(game_data)) > TRAINED_UMA_GAME_DATA_MAX_BYTES:
            raise serializers.ValidationError("One veteran in that file is too large to keep.")
        return game_data


class _ImportInput(serializers.Serializer):  # pylint: disable=abstract-method
    # No count limit (no veteran cap); IMPORT_MAX_BYTES bounds the request.
    items = _ImportItem(many=True)
    # The player chose to replace the game account held (game_account.py).
    replace_account = serializers.BooleanField(required=False, default=False)


def _bad_request(message):
    return Response({"error": message}, status=status.HTTP_400_BAD_REQUEST)


def account_refusal(refusal):
    """The answer to a game_account.AccountRefused, here and on /roster/import.
    `code` is for the page; neither account's id is ever in it."""
    return Response({"error": str(refusal), "code": refusal.code}, status=refusal.status)


# ── Output ───────────────────────────────────────────────────────────────────

def serialize_veteran(veteran, with_game_data=False, named_sparks=None):
    """One veteran on the wire. Reads `skills` through whatever was prefetched.
    `game_data` and its spark names only when asked (one veteran's GET and the
    batch): the list defers it.

    `named_sparks` is for a read of many veterans: every spark they hold, named
    in one query up front (trained_umas.name_sparks). Left out, her sparks are
    named here with a query of her own, which is right for one veteran and an
    N+1 for a batch."""
    return {
        "id": veteran.id,
        "uma": veteran.uma_id,
        "label": veteran.label,
        # The site's own note (never the game's memo below). The player's text, like the label.
        "note": veteran.note,
        **{stat: getattr(veteran, stat) for stat in STAT_FIELDS},
        "apt": veteran.aptitudes(),
        "rank_score": veteran.rank_score,
        "rank_grade": veteran.rank_grade,
        "source": veteran.source,
        "import_key": veteran.import_key,
        "missing_from_import": veteran.missing_from_import,
        "memo": veteran.memo,
        # The game's lock: annotated by every read serialised here
        # (trained_umas.owned and owned_in_full), never game_data read in Python.
        "is_locked": veteran.game_locked,
        # The icon of the game's favorite, its asset number 1..15 or null; annotated likewise.
        "favorite_icon": veteran.game_favorite_icon,
        # How many spark upgrades her file lists, her parents' included: the umadump
        # watch sees by it that the game raised one since the last import.
        "spark_upgrades": len(veteran.game_spark_upgrades) if isinstance(veteran.game_spark_upgrades, list) else 0,
        "is_borrowed": veteran.is_borrowed,
        "trained_at": veteran.trained_at,
        # The strategy she was trained on, the game's 1..4; null for a hand entry.
        "running_style": veteran.running_style,
        # From the source, not the column: the list defers game_data, and
        # reading it here would load every row's 7 KB one by one.
        "has_game_data": veteran.from_game,
        "skills": [{"skill": row.skill_id, "level": row.level} for row in veteran.skills.all()],
        "created_at": veteran.created_at,
        "updated_at": veteran.updated_at,
        **(
            {"game_data": veteran.game_data, "sparks": trained_umas.spark_names(veteran.game_data, named_sparks)}
            if with_game_data else {}
        ),
    }


def _fresh(user, veteran_id):
    return trained_umas.owned(user).get(id=veteran_id)


# ── Routes ───────────────────────────────────────────────────────────────────

@api_view(["GET", "POST"])
@permission_classes([permissions.IsAuthenticated])
def trained_uma_list(request):
    if request.method == "GET":
        return Response([serialize_veteran(veteran) for veteran in trained_umas.owned(request.user)])

    payload = _VeteranInput(data=request.data)
    if not payload.is_valid():
        return _bad_request(_first_error(payload.errors))
    try:
        veteran = trained_umas.create_manual(request.user, payload.validated_data)
    except trained_umas.VeteranRefused as refusal:
        return _bad_request(str(refusal))
    return Response(serialize_veteran(_fresh(request.user, veteran.id)), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([permissions.IsAuthenticated])
def trained_uma_detail(request, veteran_id):
    try:
        veteran = trained_umas.get_owned(request.user, veteran_id)
    except TrainedUma.DoesNotExist:
        return Response(_NOT_FOUND, status=status.HTTP_404_NOT_FOUND)

    if request.method == "GET":
        # The same read the batch below makes, asked for one id.
        full = trained_umas.owned_in_full(request.user, [veteran.id]).get()
        return Response(serialize_veteran(full, with_game_data=True))
    if request.method == "DELETE":
        veteran.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    payload = _PatchInput(data=request.data)
    if not payload.is_valid():
        return _bad_request(_first_error(payload.errors))
    try:
        trained_umas.update(veteran, payload.validated_data)
    except trained_umas.VeteranRefused as refusal:
        return _bad_request(str(refusal))
    return Response(serialize_veteran(_fresh(request.user, veteran.id)))


def _asked_ids(raw):
    """The ids in `?ids=1,2,3` as a set of whole numbers, or None when the text
    isn't a comma-separated list of them. Nothing asked for is an empty set."""
    if not raw:
        return set()
    pieces = raw.split(",")
    if not all(_ID.fullmatch(piece) for piece in pieces):
        return None
    # A set: an id asked for twice is one veteran, and counts once against the cap.
    return {int(piece) for piece in pieces}


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def trained_uma_details(request):
    """GET /trained-umas/details?ids=1,2,3: many veterans in one request, each
    exactly as GET /trained-umas/<id> serves her (the same serialize_veteran
    call), newest first like the list. Never in the order asked: the caller
    matches them up by `id`.

    WHO MAY READ WHAT is trained_umas.owned_in_full(), the read the one-veteran
    route makes: only the caller's own veterans come out of it. An id that is
    somebody else's, or that doesn't exist, is LEFT OUT of the answer, and the
    two are indistinguishable (as the one-veteran route's 404 is for both).
    Left out, not a 404 for the whole request, so one veteran deleted in
    another tab doesn't cost the page every other one. The caller treats a
    missing id as that route's 404.

    AT MOST FOUR QUERIES however many ids: the token, the veterans, their
    skills (one prefetch), and every spark any of them holds, named once
    (skipped when none of them has a spark).
    """
    ids = _asked_ids(request.query_params.get("ids", ""))
    if ids is None:
        return _bad_request("`ids` is a list of veteran ids with commas between them.")
    if len(ids) > DETAILS_MAX_IDS:
        return _bad_request(f"Ask for {DETAILS_MAX_IDS} veterans at a time, at most.")
    if not ids:
        return Response([])

    veterans = list(trained_umas.owned_in_full(request.user, ids))
    # Gather every veteran's spark ids first, then name them all in ONE query.
    wanted = set()
    for veteran in veterans:
        wanted |= trained_umas.spark_ids(veteran.game_data)
    named = trained_umas.name_sparks(wanted)
    return Response([serialize_veteran(veteran, with_game_data=True, named_sparks=named) for veteran in veterans])


@api_view(["GET"])
@permission_classes([permissions.IsAuthenticated])
def trained_uma_sparks(request):
    """GET /trained-umas/sparks: every spark the caller's veterans hold, and whose
    it is. At most three queries however many veterans: the token, the veterans,
    and their sparks named once."""
    return Response(trained_umas.sparks_held(request.user))


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@parser_classes([GzipJSONParser])
@throttle_classes([ImportThrottle])
def trained_uma_import(request):
    payload = _ImportInput(data=request.data)
    if not payload.is_valid():
        return _bad_request(_first_error(payload.errors))
    try:
        counts = trained_umas.import_veterans(request.user, **payload.validated_data)
    except game_account.AccountRefused as refusal:
        return account_refusal(refusal)
    except trained_umas.VeteranRefused as refusal:
        return _bad_request(str(refusal))
    return Response(
        {**counts, "veterans": [serialize_veteran(veteran) for veteran in trained_umas.owned(request.user)]}
    )


@api_view(["POST"])
@permission_classes([permissions.IsAuthenticated])
@parser_classes([GzipJSONParser])
def trained_uma_lookup(request):
    """POST /trained-umas/lookup: keep a veteran found by her Partner ID. The
    body is one item exactly as the import's `items` holds it, so the page reads
    a looked-up veteran and a file with one parser. The lookup itself is
    elsewhere: this route never talks to the game."""
    if not benefits.early_access(request.user):
        return Response(_LOOKUP_EARLY_ACCESS, status=status.HTTP_403_FORBIDDEN)
    payload = _ImportItem(data=request.data)
    if not payload.is_valid():
        return _bad_request(_first_error(payload.errors))
    try:
        veteran, added = trained_umas.add_lookup(request.user, payload.validated_data)
    except trained_umas.VeteranRefused as refusal:
        return _bad_request(str(refusal))
    return Response(
        serialize_veteran(_fresh(request.user, veteran.id)),
        status=status.HTTP_201_CREATED if added else status.HTTP_200_OK,
    )
