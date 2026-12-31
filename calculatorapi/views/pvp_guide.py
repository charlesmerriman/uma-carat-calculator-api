"""
GET /pvp-guides/<kind>/<event_id>: one event's PvP guide, every section.

Public and read-only; editors write guides in the admin. `kind` is "cm" or
"loh", the same short tags the frontend's ?event=cm-12 links use.

CACHED since 2026-12-02 (pvp_guide_cache.py, which says why): the body is
built once per guide version and kept as JSON bytes, two per guide (with and
without the JP-only skills). Three things are NOT cached and run on every
request, in this order: the guide row (one query), who may read it, and the
comment counts. A miss still costs the fixed number of prefetches (a test
pins the count). No throttle: editorial content, nothing about a person.

WHO MAY READ IT is guide_access.can_read (PvpGuide.visibility, owner
2026-11-02). A Private guide is a 404 with the same body as an unknown event,
so the response never says whether a draft exists; a signed-in editor (staff:
pvp_guide_editing.can_edit) gets it, `visibility: "private"`, to preview on
the site. A Supporters guide is a 403 with `supporters_only: true` to a reader
without early access: the page already knows the guide exists (the payload's
guide_visibility), and a page loaded before the guide was closed draws the
early-access card from it. The editor itself reads and writes guides through
views/pvp_guide_editor.py.

Umas, cards and skills are embedded as small objects rather than ids: the
client's banner data only knows cards that were on a banner, and skills are not
on the client at all yet.
"""

import json

from django.db.models import Count, Exists, F, OuterRef, Q, Subquery
from django.http import HttpResponse
from rest_framework import permissions, serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from calculatorapi import guide_access, pvp_guide_cache, pvp_guide_changelog, pvp_guide_editing, skill_text
from calculatorapi.pvp_guides import guide_queryset
from calculatorapi.global_release import released_cards, released_umas
from calculatorapi.models import (
    GalleryComment,
    ChampionsMeeting,
    PvpDeck,
    PvpDeckSlot,
    PvpGuide,
    PvpGuideVisibility,
    PvpSkillRecommendation,
    PvpStatConfig,
    PvpStyleNote,
    PvpTeamComp,
    PvpUmaRecommendation,
    Scenario,
    Skill,
    SupportCard,
    SupportCardSkill,
    Uma,
    UmaSkill,
    UmaSkillSource,
)
from calculatorapi.models.pvp_guide import STYLE_RANK, find_skill_mentions, find_uma_mentions
from calculatorapi.models.skill import skill_families, total_costs
from calculatorapi.skill_types import skill_type
from calculatorapi.views.pvp_catalogue import APTITUDE_FIELDS

# The URL's kind -> the guide's FK to that event.
EVENT_FIELD_FOR_KIND = {
    "cm": "champions_meeting_id",
    "loh": "league_of_heroes_id",
}

NOT_FOUND = {"error": "Guide not found"}
SUPPORTERS_ONLY = {"error": "This guide is for supporters for now.", "supporters_only": True}


def annotate_has_guide(queryset):
    """Add the event's guide, as the page needs it before fetching one, to a
    ChampionsMeeting or LeagueOfHeroes queryset:

    - `has_guide`: is there a guide out of draft (Supporters or Public)?
      Drives the Timeline card's "PvP guide" link and the PvP page's dropdown
      star. A Private guide counts as no guide.
    - `guide_visibility`: "supporters", "public", or None (no guide, or a
      Private one, so a draft's existence never reaches the payload).
    - `guide_under_construction`: whether its editors marked it unfinished.
      A reader refused a Supporters guide is told so on the early-access card,
      so nobody pledges for a guide and then finds it half written. False for
      no guide and for a Private one, like the rest. The editor's switch drops
      the cached payload when it moves (pvp_guide_editing.save_document).

    The page decides what a reader without early access may open from these
    (frontend hooks/usePvpAccess.ts). Subqueries on the one guide row, so no
    extra round trip. The race serializers read them with getattr defaults,
    so an unannotated queryset says "no guide" rather than raising.
    """
    field = "champions_meeting" if queryset.model is ChampionsMeeting else "league_of_heroes"
    guide = PvpGuide.objects.published().filter(**{field: OuterRef("pk")})
    return queryset.annotate(
        has_guide=Exists(guide),
        guide_visibility=Subquery(guide.values("visibility")[:1]),
        guide_under_construction=Subquery(guide.values("under_construction")[:1]),
    )


