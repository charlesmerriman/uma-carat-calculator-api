"""
The Rankings page's routes (/app/rankings, notes/rankings-page-plan.md),
one per tab:

  GET /rankings/guides                     every pick in the published PvP guides
  GET /rankings/gallery/<kind>/<event_id>  one event's gallery posts, counted
                                           (the PvP tab's share of posts)
  GET /rankings/pull-plans                 the banners players plan to pull
                                           on, and when (?type= &sort= &ended=
                                           for a free reader's cut)
  GET /rankings/pvp/<kind>/<event_id>      one event's saved teams, counted,
                                           and CM Runs win rates
  GET /rankings/players                    favourite umas, ranks, income
                                           options, selector picks
  GET /rankings/team-trials                who runs where in saved Team Trials
                                           lineups, and on which strategy

EVERYONE, CUT FOR FREE READERS (owner, 2026-12-02, notes/rankings-public-plan.md;
early access only before). Every route answers anyone, guests included:
early access (benefits.early_access) gets the whole payload, anyone else a
`"limited": true` answer with each list stopped where the page's "Show all"
sits (rankings_public.py; Guides counted under the reader's filters by
rankings_guides.py). That check is the gate, not the page. One URL has two
answers, so each sends `Cache-Control: private` and `Vary: Authorization`: no
cache between the browser and here may hand a supporter's answer to a guest.
Throttled per reader (RankingsThrottle).

SHARES, NEVER A COUNT OF PEOPLE (owner, 2026-10-28). The payloads below are
built with counts, which the week's snapshot needs; what is sent is
rankings_shares.py's version of each, percentages only.

HALF-DAILY (rankings_cache.py). Each payload is built at most once every
12 hours, stamped with `generated_at`, and never invalidated: the page says how old it
is. Gzipped (`gzip_page`): the rows repeat their keys, so ~280 KB of JSON is
~12 KB on the wire. The site has no GZipMiddleware; /calculator-data gzips
its own.

GUIDES: ROWS, NOT COUNTS, FOR EARLY ACCESS. The client does the counting, so
the sheet's tick boxes (card type, scenario, strategy, CM / LoH, deck tier)
and the event window are instant (utils/guideRankings.ts). A free reader can't
have the rows, so rankings_guides.py counts for them by the same rules, kept
in step by a fixture both repos run. The rows are each guide's event, its
scenario and:

  cards  one per deck slot that holds a card: the card, the deck's id (so
         the client can count decks, for a card's share), style and tier
         (below), and its role: "main", "borrow" (the
         borrowed card, counted like any other: owner), or "alt" (an "or
         Kitasan Black" alternative, shown but not counted)
  umas   one per starred uma: the uma, the style, the stars

A deck's tier comes from its label. The guides keep Beginner, Standard and
Whale for every style, and most guides add an honorable mention deck, which
the sheet's "Include" filter switches on its own. Everything else is a
one-off deck named for its idea ("xoguri pace", "runaway suzuka"): about 20
of 650 decks on prod, 2026-10-27. Those are "other".

Never sent: placeholder cards ("Your best SSR Speed card" is no card to
pull), note-only slots ("Any Wit"), and drafts. Past events are sent; the
client picks the window.
"""

from collections import Counter, defaultdict

from django.db.models import F, Q
from django.utils.cache import patch_vary_headers
from django.views.decorators.gzip import gzip_page
from rest_framework import permissions
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response

from calculatorapi import benefits, gallery, pvp_teams, rankings_public
from calculatorapi import rankings_guides as rankings_guides_count
from calculatorapi.analytics.banners import (
    BannerTally, DemandTally, banner_dates, banner_popularity, demand_calendar, favourite_umas, fold,
    live_banner_keys, step_up_popularity,
)
from calculatorapi.analytics.income_settings import income_settings, rank_distributions, selector_purchases
from calculatorapi.analytics.people import engaged_subset, non_staff_users
from calculatorapi.analytics.team_trials import tally as team_trials_tally
from calculatorapi.analytics.team_trials_sitewide import match_tally, training_tally
from calculatorapi.models import (
    PUBLISHED_VISIBILITIES, PVP_DECK_SIZE, PVP_TEAM_SIZE, PVP_WINNER_NOT_SAID, BannerStepUp, BannerTimeline,
    PvpDeckSlot, PvpGuide, PvpRunRace, PvpRunRacePlace, PvpRunRunner, PvpTeamCard, PvpTeamMember,
    PvpUmaRecommendation, Scenario, SupportCard, Uma, UserPlannedPurchase,
)
from calculatorapi.models.banner_step_up import KIND_STAMP
from calculatorapi.predictions import build_effective_date_maps
from calculatorapi.views.gallery import GalleryThrottle, use_scope
from calculatorapi.views.team_trials import early_access_refusal as team_trials_refusal
from calculatorapi.rankings_cache import cached_payload
from calculatorapi.rankings_shares import (
    gallery_shares, player_shares, pull_plan_shares, pvp_shares, team_trials_shares,
)
from calculatorapi.rankings_figures import PlanFigures, budget_by_class, selector_windows

