"""Henry's latest videos (calculatorapi/youtube_feed.py; notes/latest-video-plan.md,
Design 1 to 4): the feed is parsed, a bad fetch keeps the last good list, one
fetch per 15 minutes, and GET /site-content carries the newest. requests.get is
always mocked: no test ever reaches YouTube."""
import datetime
from unittest import mock

import requests
from django.conf import settings
from django.test import override_settings
from django.utils import timezone

from calculatorapi import youtube_feed
from calculatorapi.tests.base import CalculatorTestCase


def feed(*entries):
    """A feed in YouTube's shape, one <entry> per (video_id, title, published)."""
    body = "".join(
        f"""
        <entry>
          <id>yt:video:{video_id}</id>
          <yt:videoId>{video_id}</yt:videoId>
          <title>{title}</title>
          <published>{published}</published>
        </entry>"""
        for video_id, title, published in entries
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
      xmlns:media="http://search.yahoo.com/mrss/" xmlns="http://www.w3.org/2005/Atom">
  <title>Uploads from Henry Handsome Derby</title>{body}
</feed>""".encode()


PISCES = ("aaaaaaaaaaa", "Pisces Cup guide", "2026-12-06T17:00:12+00:00")
CYGAMES = ("bbbbbbbbbbb", "CYGAMES SAVED THE GLOBAL SERVER!!", "2026-11-25T18:30:00+00:00")


class FakeFeedResponse:  # pylint: disable=too-few-public-methods
    """A requests.Response with the two things _fetch reads."""

    def __init__(self, content=b"", status_code=200):
        self.content = content
        self.status_code = status_code


def respond(*results):
    """A requests.get mock answering each call with the next result: bytes for
    a 200 with that body, an int for that status, an exception to raise."""
    def answer(value):
        if isinstance(value, Exception):
            raise value
        if isinstance(value, int):
            return FakeFeedResponse(status_code=value)
        return FakeFeedResponse(value)
    calls = iter(results)
    return mock.patch.object(youtube_feed.requests, "get", side_effect=lambda *a, **k: answer(next(calls)))


class FeedSwitchTests(CalculatorTestCase):

    def test_a_test_run_starts_with_the_feed_off(self):
        # The runner's override and settings.py's CALCULATOR_TEST_RUN branch:
        # without them, every test that reads GET /account would call YouTube.
        self.assertFalse(settings.YOUTUBE_FEED_ENABLED)

    def test_off_means_no_request_and_no_videos(self):
        with mock.patch.object(youtube_feed.requests, "get") as get:
            self.assertEqual(youtube_feed.latest_videos(), [])
            self.assertIsNone(youtube_feed.latest())
        get.assert_not_called()


@override_settings(YOUTUBE_FEED_ENABLED=True)
class FeedTests(CalculatorTestCase):

    def expire(self):
        """Fifteen minutes on: the fresh list is gone, the last good one isn't."""
        youtube_feed._cache().delete(youtube_feed.FRESH_KEY)  # pylint: disable=protected-access

    def test_parses_the_feed_newest_first(self):
        with respond(feed(CYGAMES, PISCES)) as get:
            videos = youtube_feed.latest_videos()
        self.assertEqual([video["video_id"] for video in videos], ["aaaaaaaaaaa", "bbbbbbbbbbb"])
        self.assertEqual(videos[0]["title"], "Pisces Cup guide")
        self.assertEqual(
            videos[0]["published_at"],
            datetime.datetime(2026, 12, 6, 17, 0, 12, tzinfo=datetime.UTC),
        )
        # The stream-free feed (long-form uploads only), with a timeout.
        (url,), kwargs = get.call_args
        self.assertEqual(url, "https://www.youtube.com/feeds/videos.xml?playlist_id=UULFbKJl479CjOtg57eF-GhUDw")
        self.assertEqual(kwargs["timeout"], 5)

    def test_an_entry_that_is_not_a_video_is_skipped(self):
        broken = ("javascript:alert(1)", "Bad id", "2026-12-01T00:00:00+00:00")
        undated = ("ccccccccccc", "No date", "soon")
        with respond(feed(PISCES, broken, undated)):
            self.assertEqual([video["video_id"] for video in youtube_feed.latest_videos()], ["aaaaaaaaaaa"])

    def test_one_fetch_per_fifteen_minutes(self):
        with respond(feed(PISCES)) as get:
            youtube_feed.latest_videos()
            youtube_feed.latest_videos()
            youtube_feed.latest()
        self.assertEqual(get.call_count, 1)

    def test_nothing_before_a_good_fetch_is_empty(self):
        for failure in (requests.Timeout("slow"), 404, b"not xml", feed()):
            with self.subTest(failure=failure):
                youtube_feed._cache().clear()  # pylint: disable=protected-access
                with self.assertLogs("calculatorapi.youtube_feed", "WARNING"), respond(failure):
                    self.assertEqual(youtube_feed.latest_videos(), [])
                    self.assertIsNone(youtube_feed.latest())

    def test_a_failure_keeps_the_last_good_list(self):
        with respond(feed(PISCES)):
            good = youtube_feed.latest_videos()
        for failure in (requests.Timeout("slow"), requests.ConnectionError("down"), 404, 500, b"<feed", feed()):
            with self.subTest(failure=failure):
                self.expire()
                with self.assertLogs("calculatorapi.youtube_feed", "WARNING"), respond(failure):
                    self.assertEqual(youtube_feed.latest_videos(), good)

    def test_a_failure_waits_fifteen_minutes_before_trying_again(self):
        with self.assertLogs("calculatorapi.youtube_feed", "WARNING"), respond(404) as get:
            youtube_feed.latest_videos()
            youtube_feed.latest_videos()
        self.assertEqual(get.call_count, 1)

    def test_a_good_fetch_after_a_bad_one_replaces_the_list(self):
        with respond(feed(CYGAMES)):
            youtube_feed.latest_videos()
        self.expire()
        with respond(feed(PISCES, CYGAMES)):
            self.assertEqual(youtube_feed.latest()["video_id"], "aaaaaaaaaaa")

    def test_while_one_request_refreshes_the_others_serve_the_last_good_list(self):
        with respond(feed(PISCES)):
            good = youtube_feed.latest_videos()
        self.expire()
        # Another request holds the refresh: this one neither fetches nor waits.
        youtube_feed._cache().add(youtube_feed.REFRESH_LOCK_KEY, True, 10)  # pylint: disable=protected-access
        with mock.patch.object(youtube_feed.requests, "get") as get:
            self.assertEqual(youtube_feed.latest_videos(), good)
        get.assert_not_called()

    def test_a_premiere_still_to_come_is_not_the_latest(self):
        ahead = (timezone.now() + datetime.timedelta(days=1)).isoformat()
        with respond(feed(("ddddddddddd", "Premiere", ahead), PISCES)):
            self.assertEqual(youtube_feed.latest()["video_id"], "aaaaaaaaaaa")

    def test_site_content_carries_the_latest_video(self):
        with respond(feed(CYGAMES, PISCES)):
            body = self.client.get("/site-content").json()
        self.assertEqual(body["latest_video"], {
            "video_id": "aaaaaaaaaaa",
            "title": "Pisces Cup guide",
            "published_at": "2026-12-06T17:00:12Z",
        })

    def test_site_content_says_null_with_no_good_fetch(self):
        with self.assertLogs("calculatorapi.youtube_feed", "WARNING"), respond(requests.Timeout("slow")):
            body = self.client.get("/site-content").json()
        self.assertIsNone(body["latest_video"])
        # The pages and the FAQ are unaffected.
        self.assertTrue(body["pages"])