# ── Embedded catalogue objects ───────────────────────────────────────────────

class _ScenarioSerializer(serializers.ModelSerializer):
    # The light copy once there is one (light_pictures.py), and its 480 px twin
    # for a thumbnail, null until then.
    image = serializers.ImageField(source="picture", read_only=True)
    image_small = serializers.ImageField(source="small_picture", read_only=True)

    class Meta:
        model = Scenario
        fields = ("id", "name", "image", "image_small")


class _UniqueSkillSerializer(serializers.ModelSerializer):
    """An uma's unique, as much as the course map needs to light it: the
    hover on her tile lights her unique's zones without a catalogue fetch
    (course-map-plan-2.md, "Left for later", 1)."""

    name = serializers.CharField(source="shown_name")

    class Meta:
        model = Skill
        fields = ("id", "name", "image")


class _UmaSerializer(serializers.ModelSerializer):
    # The borderless cut (Uma.portrait): the site draws every uma inside a
    # frame of its own (frontend FramedUma). `image` stays the bordered art.
    portrait = serializers.ImageField(read_only=True)
    # The layered art drawn in that frame when it is set (Uma.portrait_layers).
    portrait_layers = serializers.ReadOnlyField()
    portrait_layers_small = serializers.ReadOnlyField()
    # Her unique skill, or null: read from a dict the view builds in one query
    # (context["unique_skill_of_uma"]), the way `unique_of` is on a skill.
    unique = serializers.SerializerMethodField()
    # The ten aptitude columns, 1..8 (G..S) or None, as /pvp-catalogue sends
    # them: the guide draws this course's distance and the row's style as
    # letters on each uma, so an author no longer types "Sprint F" as a role
    # (guide-visuals-plan.md, release 4).
    apt = serializers.SerializerMethodField()

    class Meta:
        model = Uma
        fields = ("id", "name", "image", "portrait", "portrait_layers", "portrait_layers_small", "apt", "unique")

    def get_apt(self, uma):
        return {key: getattr(uma, f"apt_{key}") for key in APTITUDE_FIELDS}

    def get_unique(self, uma):
        skill = self.context.get("unique_skill_of_uma", {}).get(uma.id)
        return _UniqueSkillSerializer(skill, context=self.context).data if skill else None


class _SupportCardSerializer(serializers.ModelSerializer):
    # `image_borderless` is the texture the deck frames itself (FramedCard),
    # null when there is none; the deck then draws the bordered `image`.
    class Meta:
        model = SupportCard
        fields = ("id", "name", "image", "image_borderless", "card_type", "rarity")


class _SkillVersionSerializer(serializers.ModelSerializer):
    """Another version of a recommended skill: its white, gold or evolved
    form. `version` is the label a chip shows ("○ white", "◎ white",
    "◎ gold", "evolved"); `tier` is the game's group_rate behind it. The
    colour is `rarity`'s: a ○/◎ pair's ◎ is tier 2 and its gold tier 3."""

    # The name and text a player reads: global's, else UmaTL's.
    name = serializers.CharField(source="shown_name")
    description = serializers.CharField(source="shown_description")
    version = serializers.CharField(source="version_label")
    is_evolved = serializers.SerializerMethodField()

    class Meta:
        model = Skill
        fields = ("id", "name", "description", "image", "rarity", "tier", "version", "is_evolved")

    def get_is_evolved(self, obj):
        return obj.evolves_from_id is not None


