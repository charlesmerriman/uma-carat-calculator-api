import gzip
import re

from rest_framework.viewsets import ViewSet
from rest_framework.decorators import action
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework import permissions, status
from django.db import transaction
from django.db.models import Prefetch
from django.http import HttpResponse
from django.utils.cache import patch_vary_headers
from calculatorapi import career_periods, note_limits, plans, public_payload_cache
from calculatorapi.eligibility import build_first_jp_date_maps
from calculatorapi.hint_book_stock import stock_payload
from calculatorapi.ledger import (
    KIND_CHAMPIONS_MEETING,
    KIND_LEAGUE_OF_HEROES,
    build_income_ledger,
)
from calculatorapi.not_changed import answer_or_not_changed
from calculatorapi.predictions import (
    build_anniversary_event_date_map,
    build_daily_legend_race_date_map,
    build_effective_date_maps,
    build_scenario_date_map,

    resolve_event_dates,
    effective_sort_key,
    planned_effective_start,
)
from calculatorapi.models import (
    CharacterNicknames,
    CalculationConstants, Plan,
    ClubRank, TeamTrialsRank, ChampionsMeetingRank, LeagueOfHeroesRank,
    UserPlannedBanner, UserPlannedPurchase, UserStepUpSelection,
    BannerUma, BannerSupport, BannerStepUp,
    ChampionsMeeting, LeagueOfHeroes, BannerTimeline, StoryEvent, EventKind, EventKindSchedule,
    AnniversaryEvent, Scenario,
    DailyLegendRaceRelease, DailyLegendRaceUma,
    UmasOnUmaBanner, SupportsOnSupportBanner,
)
from calculatorapi.models.banner_step_up import KIND_SCOUT, KIND_STAMP, KIND_STEP_UP
from calculatorapi.views.rank_viewsets import (
    ClubRankSerializer,
    TeamTrialsRankSerializer,
    ChampionsMeetingRankSerializer,
    LeagueOfHeroesRankSerializer,
)
from calculatorapi.views.user_planned_banner import UserPlannedBannerSerializer
from calculatorapi.views.income_profile import stats_serializer
from calculatorapi.views.banner_uma import BannerUmaSerializer
from calculatorapi.views.banner_support import BannerSupportSerializer
from calculatorapi.views.banner_step_up import BannerStepUpCatalogueSerializer
from calculatorapi.views.champions_meeting import ChampionsMeetingSerializer
from calculatorapi.views.league_of_heroes import LeagueOfHeroesSerializer
from calculatorapi.views.pvp_guide import annotate_has_guide
from calculatorapi.views.banner_timeline import BannerTimelineForViewingSerializer
from calculatorapi.views.anniversary_event import AnniversaryEventSerializer
from calculatorapi.views.scenario import ScenarioSerializer
from calculatorapi.views.story_event import StoryEventSerializer, story_event_queryset
from calculatorapi.timeline_visibility import banner_placements, optional_events
from calculatorapi.views.legend_race_event import legend_race_event_payload, legend_race_event_queryset
from calculatorapi.views.daily_legend_race import DailyLegendRaceReleaseSerializer
from calculatorapi.views.ledger import IncomeLedgerRowSerializer
from calculatorapi.views.calculation_constants import CalculationConstantsSerializer
from calculatorapi.views.user_planned_purchase import UserPlannedPurchaseSerializer
from calculatorapi.views.user_step_up_selection import UserStepUpSelectionSerializer
from calculatorapi.views.user_legend_race_mark import (
    replace_legend_race_marks, serialize_legend_race_marks,
)
from calculatorapi.views.star_pieces import NO_STAR_PIECES, serialize_star_pieces
from calculatorapi.views.user_campaign_note import (
    replace_campaign_notes, serialize_campaign_notes,
)
from calculatorapi.views.plan import PlanSerializer
from calculatorapi.views.user_rows import replace_user_rows

# A support banner's links with their cards, in the order they were added: what
# serialize_rate_ups (views/banner_timeline.py) reads to split a banner's SSRs
# from its SR and R rate-ups, so every support banner Prefetch uses it.
SUPPORT_LINKS = SupportsOnSupportBanner.objects.select_related("support_card").order_by("id")


def _planned_banner_kind_rank(planned_banner):
    """Tie-break for two planned rows sharing a start date.

    A campaign routinely opens several banners on one instant, and the plan is
    sorted by resolved start date alone -- so tied rows fall back to whatever
    order the queryset returned them in (effectively primary key, i.e. the order
    the user happened to add them). The client re-sorts on every edit, so
    without a matching rank here the sheet appears to reshuffle itself the next
    time the user reloads.

    The order is Uma -> Support -> Step-Up Uma -> Step-Up Support -> Scout Uma
    -> Scout Support -> Stamp Uma -> Stamp Support. The step-up split reads `BannerStepUp.card_type` and
    `kind`, which is why this cannot be expressed
    as `Meta.ordering` or an `order_by`: the discriminator lives one FK away on
    whichever of the three targets is set, and the primary key is a resolved
    date map that is computed in Python anyway.

    MUST stay in step with `plannedBannerOrderRank` in
    `frontend/src/utils/bannerHelpers.ts`.
    """
    if planned_banner.banner_uma_id is not None:
        return 0
    if planned_banner.banner_support_id is not None:
        return 1
    if planned_banner.banner_step_up_id is not None:
        first = {KIND_STEP_UP: 2, KIND_SCOUT: 4, KIND_STAMP: 6}[planned_banner.banner_step_up.kind]
        return first if planned_banner.banner_step_up.card_type == "uma" else first + 1
    # Unreachable while exactly_one_banner_target holds, but a row with no
    # target sorts last rather than raising.
    return 8


