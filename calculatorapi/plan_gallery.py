"""
Community plans: the pull plan kind of gallery post (notes/pull-plan-database-plan.md).

The gallery's shared layer (gallery.py, models/gallery.py) already handles any
post: votes, comments, reports, views, moderation, erasure. This module holds
what only a plan post has: who may use it, what posting one freezes, how the
feed is ranked and filtered, and what a copy brings.

WHO: EVERYONE, SINCE THE OPENING RELEASE
----------------------------------------
can_use() is the one gate. It was early access first (the owner, 2026-11-20)
and opened to everyone, guests included, with the plan's PR 5 (the owner,
2026-11-30: "The pull plan database is now ready to go public"). The feed,
posting, copying and reading a plan post still all ask it (every route to a
post through gallery_access.can_open), so closing it again, or gating a part
of it, stays one function. Posting still needs an account with a display
name (gallery.check_may_publish); reading and copying need nothing.

WHAT A POST FREEZES
-------------------
snapshot_from_plan(): the plan's rows through SharedPlannedBannerSerializer,
the share link's own whitelist (catalogue ids and the row's choices,
daily_pulls_to_use and count_to among them; never pulls_already_made or free_pulls_left,
never an id of the plan or the person), with `note` only when the author
ticked "Include my notes". Plus, per row, the banner's end date when it was
posted (`ends`), so a row can show the banners still ahead without working
dates out on every request. And, only when the author ticked "Include my
income", `income`: the fields in POSTED_INCOME_FIELDS and no others; and only
when they ticked "Include my current resources", `resources`: the fields in
POSTED_BALANCE_FIELDS and no others.

SELECTORS AND PACKS, AND THE NOTES ON THEM (the owner, 2026-12-23)
------------------------------------------------------------------
Only when the author ticked "Include my selectors and packs"
(posted_purchases), and only for campaigns that have not ended:

    "purchases":     [{product, quantity, target_uma, target_support}]
    "step_up_picks": [{banner_step_up, uma, support, slot, is_target}]
                     and `later_pick` on a card picked for a later climb
    "campaign_notes": [{anniversary_event, note}]   notes ticked as well

Catalogue ids, the rows' choices and the author's words, nothing else: names
and prices are read live by the page, so a corrected price is right on every
old post. Never a balance (that is its own box, below), and never the webstore
bonus or the "count my purchases" switch, which no box posts. A ticked box with
nothing planned freezes no key, so "purchases" being there means the post shows
some.

The purchases and notes are the stats block's the plan reads
(plans.purchase_scope). The step-up picks are the ACCOUNT's, whichever plan is
posted: there is one set of them, and it is what the Selectors page shows the
author with this plan open. The step-up's default ten is never stored, so it
is never posted either: stored rows are the ones a person picked.

INCOME AND BALANCES ARE TWO BOXES
---------------------------------
Income is what makes a plan affordable: ranks and income settings, which the
page turns into "average a month" with the Calculator's own engine.
POSTED_INCOME_FIELDS is exactly what the Calculator's Average Monthly Income
tiles read (frontend useAverageMonthlyIncome).

Balances are what the author holds: carats, tickets, shards and
crystals. No post showed one until 2026-12-23 (the owner had ruled them out
on 2026-11-20); a player asking "should I pull here?" can't be answered without
them, so they are now a box of their own, `include_resources`, and nothing else
posts them. In particular the income box never does. The numbers are frozen
like the rest of a post, a copy never brings them, and "Your max" on the page
stays the reader's own.

    income box       POSTED_INCOME_FIELDS
    resources box    POSTED_BALANCE_FIELDS
    no box at all    every other GameStats field: the spending switches,
                     the webstore bonus, the skipped races, the two
                     selector tickets (no page shows them to their owner),
                     and the date the author's balances are from

A test pins every GameStats field to one of the three, so a new field cannot
slip onto a post unnoticed.

THE FEED: RANKED ONCE A MINUTE, FILTERED PER REQUEST
----------------------------------------------------
The order is the same for every visitor; only "my vote" differs. So each sort
(New, and Top for Today, This week, This month, All time) is worked out at
most once a minute and remembered in the "gallery" cache as a list of
entries: a post's id with its filter values. A request filters that list
in memory and loads only its own page. Filters never multiply the remembered
lists, and a filter is never a query.

The remembered list decides ORDER only. Every page is fetched through
gallery.visible_posts(), so a post hidden, blocked, taken down or erased since
the list was made drops out at once; the page may come back a row short for
up to a minute, never with something it shouldn't show. Publishing forgets
the lists, so an author sees their own post straight away.

Worked example: 60 people open Top this week in the same minute and there are
3,000 plans. Ranked per request: 60 ranking queries, 180,000 posts loaded.
Remembered: 1 ranking query, and 60 pages of 20 posts.

TOP BY WINDOW (the team's leaderboards)
------------------------------------
Top counts the points (ups minus downs, every vote equal) a plan RECEIVED inside
a rolling window: the last 1, 7 or 30 days, or ever. A month-old plan people
are upvoting this week belongs in this week's Top. Ties go to the newer post,
then the higher id. (Waiting on the team: whether "daily" might mean plans
posted that day instead. Received is the default.)

A long write-up sorts as if it had up to 3 more upvotes, cast the moment it
went up (gallery_ranking.py, "EXTRA VOTES"). So they count in a window only for
a plan that went up inside it: an old essay earns its place in This week with
this week's votes, or the same ones would sit on top of it for good. Made-up
plans, This week:

    plan  went up      words  extra  votes this week  sorted as
    A     30 days ago  600    3      2                2 (too old for its extra)
    B     3 days ago   450    3      0                3
    C     4 days ago   20     0      2                2
    D     20 days ago  600    3      0                0 (too old for its extra)
    E     2 days ago   0      0      4                4
    F     today        200    2      1                3
    G     2 days ago   450    3      2 down           -1
    H     6 days ago   6      0      0                0

    This week: E F B C A H D G. Without the extra votes: E C A F B H D G.
    All time, with A on 40 votes: A E F B D C H G.
"""
# pylint: disable=too-many-lines