class _SkillSerializer(serializers.ModelSerializer):
    # "Lead the Pack (Maruzensky)": the outfit whose unique this skill is, or
    # null. The sheet writes acceleration skills this way. Read from a dict the
    # view builds in one query (context["unique_of"]), not per skill.
    unique_of = serializers.SerializerMethodField()
    # The skill's own version (label, tier, evolved flag) and its other
    # versions (white, gold, evolved) from models.skill.skill_families, one
    # query for the guide (context["versions"]). A guide names ONE version per
    # row; the client shows the rest beside it. The team builder counts a
    # source that teaches the pick or a version that covers it: a card that
    # teaches the gold teaches the white too (owner, 2026-10-14), never the
    # reverse, and the ○ and ◎ of one white count as one (owner, 2026-10-16).
    version = serializers.CharField(source="version_label")
    is_evolved = serializers.SerializerMethodField()
    versions = serializers.SerializerMethodField()
    # Global's name and text, else UmaTL's (Skill.shown_name). Where the
    # translation shows, `uses_translation` is true and the site credits UmaTL.
    # `availability` (global / announced / jp) is what the "JP only" tag reads.
    name = serializers.CharField(source="shown_name")
    description = serializers.CharField(source="shown_description")
    uses_translation = serializers.BooleanField()
    # When it fires and what it does, in plain English (skill_text.describe),
    # and where a player gets it (outfits and cards, a few of each with counts),
    # both built for the whole guide at once (context["text"], ["sources"]).
    readable = serializers.SerializerMethodField()
    sources = serializers.SerializerMethodField()
    # A unique's inherited copy (Skill.is_inherited_unique): a white by rarity,
    # framed in the unique's purple on the site. `unique_of` names the outfit
    # on both the unique and its copy (_unique_of); this tells them apart.
    is_inherited = serializers.BooleanField(source="is_inherited_unique", read_only=True)
    # The Skills list's type key ("velocity", skill_types.py), for the hover
    # card's header, beside `cost` (skill points; null for a unique). The same
    # two facts GET /skills sends, so the card reads alike on a guide and in
    # the Encyclopedia.
    type = serializers.SerializerMethodField()
    # `cost` plus the whites under it, or null when there are none
    # (models.skill.total_costs), one query for the guide (context["total_costs"]).
    total_cost = serializers.SerializerMethodField()

    class Meta:
        model = Skill
        fields = (
            # game_id: the skill's Encyclopedia page (/app/skills/<game_id>), which the
            # hover card links.
            "id", "game_id", "name", "description", "image", "rarity", "unique_of", "is_inherited",
            "version", "tier", "is_evolved", "versions",
            "availability", "uses_translation", "readable", "sources",
            "cost", "total_cost", "type",
        )

    def get_type(self, obj):
        return skill_type(obj.icon_id, obj.effects)

    def get_total_cost(self, obj):
        return self.context.get("total_costs", {}).get(obj.id)

    def get_readable(self, obj):
        return skill_text.describe(obj, self.context["text"])

    def get_sources(self, obj):
        return self.context["sources"].get(obj.id, EMPTY_SOURCES)

    def get_unique_of(self, obj):
        return self.context["unique_of"].get(obj.id)

    def get_is_evolved(self, obj):
        return obj.evolves_from_id is not None

    def get_versions(self, obj):
        rows = self.context.get("versions", {}).get(obj.id, [])
        return _SkillVersionSerializer(rows, many=True, context=self.context).data


# ── The guide's sections ─────────────────────────────────────────────────────

class _StatConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = PvpStatConfig
        fields = ("style", "label", "speed", "stamina", "power", "guts", "wit", "footnote")


class _UmaRecommendationSerializer(serializers.ModelSerializer):
    uma = _UmaSerializer(read_only=True)

    class Meta:
        model = PvpUmaRecommendation
        fields = ("style", "stars", "role", "note", "uma")


class _SkillRecommendationSerializer(serializers.ModelSerializer):
    skill = _SkillSerializer(read_only=True)

    class Meta:
        model = PvpSkillRecommendation
        fields = ("style", "category", "tier", "order", "note", "skill")


class _StyleNoteSerializer(serializers.ModelSerializer):
    class Meta:
        model = PvpStyleNote
        fields = ("style", "body")


class _DeckSlotSerializer(serializers.ModelSerializer):
    support_card = _SupportCardSerializer(read_only=True)

    class Meta:
        model = PvpDeckSlot
        # limit_break: the least the guide recommends, 0..4, null when unsaid;
        # the deck draws it as the game's diamonds on the card.
        fields = ("slot", "order", "is_borrow", "note", "limit_break", "support_card")


