"""
The bell's site news (notes/comment-notifications-plan.md, Design 7): what
happened on the site lately that everyone may want to hear about.

NOT A ROW PER PERSON
--------------------
A banner going live is news for every account. Writing a row each would be
tens of thousands of writes per banner for a panel most people never open, so
the news is worked out from the tables that already hold it, cached for a few
minutes and shared by everyone. Each account keeps ONE time,
CustomUser.notifications_seen_at, and news newer than that is unread
(views/notifications.py). Only the comment notifications, which ARE per
person, have rows (models/notification.py).

    kind               news when                                         its time
    changelog          an entry first appears (ChangelogEntry.created_at) created_at
    banner_confirmed   an editor first fills a banner's Global start      global_confirmed_at
    banner_started     a CONFIRMED banner's start passes                  its start
    pvp_registration   a CONFIRMED CM's or LoH's registration opens       start + the constants' hours
    pvp_guide          an official guide first turns Public               PvpGuide.public_at
    new_video          Henry posts a long-form video (youtube_feed.py),   its publish time
                       published on or after VIDEO_NEWS_FROM
    banner_ending      (per person, ending_soon) a banner on the active   its end minus 24 h
                       plan has a confirmed end within 24 hours

ONE CALENDAR, THE BOT'S RULE
----------------------------
Dates come from build_effective_date_maps, the maps the Timeline, the planner
and the Discord bot (announcements.py) read, and only a CONFIRMED date makes
news, never a prediction: a predicted date can still move, and the bell must
never sound surer than the Timeline. LoH registration makes no news while
`loh_registration_opens_hours` is blank (it is until LoH 1).

A VIDEO IS NOT IN THE DATABASE
------------------------------
`new_video` news comes from Henry's YouTube feed, read by youtube_feed.py and
cached there for 15 minutes, so a new video reaches the bell at most about 20
minutes after he posts it (15 for the feed, 5 for this cache). A failed fetch
keeps the last good list, and with none the kind simply has no news.
"""

from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from django.core.cache import caches
from django.db.models import Prefetch, Q
from django.utils import timezone

from calculatorapi.models import (
    BannerStepUp,
    BannerTimeline,
    CalculationConstants,
    ChampionsMeeting,
    ChangelogEntry,
    LeagueOfHeroes,
    Plan,
    PvpGuide,
    PvpGuideVisibility,
    SupportsOnSupportBanner,
    UmasOnUmaBanner,
    UserPlannedBanner,
)
from calculatorapi import youtube_feed
from calculatorapi.predictions import build_effective_date_maps, paid_banner_dates
# The link preview's module: featured_names is THE rule for who a banner
# features (umas first, SSRs and pictured SRs, placeholders out) and app_path
# the Timeline's deep link, so the bell and the preview can't disagree.
from calculatorapi.views import banner_share

# How far back the news goes. Someone away for longer sees the last two weeks.
WINDOW = timedelta(days=14)
# "Ends in 24 hours" for a banner on the active plan.
ENDING_NOTICE = timedelta(hours=24)
# Shared by everyone and cheap to rebuild; five minutes is how stale a "now
# live" may be, the same as the bell's poll.
CACHE_SECONDS = 5 * 60
CACHE_KEY = "site-news:v1"

CHANGELOG = "changelog"
BANNER_CONFIRMED = "banner_confirmed"
BANNER_STARTED = "banner_started"
BANNER_ENDING = "banner_ending"
PVP_REGISTRATION = "pvp_registration"
PVP_GUIDE = "pvp_guide"
NEW_VIDEO = "new_video"

# The first day a video can be news: the day this kind shipped
# (notes/latest-video-plan.md, Design 6). Without it, everyone who last opened
# the bell before the team's latest upload would see that video as new the moment
# the release deployed. Anything published from here on is real news.
VIDEO_NEWS_FROM = datetime(2026, 12, 14, tzinfo=UTC)


def _cache():
    return caches["site-news"]


def recent():
    """The site's news from the last WINDOW up to now, newest first: a list of
    dicts with `key` (stable, unique), `kind`, `created_at`, `link`, and what
    the kind's row draws. Cached; the same list for everyone."""
    news = _cache().get(CACHE_KEY)
    if news is None:
        news = build()
        _cache().set(CACHE_KEY, news, CACHE_SECONDS)
    # Cached up to five minutes, so a "live" stamped ahead of now (a start
    # still to come when it was built) waits until its moment.
    now = timezone.now()
    return [item for item in news if item["created_at"] <= now]