import datetime
import hashlib

from django.core.cache import caches
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from calculatorapi import benefits, gallery, gallery_moderation, gallery_ranking, moderation_cards, plans, post_text
from calculatorapi.models import (
    GALLERY_CAPTION_MAX_LENGTH,
    GALLERY_STRATEGY_MAX_LENGTH,
    PLAN_STRATEGIES,
    AnniversaryEvent,
    AnniversaryEventProduct,
    BannerStepUp,
    BannerSupport,
    BannerTimeline,
    BannerUma,
    CustomUser,
    GalleryPost,
    GalleryPostKind,
    GalleryPostVisibility,
    PlanSticker,
    PlanSweat,
    Scenario,
    SupportCard,
    Uma,
    UserCampaignNote,
    UserPlannedPurchase,
    UserStepUpSelection,
)
from calculatorapi.models.banner_step_up import KIND_SCOUT
from calculatorapi.models.pvp_guide import PvpStyle
from calculatorapi.note_marks import plain_note
from calculatorapi.predictions import (
    build_anniversary_event_date_map,
    build_effective_date_maps,
    planned_effective_start,
    scenario_effective_dates,
)
from calculatorapi.views.income_profile import stats_serializer
from calculatorapi.views.plan_public import SharedPlannedBannerSerializer, rows_in_order

REFUSED_TEXT = "The Pull Plan Library is open to supporters first."

# A note is shown beside a name once posted, so it goes through the gallery's
# text filters. Its length is the most any stored note holds, NOT the author's
# own limit: what is posted is always a note their plan already has, so
# note_limits.py has judged it, and asking again here would stop somebody whose
# pledge ended from updating their own post.
PLAN_NOTE_MAX_LENGTH = benefits.highest_limit(benefits.NOTE_LENGTH)
# How many banners a feed row draws, and the link preview's picture.
LEAD_ROWS = 4
PREVIEW_ROWS = 5

FEED_CACHE_SECONDS = 60
SORT_TOP, SORT_NEW = "top", "new"
SORTS = (SORT_TOP, SORT_NEW)
# Top's windows, in days; None is all time.
TOP_WINDOWS = {"day": 1, "week": 7, "month": 30, "all": None}
DEFAULT_WINDOW = "week"

# The most a yearly amount may be, in whole US dollars. It only stops typing
# slips and silly numbers.
SPEND_MAX = 100_000
# Where the Library's yearly spend slider can stop. Evenly spaced stops, not
# evenly spaced dollars: on a plain $0 to $10,000 track everyone from $0 to $500
# would share the first twentieth. The last stop has no ceiling ("or more"), so
# one very large amount doesn't stretch it. Sent with the feed, so it changes
# without a web release.
SPEND_STOPS = (0, 25, 50, 100, 200, 350, 500, 1_000, 2_000, 3_500, 5_000, 10_000)

# "The request didn't name this", for the yearly amount: None can't say it,
# because a null amount means "take it off".
KEEP = object()

# The stats a post may show when its author ticks "Include my income": what
# the Calculator's Average Monthly Income tiles read, so the page can show the
# same five numbers from them. Never a balance: those have their own box.
POSTED_INCOME_FIELDS = (
    "club_rank",
    "team_trials_rank",
    "champions_meeting_rank",
    "league_of_heroes_rank",
    "daily_carat",
    "training_pass",
    "misc_earnings",
    "custom_misc_earnings_monthly",
    "monthly_shop_tickets",
    "shop_uma_tickets_bought",
    "shop_support_tickets_bought",
)

# The stats a post may show when its author ticks "Include my current
# resources": what they hold. A GameStats field in neither tuple never leaves an
# account this way: the spending choices, and the two selector tickets, which no
# page lets their owner see or change, so a leftover number would go out unseen.
POSTED_BALANCE_FIELDS = (
    "current_carat",
    "current_paid_carat",
    "uma_ticket",
    "support_ticket",
    "ssr_shards",
    "ssr_crystals",
    "sr_shards",
    "sr_crystals",
)

# The keys of one posted purchase and one posted step-up pick. Whitelists: a
# column added to either model reaches no post until it is named here.
POSTED_PURCHASE_FIELDS = ("product", "quantity", "target_uma", "target_support")
POSTED_PICK_FIELDS = ("banner_step_up", "uma", "support", "slot", "is_target", "later_pick")

# What readers see of the plan itself. An update that changes one of these
# moves the "Edited" mark (publish_plan).
_CONTENT_KEYS = ("rows", "income", "resources", "purchases", "step_up_picks", "campaign_notes")

_BANNER_KEYS = ("banner_uma", "banner_support", "banner_step_up")
_BANNER_MODELS = {"banner_uma": BannerUma, "banner_support": BannerSupport, "banner_step_up": BannerStepUp}


def can_use(user):  # pylint: disable=unused-argument
    """Whether `user` may read, post or copy Community plans right now:
    anyone, guests included (the opening release, 2026-11-30). Kept as the
    one gate every route asks, so a future limit is one place."""
    return True


# ── Posting ──────────────────────────────────────────────────────────────────


def posted_income(target):
    """{field: value} of the income fields only, from a stats block
    (plans.stats_target's answer), in the shape the client's stats use."""
    data = stats_serializer(target).data
    return {field: data[field] for field in POSTED_INCOME_FIELDS}


