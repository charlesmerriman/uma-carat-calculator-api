"""The bell's site news (notes/comment-notifications-plan.md, Design 7 and 8):
each kind's rule, only confirmed dates, the switches and the seen time."""
import datetime
from unittest import mock

from django.utils import timezone

from calculatorapi import pvp_guide_editing, site_news, youtube_feed
from calculatorapi.models import (
    BannerTimeline,
    CalculationConstants,
    ChangelogEntry,
    Plan,
    PvpGuide,
    UserPlannedBanner,
)
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import (
    auth_client,
    make_champions_meeting,
    make_league_of_heroes,
    make_timeline,
    make_uma_banner,
    make_user,
)

DAY = datetime.timedelta(days=1)


class SiteNewsFixture(CalculatorTestCase):

    def setUp(self):
        self.now = timezone.now()
        self.user = make_user("reader")
        # Joined a month ago, so the news below is newer than the account.
        self.user.date_joined = self.now - 30 * DAY
        self.user.save()
        self.client_, _ = auth_client(self.user)

    def news(self, kind=None):
        """The list's items, fresh (the news is cached for five minutes)."""
        site_news._cache().clear()  # pylint: disable=protected-access
        items = self.client_.get("/notifications").json()["items"]
        return [item for item in items if kind is None or item["kind"] == kind]

    def unread(self):
        site_news._cache().clear()  # pylint: disable=protected-access
        return self.client_.get("/notifications/count").json()["unread"]

    def predicted_timeline(self, name="Predicted"):
        """A banner with JP dates only: the site predicts its Global run."""
        return make_timeline(name=name, jp_start_date=self.now - 400 * DAY, jp_end_date=self.now - 390 * DAY)


class ChangelogNewsTests(SiteNewsFixture):

    def test_a_new_entry_is_a_link_to_the_changelog(self):
        ChangelogEntry.objects.create(title="Bells", version="v2.28", date=self.now.date())
        [item] = self.news("changelog")
        # Open at that entry, not only at the page.
        self.assertEqual(item["link"], "/changelog#v2.28")
        self.assertEqual(item["version"], "v2.28")
        self.assertFalse(item["read"])

    def test_an_entry_older_than_the_bell_is_no_news(self):
        entry = ChangelogEntry.objects.create(title="Old", date=self.now.date())
        ChangelogEntry.objects.filter(pk=entry.pk).update(created_at=None)
        self.assertEqual(self.news("changelog"), [])

    def test_an_entry_past_the_window_is_no_news(self):
        entry = ChangelogEntry.objects.create(title="Old", date=self.now.date())
        ChangelogEntry.objects.filter(pk=entry.pk).update(created_at=self.now - 20 * DAY)
        self.assertEqual(self.news("changelog"), [])


class BannerNewsTests(SiteNewsFixture):

    def test_filling_the_global_start_confirms_once(self):
        banner = self.predicted_timeline("Kitasan Black")
        self.assertIsNone(banner.global_confirmed_at)
        banner.global_start_date = self.now + 10 * DAY
        banner.global_end_date = self.now + 20 * DAY
        banner.save()
        stamped = banner.global_confirmed_at
        self.assertIsNotNone(stamped)
        banner.name = "Kitasan Black (renamed)"
        banner.save()
        banner.refresh_from_db()
        self.assertEqual(banner.global_confirmed_at, stamped)
        [item] = self.news("banner_confirmed")
        self.assertEqual(item["banner"]["id"], banner.pk)
        self.assertEqual(item["link"], f"/app/timeline?focus=banner-{banner.pk}")
        # Starting in ten days: confirmed is news, live is not yet.
        self.assertEqual(self.news("banner_started"), [])

    def test_a_banner_confirmed_before_the_bell_never_makes_news(self):
        banner = make_timeline(name="Old", global_start_date=self.now - 2 * DAY,
                               global_end_date=self.now + 5 * DAY)
        BannerTimeline.objects.filter(pk=banner.pk).update(global_confirmed_at=None)
        banner.refresh_from_db()
        banner.name = "Old, edited"
        banner.save()
        banner.refresh_from_db()
        self.assertIsNone(banner.global_confirmed_at)
        self.assertEqual(self.news("banner_confirmed"), [])

    def test_a_confirmed_banner_going_live_is_news_with_its_details(self):
        banner = make_timeline(name="Live", global_start_date=self.now - DAY, global_end_date=self.now + 9 * DAY)
        make_uma_banner(timeline=banner)
        [item] = self.news("banner_started")
        self.assertEqual(item["banner"]["title"], "Live")
        self.assertEqual(item["created_at"][:10], str((self.now - DAY).date()))
        self.assertIsNotNone(item["banner"]["ends_at"])

    def test_a_predicted_banner_is_never_news(self):
        self.predicted_timeline()
        self.assertEqual(self.news("banner_started"), [])
        self.assertEqual(self.news("banner_confirmed"), [])