TIERS = ("beginner", "standard", "whale")
# Exact three-uma teams listed under "Trios players build most".
TOP_TRIOS = 10
# A gallery member's borrowed card sits in slot 6 (gallery.snapshot_from_team).
BORROW_SLOT = 6
# Matched as the label's START, any case: prod has "Honorable mention",
# "Honorable mentions" and "Honorable mention deck".
HONORABLE = "honorable mention"

class RankingsThrottle(GalleryThrottle):
    """Every /rankings/* read, counted in the gallery's cache (never the
    payloads' own, views/gallery.py GalleryThrottle). A guest's budget is per
    IP and shared behind it; a signed-in reader's is per account and larger.
    A visit reads one tab at a time, and a Guides or Pull plans filter change
    is one more read, so the guest rate is a long session with room to spare."""

    scope = "rankings"

    def allow_request(self, request, view):
        use_scope(self, "rankings_account" if request.user.is_authenticated else "rankings")
        return super().allow_request(request, view)


def answered(request, payload, cut):
    """`payload` for early access, else `cut(payload)`, never cached on the way
    (one URL, two answers: module docstring)."""
    response = Response(payload if benefits.early_access(request.user) else cut(payload))
    response["Cache-Control"] = "private"
    patch_vary_headers(response, ("Authorization",))
    return response


def pvp_rankings(kind, event_id, event):
    """The PvP tab's cached payload for one event (shared by the gallery's cut,
    which looks up the shown umas)."""
    return cached_payload(f"pvp:{kind}:{event_id}", lambda: pvp_payload(event), pvp_shares)


def deck_tier(label):
    """A deck's label as a tier: "beginner" / "standard" / "whale" /
    "honorable", else "other"."""
    word = label.strip().lower()
    if word in TIERS:
        return word
    return "honorable" if word.startswith(HONORABLE) else "other"


def slot_role(is_borrow, order):
    """An alternative (order 1 and up) first, a borrowed card's included."""
    if order > 0:
        return "alt"
    return "borrow" if is_borrow else "main"


def guides_payload():
    """{"scenarios": [{"id", "name"}], "guides": [{"kind", "event",
    "scenario", "cards": [...], "umas": [...]}]}. The scenarios are the ones
    some published guide names, in release order (JP's, the order the
    sheet's filter lists them); the guides in no particular order. Four
    queries whatever the guide count."""
    guides = {}
    for guide_id, cm_id, loh_id, scenario_id in PvpGuide.objects.published().values_list(
        "id", "champions_meeting_id", "league_of_heroes_id", "scenario_id"
    ):
        guides[guide_id] = {
            "kind": "cm" if cm_id else "loh",
            "event": cm_id or loh_id,
            "scenario": scenario_id,
            "cards": [],
            "umas": [],
        }
    _add_cards(guides)
    _add_umas(guides)
    return {"scenarios": _scenarios_in_use(guides), "guides": list(guides.values())}


def _add_cards(guides):
    slots = (
        PvpDeckSlot.objects.filter(
            deck__guide__visibility__in=PUBLISHED_VISIBILITIES,
            support_card__isnull=False,
            support_card__is_placeholder=False,
        )
        .order_by("deck__guide_id", "deck__order", "deck_id", "slot", "order")
        .values_list(
            "deck__guide_id", "deck_id", "deck__style", "deck__label", "is_borrow", "order", "support_card_id",
        )
    )
    for guide_id, deck_id, style, label, is_borrow, order, card_id in slots:
        guides[guide_id]["cards"].append({
            "card": card_id,
            "deck": deck_id,
            "style": style,
            "tier": deck_tier(label),
            "role": slot_role(is_borrow, order),
        })