def posted_balances(target):
    """{field: number} of the balance fields only, from a stats block
    (plans.stats_target's answer), or None when the author holds nothing: a
    block of zeros would be a heading over an empty box."""
    data = stats_serializer(target).data
    balances = {field: data[field] for field in POSTED_BALANCE_FIELDS}
    return balances if any(value > 0 for value in balances.values()) else None


def _banner_name(row):
    banner = row.banner_target
    return banner.name if banner is not None else "a banner"


def _check_notes(notes):
    """GalleryRefused naming the banner or campaign, for the first of these
    (name, note) pairs that may not be posted. Nothing is cut short for the
    author: they fix it or untick."""
    for name, text in notes:
        note = text.strip()
        if not note:
            continue
        if len(note) > PLAN_NOTE_MAX_LENGTH:
            raise gallery.GalleryRefused(
                f"Keep the note on {name} to {PLAN_NOTE_MAX_LENGTH:,} characters.", field="notes"
            )
        try:
            gallery_moderation.check_text(note)
            # And as readers see it: "[[wo]]rd" is drawn as one word.
            gallery_moderation.check_text(plain_note(note))
        except gallery_moderation.TextRefused as refusal:
            raise gallery.GalleryRefused(f"Check the note on {name}. {refusal}", field="notes") from refusal


def _posted_pick(row):
    """One step-up pick as a post holds it. `later_pick` only where there is
    one: posts from before the column have no such key, and a null in its place
    would mark every one of them "Edited" on an update that changed nothing."""
    pick = {field: row[field] for field in POSTED_PICK_FIELDS}
    if pick["later_pick"] is None:
        del pick["later_pick"]
    return pick


def posted_purchases(plan, emap, *, include_notes):
    """The snapshot keys "Include my selectors and packs" adds (the module
    docstring has their shapes), or {} when nothing is planned.

    A campaign shows when it has not ended and has a purchase or a step-up
    the author picked cards for: what the Selectors page's own picture draws
    (frontend selectorsPictureLayout.ts). One with no end date counts as not
    ended, as on that page. A note is posted, and checked, only for a campaign
    that shows, so a link in an old note never blocks a post it isn't on.

    `emap` is the BannerTimeline date map the caller already built. Each list
    has a fixed order, so posting the same things twice compares as equal.
    """
    scope = plans.purchase_scope(plan)
    purchases = list(
        UserPlannedPurchase.objects.filter(**scope, quantity__gt=0)
        .order_by("product_id", "id")
        .values(*POSTED_PURCHASE_FIELDS, event=F("product__anniversary_event"))
    )
    picks = list(
        UserStepUpSelection.objects.filter(user=scope["user"])
        .order_by("banner_step_up_id", "slot")
        .values(*POSTED_PICK_FIELDS, event=F("banner_step_up__anniversary_event"))
    )
    events = AnniversaryEvent.objects.filter(
        id__in={row["event"] for row in purchases + picks}
    ).prefetch_related("banner_links").in_bulk()
    dates = build_anniversary_event_date_map(events.values(), emap)
    now = timezone.now()
    shown = {
        event_id for event_id, entry in dates.items() if entry["end_date"] is None or entry["end_date"] > now
    }
    if not shown:
        return {}
    posted = {
        "purchases": [
            {field: row[field] for field in POSTED_PURCHASE_FIELDS} for row in purchases if row["event"] in shown
        ],
        "step_up_picks": [
            _posted_pick(row) for row in picks if row["event"] in shown
        ],
    }
    if include_notes:
        notes = list(
            UserCampaignNote.objects.filter(**scope, anniversary_event__in=shown).order_by("anniversary_event_id")
        )
        _check_notes([(events[row.anniversary_event_id].name, row.note) for row in notes])
        if notes:
            posted["campaign_notes"] = [
                {"anniversary_event": row.anniversary_event_id, "note": row.note} for row in notes
            ]
    return posted


def range_for(rows, emap):
    """The scenario a plan runs up to: the newest one that has started by the
    end of its last counted banner, from the site's own dates (the ones the
    Timeline shows). None when its banners have no dates or no scenario has
    started by then. Worked out, never typed, so it can't be gamed."""
    ends = [
        entry["end_date"]
        for entry in (planned_effective_start(row, emap) for row in rows if not row.excluded_from_projection)
        if entry is not None and entry.get("end_date") is not None
    ]
    if not ends:
        return None
    last_end = max(ends)
    best, best_start = None, None
    for scenario in Scenario.objects.filter(banner_timeline__isnull=False):
        start = scenario_effective_dates(scenario, emap)["start_date"]
        if start is not None and start <= last_end and (best_start is None or start > best_start):
            best, best_start = scenario, start
    return best


def snapshot_from_plan(plan, *, include_notes, include_income, include_purchases=False, include_resources=False):
    """(snapshot, range) for posting `plan`. See the module docstring for
    what a snapshot holds. GalleryRefused when there is nothing to post or a
    note may not be posted."""
    emap = build_effective_date_maps()[BannerTimeline]
    rows = rows_in_order(plan, emap)
    if not any(not row.excluded_from_projection for row in rows):
        raise gallery.GalleryRefused("Add a banner to this plan before posting it.")
    if include_notes:
        _check_notes([(_banner_name(row), row.note) for row in rows])
    data = SharedPlannedBannerSerializer(rows, many=True, context={"share_notes": include_notes}).data
    ends = []
    for row in rows:
        entry = planned_effective_start(row, emap)
        end = entry.get("end_date") if entry else None
        ends.append(end.isoformat() if end is not None else None)
    snapshot = {"rows": [dict(row) for row in data], "ends": ends}
    if include_income:
        snapshot["income"] = posted_income(plans.stats_target(plan))
    if include_resources:
        balances = posted_balances(plans.stats_target(plan))
        if balances is not None:
            snapshot["resources"] = balances
    if include_purchases:
        snapshot.update(posted_purchases(plan, emap, include_notes=include_notes))
    return snapshot, range_for(rows, emap)