def _stored_selection_pairs(user):
    """{(banner_step_up_id, "uma"|"support", card_id)} the user already had saved.

    The grandfathering set for step-up selection eligibility. One values_list
    query; a card FK that has gone null (its card was deleted) contributes
    nothing, which is right -- there is no pairing left to grandfather.
    """
    pairs = set()
    rows = UserStepUpSelection.objects.filter(user=user).values_list(
        "banner_step_up_id", "uma_id", "support_id"
    )
    for step_up_id, uma_id, support_id in rows:
        if uma_id is not None:
            pairs.add((step_up_id, "uma", uma_id))
        elif support_id is not None:
            pairs.add((step_up_id, "support", support_id))
    return pairs


def _body_rows(data, key, user):
    """The body's rows for one collection. A step-up pick that leaves
    `later_pick` out carries what is stored for its card.

    Only a tab loaded before that column existed leaves it out, and its first
    save after ANY edit resends every pick (the web's performSave). The rows
    are recreated from the body (replace_user_rows), so without this, changing
    a carat balance in that tab would wipe the later picks made in another.
    A body from a current tab names the key on every row and costs no query.
    """
    rows = data.get(key)
    if key != "user_step_up_selection_data" or not rows or all("later_pick" in row for row in rows):
        return rows
    stored = {
        (str(step_up_id), str(uma_id), str(support_id)): later_pick
        for step_up_id, uma_id, support_id, later_pick in UserStepUpSelection.objects
        .filter(user=user, later_pick__isnull=False)
        .values_list("banner_step_up_id", "uma_id", "support_id", "later_pick")
    }
    # Popped, so two rows naming one card can't both claim its climb.
    return [
        row if "later_pick" in row else {
            **row,
            "later_pick": stored.pop(
                tuple(str(row.get(key)) for key in ("banner_step_up", "uma", "support")), None
            ),
        }
        for row in rows
    ]


def _save_stats(data, plan):
    """Write the body's stats, if any, to the PLAN's target: the account row, or
    the plan's own income profile. The body already names the plan beside the
    stats, so the two can never disagree about which block is being written.
    Returns an error Response or None."""
    if not data:
        return None
    serializer = stats_serializer(plans.stats_target(plan), data=data, partial=True)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    serializer.save()
    return None


def _save_contexts(data, user):
    """{collection key: serializer context} for the collections that take one,
    each None when the body leaves that collection out.

    The step-up picks' context is snapshotted BEFORE any collection is
    written, because replace_user_rows deletes the user's existing selections
    before recreating them: read afterwards, every pick would look new. See
    UserStepUpSelectionSerializer._validate_eligibility for why grandfathering
    the stored set is what stops a corrected cutoff from 400ing an untouched
    plan. Purchases check a selector's pick against the same eligibility maps,
    read from the cache (first_jp_date_maps).
    """
    selection_context = None
    if data.get("user_step_up_selection_data") is not None:
        selection_context = {
            "stored_pairs": _stored_selection_pairs(user),
            "first_jp_dates": first_jp_date_maps(),
        }
    purchase_context = None
    if data.get("user_planned_purchase_data") is not None:
        purchase_context = {"first_jp_dates": first_jp_date_maps()}
    return {
        "user_step_up_selection_data": selection_context,
        "user_planned_purchase_data": purchase_context,
    }


def build_user_context():
    """The three lookups the user-scoped collections need, and nothing else.

    A signed-in request still has to order its planned banners by resolved
    banner date and its planned purchases by resolved campaign date, and to
    resolve selector eligibility on the cards nested inside a planned row --
    none of which the cached public bytes carry in usable form.

    _build_public_payload() derives the same three while assembling the
    catalogue and passes its own down; this exists for the cache-HIT path,
    where none of that work has happened. Six queries against a payload that
    would otherwise cost hundreds.
    """
    date_maps = build_effective_date_maps()
    emap = date_maps[BannerTimeline]
    # banner_links only: build_anniversary_event_date_map spans a campaign's
    # banner "Parts" to date it, and reads nothing off products.
    anniversary_emap = build_anniversary_event_date_map(
        AnniversaryEvent.objects.prefetch_related("banner_links"), emap
    )
    uma_first_jp_dates, support_first_jp_dates = build_first_jp_date_maps()
    return emap, anniversary_emap, {
        "uma_first_jp_dates": uma_first_jp_dates,
        "support_first_jp_dates": support_first_jp_dates,
    }


def user_context():
    """build_user_context(), cached: what signed-in requests call.

    Its eight queries (~6ms locally) read only catalogue tables and nothing
    about the viewer or the date, so every signed-in /calculator-data load and
    every plan switch was building the same answer. It is kept beside the
    payload and dropped with it (public_payload_cache.USER_CONTEXT_KEY).

    No rebuild lock, unlike the payload: a miss costs ~6ms and well under a
    megabyte, so two threads occasionally building it together is cheaper than
    making one wait.
    """
    context = public_payload_cache.read_user_context()
    if context is None:
        context = build_user_context()
        public_payload_cache.store_user_context(context)
    return context


