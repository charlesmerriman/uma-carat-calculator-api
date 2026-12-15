"""
Henry Handsome Derby's latest long-form videos (notes/latest-video-plan.md):
the home page plays the newest (GET /site-content's `latest_video`) and the
bell tells everyone about each new one (site_news.py, kind `new_video`).

THE FEED, NOT THE YOUTUBE DATA API (Design 1)
---------------------------------------------
YouTube publishes a public Atom feed per playlist that needs no key. Every
channel's uploads playlist has filtered twins: `UU<id>` is every upload,
`UULF<id>` long-form videos only (no live streams, no Shorts), `UULV<id>` the
streams. Henry asked for "the latest video, excluding live video", which is
exactly the `UULF` feed: the latest 15, newest first, each with its id, title
and publish time. The Data API could tell a stream apart too, but needs a
Google Cloud key to keep and rotate for nothing the feed doesn't give.
The `UULF` prefix is a widely used convention, not documented by YouTube. If
it ever stops working the feed fails and the fallback below takes over.

ONE FETCH EVERY 15 MINUTES, BY THE SERVER (Design 2)
----------------------------------------------------
Never a visitor's browser: the request carries nothing about anyone. Both
readers (the home page and the bell) read one cached list, so YouTube sees
about 100 requests a day from us whatever the traffic. Only one request
refreshes it at a time (REFRESH_LOCK_KEY): the others serve the last good
list straight away, so a hung YouTube holds up one worker for the timeout,
never every request that arrives in those seconds.

A BAD FETCH CHANGES NOTHING ANYONE SEES (Design 3)
-------------------------------------------------
A timeout, a non-200, a feed that doesn't parse or one with no usable entry
logs a warning and keeps the last good list (kept for up to 7 days), then the
next try is 15 minutes later, not on the very next request. With no good list
at all (a cold start while YouTube is down) the answer is [], and the home
page falls back to its fixed video while the bell shows no video news.

The backend has no defusedxml: Python 3.14's xml.etree runs on expat 2.6+,
which refuses the entity-expansion attacks, so the stdlib parser is safe here.
"""

import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime

import requests
from django.conf import settings
from django.core.cache import caches
from django.utils import timezone

logger = logging.getLogger(__name__)

# Henry's channel, read from the public page of @HenryHandsomeDerby.
CHANNEL_ID = "UCbKJl479CjOtg57eF-GhUDw"
# "UC" + the rest is the channel; "UULF" + the same rest is its long-form
# uploads playlist (see the docstring).
FEED_URL = f"https://www.youtube.com/feeds/videos.xml?playlist_id=UULF{CHANNEL_ID[2:]}"
WATCH_URL = "https://www.youtube.com/watch?v={video_id}"

TIMEOUT_SECONDS = 5
FRESH_SECONDS = 15 * 60
# How long the last good list outlives a run of failed fetches.
KEEP_GOOD_SECONDS = 7 * 24 * 60 * 60
# Held by the request doing the refresh. A little over the timeout, so a
# fetch that hangs to the end still holds it, and a crashed one frees it soon.
REFRESH_LOCK_SECONDS = TIMEOUT_SECONDS * 2

FRESH_KEY = "youtube:fresh:v1"
GOOD_KEY = "youtube:good:v1"
REFRESH_LOCK_KEY = "youtube:refreshing"

_ATOM = "{http://www.w3.org/2005/Atom}"
_YT = "{http://www.youtube.com/xml/schemas/2015}"
# A YouTube video id. It goes into the home page's iframe URL and the bell's
# link, so anything else in the feed is dropped rather than passed along.
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _cache():
    return caches["youtube"]


def latest_videos():
    """Henry's latest long-form videos, newest first: a list of
    {video_id, title, published_at (an aware datetime)}, or [] when there has
    never been a good fetch (or the feed is switched off, as in a test run)."""
    if not settings.YOUTUBE_FEED_ENABLED:
        return []
    cache = _cache()
    # `is None`, never falsiness: [] is a real cached answer (no good list
    # yet, retry later) and must not trigger a fetch on every request.
    videos = cache.get(FRESH_KEY)
    if videos is not None:
        return videos
    # Someone else is already fetching: serve what we last knew.
    if not cache.add(REFRESH_LOCK_KEY, True, REFRESH_LOCK_SECONDS):
        return cache.get(GOOD_KEY, [])
    try:
        fetched = _fetch()
        if fetched:
            cache.set(GOOD_KEY, fetched, KEEP_GOOD_SECONDS)
            videos = fetched
        else:
            videos = cache.get(GOOD_KEY, [])
        # On failure too, so the next try waits FRESH_SECONDS.
        cache.set(FRESH_KEY, videos, FRESH_SECONDS)
        return videos
    finally:
        cache.delete(REFRESH_LOCK_KEY)


def latest():
    """The newest video already out, or None: what the home page plays. A
    premiere scheduled ahead can sit in the feed with a future time; it waits."""
    now = timezone.now()
    return next((video for video in latest_videos() if video["published_at"] <= now), None)


def watch_url(video_id):
    return WATCH_URL.format(video_id=video_id)


def _fetch():
    """One request to the feed: the parsed list, or None on any failure
    (logged). An empty parse counts as a failure: Henry's channel always has
    videos, so no entries means the feed's shape changed."""
    try:
        response = requests.get(FEED_URL, timeout=TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        logger.warning("YouTube feed request failed: %s", exc)
        return None
    if response.status_code != 200:
        logger.warning("YouTube feed returned %s", response.status_code)
        return None
    try:
        videos = parse(response.content)
    except ET.ParseError as exc:
        logger.warning("YouTube feed did not parse: %s", exc)
        return None
    if not videos:
        logger.warning("YouTube feed had no usable entries")
        return None
    return videos


def parse(xml_bytes):
    """The feed's entries as dicts, newest first. An entry missing its id,
    title or publish time, or with an id that isn't a video id, is skipped."""
    root = ET.fromstring(xml_bytes)
    videos = []
    for entry in root.iter(f"{_ATOM}entry"):
        video_id = (entry.findtext(f"{_YT}videoId") or "").strip()
        title = (entry.findtext(f"{_ATOM}title") or "").strip()
        published = _parse_time(entry.findtext(f"{_ATOM}published"))
        if not _VIDEO_ID.match(video_id) or not title or published is None:
            continue
        videos.append({"video_id": video_id, "title": title, "published_at": published})
    # The feed is newest first already; sorted anyway so nothing downstream
    # depends on YouTube's order.
    videos.sort(key=lambda video: video["published_at"], reverse=True)
    return videos


def _parse_time(text):
    """"2026-12-06T17:00:12+00:00" to an aware datetime; None if it isn't one.
    Aware matters: site_news compares it with timezone.now()."""
    try:
        value = datetime.fromisoformat((text or "").strip())
    except ValueError:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        return None
    return value