def _add_umas(guides):
    umas = (
        PvpUmaRecommendation.objects.filter(
            guide__visibility__in=PUBLISHED_VISIBILITIES, uma__is_placeholder=False,
        )
        .order_by("guide_id", "order", "id")
        .values_list("guide_id", "style", "uma_id", "stars")
    )
    for guide_id, style, uma_id, stars in umas:
        guides[guide_id]["umas"].append({"uma": uma_id, "style": style, "stars": stars})


def _scenarios_in_use(guides):
    used = {guide["scenario"] for guide in guides.values()} - {None}
    return list(
        Scenario.objects.filter(id__in=used)
        .order_by(F("banner_timeline__jp_start_date").asc(nulls_last=True), "id")
        .values("id", "name")
    )


@gzip_page
@api_view(["GET"])
@permission_classes([permissions.AllowAny])
@throttle_classes([RankingsThrottle])
def rankings_guides(request):
    # A free reader gets the server's count under their filters, never the rows
    # (rankings_guides.py); early access the rows to count in the browser.
    payload = cached_payload("guides", guides_payload)
    return answered(request, payload, lambda full: rankings_guides_count.limited(full, request.query_params))


def count_teams(teams):
    """Teams counted: {"teams", "decks", "umas": [{"uma", "teams", "styles":
    {style: members}}], "cards": [{"card", "decks", "borrows"}]}, most first.

    `teams` is a list of teams, each a list of members shaped like a gallery
    snapshot's: {"uma", "style", "is_debuffer"?, "cards": [{"slot", "support_card"}]}. Shared
    by the gallery (posted teams) and the PvP tab (saved teams), so the two
    count by one rule:

      - an uma once per team with her (a team never repeats a character),
        with how many members ran each strategy;
      - a card once per member's deck holding it, the borrowed card (slot 6)
        included (the owner's rule for the guides, kept here) and counted
        apart in `borrows`;
      - placeholder cards ("your best SSR Speed card") never: they are no
        card to pull, though one still fills its slot;
      - a stand-in uma ("NPC uma") never, nor her deck: she is nobody players
        build. The team still counts, for the umas beside her;
      - only a team of three, and of its decks only the full ones: half-built
        teams pulled every share down (owner, 2026-10-30). A posted team is
        complete but for a debuffer's deck;
      - never a debuffer's deck, even a full one (owner, 2026-12-10): it is
        mostly SR or free cards, not what players build to win. Her uma and
        style still count. `member.get`, so a snapshot without the key counts
        as before.

    `teams` is every team counted (an uma's share is out of it), `decks`
    every full deck in them (a card's share). Ties go to the lower id. Two
    queries.

    `trios`: the exact three-uma teams built most, any styles, as sorted id
    triples, the top TOP_TRIOS (the redesign's "Trios players build most").
    """
    stand_ins = set(Uma.objects.filter(is_placeholder=True).values_list("id", flat=True))
    teams = [
        [member for member in team if member["uma"] not in stand_ins]
        for team in teams if len(team) == PVP_TEAM_SIZE
    ]
    card_ids = {card["support_card"] for team in teams for member in team for card in member["cards"]}
    placeholders = set(
        SupportCard.objects.filter(id__in=card_ids, is_placeholder=True).values_list("id", flat=True)
    )
    umas, styles = Counter(), defaultdict(Counter)
    decks, borrows = Counter(), Counter()
    trios = Counter()
    full_decks = 0
    for team in teams:
        team_umas = {member["uma"] for member in team}
        for uma in team_umas:
            umas[uma] += 1
        if len(team_umas) == 3:
            trios[tuple(sorted(team_umas))] += 1
        for member in team:
            styles[member["uma"]][member["style"]] += 1
            if member.get("is_debuffer") or len(member["cards"]) < PVP_DECK_SIZE:
                continue
            full_decks += 1
            for card in member["cards"]:
                if card["support_card"] in placeholders:
                    continue
                decks[card["support_card"]] += 1
                if card["slot"] == BORROW_SLOT:
                    borrows[card["support_card"]] += 1
    return {
        "teams": len(teams),
        "decks": full_decks,
        "umas": [
            {"uma": uma, "teams": count, "styles": dict(styles[uma])}
            for uma, count in _most_first(umas)
        ],
        "cards": [
            {"card": card, "decks": count, "borrows": borrows[card]}
            for card, count in _most_first(decks)
        ],
        "trios": [{"umas": list(trio), "teams": count} for trio, count in _most_first(trios)[:TOP_TRIOS]],
    }