class _DeckSerializer(serializers.ModelSerializer):
    # Arrive in (slot, order) through the prefetch's queryset ordering.
    slots = _DeckSlotSerializer(many=True, read_only=True)

    class Meta:
        model = PvpDeck
        fields = ("id", "style", "label", "note", "is_highlighted", "slots")


class _TeamCompSerializer(serializers.ModelSerializer):
    class Meta:
        model = PvpTeamComp
        fields = ("text", "note")


# ── Ordering ─────────────────────────────────────────────────────────────────
# By style in STYLE_ORDER (Everyone, Runaway, Front, Pace, Late, End), done in
# Python because the database would sort the style strings alphabetically.
# Within a style each section has its own rule.

def _by_style(row):
    return STYLE_RANK.get(row.style, len(STYLE_RANK))


def _stat_key(row):
    return (_by_style(row), row.order, row.id)


def _uma_key(row):
    # Most stars first; the editor's order breaks ties, then the name.
    return (_by_style(row), -row.stars, row.order, row.uma.name)


def _skill_key(row):
    # Tier 0 first, untiered rows last.
    return (_by_style(row), row.tier is None, row.tier or 0, row.order, row.id)


def _ordered_key(row):
    return (_by_style(row), row.order, row.id)


# A unique's inherited copy is the same game id with its leading 1 made a 9
# (Shooting Star 100011, its copy 900011); true of all 272 uniques that have
# one (2026-11-12). The game links them by nothing else.
INHERITED_OFFSET = 800000


def _unique_of(skill_ids):
    """{skill id: outfit name} for the skills that are some outfit's unique,
    and for each unique's inherited copy, which names the same outfit
    (a tester, 2026-11-12: e.g. "Lights of Vaudeville (Fuji Kiseki)" whichever
    version a guide recommends).

    Two queries for the whole guide. If two outfits ever share a unique, the
    lower uma id wins, so the answer is stable between requests.
    """
    copies = dict(
        Skill.objects.filter(pk__in=skill_ids, game_id__gte=900000, game_id__lt=1000000)
        .values_list("pk", "game_id")
    )
    unique_game_ids = {game_id - INHERITED_OFFSET for game_id in copies.values()}
    rows = (
        UmaSkill.objects.filter(
            Q(skill_id__in=skill_ids) | Q(skill__game_id__in=unique_game_ids),
            source=UmaSkillSource.UNIQUE,
        )
        .select_related("uma", "skill")
        .order_by("uma_id")
    )
    owners, by_game_id = {}, {}
    for row in rows:
        owners.setdefault(row.skill_id, row.uma.name)
        by_game_id.setdefault(row.skill.game_id, row.uma.name)
    for pk, game_id in copies.items():
        if game_id - INHERITED_OFFSET in by_game_id:
            owners.setdefault(pk, by_game_id[game_id - INHERITED_OFFSET])
    return owners


def _unique_skill_of_uma(uma_ids):
    """{uma id: her unique skill} for the recommended umas, one query.

    A ★1/★2 character has two `unique` rows (the weaker one she starts with
    at level 1, the one that replaces it at level 3); the higher level wins,
    the form a built runner has. Either form reads the same conditions.
    """
    rows = (
        UmaSkill.objects.filter(uma_id__in=uma_ids, source=UmaSkillSource.UNIQUE)
        .select_related("skill")
        .order_by("uma_id", F("level").desc(nulls_last=True), "skill_id")
    )
    uniques = {}
    for row in rows:
        uniques.setdefault(row.uma_id, row.skill)
    return uniques


def _guide_texts(guide):
    """Every editor-written text in the guide: where [[skill]] and ((uma)) mentions live."""
    yield guide.style_ranking
    yield guide.short_description
    yield guide.meta_analysis
    for row in guide.stat_configs.all():
        yield row.footnote
    for row in guide.uma_recommendations.all():
        yield row.note
    for row in guide.skill_recommendations.all():
        yield row.note
    for row in guide.style_notes.all():
        yield row.body
    for deck in guide.decks.all():
        yield deck.note
        for slot in deck.slots.all():
            yield slot.note
    for row in guide.team_comps.all():
        yield row.text
        yield row.note