def _clean_choice(value, choices, *, field, message):
    """A pick from a fixed list, or "" for "not said"."""
    if value in (None, ""):
        return ""
    if value not in choices:
        raise gallery.GalleryRefused(message, field=field)
    return value


def clean_strategies(value):
    """The ticked running styles as the stored string, in PLAN_STRATEGIES'
    order: ["end", "front"] becomes "front,end"."""
    if value in (None, ""):
        return ""
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise gallery.GalleryRefused("Pick running styles from Front, Pace, Late and End.", field="strategies")
    chosen = set(value)
    if not chosen <= set(PLAN_STRATEGIES):
        raise gallery.GalleryRefused("Pick running styles from Front, Pace, Late and End.", field="strategies")
    return ",".join(style for style in PLAN_STRATEGIES if style in chosen)


def _preview_version(snapshot):
    """A short hash of the banners the preview picture can draw, so a re-post
    that changes them gets a new picture URL (as a team's does)."""
    drawn = "|".join(
        f"{key}:{row[key]}" for row in snapshot["rows"] for key in _BANNER_KEYS if row.get(key)
    )
    return hashlib.sha1(drawn.encode("utf-8")).hexdigest()[:12]


def clean_visibility(value):
    """One of the three levels, or GalleryRefused. None (an older client that
    sends no level) means public, the only level there was."""
    if value is None:
        return GalleryPostVisibility.PUBLIC
    if value not in GalleryPostVisibility.values:
        raise gallery.GalleryRefused("Pick who can see your plan.", field="visibility")
    return value


def _check_level(user, *, visibility, caption, confirm_public_identity, post=None, reposting=False):  # pylint: disable=too-many-arguments
    """The rules a level brings, for a new post (`post` None) or one moving to
    `visibility`. Raises GalleryRefused; the caller holds the author's row lock.

    - Link and public show the author's name, so they need the agree box:
      on every post and re-post (`reposting`, publish_plan, as it always
      has), and on a level change only when the post comes OUT of private.
      Moving between link and the Library shows the same name to fewer or
      more people, which is the choice itself. A draft needs no box at all.
    - Only the Library needs a title (the owner, 2026-12-01). A link-only or
      private post without one is read as "Pull plan, N banners" (title_of).
    - At most benefits.LIBRARY_PLANS in the Library: a team post is limited to
      one per event, but a plan has no event, so without a count one person
      could fill the feed. And at most benefits.POSTED_PLANS in all (the owner,
      2026-12-01): drafts and link-only posts are listed nowhere, but they are
      still rows and still reportable. Both are asked of a post that is new or
      joining the Library, so a pledge ending takes nothing down.
    """
    shows_name_now = post is not None and post.visibility != GalleryPostVisibility.PRIVATE
    needs_agree = visibility != GalleryPostVisibility.PRIVATE and (reposting or not shows_name_now)
    if needs_agree and confirm_public_identity is not True:
        raise gallery.GalleryRefused("Tick the box to agree to what will show with your plan.")
    if visibility == GalleryPostVisibility.PUBLIC and not caption:
        raise gallery.GalleryRefused("Give your plan a title to post it in the Library.", field="caption")
    mine = GalleryPost.objects.filter(author=user, kind=GalleryPostKind.PLAN)
    if post is None:
        limit = benefits.full_at(user, benefits.POSTED_PLANS, mine.count())
        if limit is not None:
            raise gallery.GalleryRefused(
                f"You can have up to {limit} plans posted or shared. Take one down to add another."
            )
    joining_library = visibility == GalleryPostVisibility.PUBLIC and (
        post is None or post.visibility != GalleryPostVisibility.PUBLIC
    )
    if joining_library:
        listed = mine.filter(visibility=GalleryPostVisibility.PUBLIC).count()
        limit = benefits.full_at(user, benefits.LIBRARY_PLANS, listed)
        if limit is not None:
            raise gallery.GalleryRefused(
                f"You can have up to {limit} plans in the Library. Take one down or share it by link instead."
            )


def _level_fields(post, visibility, now):
    """The columns a change of level writes on an existing post.

    The FIRST time a post joins the Library it starts fresh there:
    `published_at` is what New sorts by and the Top windows age from, so a
    plan shared by link for a month and then listed doesn't arrive already a
    month old. `listed_at` records that it happened, and every later join
    keeps the date: taking a plan off the Library and listing it again must
    never be a way to the top of New (the promise a re-post keeps,
    gallery_ranking). Votes and comments stay either way. Leaving the Library
    changes only the level."""
    if post.visibility == visibility:
        return {}
    fields = {"visibility": visibility}
    if visibility == GalleryPostVisibility.PUBLIC and post.listed_at is None:
        fields["published_at"] = now
        fields["listed_at"] = now
    return fields


def clean_spend(value):
    """The yearly amount as stored: a whole number of dollars, or None for
    "didn't say". `True` is refused by name, since Python counts it as 1."""
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= SPEND_MAX:
        raise gallery.GalleryRefused(f"Use a whole number from 0 to {SPEND_MAX:,}.", field="yearly_spend")
    return value


def _written_words(strategy, snapshot, published_at, *, own_id=None):
    """How much a plan post says that no older Library plan said first."""
    return gallery.count_written_words(
        post_text.pieces_of(strategy, snapshot),
        gallery.visible_posts().filter(kind=GalleryPostKind.PLAN),
        published_at,
        own_id=own_id,
    )