def gallery_payload(event):
    """One event's visible gallery posts, counted (count_teams); `posts` is
    its `teams`. COUNTED HERE, unlike the guides: the tab has no filters, so
    the client needs totals, and a few hundred posts' snapshots stay on the
    server. One query."""
    counted = count_teams(gallery.visible_teams().filter(**event).values_list("team_snapshot", flat=True))
    counted["posts"] = counted.pop("teams")
    return counted


def _most_first(counter):
    """(id, count), most first, ties by id so the order never depends on the posts'."""
    return sorted(counter.items(), key=lambda item: (-item[1], item[0]))


@gzip_page
@api_view(["GET"])
@permission_classes([permissions.AllowAny])
@throttle_classes([RankingsThrottle])
def rankings_gallery(request, kind, event_id):
    try:
        event = pvp_teams.resolve_event(kind, event_id)
    except pvp_teams.TeamRefused:
        return Response({"error": "Event not found"}, status=404)
    payload = cached_payload(f"gallery:{kind}:{event_id}", lambda: gallery_payload(event), gallery_shares)

    def cut(full):
        # An opened row on the PvP tab reads her gallery share: the shown umas'.
        shown = [row["uma"] for row in rankings_public.pvp(pvp_rankings(kind, event_id, event))["built"]["umas"]]
        return rankings_public.limited(f"gallery:{kind}:{event_id}", full, related=shown)

    return answered(request, payload, cut)


def pull_plans_payload():
    """The admin analytics' Popular banners tables as one list, plus the
    demand calendar: {"banners": [...], "demand": [...]}.

    One row per banner anyone plans: `type` ("uma" / "support" / "step_up"),
    its id, name and banner window (start, end, predicted, status), and
    `planners`, `total`, `average`, `median`. A step-up row's figures are
    STEPS, and a scout's are scouts (`unit`), never pulls (rules file step-up.md), so the client never
    adds them to a pull figure. A Stamp Banner is a `step_up` row in pulls. Staff are left out and only active plans
    count (analytics.banners.active_rows); a row with an impossible pull
    count still counts as a planner but not in the figures (`SANE_MAX_*`).

    `planners` at the top is everyone with any banner in their active plan,
    each once: the denominator of a row's "N% of planners" (the redesign's
    Pull plans tab, notes/rankings-redesign-plan.md). Each row also carries
    `spread` and `also` (rankings_figures.PlanFigures).

    ONE PASS over the active rows feeds every figure here (analytics.banners
    fold(); notes/rankings-speed-plan.md): it was seven, and 31 s on prod.
    """
    timeline_dates = build_effective_date_maps()[BannerTimeline]
    dates = banner_dates(timeline_dates)
    popularity, demand = BannerTally(), DemandTally(timeline_dates, dates, months=PULL_PLAN_DEMAND_MONTHS)
    # A banner an editor hid stays off the site, whoever planned it before:
    # here from "also planning", and below from the list itself.
    hidden = {("step_up", pk) for pk in BannerStepUp.objects.filter(is_shown=False).values_list("pk", flat=True)}
    stamps = {("step_up", pk) for pk in BannerStepUp.objects.filter(kind=KIND_STAMP).values_list("pk", flat=True)}
    figures = PlanFigures(live_banner_keys(dates) - hidden, stamps)
    planners = fold(popularity, demand, figures)

    def window(row):
        return {key: row[key] for key in ("start_date", "end_date", "predicted", "status")}

    banners = [
        {
            "type": banner_type, "unit": "pulls", "id": row["id"], "name": row["name"], **window(row),
            "planners": row["planners"], "total": row["total_pulls"],
            "average": row["avg_pulls"], "median": row["median_pulls"],
        }
        for banner_type, fk_name in (("uma", "banner_uma"), ("support", "banner_support"))
        for row in banner_popularity(fk_name, timeline_dates, popularity)
    ] + [
        {
            "type": "step_up", "unit": row["unit"],
            "id": row["id"], "name": row["name"], **window(row),
            "planners": row["planners"], "total": row["total_steps"],
            "average": row["avg_steps"], "median": row["median_steps"],
        }
        for row in step_up_popularity(timeline_dates)
        # Picked cards but planned no steps: nothing to rank.
        if row["planners"] > 0 and ("step_up", row["id"]) not in hidden
    ]
    names = {(row["type"], row["id"]): row["name"] for row in banners}
    by_key = figures.result(names)
    empty = {"spread": None, "also": []}
    for row in banners:
        row.update(by_key.get((row["type"], row["id"]), empty))
    return {
        "planners": planners,
        "banners": banners,
        "demand": demand_calendar(timeline_dates, demand),
    }