def _mentioned_skills(texts, skills=None):
    """{lower-case name as written: skill} for every [[name]] in the guide's `texts`.

    Matched the way the save check matches (Skill.objects.shown().resolve_names:
    global's name, the translation, or an old name kept as an alias), so a guide
    that wrote a fan name keeps linking after global names the skill, and a
    mention that has since gone stale drops out and renders as plain text.
    """
    names = {name for text in texts for name in find_skill_mentions(text)}
    skills = Skill.objects.shown() if skills is None else skills
    return skills.select_related("evolves_from").resolve_names(names)


class _UmaMentionSerializer(serializers.ModelSerializer):
    """An uma a guide's text names as ((Name)): enough to draw her framed picture."""

    portrait = serializers.ImageField(read_only=True)
    portrait_layers = serializers.ReadOnlyField()
    portrait_layers_small = serializers.ReadOnlyField()

    class Meta:
        model = Uma
        fields = ("id", "name", "portrait", "portrait_layers", "portrait_layers_small")


def _mentioned_umas(texts, context):
    """{lower-case name: uma} for every ((Name)) in the guide's `texts`, matched
    the way the save check matches (a trainee outfit's exact name, ignoring
    case). One that has since gone (an outfit renamed) drops out and the
    page shows the plain name."""
    names = {name.casefold() for text in texts for name in find_uma_mentions(text)}
    if not names:
        return {}
    found = {}
    for uma in Uma.trainees().order_by("id"):
        key = uma.name.casefold()
        if key in names and key not in found:
            found[key] = _UmaMentionSerializer(uma, context=context).data
    return found


# A skill with no outfit or card: what `sources` holds for it.
EMPTY_SOURCES = {"umas": [], "uma_count": 0, "cards": [], "card_count": 0}
# A hover card names a few of each and counts the rest; the Skills page lists all.
SOURCES_SHOWN = 4


def _inherited_owners(skill_ids):
    """{inherited copy's id: [the unique's UmaSkill rows]}, two queries.

    No outfit lists a unique's inherited copy (it is learnt from a parent), so
    the copy's card named no uma at all while its unique's named its owner:
    "two types of popup" (the team, board, 2026-11-19: "inherit should also
    include source umas"). The copy is paired with its unique by game id
    (INHERITED_OFFSET), the one link the game has.
    """
    copies = dict(
        Skill.objects.filter(pk__in=skill_ids, game_id__gte=900000, game_id__lt=1000000)
        .values_list("game_id", "pk")
    )
    if not copies:
        return {}
    rows = (
        UmaSkill.objects.filter(
            skill__game_id__in=[game_id - INHERITED_OFFSET for game_id in copies],
            source=UmaSkillSource.UNIQUE,
        )
        .select_related("uma", "skill")
        .order_by("uma__name", "uma_id")
    )
    owners = {}
    for row in rows:
        owners.setdefault(copies[row.skill.game_id + INHERITED_OFFSET], []).append(row)
    return owners


def _sources(skill_ids):
    """
    {skill id: where a player gets it}, a few queries for the whole guide:
    {"umas": [{"id", "name", "source", "level", "on_global"}], "uma_count",
     "cards": [{"id", "name", "source", "on_global"}], "card_count"}.
    Outfits and cards on global come first, so a player sees what they can get.
    `id` is the outfit's or card's row id, so a name in the card can open its
    own card (the team, board, 2026-11-19). A unique's inherited copy lists its
    unique's owners as `source: "inherited"` (_inherited_owners).
    """
    found = {}
    # Out on Global right now (global_release.py). The sort below is stable,
    # so the out ones move to the front and each half keeps the SQL order.
    out_umas, out_cards = released_umas(), released_cards()

    def entry(skill_id):
        return found.setdefault(skill_id, {"umas": [], "uma_count": 0, "cards": [], "card_count": 0})

    uma_rows = UmaSkill.objects.filter(skill_id__in=skill_ids).select_related("uma").order_by(
        "source", "uma__name",
    )
    for row in sorted(uma_rows, key=lambda row: row.uma_id not in out_umas):
        item = entry(row.skill_id)
        item["uma_count"] += 1
        if len(item["umas"]) < SOURCES_SHOWN:
            item["umas"].append({"id": row.uma_id, "name": row.uma.name, "source": row.source,
                                 "level": row.level, "on_global": row.uma_id in out_umas})
    for copy, rows in _inherited_owners(skill_ids).items():
        item = entry(copy)
        for row in sorted(rows, key=lambda row: row.uma_id not in out_umas):
            item["uma_count"] += 1
            if len(item["umas"]) < SOURCES_SHOWN:
                item["umas"].append({"id": row.uma_id, "name": row.uma.name, "source": "inherited",
                                     "level": None, "on_global": row.uma_id in out_umas})
    card_rows = SupportCardSkill.objects.filter(skill_id__in=skill_ids).select_related(
        "support_card",
    ).order_by("source", "support_card__name")
    for row in sorted(card_rows, key=lambda row: row.support_card_id not in out_cards):
        item = entry(row.skill_id)
        item["card_count"] += 1
        if len(item["cards"]) < SOURCES_SHOWN:
            item["cards"].append({"id": row.support_card_id, "name": row.support_card.name,
                                  "source": row.source, "on_global": row.support_card_id in out_cards})
    return found