def build(now=None):
    """The news, uncached. Items up to CACHE_SECONDS in the future are kept so
    a banner starting within the cache's life still shows on time."""
    now = now or timezone.now()
    since, until = now - WINDOW, now + timedelta(seconds=CACHE_SECONDS)
    maps = build_effective_date_maps()
    news = (
        _changelog(since, until)
        + _banners(maps[BannerTimeline], since, until)
        + _registrations(maps, since, until)
        + _guides(since, until)
        + _videos(since, until)
    )
    return sorted(news, key=lambda item: (item["created_at"], item["key"]), reverse=True)


def _changelog(since, until):
    return [
        {
            "key": f"changelog-{entry.pk}",
            "kind": CHANGELOG,
            "created_at": entry.created_at,
            # The owner: "Changelog should just have a link to the changelog."
            "link": "/changelog",
            "version": entry.version,
        }
        for entry in ChangelogEntry.objects.filter(created_at__gte=since, created_at__lte=until)
    ]


def _banner_rows(ids):
    """The banners with their umas and cards in a fixed number of queries,
    in the junction order the Timeline card uses (banner_share._lookup)."""
    return BannerTimeline.objects.filter(pk__in=ids).prefetch_related(
        Prefetch("uma_banners__umasonumabanner_set",
                 queryset=UmasOnUmaBanner.objects.select_related("uma").order_by("id")),
        Prefetch("support_banners__supportsonsupportbanner_set",
                 queryset=SupportsOnSupportBanner.objects.select_related("support_card").order_by("id")),
    )


def banner_block(banner, entry):
    """What a banner's row draws: the Timeline card's title, its art, who is
    on it and its dates. `entry` is the banner's effective date map row."""
    names = banner_share.featured_names(banner)
    return {
        "id": banner.pk,
        "title": banner_share.featured_title(names) or banner.name,
        "names": names,
        "image": banner.image.url if banner.image else None,
        "starts_at": entry["start_date"],
        "ends_at": entry["end_date"],
    }


def paid_banner_block(banner, entry):
    """banner_block for a paid banner with an end of its own. It goes by its own
    name, never by the window's umas and cards, whose banner has other dates."""
    window = banner.banner_timeline
    return {
        "id": window.pk,
        "title": banner.name,
        "names": [],
        "image": window.image.url if window.image else None,
        "starts_at": entry["start_date"],
        "ends_at": entry["end_date"],
    }


def _banners(emap, since, until):
    confirmed = {
        row.pk: row.global_confirmed_at
        for row in BannerTimeline.objects.filter(global_confirmed_at__gte=since, global_confirmed_at__lte=until)
    }
    started = {
        banner_id
        for banner_id, entry in emap.items()
        if not entry["is_predicted"] and entry["start_date"] is not None
        and since <= entry["start_date"] <= until
    }
    news = []
    for banner in _banner_rows(set(confirmed) | started):
        entry = emap.get(banner.pk)
        if entry is None or entry["is_predicted"]:
            continue
        block = banner_block(banner, entry)
        link = banner_share.app_path(banner.pk)
        if banner.pk in confirmed:
            news.append({"key": f"banner-{banner.pk}-confirmed", "kind": BANNER_CONFIRMED,
                         "created_at": confirmed[banner.pk], "link": link, "banner": block})
        if banner.pk in started:
            news.append({"key": f"banner-{banner.pk}-started", "kind": BANNER_STARTED,
                         "created_at": entry["start_date"], "link": link, "banner": block})
    return news


def _registrations(maps, since, until):
    constants = CalculationConstants.load()
    news = []
    for kind, model in (("cm", ChampionsMeeting), ("loh", LeagueOfHeroes)):
        hours = getattr(constants, f"{kind}_registration_opens_hours")
        if hours is None:
            continue
        for event in model.objects.all():
            entry = maps[model].get(event.pk)
            if not entry or entry["is_predicted"] or entry["start_date"] is None:
                continue
            opens = entry["start_date"] + timedelta(hours=hours)
            if since <= opens <= until:
                news.append({
                    "key": f"{kind}-{event.pk}-registration",
                    "kind": PVP_REGISTRATION,
                    "created_at": opens,
                    "link": f"/app/pvp?{urlencode({'event': f'{kind}-{event.pk}'})}",
                    "event": event.name,
                })
    return news