@gzip_page
@api_view(["GET"])
@permission_classes([permissions.AllowAny])
@throttle_classes([RankingsThrottle])
def rankings_pull_plans(request):
    # Open to everyone since 2026-12-02 (the owner lifted the Raptive gate,
    # editors only before). A free reader's cut follows ?type= &sort= &ended=.
    payload = cached_payload("pull-plans", pull_plans_payload, pull_plan_shares)
    return answered(request, payload, lambda full: rankings_public.limited("pull-plans", full, request.query_params))


# A win rate under this many races is noise; the client says "not enough
# runs yet" for it rather than drawing 100% from one lucky ticket.
# "When the pulls fall due" lists this month and the next five, then four
# quarters, then Later (owner, 2026-11-12: with five months 82% sat in Later,
# because players plan a year ahead). The server sends the eighteen months one
# by one and the client groups months seven to eighteen into quarters
# (utils/pullPlanRankings.ts stripColumns), so a label change is client-only.
PULL_PLAN_DEMAND_MONTHS = 18

MIN_RACES = 20


def saved_teams(event):
    """Every non-staff saved team for `event`, as count_teams() reads them
    (which leaves the unfinished ones out).
    Saved, not only posted: what players BUILD (owner, 2026-10-27; the
    privacy policy says totals count saved teams). Two queries."""
    lookup = {f"team__{field}": value for field, value in event.items()}
    members = {}
    teams = defaultdict(list)
    for member_id, team_id, uma_id, style, is_debuffer in (
        PvpTeamMember.objects.filter(team__user__is_staff=False, **lookup)
        .order_by("team_id", "position")
        .values_list("id", "team_id", "uma_id", "style", "is_debuffer")
    ):
        members[member_id] = {"uma": uma_id, "style": style, "is_debuffer": is_debuffer, "cards": []}
        teams[team_id].append(members[member_id])
    card_lookup = {f"member__{key}": value for key, value in lookup.items()}
    for member_id, slot, card_id in (
        PvpTeamCard.objects.filter(member__team__user__is_staff=False, **card_lookup)
        .values_list("member_id", "slot", "support_card_id")
    ):
        members[member_id]["cards"].append({"slot": slot, "support_card": card_id})
    return list(teams.values())