def serialize_guide(guide, request=None, *, comment_counts=True, changelog=()):
    """The response body for one guide. `request` makes image URLs absolute.

    `guide` is a PvpGuide from guide_queryset(), or anything that reads like
    one: a player's posted guide is drawn through here from an in-memory
    stand-in (guide_gallery._standin), so it reads exactly as the site's guide
    does. `comment_counts=False` leaves the per-section counts out (a guide
    post has one thread, the post's). `changelog` is the guide's
    pvp_guide_changelog.public_entries, and nothing else: this body is cached
    and shared. A player's guide has none."""
    # JP-only skills on a guide are early access (pvp_guide_editing
    # .sees_jp_only_skills): everyone else gets the guide with global's skills
    # only. A skill that IS sent carries every fact of its card for everyone.
    jp_only = pvp_guide_editing.sees_jp_only_skills(getattr(request, "user", None))
    skill_rows = sorted(
        (row for row in guide.skill_recommendations.all() if jp_only or row.skill.is_on_global),
        key=_skill_key,
    )
    told = pvp_guide_changelog.for_reader(changelog, preview=jp_only)
    # The changelog's lines are read for mentions with the guide's own texts,
    # so a skill or an uma the guide no longer has still draws as a chip there.
    texts = [*_guide_texts(guide), *(line for entry in told for line in entry["lines"])]
    mentioned = _mentioned_skills(texts, None if jp_only else Skill.objects.on_global())
    skills = [row.skill for row in skill_rows] + list(mentioned.values())
    skill_ids = [skill.id for skill in skills]
    context = {
        "request": request,
        "unique_of": _unique_of(skill_ids),
        "unique_skill_of_uma": _unique_skill_of_uma(
            [row.uma_id for row in guide.uma_recommendations.all()]
        ),
        "versions": skill_families(skills),
        "total_costs": total_costs(skills),
        "text": skill_text.context_from_database(),
        "sources": _sources(skill_ids),
    }
    # resolve_names already picked one skill per written name (global's name,
    # then the translation, then an alias; lowest game id), so a duplicate
    # name resolves the same way on every request.
    mentions = {
        name: _SkillSerializer(skill, context=context).data for name, skill in mentioned.items()
    }

    def many(serializer, rows):
        return serializer(rows, many=True, context=context).data

    event_id = guide.champions_meeting_id or guide.league_of_heroes_id
    return {
        "event_type": guide.event_type,
        "event": event_id,
        "visibility": guide.visibility,
        "updated_at": serializers.DateTimeField().to_representation(guide.updated_at),
        "scenario": (
            _ScenarioSerializer(guide.scenario, context=context).data
            if guide.scenario_id else None
        ),
        "style_ranking": guide.style_ranking,
        "short_description": guide.short_description,
        "meta_analysis": guide.meta_analysis,
        "under_construction": guide.under_construction,
        "team_comps": many(_TeamCompSerializer, guide.team_comps.all()),
        "stat_configs": many(
            _StatConfigSerializer, sorted(guide.stat_configs.all(), key=_stat_key)
        ),
        "uma_recommendations": many(
            _UmaRecommendationSerializer,
            sorted(guide.uma_recommendations.all(), key=_uma_key),
        ),
        "skill_recommendations": many(_SkillRecommendationSerializer, skill_rows),
        "style_notes": many(
            _StyleNoteSerializer, sorted(guide.style_notes.all(), key=_by_style)
        ),
        "decks": many(_DeckSerializer, sorted(guide.decks.all(), key=_ordered_key)),
        # What changed in the guide, a sitting of edits at a time, newest first:
        # [{"changed_at", "lines"}].
        "changelog": told,
        # {lower-case name: skill} for every [[name]] in the guide's text and
        # its changelog.
        "skill_mentions": mentions,
        # {lower-case name: uma} for every ((name)) in it, the style ranking included.
        "uma_mentions": _mentioned_umas(texts, context),
        # {section: visible comments}, "" for the whole guide, so the tabs can
        # show counts without fetching every thread (views/gallery.py).
        "comment_counts": _comment_counts(guide) if comment_counts else {},
    }