def _guides(since, until):
    rows = PvpGuide.objects.filter(
        public_at__gte=since, public_at__lte=until, visibility=PvpGuideVisibility.PUBLIC
    ).select_related("champions_meeting", "league_of_heroes")
    news = []
    for guide in rows:
        kind = "cm" if guide.champions_meeting_id else "loh"
        event = guide.champions_meeting or guide.league_of_heroes
        news.append({
            "key": f"guide-{guide.pk}-public",
            "kind": PVP_GUIDE,
            "created_at": guide.public_at,
            "link": f"/app/pvp?{urlencode({'event': f'{kind}-{event.pk}'})}",
            "event": event.name,
        })
    return news


def _videos(since, until):
    """Henry's long-form uploads inside the window, from VIDEO_NEWS_FROM on.
    The row opens the video on YouTube (in a new tab, the client's call)."""
    since = max(since, VIDEO_NEWS_FROM)
    return [
        {
            "key": f"video-{video['video_id']}",
            "kind": NEW_VIDEO,
            "created_at": video["published_at"],
            "link": youtube_feed.watch_url(video["video_id"]),
            "title": video["title"],
        }
        for video in youtube_feed.latest_videos()
        if since <= video["published_at"] <= until
    ]


def ending_soon(user, now=None):
    """The banners on `user`'s ACTIVE plan whose confirmed Global end is
    within 24 hours: the one personal kind of news, so never cached. Read
    only: plans.get_active_plan would CREATE a plan for someone with none.
    A row excluded from the projection counts as not planned (the planner's
    own rule for background pulls).

    A paid banner that ends on its own day is news then and by its own name,
    and never when its window ends; any other paid banner is its window."""
    now = now or timezone.now()
    plan = Plan.objects.filter(user=user, is_active=True).first()
    if plan is None:
        return []
    ids, paid_ids = set(), set()
    for *windows, paid_id in UserPlannedBanner.objects.filter(plan=plan, excluded_from_projection=False).values_list(
        "banner_uma__banner_timeline", "banner_support__banner_timeline", "banner_step_up"
    ):
        ids.update(banner_id for banner_id in windows if banner_id is not None)
        if paid_id is not None:
            paid_ids.add(paid_id)
    # Only an announced end is news, so the two confirmed columns are enough to
    # tell whether anything can be: the date maps are built only when one is.
    paid = list(
        BannerStepUp.objects.filter(
            _soon("global_end_date", now) | _soon("banner_timeline__global_end_date", now), pk__in=paid_ids
        ).select_related("banner_timeline")
    ) if paid_ids else []
    windows = set(BannerTimeline.objects.filter(
        _soon("global_end_date", now), pk__in=ids).values_list("pk", flat=True))
    if not windows and not paid:
        return []
    emap = build_effective_date_maps()[BannerTimeline]
    own = []
    for banner in paid:
        entry = paid_banner_dates(banner, emap)
        if entry is not None and entry.get("own_end"):
            own.append((banner, entry))
        else:
            windows.add(banner.banner_timeline_id)
    news = []
    for banner in _banner_rows(windows):
        entry = emap.get(banner.pk)
        if entry is None or entry["is_predicted"] or entry["end_date"] is None:
            continue
        news.append(_ending(f"banner-{banner.pk}-ending", entry, banner_block(banner, entry)))
    for banner, entry in own:
        # An end worked out from JP is no announcement, and the window ending
        # is what may have let this one through the filter above.
        if entry["is_predicted"] or not now < entry["end_date"] <= now + ENDING_NOTICE:
            continue
        news.append(_ending(f"paid-banner-{banner.pk}-ending", entry, paid_banner_block(banner, entry)))
    return news


def _soon(column, now):
    """The filter for a stored end within ENDING_NOTICE of `now`."""
    return Q(**{f"{column}__gt": now, f"{column}__lte": now + ENDING_NOTICE})


def _ending(key, entry, block):
    """One "ends within a day" row."""
    return {
        "key": key,
        "kind": BANNER_ENDING,
        "created_at": entry["end_date"] - ENDING_NOTICE,
        # The Calculator, where the plan's rows are.
        "link": "/app",
        "banner": block,
    }