def run_results(event):
    """CM Runs, totalled per uma and strategy: {"players", "races", "rows":
    [{"uma", "style", "races", "wins", "placed", "place_total", "top3"}],
    "named_losses", "beaten_by": [{"uma", "losses"}]}, rows most races first.

    A runner RAN every race of her ticket that has a result (a race with no
    row isn't raced yet), and WON the ones whose winner is her spot. So a
    ticket's three runners share its races, and their wins add up to the
    ticket's wins. Skipped tickets never count; staff never do. `min_races`
    is the floor under which the client shows no rate.

    A ticket with a win nobody was named for (PVP_WINNER_NOT_SAID) gives no
    races or wins to anybody, its losses included: the page has no row for that
    win, so counting the ticket would lower every rate on it. `players` and
    `races` leave it out too. Its places and named losses are facts of their
    own and count (notes/runs-without-winners-plan.md, "How a mixed run is
    counted").

    Places are optional (notes/cm-runs-plan-2.md), so a row's places count
    only the races she has one in: `placed` of them, their sum for the
    average, and how many were 1st to 3rd. A race logged without places
    still counts in `races` exactly as before. Worked: Oguri placed 1, 2, 3, 2
    over four of her five races is placed 4, place_total 8 (average 2.0),
    top3 4.

    What beats players: a loss that names the uma that won it (`lost_to_uma`)
    counts once for that uma, and `named_losses` is how many losses named
    one. Shares and floors are rankings_shares.py's. Three queries.
    """
    lookup = {f"run__{field}": value for field, value in event.items()}
    base = {"run__user__is_staff": False, "run__skipped": False, **lookup}
    races, beaten_by = _race_results(base)
    totals = defaultdict(lambda: {"races": 0, "wins": 0, "placed": 0, "place_total": 0, "top3": 0})
    players = set()
    # (run, spot) -> the row its runner counts in, for the places below.
    spots = {}
    for run_id, user_id, position, uma_id, style in (
        # A stand-in ("NPC uma") is nobody to rank; her places drop with her row.
        PvpRunRunner.objects.filter(uma__is_placeholder=False, **base)
        .values_list("run_id", "run__user_id", "position", "uma_id", "style")
    ):
        if not races[run_id]:
            continue
        row = totals[(uma_id, style)]
        spots[(run_id, position)] = row
        if PVP_WINNER_NOT_SAID in races[run_id]:
            continue
        players.add(user_id)
        row["races"] += len(races[run_id])
        row["wins"] += races[run_id].count(position)
    _add_places(base, spots)
    rows = [{"uma": uma, "style": style, **counts} for (uma, style), counts in totals.items()]
    rows.sort(key=lambda row: (-row["races"], row["uma"], row["style"]))
    return {
        "players": len(players),
        "races": sum(len(winners) for winners in races.values() if PVP_WINNER_NOT_SAID not in winners),
        "min_races": MIN_RACES,
        "rows": rows,
        "named_losses": sum(beaten_by.values()),
        "beaten_by": [
            {"uma": uma, "losses": losses}
            for uma, losses in sorted(beaten_by.items(), key=lambda item: (-item[1], item[0]))
        ],
    }


def _race_results(base):
    """({run id: [winner per race]}, Counter of the umas named as winning a
    loss) for run_results' race filter. One query."""
    races = defaultdict(list)
    beaten_by = Counter()
    for run_id, winner, lost_to in PvpRunRace.objects.filter(**base).values_list("run_id", "winner", "lost_to_uma_id"):
        races[run_id].append(winner)
        if winner is None and lost_to is not None:
            beaten_by[lost_to] += 1
    return races, beaten_by


def _add_places(base, spots):
    """Add each place to the row of the runner who finished there, joined on
    (run, spot): `spots` maps (run id, position) to its (uma, style) row, and
    `base` is run_results' race filter, applied one level down. A place whose
    runner isn't counted (no such spot) is skipped. One query."""
    place_filter = {f"race__{key}": value for key, value in base.items()}
    for run_id, position, place in PvpRunRacePlace.objects.filter(**place_filter).values_list(
        "race__run_id", "position", "place",
    ):
        row = spots.get((run_id, position))
        if row is None:
            continue
        row["placed"] += 1
        row["place_total"] += place
        row["top3"] += place <= 3


def pvp_payload(event):
    """The Rankings page's PvP tab for one event: what players build (every
    finished saved team, count_teams) and what wins (CM Runs, run_results)."""
    return {"built": count_teams(saved_teams(event)), "runs": run_results(event)}


@gzip_page
@api_view(["GET"])
@permission_classes([permissions.AllowAny])
@throttle_classes([RankingsThrottle])
def rankings_pvp(request, kind, event_id):
    try:
        event = pvp_teams.resolve_event(kind, event_id)
    except pvp_teams.TeamRefused:
        return Response({"error": "Event not found"}, status=404)
    return answered(request, pvp_rankings(kind, event_id, event), rankings_public.pvp)


# The income ranks the Players tab shows, by the label rank_distributions gives them.
PLAYER_RANKS = ("Team Trials", "Club Rank")
# Picks listed under each selector.
TOP_PICKS = 5