def first_jp_date_maps():
    """(uma_map, support_map), the selector-eligibility maps, from the cached
    user_context() instead of two fresh aggregate queries.

    Saves validate step-up picks and selector purchases against these maps, and
    used to rebuild them every time: pg_stat_statements put those two queries
    at the top of the database's total time for October (1,240,706 runs each,
    ~6,100 s together), because every auto-save carries the step-up picks. They
    read only catalogue tables, so the cached copy, dropped with the payload on
    any catalogue edit, is exactly as fresh as what signed-in loads already use.
    """
    card_context = user_context()[2]
    return card_context["uma_first_jp_dates"], card_context["support_first_jp_dates"]


def planned_banners_in_order(rows, *, emap):
    """Planned rows in the order the planner renders them: resolved start
    date, then kind (_planned_banner_kind_rank). `rows` must select_related
    the three banner FKs, which both keys read.

    Shared by serialize_planned_banners() and the share routes
    (views/plan_public.py), so a shared plan's landing card lists its banners
    in the same order its owner sees them.
    """
    return sorted(
        rows,
        key=lambda pb: (
            effective_sort_key(planned_effective_start(pb, emap)),
            _planned_banner_kind_rank(pb),
        ),
    )


def serialize_planned_banners(plan, *, emap, card_context):
    """One plan's banner rows, date-sorted and serialized.

    Shared by GET /calculator-data (the active plan) and GET /plans/<id> (the
    plan being switched to), so a row looks identical whichever route served
    it and the client needs one type for both.
    """
    planned_banners = planned_banners_in_order(
        UserPlannedBanner.objects.filter(plan=plan).select_related(
            "banner_uma__banner_timeline",
            "banner_support__banner_timeline",
            "banner_step_up__banner_timeline",
            "banner_step_up__anniversary_event",
        # UserPlannedBannerSerializer nests BannerUma/BannerSupportSerializer,
        # so a signed-in user pays the same M2M N+1 as the catalogue does --
        # once per planned row rather than once per banner, but same cause.
        ).prefetch_related(
            "banner_uma__umas",
            "banner_uma__umasonumabanner_set",
            # The card rides on the link (serialize_rate_ups splits SSRs from
            # SRs and Rs by it); one query, never one per row.
            Prefetch(
                "banner_support__supportsonsupportbanner_set",
                queryset=SUPPORT_LINKS,
            ),
        ),
        emap=emap,
    )
    return UserPlannedBannerSerializer(
        planned_banners, many=True,
        # No "request" in context on purpose: with it, DRF's ImageField
        # emits absolute URLs via request.build_absolute_uri(), which
        # behind the prod reverse proxy point at the wrong (internal/http)
        # host and break the nested banner images. Every other serializer
        # omits request and emits relative /media/... URLs that the
        # frontend/ingress resolves correctly — keep this one consistent.
        context={"effective_dates": emap, **card_context},
    ).data


def serialize_planned_purchases(scope, *, anniversary_emap):
    """One stats block's planned purchases, date-sorted and serialized.

    `scope` is plans.purchase_scope(plan). Shared by GET /calculator-data (the
    active plan's block) and GET /plans/<id> (the plan being switched to), so
    a switch delivers the purchases with the stats and the rows, and the
    client stores all three with the same code.
    """
    # Ordered by their campaign's resolved start so the planner renders
    # chronologically without re-deriving dates client-side.
    planned_purchases = sorted(
        UserPlannedPurchase.objects.filter(**scope).select_related(
            "product__anniversary_event"
        ),
        key=lambda pp: effective_sort_key(
            anniversary_emap.get(pp.product.anniversary_event_id)
        ),
    )
    return UserPlannedPurchaseSerializer(planned_purchases, many=True).data


# The keys _build_user_payload() returns. The cached signed-in "head" is the
# public payload WITHOUT these, and a signed-in response appends the user's own
# (public_payload_cache.signed_in_gzip), so a key returned there but missing
# here would be sent twice. A test holds the two together.
USER_PAYLOAD_KEYS = frozenset({
    "user_plans",
    "active_plan_id",
    "user_planned_banner_data",
    "user_planned_purchase_data",
    "user_campaign_note_data",
    "user_step_up_selection_data",
    "user_legend_race_mark_data",
    "user_star_piece_data",
    "user_stats_data",
})