def publish_plan(user, plan, *, caption="", strategy="", yearly_spend=KEEP, sweat="", strategies=None,  # pylint: disable=too-many-arguments,too-many-locals
                 include_notes=False, include_income=False, include_purchases=False, include_resources=False,
                 confirm_public_identity=False, as_new=False, visibility=None, sticker=None):
    """Post `plan` at a level, or update its post. Returns (post, created).

    A plan may have several posts (owner, 2026-11-24). `as_new=True` always
    makes a new one, within the caps. Otherwise a plan that has posts
    updates its NEWEST one (what "Update my post" means, and what an older
    client that sends no flag has always meant), and a plan with none is
    posted for the first time.

    `visibility` is the level (models/gallery.py, "THREE LEVELS"): private,
    link or public. Left out (a client from before the levels): a NEW post is
    public, the only level there was, and an UPDATE keeps the post's level,
    so an old tab's "Update my post" never lists a link-only plan in the
    Library. _check_level holds what each level needs.
    The title (`caption`) is required for the Library only; the description
    (`strategy`, the gallery's column name) and the three filter picks are
    optional. Notes, income, purchases and balances (`include_resources`) go
    only when their flag is literally True: posting them is the author's choice
    every time, never a share link's settings. A re-post keeps the link, the
    comments and the votes, and moves
    `content_updated_at` (the "Edited" mark) only when what readers see of the
    plan changed (_CONTENT_KEYS), so ticking a box that adds something is a
    change on its own. A hidden post stays hidden.

    `sticker` (PlanSticker, "" for none) left out keeps an updated post's
    sticker, the way a left-out level does: a client from before stickers
    must not strip one its author set on the post.

    `yearly_spend` left out (KEEP) keeps an updated post's amount for the same
    reason; None or "" takes it off.
    """
    if not can_use(user):
        raise gallery.GalleryRefused(REFUSED_TEXT, status=403)
    # None stays None until the post is known (an update keeps its level).
    requested = None if visibility is None else clean_visibility(visibility)
    gallery.check_may_publish(user)
    if plan.user_id != user.pk:
        # The view resolves the plan through plans.get_owned_plan; this is
        # the backstop for any other caller.
        raise gallery.GalleryRefused("That plan isn't yours.", status=403)
    caption = gallery.clean_text(caption, field="caption", label="title", limit=GALLERY_CAPTION_MAX_LENGTH)
    strategy = gallery.clean_text(strategy, field="strategy", label="description", limit=GALLERY_STRATEGY_MAX_LENGTH)
    sweat = _clean_choice(sweat, PlanSweat.values, field="sweat", message="Pick a sweat level from the list.")
    strategies = clean_strategies(strategies)
    # The two a request may leave out: only what it names is written, so an
    # update keeps the rest and a new post gets the column's default.
    named = {}
    if sticker is not None:
        named["plan_sticker"] = clean_sticker(sticker)
    if yearly_spend is not KEEP:
        named["plan_yearly_spend"] = clean_spend(yearly_spend)
    snapshot, plan_range = snapshot_from_plan(
        plan,
        include_notes=include_notes is True,
        include_income=include_income is True,
        include_purchases=include_purchases is True,
        include_resources=include_resources is True,
    )
    now = timezone.now()
    fields = {
        "caption": caption,
        "strategy": strategy,
        "plan_snapshot": snapshot,
        "plan_sweat": sweat,
        "plan_strategies": strategies,
        "plan_range": plan_range,
        "preview_version": _preview_version(snapshot),
        "content_updated_at": now,
        **named,
    }
    with transaction.atomic():
        # Locks the author's row, so two quick posts cannot both pass the cap
        # (the idiom plans._refuse_at_cap uses).
        CustomUser.objects.select_for_update().get(pk=user.pk)
        post = None if as_new is True else (
            GalleryPost.objects.select_for_update()
            .filter(author=user, source_plan=plan)
            .order_by("-published_at", "-pk")
            .first()
        )
        if requested is not None:
            visibility = requested
        else:
            visibility = post.visibility if post is not None else GalleryPostVisibility.PUBLIC
        _check_level(
            user, visibility=visibility, caption=caption,
            confirm_public_identity=confirm_public_identity, post=post, reposting=True,
        )
        if post is None:
            listed = visibility == GalleryPostVisibility.PUBLIC
            post = GalleryPost.objects.create(
                public_id=gallery.generate_unique_post_id(),
                author=user,
                kind=GalleryPostKind.PLAN,
                source_plan=plan,
                published_at=now,
                visibility=visibility,
                listed_at=now if listed else None,
                written_words=_written_words(strategy, snapshot, now),
                **fields,
            )
            created = True
        else:
            before = post.plan_snapshot or {}
            if all(before.get(key) == snapshot.get(key) for key in _CONTENT_KEYS):
                del fields["content_updated_at"]
            fields.update(_level_fields(post, visibility, now))
            fields["written_words"] = _written_words(
                strategy, snapshot, fields.get("published_at", post.published_at), own_id=post.pk
            )
            for name, value in fields.items():
                setattr(post, name, value)
            post.save(update_fields=list(fields))
            created = False
    forget_ranking()
    if not created:
        # A reported post that is re-posted shows its new words on its card.
        moderation_cards.refresh(post)
    return post, created