def selector_picks():
    """{product id: [{"uma"|"card": id, "people"}]}, the cards and umas people
    plan to take with each campaign selector, most first, at most TOP_PICKS.
    Distinct people, staff out, quantity 1 or more. One query."""
    picks = defaultdict(Counter)
    seen = set()
    for user_id, product_id, uma_id, card_id in (
        UserPlannedPurchase.objects.filter(
            user__is_staff=False, quantity__gte=1,
        ).filter(Q(target_uma__isnull=False) | Q(target_support__isnull=False))
        .values_list("user_id", "product_id", "target_uma_id", "target_support_id")
    ):
        target = ("uma", uma_id) if uma_id else ("card", card_id)
        # One person planning the same pick for two stats blocks is one person.
        if (user_id, product_id, target) in seen:
            continue
        seen.add((user_id, product_id, target))
        picks[product_id][target] += 1
    return {
        product_id: [
            {target[0]: target[1], "people": people}
            for target, people in sorted(counter.items(), key=lambda item: (-item[1], item[0]))[:TOP_PICKS]
        ]
        for product_id, counter in picks.items()
    }


def players_payload():
    """The Players tab: four panels, from the admin analytics, among ENGAGED
    accounts (people who use the calculator; analytics.people.engaged_q),
    staff out.

      favourites  the most-picked favourite umas (id, people)
      ranks       Team Trials and club rank: people per rank among those who
                  set one (the "Not set" row is left out, and the share is out
                  of the people who set it)
      income      each income option: people with it on, of `engaged`, and
                  whether a new account starts with it on (`default_on`)
      budget      per Team Trials class: people and the median carats held and
                  pulls planned (rankings_figures.budget_by_class)
      selectors   each campaign selector: buyers, how many picked a card, the
                  top picks, and whether it is on sale (`status`, `end_date`)
    """
    engaged = engaged_subset(non_staff_users())
    engaged_count = engaged.count()

    ranks = []
    for distribution in rank_distributions(engaged, engaged_count):
        if distribution["label"] not in PLAYER_RANKS:
            continue
        rows = [row for row in distribution["rows"] if row["name"] != "Not set"]
        set_count = sum(row["count"] for row in rows)
        ranks.append({
            "label": distribution["label"],
            "people": set_count,
            "rows": [{"name": row["name"], "people": row["count"]} for row in rows],
        })

    picks = selector_picks()
    windows = selector_windows()
    selectors = selector_purchases(engaged_count, engaged_count)["selector_purchases"]
    return {
        "engaged": engaged_count,
        "favourites": [{"uma": row["uma_id"], "people": row["people"]} for row in favourite_umas()],
        "ranks": ranks,
        "income": [
            {"key": row["key"], "label": row["label"], "people": row["users_on"], "default_on": row["default"] == "On"}
            for row in income_settings(engaged, engaged_count)
        ],
        "budget": budget_by_class(engaged),
        "selectors": [
            {
                "campaign": row["campaign"], "label": row["label"], "buyers": row["count"],
                "picked": row["picked"], "top": picks.get(row["id"], []),
                **windows.get(row["id"], {"status": "upcoming", "end_date": None}),
            }
            for row in selectors
        ],
    }


@gzip_page
@api_view(["GET"])
@permission_classes([permissions.AllowAny])
@throttle_classes([RankingsThrottle])
def rankings_players(request):
    return answered(request, cached_payload("players", players_payload, player_shares), rankings_public.players)


def team_trials_payload():
    """The Team Trials tab: every non-staff current lineup's linked runners,
    counted (analytics/team_trials.tally, the staff dashboard's own figures).
    What people plan and their goal lineups stay on the dashboard: the tab is
    what players run. No Team Rank figure (that module says why).

    Beside them, across every player (analytics/team_trials_sitewide.py):
    `matches`, each uma's scores and each skill's fires from stored matches,
    and `training`, the decks and parents of the veterans players field."""
    counted = team_trials_tally()
    return {
        **{key: counted[key] for key in ("lineups", "umas", "by_race")},
        "matches": match_tally(),
        "training": training_tally(),
    }


@gzip_page
@api_view(["GET"])
@permission_classes([permissions.AllowAny])
@throttle_classes([RankingsThrottle])
def rankings_team_trials(request):
    # The numbers follow the planner's switch (views/team_trials.EARLY_ACCESS_ONLY,
    # off): on, the page hides the tab from everyone without early access, and
    # a direct call gets the planner's own 403.
    refusal = team_trials_refusal(request.user)
    if refusal is not None:
        return refusal
    payload = cached_payload("team-trials", team_trials_payload, team_trials_shares)
    return answered(request, payload, rankings_public.team_trials)