class RegistrationNewsTests(SiteNewsFixture):

    def test_a_confirmed_cm_registration_opening_is_news(self):
        # Starts tomorrow; registration opened 72 hours before, two days ago.
        cm = make_champions_meeting(name="CM 22", global_start_date=self.now + DAY,
                                    global_end_date=self.now + 8 * DAY)
        [item] = self.news("pvp_registration")
        self.assertEqual(item["event"], "CM 22")
        self.assertEqual(item["link"], f"/app/pvp?event=cm-{cm.pk}")

    def test_a_registration_still_to_come_or_predicted_is_no_news(self):
        make_champions_meeting(name="Later", global_start_date=self.now + 10 * DAY,
                               global_end_date=self.now + 17 * DAY)
        make_champions_meeting(name="Guess", jp_start_date=self.now - 300 * DAY,
                               jp_end_date=self.now - 293 * DAY)
        self.assertEqual(self.news("pvp_registration"), [])

    def test_loh_waits_for_its_registration_hours(self):
        make_league_of_heroes(name="LoH 1", global_start_date=self.now + DAY, global_end_date=self.now + 7 * DAY)
        self.assertEqual(self.news("pvp_registration"), [])
        constants = CalculationConstants.load()
        constants.loh_registration_opens_hours = -48
        constants.save()
        [item] = self.news("pvp_registration")
        self.assertEqual(item["event"], "LoH 1")


class GuideNewsTests(SiteNewsFixture):

    def setUp(self):
        super().setUp()
        self.editor = make_user("editor", is_staff=True)
        self.cm = make_champions_meeting(name="CM 23", global_start_date=self.now + 30 * DAY,
                                         global_end_date=self.now + 37 * DAY)
        self.guide = PvpGuide.objects.create(champions_meeting=self.cm, visibility="private")

    def test_a_guide_turning_public_is_news_once(self):
        self.assertEqual(self.news("pvp_guide"), [])
        pvp_guide_editing.set_visibility(self.guide, self.editor, "public")
        [item] = self.news("pvp_guide")
        self.assertEqual(item["event"], "CM 23")
        first = PvpGuide.objects.get(pk=self.guide.pk).public_at
        # Taken down: no news. Put back: the same moment, not a second one.
        pvp_guide_editing.set_visibility(self.guide, self.editor, "private")
        self.assertEqual(self.news("pvp_guide"), [])
        pvp_guide_editing.set_visibility(self.guide, self.editor, "public")
        self.assertEqual(PvpGuide.objects.get(pk=self.guide.pk).public_at, first)
        self.assertEqual(len(self.news("pvp_guide")), 1)

    def test_supporters_only_is_not_public(self):
        pvp_guide_editing.set_visibility(self.guide, self.editor, "supporters")
        self.assertIsNone(PvpGuide.objects.get(pk=self.guide.pk).public_at)


class EndingSoonTests(SiteNewsFixture):

    def setUp(self):
        super().setUp()
        self.plan = Plan.objects.create(user=self.user, name="Main", is_active=True)
        self.banner = make_timeline(name="Ending", global_start_date=self.now - 9 * DAY,
                                    global_end_date=self.now + 12 * datetime.timedelta(hours=1))

    def plan_row(self, timeline, **fields):
        return UserPlannedBanner.objects.create(
            plan=self.plan, number_of_pulls=50, reserved_copies=0,
            banner_uma=make_uma_banner(timeline=timeline), **fields,
        )

    def test_a_planned_banner_ending_within_a_day_is_news(self):
        self.plan_row(self.banner)
        [item] = self.news("banner_ending")
        self.assertEqual(item["banner"]["id"], self.banner.pk)
        self.assertEqual(item["link"], "/app")
        self.assertFalse(item["read"])

    def test_not_planned_excluded_or_far_off_is_no_news(self):
        make_uma_banner(timeline=self.banner)  # on the Timeline, not on the plan
        later = make_timeline(name="Later", global_start_date=self.now - DAY, global_end_date=self.now + 5 * DAY)
        self.plan_row(later)
        excluded = make_timeline(name="Skipped", global_start_date=self.now - DAY,
                                 global_end_date=self.now + 6 * datetime.timedelta(hours=1))
        self.plan_row(excluded, excluded_from_projection=True)
        self.assertEqual(self.news("banner_ending"), [])

    def test_only_the_active_plan_counts_and_none_is_created(self):
        other = Plan.objects.create(user=self.user, name="Other", is_active=False)
        UserPlannedBanner.objects.create(
            plan=other, number_of_pulls=50, reserved_copies=0,
            banner_uma=make_uma_banner(timeline=self.banner),
        )
        self.assertEqual(self.news("banner_ending"), [])
        self.plan.delete()
        self.assertEqual(self.news("banner_ending"), [])
        self.assertFalse(Plan.objects.filter(user=self.user, is_active=True).exists())