def set_visibility(user, post, visibility, *, confirm_public_identity=False):
    """Move `user`'s own plan post to another level without posting the plan
    again (the account page's list, the open post's own control). The same
    rules as publish_plan's, on the post's current title. Returns the post."""
    if not post.is_plan:
        # Only a plan has levels (the model's gallery_post_levels_are_plans).
        raise gallery.GalleryRefused("Only a pull plan can change who sees it.")
    if post.author_id != user.pk:
        # The view answers someone else's post as a missing one; this is the
        # backstop for any other caller.
        raise gallery.GalleryRefused("That post isn't yours.", status=403)
    visibility = clean_visibility(visibility)
    if visibility != GalleryPostVisibility.PRIVATE:
        # Showing a name again checks the account as posting does.
        gallery.check_may_publish(user)
    with transaction.atomic():
        CustomUser.objects.select_for_update().get(pk=user.pk)
        post = GalleryPost.objects.select_for_update().get(pk=post.pk)
        if post.visibility == visibility:
            return post
        _check_level(
            user, visibility=visibility, caption=post.caption,
            confirm_public_identity=confirm_public_identity, post=post,
        )
        fields = _level_fields(post, visibility, timezone.now())
        if visibility == GalleryPostVisibility.PUBLIC:
            # Joining the list is when it first shares one with older plans.
            fields["written_words"] = _written_words(
                post.strategy, post.plan_snapshot, fields.get("published_at", post.published_at), own_id=post.pk
            )
        for name, value in fields.items():
            setattr(post, name, value)
        post.save(update_fields=list(fields))
    forget_ranking()
    return post


def clean_sticker(value):
    """A PlanSticker value, or "" for none."""
    return _clean_choice(value, PlanSticker.values, field="sticker", message="Pick a sticker from the list.")


def set_sticker(user, post, sticker):
    """Change `user`'s own plan post's sticker without posting the plan again
    (the open post's control, the account page). Moves no date: readers still
    see the same plan, so it is neither a bump nor an edit. Returns the post."""
    if not post.is_plan:
        # The model's gallery_post_plan_matches_kind holds a sticker to plans.
        raise gallery.GalleryRefused("Only a pull plan can carry a sticker.")
    if post.author_id != user.pk:
        # The view answers someone else's post as a missing one; this is the
        # backstop for any other caller.
        raise gallery.GalleryRefused("That post isn't yours.", status=403)
    sticker = clean_sticker(sticker)
    if post.plan_sticker != sticker:
        post.plan_sticker = sticker
        post.save(update_fields=["plan_sticker"])
        # The remembered feed holds each post's sticker for the filter.
        forget_ranking()
    return post


def set_spend(user, post, yearly_spend):
    """Change or remove (None) the yearly amount on `user`'s own plan post
    without posting the plan again. Moves no date, as set_sticker doesn't.
    Returns the post."""
    if not post.is_plan:
        raise gallery.GalleryRefused("Only a pull plan can carry a yearly amount.")
    if post.author_id != user.pk:
        raise gallery.GalleryRefused("That post isn't yours.", status=403)
    yearly_spend = clean_spend(yearly_spend)
    if post.plan_yearly_spend != yearly_spend:
        post.plan_yearly_spend = yearly_spend
        post.save(update_fields=["plan_yearly_spend"])
        forget_ranking()
    return post


# What set_words changes: the parts of a post its author wrote or picked that
# no other PATCH key covers.
WORD_KEYS = ("caption", "strategy", "sweat", "strategies")


def set_words(user, post, words, *, visibility=None):
    """Change the title, the text and the filter picks on `user`'s own plan
    post without posting the plan again: the banners, notes and everything else
    in the snapshot stay as they are, so it works when the plan behind the post
    is gone. `words` holds the WORD_KEYS to change; one left out is kept. The
    same rules as publish_plan's, and like its words these move no date.
    Returns the post.

    `visibility` is the level the same request moves the post to, if any: a
    post leaving the Library in the same save may drop its title.
    """
    if not post.is_plan:
        raise gallery.GalleryRefused("Only a pull plan can be edited here.")
    if post.author_id != user.pk:
        # The view answers someone else's post as a missing one; this is the
        # backstop for any other caller.
        raise gallery.GalleryRefused("That post isn't yours.", status=403)
    if post.visibility != GalleryPostVisibility.PRIVATE:
        # New words beside a name are checked as posting is. Coming out of
        # private is set_visibility's check.
        gallery.check_may_publish(user)
    fields = {}
    if "caption" in words:
        fields["caption"] = gallery.clean_text(
            words["caption"], field="caption", label="title", limit=GALLERY_CAPTION_MAX_LENGTH
        )
    if "strategy" in words:
        fields["strategy"] = gallery.clean_text(
            words["strategy"], field="strategy", label="description", limit=GALLERY_STRATEGY_MAX_LENGTH
        )
    if "sweat" in words:
        fields["plan_sweat"] = _clean_choice(
            words["sweat"], PlanSweat.values, field="sweat", message="Pick a sweat level from the list."
        )
    if "strategies" in words:
        fields["plan_strategies"] = clean_strategies(words["strategies"])
    with transaction.atomic():
        post = GalleryPost.objects.select_for_update().get(pk=post.pk)
        if (visibility or post.visibility) == GalleryPostVisibility.PUBLIC and fields.get("caption") == "":
            raise gallery.GalleryRefused("Give your plan a title to keep it in the Library.", field="caption")
        if fields.get("strategy", post.strategy) != post.strategy:
            fields["written_words"] = _written_words(
                fields["strategy"], post.plan_snapshot, post.published_at, own_id=post.pk
            )
        for name, value in fields.items():
            setattr(post, name, value)
        post.save(update_fields=list(fields))
        # After the commit, which is the caller's when it changes the level too:
        # the remembered feed holds the filter picks, and a reported post's card
        # shows its words.
        transaction.on_commit(forget_ranking)
        transaction.on_commit(lambda: moderation_cards.refresh(post))
    return post


def title_of(post, row_count):
    """What a reader sees as the plan's title: its own, or for a link-only or
    private post the author left untitled, "Pull plan, 12 banners" (the owner,
    2026-12-01: a title is required only for the Library)."""
    if post.caption:
        return post.caption
    return f"Pull plan, {row_count} {'banner' if row_count == 1 else 'banners'}"