def _build_user_payload(user, *, emap, anniversary_emap, card_context):
    """The user-owned half of the response, serialized, for stitching onto the
    cached public payload. Every key here MUST be in USER_PAYLOAD_KEYS and also
    appear in _build_public_payload()'s response dict with its guest value, or a
    signed-in response and a guest one would carry different keys.

    Planned banners are the ACTIVE PLAN's, and so are the stats, the
    purchases and the campaign notes: a plan reads either the account's own or its income profile's
    (plans.stats_target, plans.purchase_scope). Step-up selections, Legend
    Race marks and Star Pieces belong to the account and are the same whichever plan is open --
    see models/plan.py for why the line falls there.
    """
    # Creates the account's first plan if it has none, so everything below can
    # assume one exists. A write on a GET, deliberately: see get_active_plan.
    # The list and the active plan come from ONE read (plans.plans_with_active),
    # and a first plan it just created is in the list.
    user_plans, active_plan = plans.plans_with_active(user)
    # The plan was read by `user=user`, so its owner IS this user, whose row
    # this request's sign-in lookup loaded a moment ago. Saying so here keeps
    # stats_target() and purchase_scope() below from fetching that same row a
    # second time through `plan.user` (one round trip less per signed-in load).
    # Read-only: nothing on this path saves the plan or the user.
    active_plan.user = user

    # Ordered by the model's own Meta.ordering (banner, then slot) so the client
    # can render the ten slots without re-sorting. Cards are joined for nothing
    # here -- only ids are serialized -- so this stays a single query.
    step_up_selections = UserStepUpSelection.objects.filter(user=user)

    return {
        "user_plans": PlanSerializer(user_plans, many=True).data,
        "active_plan_id": active_plan.id,
        "user_planned_banner_data": serialize_planned_banners(
            active_plan, emap=emap, card_context=card_context
        ),
        "user_planned_purchase_data": serialize_planned_purchases(
            plans.purchase_scope(active_plan), anniversary_emap=anniversary_emap
        ),
        "user_campaign_note_data": serialize_campaign_notes(
            plans.purchase_scope(active_plan)
        ),
        "user_step_up_selection_data": UserStepUpSelectionSerializer(
            step_up_selections, many=True
        ).data,
        "user_legend_race_mark_data": serialize_legend_race_marks(user),
        "user_star_piece_data": serialize_star_pieces(user),
        "user_stats_data": stats_serializer(plans.stats_target(active_plan)).data,
    }


# The same test Django's own GZipMiddleware uses. It ignores q-values, so a
# client sending "gzip;q=0" would still get gzip; no browser or proxy does.
_ACCEPTS_GZIP = re.compile(r"\bgzip\b")


def _payload_response(request, gzipped):
    """A gzipped /calculator-data body as the HTTP response, compressed when allowed.

    Used for both the guest's cached bytes and a signed-in user's stitched
    ones. Every browser, and Cloudflare in front of the ingress, sends
    `Accept-Encoding: gzip`, so in production the bytes go out untouched.
    Cloudflare may re-encode them as brotli for the browser, which is its CPU,
    not ours. Anything that does not ask for gzip (curl without --compressed,
    the test client) gets them decompressed.
    """
    # HttpResponse, not the JsonResponse pylint suggests: JsonResponse
    # serializes a dict, and the whole point is that these bytes already are.
    # pylint: disable=http-response-with-content-type-json
    if _ACCEPTS_GZIP.search(request.META.get("HTTP_ACCEPT_ENCODING", "")):
        response = HttpResponse(gzipped, content_type="application/json")
        response["Content-Encoding"] = "gzip"
    else:
        response = HttpResponse(gzip.decompress(gzipped), content_type="application/json")
    # The same URL now answers in two encodings, so any cache between here and
    # the browser has to key on the request's Accept-Encoding. Patched, not
    # set: DRF adds `Accept` and corsheaders adds `origin` after this returns.
    patch_vary_headers(response, ("Accept-Encoding",))
    return response


def _compressed(payload):
    """One shape of the public payload, ready to store.

    Rendered twice, once per rebuild: the full guest response, and the "head"
    signed-in responses are stitched onto, which leaves the user keys to them.
    """
    head = {k: v for k, v in payload.items() if k not in USER_PAYLOAD_KEYS}
    return public_payload_cache.compressed(JSONRenderer().render(payload), JSONRenderer().render(head))