class VideoNewsTests(SiteNewsFixture):
    """Henry's new long-form videos (notes/latest-video-plan.md, Design 5 and 6).
    The feed itself is tests/test_youtube_feed.py; here it is mocked whole."""

    def setUp(self):
        super().setUp()
        self.video = {"video_id": "aaaaaaaaaaa", "title": "Pisces Cup guide", "published_at": self.now - DAY}
        # The feed answers with one video posted yesterday, and the release
        # guard sits a month back unless a test moves it.
        patchers = (
            mock.patch.object(youtube_feed, "latest_videos", side_effect=lambda: [self.video]),
            mock.patch.object(site_news, "VIDEO_NEWS_FROM", self.now - 30 * DAY),
        )
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_new_video_is_news_that_opens_it_on_youtube(self):
        [item] = self.news("new_video")
        self.assertEqual(item["id"], "video-aaaaaaaaaaa")
        self.assertEqual(item["title"], "Pisces Cup guide")
        self.assertEqual(item["link"], "https://www.youtube.com/watch?v=aaaaaaaaaaa")
        self.assertFalse(item["read"])
        self.assertEqual(self.unread(), 1)

    def test_a_video_from_before_the_release_is_no_news(self):
        # Release day lights no bell: the guard sits after yesterday's video.
        with mock.patch.object(site_news, "VIDEO_NEWS_FROM", self.now - DAY / 2):
            self.assertEqual(self.news("new_video"), [])
            self.assertEqual(self.unread(), 0)

    def test_a_video_past_the_window_is_no_news(self):
        self.video["published_at"] = self.now - 20 * DAY
        self.assertEqual(self.news("new_video"), [])

    def test_the_switch_hides_it_from_the_list_and_the_count(self):
        response = self.client_.patch("/account", {"notifications_off": ["new_video"]}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["notifications_off"], ["new_video"])
        self.assertEqual(self.news("new_video"), [])
        self.assertEqual(self.unread(), 0)

    def test_an_account_made_after_the_video_sees_it_as_read(self):
        newcomer = make_user("newcomer")
        client, _ = auth_client(newcomer)
        site_news._cache().clear()  # pylint: disable=protected-access
        self.assertEqual(client.get("/notifications/count").json()["unread"], 0)
        [item] = [item for item in client.get("/notifications").json()["items"] if item["kind"] == "new_video"]
        self.assertTrue(item["read"])


class SwitchesAndSeenTests(SiteNewsFixture):

    def setUp(self):
        super().setUp()
        ChangelogEntry.objects.create(title="Bells", version="v2.28", date=self.now.date())
        make_timeline(name="Live", global_start_date=self.now - DAY, global_end_date=self.now + 9 * DAY)

    def test_news_counts_until_the_bell_is_opened(self):
        # The changelog entry, the banner's confirmation (made now) and its start.
        self.assertEqual(self.unread(), 3)
        self.assertEqual(self.client_.get("/account").json()["unread_notifications"], 3)
        self.client_.post("/notifications/read")
        self.assertEqual(self.unread(), 0)
        self.assertTrue(all(item["read"] for item in self.news()))

    def test_a_switched_off_kind_leaves_the_list_and_the_count(self):
        self.client_.patch("/account", {"notifications_off": ["changelog", "banner_confirmed"]}, format="json")
        self.assertEqual(self.unread(), 1)
        self.assertEqual({item["kind"] for item in self.news()}, {"banner_started"})

    def test_a_new_account_starts_with_nothing_unread(self):
        newcomer = make_user("newcomer")
        client, _ = auth_client(newcomer)
        site_news._cache().clear()  # pylint: disable=protected-access
        self.assertEqual(client.get("/notifications/count").json()["unread"], 0)
        items = client.get("/notifications").json()["items"]
        self.assertTrue(items)
        self.assertTrue(all(item["read"] for item in items))