def posted_plan_ids(user):
    """{plan id: post public id} for `user`'s posted plans, for the plan menu.
    A plan with several posts names its NEWEST: the one "Update my post"
    changes (publish_plan). Oldest first, so the newest overwrites in the dict."""
    return dict(
        GalleryPost.objects.filter(author=user, source_plan__isnull=False)
        .order_by("published_at", "pk")
        .values_list("source_plan_id", "public_id")
    )


# ── Reading a post ───────────────────────────────────────────────────────────


def known_banners(snapshots):
    """{"banner_uma": {ids}, ..., "scouts": {ids}}: the banners these snapshots
    name that are still in the catalogue, and which of the paid ones are
    scouts (a snapshot's row is an id, and their counts are summed apart).
    Three queries for a whole page at most, none when the page has no plan
    post."""
    wanted = {key: set() for key in _BANNER_KEYS}
    for snapshot in snapshots:
        for row in snapshot.get("rows", []):
            for key in _BANNER_KEYS:
                if row.get(key):
                    wanted[key].add(row[key])
    paid = wanted.pop("banner_step_up")
    kinds = dict(BannerStepUp.objects.filter(id__in=paid).values_list("id", "kind")) if paid else {}
    known = {
        key: set(_BANNER_MODELS[key].objects.filter(id__in=ids).values_list("id", flat=True)) if ids else set()
        for key, ids in wanted.items()
    }
    known["banner_step_up"] = set(kinds)
    known["scouts"] = {banner_id for banner_id, kind in kinds.items() if kind == KIND_SCOUT}
    return known


def _is_known(row, known):
    return any(row.get(key) in known[key] for key in _BANNER_KEYS if row.get(key))


def rows_for_display(snapshot, known):
    """The snapshot's rows whose banner is still in the catalogue, in order.
    A banner taken out of the catalogue is dropped, as a team's uma is."""
    return [row for row in snapshot.get("rows", []) if _is_known(row, known)]


def known_purchases(snapshots):
    """What these snapshots' purchases and step-up picks name that is still in
    the catalogue: {product id: campaign id}, {step-up id: campaign id}, and
    the uma and support ids. Four queries for a whole page at most, none when
    no post on it shows purchases. A campaign needs no query of its own:
    deleting one takes its products and step-ups with it."""
    products, step_ups, umas, supports = set(), set(), set(), set()
    for snapshot in snapshots:
        for row in snapshot.get("purchases", []):
            products.add(row["product"])
            umas.add(row["target_uma"])
            supports.add(row["target_support"])
        for row in snapshot.get("step_up_picks", []):
            step_ups.add(row["banner_step_up"])
            umas.add(row["uma"])
            supports.add(row["support"])

    def campaigns(model, ids):
        return dict(model.objects.filter(id__in=ids).values_list("id", "anniversary_event_id")) if ids else {}

    def existing(model, ids):
        ids.discard(None)
        return set(model.objects.filter(id__in=ids).values_list("id", flat=True)) if ids else set()

    return {
        "products": campaigns(AnniversaryEventProduct, products),
        "step_ups": campaigns(BannerStepUp, step_ups),
        "umas": existing(Uma, umas),
        "supports": existing(SupportCard, supports),
    }


def purchases_for_display(snapshot, known):
    """The three purchase keys of an open post, each null when the post has
    none. `known` is known_purchases' answer. A product or step-up that left
    the catalogue is dropped, and so is a step-up pick whose card did; a
    selector whose card left is shown with nothing picked. A note goes with
    its campaign: it shows only while something else of that campaign does."""
    if "purchases" not in snapshot:
        return {"purchases": None, "step_up_picks": None, "campaign_notes": None}
    umas, supports = known["umas"], known["supports"]
    purchases = [
        {
            **row,
            "target_uma": row["target_uma"] if row["target_uma"] in umas else None,
            "target_support": row["target_support"] if row["target_support"] in supports else None,
        }
        for row in snapshot["purchases"]
        if row["product"] in known["products"]
    ]
    picks = [
        row for row in snapshot["step_up_picks"]
        if row["banner_step_up"] in known["step_ups"] and (row["uma"] in umas or row["support"] in supports)
    ]
    shown = {known["products"][row["product"]] for row in purchases}
    shown |= {known["step_ups"][row["banner_step_up"]] for row in picks}
    notes = [row for row in snapshot.get("campaign_notes", []) if row["anniversary_event"] in shown]
    return {"purchases": purchases, "step_up_picks": picks, "campaign_notes": notes or None}


def summary(rows, known):
    """(row count, pulls, steps, scouts). `number_of_pulls` is STEPS on a
    step-up row and scouts on a scout's (`known` is known_banners' answer, which
    says which is which), so the three are summed apart (plan_public.plan_totals'
    rule), and a row the author left out of their projection is left out of the
    totals."""
    counted = [row for row in rows if not row.get("excluded_from_projection")]
    pulls = sum(row["number_of_pulls"] for row in counted if not row.get("banner_step_up"))
    paid = [row for row in counted if row.get("banner_step_up")]
    steps = sum(row["number_of_pulls"] for row in paid if row["banner_step_up"] not in known["scouts"])
    scouts = sum(row["number_of_pulls"] for row in paid if row["banner_step_up"] in known["scouts"])
    return len(rows), pulls, steps, scouts