class CalculatorViewSet(ViewSet):
    def get_permissions(self):
        # GET serves mostly reference data, so guests may read it; the PATCH
        # writes to request.user's rows and stays account-only.
        if self.action == "get_calculator_data":
            return [permissions.AllowAny()]
        return [permissions.IsAuthenticated()]

    @action(detail=False, methods=["get"], url_path="calculator-data")
    def get_calculator_data(self, request):
        """The app's hot route: everything under /app blocks on it.

        Served from calculatorapi/public_payload_cache.py, because the expensive
        part of this response is identical for every visitor -- the catalogue
        below serializes ~900 nested cards twice over and none of it is
        per-user. On a cache hit neither branch runs a single catalogue query:
        a guest is answered straight from the cached bytes, and a signed-in user
        has only their own user-scoped keys read and stitched onto them.

        A browser that already holds this exact answer is told so and sent no
        body (calculatorapi/not_changed.py). `?timeline=refs` asks for the
        smaller shape ("TWO SHAPES OF ONE ANSWER" in public_payload_cache).
        """
        entry = public_payload_cache.read_entry()
        if entry is None:
            # One rebuild at a time (public_payload_cache.rebuild_lock). The
            # second read is the point: a thread that waited on the lock finds
            # the payload the first thread just stored and skips the rebuild.
            with public_payload_cache.rebuild_lock:
                entry = public_payload_cache.read_entry()
                if entry is None:
                    payload = self._build_public_payload()
                    refs = {
                        **payload,
                        "banner_timeline_data": public_payload_cache.banner_refs(payload["banner_timeline_data"]),
                    }
                    entry = public_payload_cache.store(nested=_compressed(payload), refs=_compressed(refs))
        shape = entry.refs if request.query_params.get("timeline") == "refs" else entry.nested

        # A guest is answered with the cached bytes exactly as stored. This
        # used to json.loads them and let DRF render them straight back to the
        # same JSON, on the theory that it cost "single-digit milliseconds".
        # Measured on 2026-10-14 it was 12.5ms and a 9MB burst of objects per
        # request locally (several times that on the production shared vCPU),
        # and a banner-launch crowd of guests running it at once pinned the CPU
        # and ran the instance out of memory. Sending the bytes costs 0.04ms.
        # What it gives up: DRF's content negotiation (there is only one
        # renderer anyway) and `.data` on the test client, so these tests read
        # `res.json()`.
        if not request.user.is_authenticated:
            return answer_or_not_changed(
                request, shape.guest_tag, lambda: _payload_response(request, shape.guest_gzip)
            )

        # A signed-in user's own ~9KB is the only part rendered and compressed
        # here; it is stitched onto the cached catalogue as it stands. Until
        # 2026-10-27 this parsed the whole catalogue back into Python and
        # re-rendered it (~36ms, ~10MB, 1.27MB sent uncompressed) for the same
        # guest-shaped reason as above. See "STITCHING" in public_payload_cache.
        emap, anniversary_emap, card_context = user_context()
        user_payload = _build_user_payload(
            request.user,
            emap=emap,
            anniversary_emap=anniversary_emap,
            card_context=card_context,
        )
        user_json = JSONRenderer().render(user_payload)
        return answer_or_not_changed(
            request,
            public_payload_cache.signed_in_tag(shape, user_json),
            lambda: _payload_response(request, public_payload_cache.signed_in_gzip(shape, user_json)),
        )

    def _build_public_payload(self):
        """Assemble the visitor-independent half of /calculator-data.

        Runs only on a cache miss. Everything it touches is content an admin
        edits, never anything about the requesting user -- which is what lets
        the result be shared by everyone until a write invalidates it.
        """
        # pylint: disable=too-many-locals
        #
        # This endpoint's job IS to assemble the whole payload: every local is a
        # named section of the response, and most carry a comment explaining
        # which anchor resolved its dates. Splitting it to satisfy a locals
        # count would scatter that reasoning across helpers that each run once,
        # in order, and would touch the app's most-used public route for no
        # behavioural gain.
        club_rank_data = ClubRank.objects.all()
        team_trials_rank_data = TeamTrialsRank.objects.all()
        # Each rank's payouts from a later event on, one query per kind.
        champions_meeting_rank_data = ChampionsMeetingRank.objects.prefetch_related("rewards")
        league_of_heroes_rank_data = LeagueOfHeroesRank.objects.prefetch_related("rewards")

        # Resolve every timeline's effective (confirmed-or-predicted) global
        # dates once. Banner ordering now keys off these resolved dates rather
        # than a DB column, so we sort in Python (the sets are small). Champions
        # Meetings and League of Heroes events get their own maps — each content
        # type predicts against its own anchor, so rows are never mixed.
        # Resolved together in one call because schedule offsets DO span content
        # types (one shared calendar) — see schedule_offsets.apply_schedule_offsets.
        # The career campaigns ride along as events do, moved by the calendar
        # and moving nothing on it (career_periods.py).
        date_maps = build_effective_date_maps(events=career_periods.awaiting_global())
        emap = date_maps[BannerTimeline]
        cm_emap = date_maps[ChampionsMeeting]
        loh_emap = date_maps[LeagueOfHeroes]

        # prefetch_related on the M2M is what keeps this ONE query for every
        # card rather than one per banner: BannerUmaSerializer nests
        # `umas`/`support_cards`, so without it DRF walks the relation per row
        # and the endpoint costs ~340 extra round trips. Cheap on SQLite,
        # ~6ms each against the networked prod Postgres.
        banner_uma_data = sorted(
            BannerUma.objects.select_related("banner_timeline").prefetch_related(
                "umas", "umasonumabanner_set"
            ),
            key=lambda b: effective_sort_key(emap.get(b.banner_timeline_id)),
        )
        banner_support_data = sorted(
            BannerSupport.objects.select_related("banner_timeline").prefetch_related(
                Prefetch("supportsonsupportbanner_set", queryset=SUPPORT_LINKS)
            ),
            key=lambda b: effective_sort_key(emap.get(b.banner_timeline_id)),
        )
        # Sorted through the same emap as its two peers — a step-up dates itself
        # off an ordinary BannerTimeline (its campaign's Part 2), so it needs no
        # prediction of its own. anniversary_event is joined for the cutoff the
        # serializer folds in.
        banner_step_up_data = sorted(
            BannerStepUp.objects.select_related(
                "banner_timeline", "anniversary_event"
            ).prefetch_related("game_banners"),
            key=lambda b: effective_sort_key(emap.get(b.banner_timeline_id)),
        )
        # Campaigns own no dates — resolved by spanning the BannerTimeline parts
        # they link to, reusing the emap above rather than predicting afresh.
        anniversary_event_data = AnniversaryEvent.objects.prefetch_related(
            "banner_links", "products"
        )
        anniversary_emap = build_anniversary_event_date_map(
            anniversary_event_data, emap
        )
        anniversary_event_data = sorted(
            anniversary_event_data,
            key=lambda ev: effective_sort_key(anniversary_emap.get(ev.id)),
        )
        # Scenarios borrow their launch banner's START and nothing else — they
        # have no end date at all, so they resolve through their own map rather
        # than the campaign one. select_related is not needed: the resolver reads
        # banner_timeline_id off the row and looks it up in the emap.
        scenario_data = Scenario.objects.all()
        scenario_emap = build_scenario_date_map(scenario_data, emap)
        scenario_data = sorted(
            scenario_data,
            key=lambda sc: effective_sort_key(scenario_emap.get(sc.id)),
        )
        # Daily legend race batches: the same start-only shape as a scenario,
        # plus each release's own day offset. The junction rows are prefetched
        # with their uma joined, so every release's umas cost ONE query in
        # total; the select_related must live in this Prefetch, not in the
        # serializer (see BannerUmaNestedSerializer.get_umas).
        #
        # A release with no banner is TENTATIVE: entered before the timeline
        # has a banner for it. It is sent with a null start and the Legend
        # Races tab lists it as such, with no date. One with no banner AND no
        # umas is a draft with nothing to show, so it is not sent; that is
        # decided here and not on the client, because this payload is public.
        #
        # order_by("id") so the tentative ones, which all tie on "no date" in
        # the sort below, come out in the order they were entered. Python's
        # sort is stable, so it keeps that order among ties.
        releases = DailyLegendRaceRelease.objects.order_by("id").prefetch_related(
            Prefetch(
                "uma_links",
                queryset=DailyLegendRaceUma.objects.select_related("uma"),
            )
        )
        daily_legend_race_data = [
            release for release in releases
            # .all() reads the prefetch cache here; .exists() would re-query.
            if release.banner_timeline_id is not None or release.uma_links.all()
        ]
        daily_legend_race_emap = build_daily_legend_race_date_map(
            daily_legend_race_data, emap
        )
        daily_legend_race_data = sorted(
            daily_legend_race_data,
            key=lambda rel: effective_sort_key(daily_legend_race_emap.get(rel.id)),
        )

        # Story events: the row under a banner on the Timeline, with the free
        # card(s) the event gives. Never eligibility (story_event.py says why;
        # income comes from the same rows through the ledger). Only
        # events with a banner are sent, since the Timeline places them by it.
        # Any event an editor shows (notes/carat-data-sheet-plan.md, PR 6):
        # a built-in kind takes its banner's dates, a newer kind its own
        # (resolve_event_dates), and each sits under the banner running at its
        # start when it has no banner of its own. One that cannot be placed is
        # not sent: the Timeline draws events under banner cards only.
        event_kinds = {kind.slug: kind for kind in EventKind.objects.all()}

        def story_event_rows(events):
            events = list(events)
            dates = resolve_event_dates(events)
            placements = banner_placements(events, dates, emap)
            placed = sorted(
                (event for event in events if event.id in placements),
                key=lambda ev: effective_sort_key(dates.get(ev.id)),
            )
            return StoryEventSerializer(
                placed, many=True,
                context={"effective_dates": dates, "placements": placements, "kinds": event_kinds},
            ).data

        # Legend Race events: their place is the Legend Races page, never the
        # Timeline (notes/carat-data-sheet-plan.md, PR 7).
        legend_race_events = list(legend_race_event_queryset())
        legend_race_dates_map = resolve_event_dates(legend_race_events)
        legend_race_event_data = legend_race_event_payload(
            legend_race_events, legend_race_dates_map,
            placements=banner_placements(legend_race_events, legend_race_dates_map, emap))

        # Selector eligibility keys off each card's earliest JP banner. Built
        # once here and handed to every serializer that nests a card, because
        # resolving it per card would be an N+1 across the whole catalogue.
        uma_first_jp_dates, support_first_jp_dates = build_first_jp_date_maps()
        card_context = {
            "uma_first_jp_dates": uma_first_jp_dates,
            "support_first_jp_dates": support_first_jp_dates,
        }

        champions_meeting_data = sorted(
            # select_related: each event sends its course (views/race_course.py).
            annotate_has_guide(ChampionsMeeting.objects.select_related("course")),
            key=lambda cm: effective_sort_key(cm_emap.get(cm.id)),
        )
        league_of_heroes_event_data = sorted(
            # select_related: each event sends its course (views/race_course.py).
            annotate_has_guide(LeagueOfHeroes.objects.select_related("course")),
            key=lambda loh: effective_sort_key(loh_emap.get(loh.id)),
        )
        banner_timeline_data = sorted(
            BannerTimeline.objects.prefetch_related(
                # The nested serializers walk the JUNCTION rows (they need
                # `recommendation`, which lives on the through model), so it is
                # the junction sets that must be prefetched -- prefetching
                # "uma_banners" alone leaves the cards themselves an N+1.
                # select_related("uma") rides along inside the Prefetch so the
                # card arrives on the same query; it CANNOT go in the serializer,
                # because select_related() on a related manager builds a fresh
                # queryset and silently bypasses this cache.
                # -> BannerUmaNestedSerializer.get_umas in views/banner_timeline.py
                Prefetch(
                    "uma_banners__umasonumabanner_set",
                    queryset=UmasOnUmaBanner.objects.select_related("uma"),
                ),
                Prefetch(
                    "support_banners__supportsonsupportbanner_set",
                    queryset=SUPPORT_LINKS,
                ),
                # Prefetched so the attached-campaign strip costs no extra query
                # per banner (195 rows would otherwise be 195 lookups).
                "anniversary_links__anniversary_event",
                # Same reason: the step-up chip would otherwise be one lookup
                # per timeline row.
                Prefetch("step_up_banners", queryset=BannerStepUp.objects.filter(is_shown=True)),
            ),
            key=lambda t: effective_sort_key(emap.get(t.id)),
        )

        # The income ledger: every reward instant on one flat, date-sorted
        # timeline, which the projection queries for cumulative totals instead of
        # accruing income window by window. Built from the querysets and date maps
        # already in hand above — no extra queries, and no prediction of its own.
        # Event income is the events themselves, each paid on the days the game
        # pays it.
        income_ledger = build_income_ledger(
            **_income_from_events(),
            race_sources=(
                (KIND_CHAMPIONS_MEETING, champions_meeting_data, cm_emap),
                (KIND_LEAGUE_OF_HEROES, league_of_heroes_event_data, loh_emap),
            ),
        )

        response = {
            "club_rank_data": ClubRankSerializer(club_rank_data, many=True).data,
            "team_trials_rank_data": TeamTrialsRankSerializer(team_trials_rank_data, many=True).data,
            "champions_meeting_rank_data": ChampionsMeetingRankSerializer(champions_meeting_rank_data, many=True).data,
            "league_of_heroes_rank_data": LeagueOfHeroesRankSerializer(league_of_heroes_rank_data, many=True).data,
            "banner_uma_data": BannerUmaSerializer(
                banner_uma_data, many=True,
                context={"effective_dates": emap, **card_context}
            ).data,
            "banner_support_data": BannerSupportSerializer(
                banner_support_data, many=True,
                context={"effective_dates": emap, **card_context}
            ).data,
            # What players can choose from, and apart from it the ones an editor
            # hid. A signed-in row carries its own banner, but a guest's row, a
            # shared plan and a posted one are ids the client looks up, so a
            # hidden banner still has to be findable. Its own key, so a list of
            # choices can't show one by forgetting to filter.
            "banner_step_up_data": BannerStepUpCatalogueSerializer(
                [banner for banner in banner_step_up_data if banner.is_shown], many=True,
                context={"effective_dates": emap}
            ).data,
            "banner_step_up_hidden_data": BannerStepUpCatalogueSerializer(
                [banner for banner in banner_step_up_data if not banner.is_shown], many=True,
                context={"effective_dates": emap}
            ).data,
            # The guest values. A signed-in request overwrites all of them from
            # _build_user_payload() after this dict comes back out of the cache;
            # they are spelled out here so the CACHED bytes are already a
            # complete, correct guest response and can be returned untouched.
            # A guest has one unnamed in-memory plan, hence no list and no id.
            "user_plans": [],
            "active_plan_id": None,
            "user_planned_banner_data": [],
            "user_planned_purchase_data": [],
            "user_campaign_note_data": [],
            "user_step_up_selection_data": [],
            "user_legend_race_mark_data": [],
            "user_star_piece_data": NO_STAR_PIECES,
            "anniversary_event_data": AnniversaryEventSerializer(
                anniversary_event_data, many=True,
                context={"effective_dates": anniversary_emap}
            ).data,
            "scenario_data": ScenarioSerializer(
                scenario_data, many=True,
                context={"effective_dates": scenario_emap}
            ).data,
            "daily_legend_race_data": DailyLegendRaceReleaseSerializer(
                daily_legend_race_data, many=True,
                context={"effective_dates": daily_legend_race_emap}
            ).data,
            "legend_race_event_data": legend_race_event_data,
            "story_event_data": story_event_rows(story_event_queryset()),
            # The events a reader can switch on, kind by kind, in the
            # Timeline's filter (timeline_visibility.optional_events).
            "optional_story_event_data": story_event_rows(story_event_queryset(optional_events())),
            "champions_meeting_data": ChampionsMeetingSerializer(
                champions_meeting_data, many=True, context={"effective_dates": cm_emap}
            ).data,
            "league_of_heroes_event_data": LeagueOfHeroesSerializer(
                league_of_heroes_event_data, many=True, context={"effective_dates": loh_emap}
            ).data,
            "income_ledger": IncomeLedgerRowSerializer(income_ledger, many=True).data,
            # When a career costs half the TP or its races pay more. The same
            # for everybody: the player's own numbers are applied client-side.
            "career_periods": career_periods.career_periods(
                banner_timeline_data, emap, date_maps[StoryEvent]
            ),
            # Every tunable number the projection uses. Served on each request so
            # an admin edit takes effect on the next page load without a deploy.
            "calculation_constants": CalculationConstantsSerializer(
                CalculationConstants.load()
            ).data,
            # The hint books no event pays (shops, Training Pass, transfers), from
            # each day the amounts change. The events' are on the ledger's rows.
            "hint_book_stock_data": stock_payload(),
            "user_stats_data": None,
            # The names players call a character by, which the planner's,
            # Timeline's, Legend Races' and Selectors' searches match by
            # character id and nothing shows (models/character_nicknames.py).
            "character_nicknames": CharacterNicknames.as_map(),
            "banner_timeline_data": BannerTimelineForViewingSerializer(
                banner_timeline_data, many=True,
                context={"effective_dates": emap, **card_context}
            ).data,
        }

        return response

    @action(detail=False, methods=["patch"], url_path="calculator-data")
    def update_calculator_data(self, request):
        # Wrap everything in a transaction so a mid-update failure doesn't leave
        # stats saved but banners half-updated (or vice versa).
        #
        # set_rollback is load-bearing: `return`ing a Response from inside an
        # atomic block exits the context manager NORMALLY, so Django commits.
        # Without this the rejected half of a partly-invalid PATCH would be
        # rolled back but the accepted half would persist -- which is exactly
        # the state this transaction exists to prevent.
        with transaction.atomic():
            notes = note_limits.NoteCheck(request.user, request.data.get("note_pass"))
            error = self._apply_updates(request, notes)
            if error is not None:
                transaction.set_rollback(True)
                return error

        return Response(
            {"message": "Data updated successfully", **notes.answer()}, status=status.HTTP_200_OK
        )

    @staticmethod
    def _apply_updates(request, notes):
        """Apply every section of the PATCH body. Returns an error Response or None.
        `notes` (note_limits.NoteCheck) collects the notes it had to refuse.

        Order matters only in that stats are cheapest to validate; all three
        sections stand or fall together via the caller's transaction.
        """
        user = request.user

        # WHICH PLAN the banner rows belong to. The body says; the server never
        # guesses for a client that knows about plans. replace_user_rows
        # deletes every row the body does not name, and auto-save fires five
        # seconds after the last edit -- so "whatever plan is active when the
        # save arrives" would let someone who edits plan A and switches to B
        # inside that window have A's rows written over B's.
        #
        # An ABSENT plan_id means the active plan. That exists for one case: a
        # tab left open across the deploy that introduced plans. Its bundle has
        # never heard of them and the account then has exactly one.
        plan_id = request.data.get("plan_id")
        try:
            plan = (
                plans.get_active_plan(user) if plan_id is None
                else plans.get_owned_plan(user, plan_id)
            )
            # Before anything is written, so a delete of this plan running at
            # the same moment queues behind this save, or this save behind it
            # (and then 404s). See plans.lock_plan.
            plans.lock_plan(plan)
        except Plan.DoesNotExist:
            return Response({"error": "Plan not found"},
                            status=status.HTTP_404_NOT_FOUND)

        error = _save_stats(request.data.get("user_stats_data"), plan)
        if error is not None:
            return error

        # Built BEFORE any collection is written: see _save_contexts.
        contexts = _save_contexts(request.data, user)

        # Banners are scoped to the plan; purchases to the stats block the
        # plan reads (the account's own, or its profile's); step-up selections
        # are the account's, the same under every plan.
        collections = (
            ("user_planned_banner_data", UserPlannedBanner,
             UserPlannedBannerSerializer, "Banner not found", None,
             {"plan": plan}),
            ("user_planned_purchase_data", UserPlannedPurchase,
             UserPlannedPurchaseSerializer, "Purchase not found",
             contexts["user_planned_purchase_data"],
             plans.purchase_scope(plan)),
            ("user_step_up_selection_data", UserStepUpSelection,
             UserStepUpSelectionSerializer, "Step-up selection not found",
             contexts["user_step_up_selection_data"], {"user": user}),
        )
        for key, model, serializer_class, missing_message, context, scope \
                in collections:
            rows = _body_rows(request.data, key, user)
            if key == "user_planned_banner_data":
                rows = notes.check_rows(rows, plan)
            error = replace_user_rows(
                rows,
                model=model,
                serializer_class=serializer_class,
                scope=scope,
                missing_message=missing_message,
                context=context,
            )
            if error is not None:
                return error

        # The campaign notes follow the purchases' stats block. Apart from the
        # loop because they are matched by campaign, not by row id.
        scope = plans.purchase_scope(plan)
        error = replace_campaign_notes(
            notes.check_campaign_notes(request.data.get("user_campaign_note_data"), scope), scope=scope
        )
        if error is not None:
            return error

        error = replace_legend_race_marks(request.data.get("user_legend_race_mark_data"), user=user)
        if error is not None:
            return error

        # auto_now only fires on save(), and the rows above were written through
        # their own serializers. Stamp the plan so "last edited" means its rows.
        if request.data.get("user_planned_banner_data") is not None:
            plan.save(update_fields=["updated_at"])

        return None


def _income_from_events():
    """build_income_ledger's event arguments: the events in income, their
    resolved dates (predictions.resolve_event_dates, the same rule the Timeline uses), and the Legend Race
    kinds. A fixed handful of queries whatever the number of events."""
    events = list(
        StoryEvent.objects.filter(in_income=True).prefetch_related("legend_races__uma")
    )
    legend_kinds = EventKind.objects.filter(schedule=EventKindSchedule.LEGEND_RACE).values_list("slug", flat=True)
    return {
        "events": events,
        "event_dates": resolve_event_dates(events),
        "legend_kinds": list(legend_kinds),
    }