def _comment_counts(guide):
    """Visible comments per section: not hidden, not "[deleted]", not by a
    blocked account, the rule a post's comment count keeps."""
    rows = (
        GalleryComment.objects.filter(guide=guide, is_hidden=False, is_deleted=False)
        .exclude(author__publishing_blocked=True)
        .values("section").annotate(n=Count("id")).values_list("section", "n")
    )
    return dict(rows)


@api_view(["GET"])
@permission_classes([permissions.AllowAny])
def pvp_guide_detail(request, kind, event_id):
    field = EVENT_FIELD_FOR_KIND.get(kind)
    if field is None:
        return Response(NOT_FOUND, status=404)

    # The guide row alone, one query, read FRESH on every request: it decides
    # who may read (never cached) and names the body that is current (its
    # version and updated_at are in the cache key). only() leaves the long
    # texts in the database; the full guide is read on a cache miss alone.
    guide = (
        PvpGuide.objects.filter(**{field: event_id})
        .only("id", "visibility", "version", "updated_at")
        .first()
    )
    if guide is None:
        return Response(NOT_FOUND, status=404)
    if not guide_access.can_read(request.user, guide):
        # A Private guide answers exactly like a missing one; a Supporters
        # guide says so, since the payload already told the page it exists.
        if guide.visibility == PvpGuideVisibility.SUPPORTERS:
            return Response(SUPPORTERS_ONLY, status=403)
        return Response(NOT_FOUND, status=404)

    # The key is taken ONCE, before any build, and the body is stored under
    # that same key (pvp_guide_cache.body_key says why).
    key = pvp_guide_cache.body_key(
        guide,
        pvp_guide_editing.sees_jp_only_skills(request.user),
        request.build_absolute_uri("/"),
    )
    body = pvp_guide_cache.read(key)
    if body is None:
        # Re-read under the lock: a thread that waited finds the stored bytes.
        with pvp_guide_cache.rebuild_lock:
            body = pvp_guide_cache.read(key)
            if body is None:
                body = _cacheable_body(guide.pk, request)
                if body is None:
                    # Deleted between the row read and the build.
                    return Response(NOT_FOUND, status=404)
                pvp_guide_cache.store(key, body)

    # The cached bytes are a JSON object with every key but the last one;
    # the live comment counts close it. Bytes already rendered, so a Response
    # (which serialises a dict) would undo the point of caching them.
    counts = json.dumps(_comment_counts(guide), separators=(",", ":")).encode()
    return HttpResponse(  # pylint: disable=http-response-with-content-type-json
        body[:-1] + b',"comment_counts":' + counts + b"}",
        content_type="application/json",
    )


def _cacheable_body(guide_id, request):
    """One guide's body as JSON bytes without `comment_counts`, which the view
    adds per request; None if the guide is gone. Rendered by DRF's own
    JSONRenderer, so the bytes are what Response() sent before the cache."""
    guide = guide_queryset().filter(pk=guide_id).first()
    if guide is None:
        return None
    body = serialize_guide(
        guide, request, comment_counts=False, changelog=pvp_guide_changelog.public_entries(guide),
    )
    del body["comment_counts"]
    return JSONRenderer().render(body)