def lead_rows(snapshot, known, count=LEAD_ROWS, now=None):
    """The banners a row draws: the first `count` still ahead (their end
    after `now`, from the dates frozen at posting), else the first `count`."""
    now = now or timezone.now()
    rows = snapshot.get("rows", [])
    ends = snapshot.get("ends") or [None] * len(rows)
    shown = [row for row in rows if _is_known(row, known)]
    ahead = [
        row for row, end in zip(rows, ends)
        if _is_known(row, known) and end is not None and datetime.datetime.fromisoformat(end) > now
    ]
    picked = (ahead or shown)[:count]
    return [{key: row.get(key) for key in _BANNER_KEYS} for row in picked]


def strategies_of(post):
    """The post's running styles as a list, in PLAN_STRATEGIES' order."""
    return [style for style in post.plan_strategies.split(",") if style]


# ── The feed ─────────────────────────────────────────────────────────────────


def _cache_key(sort, window):
    return f"plan-feed:{sort}:{window if sort == SORT_TOP else 'all'}"


def forget_ranking():
    """Drop every remembered order, so the next request ranks afresh."""
    keys = [_cache_key(SORT_TOP, window) for window in TOP_WINDOWS] + [_cache_key(SORT_NEW, None)]
    caches["gallery"].delete_many(keys)


def _top_points(posts, days, now):
    """{post id: what Top sorts it by} over the last `days`, or ever (None)."""
    since = now - datetime.timedelta(days=days) if days is not None else None
    rows = gallery_ranking.with_points(posts, since=since).values_list(
        "id", "ups", "downs", "written_words", "published_at"
    )
    return {
        post_id: gallery_ranking.rank_points(ups, downs, words if since is None or published_at >= since else 0)
        for post_id, ups, downs, words, published_at in rows
    }


def _rank(sort, window, now):
    """The remembered list: entries in order, and the scenarios they reach."""
    posts = gallery.visible_posts().filter(kind=GalleryPostKind.PLAN)
    # Newest first, which is New's order and settles Top's ties below.
    posts = posts.order_by("-published_at", "-id")
    # One tuple per post, read by position in filtered(). The cache lives in
    # the process and empties on deploy, so no tuple of an older shape
    # survives a change to this list.
    entries = list(
        posts.values_list(
            "id", "plan_sweat", "plan_strategies", "plan_range_id", "plan_sticker", "plan_yearly_spend",
        )
    )
    if sort == SORT_TOP:
        points = _top_points(posts, TOP_WINDOWS[window], now)
        # Python's sort keeps equal ones in the order they came.
        entries.sort(key=lambda entry: points.get(entry[0], 0), reverse=True)
    reached = {entry[3] for entry in entries if entry[3] is not None}
    # Release order, by the launch banner's JP date: the same order the
    # site's predicted dates give, without building the date maps per minute.
    ranges = list(
        Scenario.objects.filter(id__in=reached)
        .order_by("banner_timeline__jp_start_date", "id")
        .values_list("id", "name")
    )
    return {"entries": entries, "ranges": ranges}


def ranked(sort, window, now=None):
    """The remembered list for this sort, worked out at most once a minute."""
    key = _cache_key(sort, window)
    bundle = caches["gallery"].get(key)
    if bundle is None:
        bundle = _rank(sort, window, now or timezone.now())
        caches["gallery"].set(key, bundle, FEED_CACHE_SECONDS)
    return bundle


def _in_spend_range(amount, spend_min, spend_max):
    """Both ends included. 0 is a real limit and a real amount, so every test
    here is against None. No amount matches only when neither end is set."""
    if spend_min is None and spend_max is None:
        return True
    if amount is None:
        return False
    return (spend_min is None or amount >= spend_min) and (spend_max is None or amount <= spend_max)


def filtered(bundle, *, range_id=None, strategies=(), sweat="", sticker="",  # pylint: disable=too-many-arguments,too-many-locals
             spend_min=None, spend_max=None):
    """The entries that match. Sweat and sticker: that value. Strategies: ANY
    of the ticked styles. Range: plans that run up to that scenario or an
    earlier one. Yearly spend: _in_spend_range. An unset filter matches everything; a post that left a field
    blank matches only when that filter is unset. In memory, never a query."""
    order = {scenario_id: index for index, (scenario_id, _) in enumerate(bundle["ranges"])}
    limit = order.get(range_id) if range_id is not None else None
    wanted = set(strategies)
    matches = []
    for entry in bundle["entries"]:
        _, entry_sweat, entry_strategies, entry_range, entry_sticker, entry_yearly = entry
        if not _in_spend_range(entry_yearly, spend_min, spend_max):
            continue
        if sticker and entry_sticker != sticker:
            continue
        if sweat and entry_sweat != sweat:
            continue
        if wanted and not wanted & set(entry_strategies.split(",")):
            continue
        if limit is not None and (entry_range is None or order[entry_range] > limit):
            continue
        matches.append(entry)
    return matches


def filter_choices(bundle):
    """Every choice the sidebar offers, with its label: the page never
    hard-codes one. Range offers only the scenarios some visible plan reaches, and
    the yearly spend slider has no stops until some visible plan has an amount
    (a slider over none would only empty the list)."""
    return {
        # The labels the amounts replaced are gone. A tab opened before v3.1
        # (2026-12-27) still loops over this list with no guard, in the sidebar
        # and in the post dialog, and would crash without it. Empty, those two
        # offer only "Any". It goes with the plan_spending column, a release
        # after 0228.
        "spending": [],
        "spend_stops": list(SPEND_STOPS) if any(entry[5] is not None for entry in bundle["entries"]) else [],
        "sweat": [{"value": value, "label": label} for value, label in PlanSweat.choices],
        "stickers": [{"value": value, "label": label} for value, label in PlanSticker.choices],
        "strategies": [{"value": style, "label": PvpStyle(style).label} for style in PLAN_STRATEGIES],
        "ranges": [{"value": scenario_id, "label": name} for scenario_id, name in bundle["ranges"]],
    }
