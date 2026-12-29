"""A pull plan post on the gallery's shared layer (notes/pull-plan-database-plan.md, PR 1).

Nothing in the app makes a plan post yet: these build one straight in the
database and send it through everything that works on ANY gallery post (the
post routes, votes, views, comments, reports, the share page, the profile
card, moderation cards, the downvote alert, erasing an account, the admin),
so the plan kind is safe everywhere before the route that creates it exists.
The team gallery's own behaviour is pinned in test_gallery.py and
test_pvp_gallery.py; here only what a plan post changes.
"""

from unittest import mock

from django.db import IntegrityError, transaction
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from calculatorapi import gallery, moderation_cards
from calculatorapi.models import (
    CustomUser,
    GalleryPost,
    GalleryPostKind,
    GalleryReportReason,
    Plan,
    PlanSticker,
    PlanSweat,
    VoteValue,
)
from calculatorapi.tests.base import PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import make_scenario
from calculatorapi.tests.test_moderation_cards import CHANNEL, ok
from calculatorapi.tests.test_pvp_gallery import FORBIDDEN, ROW_KEYS, RouteFixture, all_keys
from calculatorapi.views.gallery_share import SITE_NAME

# A plan post's row: the common fields and the plan's own (test_plan_gallery.py
# pins what each holds). Opened, it adds the rows, the income block, the
# author's balances (test_plan_post_resources.py) and their selectors and packs
# (test_plan_post_purchases.py).
PLAN_ROW_KEYS = (ROW_KEYS - {"umas", "win", "win_rates"}) | {
    "plan", "yearly_spend", "sweat", "sticker", "strategies", "range", "untitled", "visibility",
}
PLAN_FULL_KEYS = PLAN_ROW_KEYS | {
    "strategy", "hidden", "can_edit", "rows", "income", "resources", "purchases", "step_up_picks", "campaign_notes",
}


def make_plan_post(user, **fields):
    """A plan post by `user`, made straight in the database."""
    return GalleryPost.objects.create(
        public_id=gallery.generate_unique_post_id(),
        author=user,
        kind=GalleryPostKind.PLAN,
        caption=fields.pop("caption", "F2P road to the anniversary"),
        strategy=fields.pop("strategy", "Skip everything until the anniversary."),
        plan_snapshot=fields.pop("plan_snapshot", {"rows": []}),
        **fields,
    )


class PlanPostConstraintTests(RouteFixture):

    def test_a_team_post_carries_no_plan_field(self):
        user = self.person()
        plan = Plan.objects.create(user=user, name="Main")
        for field, value in (
            ("plan_sweat", PlanSweat.COMP),
            ("plan_strategies", "front,end"),
            ("plan_sticker", PlanSticker.ADVICE),
            # 0 is an amount, so the rule must be "no value", never "not zero".
            ("plan_yearly_spend", 0),
            ("plan_range", make_scenario()),
            ("source_plan", plan),
        ):
            with self.subTest(field=field):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    GalleryPost.objects.create(
                        author=user, kind=GalleryPostKind.PVP_TEAM, champions_meeting=self.cm,
                        **{field: value},
                    )

    def test_a_plan_post_has_no_event(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_plan_post(self.person(), champions_meeting=self.cm)

    def test_a_plan_post_takes_every_plan_field(self):
        user = self.person()
        post = make_plan_post(
            user,
            plan_sweat=PlanSweat.NO_LIFE,
            plan_strategies="pace,late",
            plan_sticker=PlanSticker.OSHI,
            plan_yearly_spend=120,
            plan_range=make_scenario(),
            source_plan=Plan.objects.create(user=user, name="Main"),
        )
        self.assertTrue(post.is_plan)
        self.assertIsNone(post.event)

    def test_a_plan_may_have_several_posts(self):
        # The one-post-per-plan constraint went in 0145 (owner, 2026-11-24);
        # the cap on a person is plan_gallery's, tested in test_plan_gallery.
        user = self.person()
        plan = Plan.objects.create(user=user, name="Main")
        make_plan_post(user, source_plan=plan)
        make_plan_post(user, source_plan=plan)
        self.assertEqual(GalleryPost.objects.filter(source_plan=plan).count(), 2)
        # Posts whose plans were deleted have none, and may be several.
        make_plan_post(user)
        make_plan_post(user)

    def test_deleting_the_plan_or_the_scenario_leaves_the_post(self):
        user = self.person()
        plan = Plan.objects.create(user=user, name="Main")
        scenario = make_scenario()
        post = make_plan_post(user, source_plan=plan, plan_range=scenario)
        plan.delete()
        scenario.delete()
        post.refresh_from_db()
        self.assertIsNone(post.source_plan)
        self.assertIsNone(post.plan_range)


class PlanPostRouteTests(RouteFixture):  # pylint: disable=too-many-public-methods

    def setUp(self):
        super().setUp()
        self.author = self.person()
        self.post_row = make_plan_post(self.author)
        self.url = f"/gallery/posts/{self.post_row.public_id}"

    def reader(self):
        """An account with early access: Community plans is theirs first."""
        user = self.person()
        user.early_access = True
        user.save()
        return user

    def test_detail_is_open_to_everyone_and_says_its_kind(self):
        self.assertEqual(self.client_for(self.person()).get(self.url).status_code, 200)
        response = APIClient().get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.data), PLAN_FULL_KEYS)
        self.assertEqual(response.data["kind"], "plan")
        self.assertEqual(response.data["caption"], "F2P road to the anniversary")
        self.assertFalse(all_keys(response.data) & (FORBIDDEN | {"team", "event", "source_plan"}))

    def test_a_team_post_says_its_kind_too(self):
        team_post = self.post(self.person())
        response = APIClient().get(f"/gallery/posts/{team_post.public_id}")
        self.assertEqual(response.data["kind"], "pvp_team")

    def test_votes_both_ways_and_the_score_never_reads_below_zero(self):
        up, down, down_too = self.reader(), self.reader(), self.reader()
        self.assertEqual(self.client_for(up).put(f"{self.url}/vote", {"value": "up"}, format="json").status_code, 200)
        self.client_for(down).put(f"{self.url}/vote", {"value": "down"}, format="json")
        response = self.client_for(down_too).put(f"{self.url}/vote", {"value": "down"}, format="json")
        self.assertEqual(response.data["score"], 0)
        self.assertEqual(gallery.tally(self.post_row.votes), (1, 2))

    def test_a_view_is_counted(self):
        self.assertEqual(self.client_for(self.reader()).post(f"{self.url}/view").status_code, 204)
        self.post_row.refresh_from_db()
        self.assertEqual(self.post_row.view_count, 1)

    def test_comments(self):
        reader = self.reader()
        created = self.client_for(reader).post(f"{self.url}/comments", {"body": "Nice plan"}, format="json")
        self.assertEqual(created.status_code, 201)
        thread = self.client_for(self.reader()).get(f"{self.url}/comments")
        self.assertEqual(thread.status_code, 200)
        self.assertIn("Nice plan", str(thread.data))

    def test_every_route_is_open_to_everyone(self):
        """Votes, comments, reports, views and cards ask the same gate as the
        detail (gallery_access.can_open), which lets everyone in since the
        opening release (2026-11-30)."""
        comment = gallery.add_comment(self.reader(), self.post_row, "Nice plan")
        outsider = self.client_for(self.person())
        for client in (APIClient(), outsider):
            self.assertEqual(client.get(f"{self.url}/comments").status_code, 200)
            self.assertEqual(client.get(f"/profile-cards/post/{self.post_row.public_id}").status_code, 200)
            self.assertEqual(client.get(f"/profile-cards/comment/{comment.pk}").status_code, 200)
        self.assertLess(outsider.put(f"{self.url}/vote", {"value": "up"}, format="json").status_code, 300)
        self.assertEqual(outsider.post(f"{self.url}/comments", {"body": "Hi"}, format="json").status_code, 201)
        self.assertEqual(gallery.tally(self.post_row.votes), (1, 0))

    def test_a_card_lists_plan_posts_to_everyone(self):
        team_post = self.post(self.author)
        card = f"/profile-cards/post/{team_post.public_id}"

        def listed(client):
            return {row["kind"] for row in client.get(card).data["posts"]}

        # Everyone sees both kinds since the opening release (2026-11-30).
        for client in (APIClient(), self.client_for(self.person()), self.client_for(self.author)):
            self.assertEqual(listed(client), {"pvp_team", "plan"})

    def test_the_author_reaches_their_own_post_without_early_access(self):
        response = self.client_for(self.author).get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client_for(self.author).get(f"{self.url}/comments").status_code, 200)

    def test_report(self):
        response = self.client_for(self.reader()).post(
            "/gallery/reports", {"post": self.post_row.public_id, "reason": "spam"}, format="json"
        )
        self.assertEqual(response.status_code, 201)

    def test_the_author_takes_it_down(self):
        self.assertEqual(self.client_for(self.person()).delete(self.url).status_code, 404)
        self.assertEqual(self.client_for(self.author).delete(self.url).status_code, 204)
        self.assertFalse(GalleryPost.objects.filter(pk=self.post_row.pk).exists())

    def test_the_team_copy_route_refuses_a_plan_and_counts_nothing(self):
        response = APIClient().post(f"{self.url}/copy")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.data, {"error": "This post isn't available any more."})
        with self.assertRaises(gallery.GalleryRefused):
            gallery.copy_snapshot(mock.Mock(user=self.person()), self.post_row)
        self.post_row.refresh_from_db()
        self.assertEqual(self.post_row.copy_count, 0)

    def test_my_posts_lists_both_kinds(self):
        team_post = self.post(self.author)
        response = self.client_for(self.author).get("/gallery/my-posts")
        self.assertEqual(
            {(row["public_id"], row["kind"]) for row in response.data},
            {(team_post.public_id, "pvp_team"), (self.post_row.public_id, "plan")},
        )

    def test_never_in_an_event_feed(self):
        self.post(self.person())
        rows = self.feed().data["results"]
        self.assertNotIn(self.post_row.public_id, [row["public_id"] for row in rows])

    def test_share_page_names_a_plan_and_nothing_its_author_wrote(self):
        page = APIClient().get(f"/post/{self.post_row.public_id}")
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        self.assertIn("<title>Pull Plan Library</title>", html)
        self.assertNotIn(SITE_NAME + "</title>", html)
        self.assertNotIn(self.post_row.caption, html)
        self.assertNotIn(self.post_row.strategy, html)
        # The plan's own page, and the address a website from before those pages opens.
        self.assertIn(f"/app/plans/{self.post_row.public_id}", html)
        self.assertIn(f"/app/plans?post\\u003D{self.post_row.public_id}", html)
        self.assertIn("/version.json", html)
        picture = APIClient().get(f"/post/{self.post_row.public_id}/preview.jpg")
        self.assertEqual(picture.status_code, 200)
        self.assertEqual(picture["Content-Type"], "image/jpeg")

    def test_profile_card_lists_plans_with_their_totals(self):
        team_post = self.post(self.author)
        response = self.client_for(self.reader()).get(f"/profile-cards/post/{self.post_row.public_id}")
        self.assertEqual(response.status_code, 200)
        rows = {row["public_id"]: row for row in response.data["posts"]}
        self.assertEqual(set(rows), {team_post.public_id, self.post_row.public_id})
        self.assertEqual(rows[self.post_row.public_id]["kind"], "plan")
        self.assertEqual(
            rows[self.post_row.public_id]["totals"],
            {"row_count": 0, "pull_count": 0, "step_count": 0, "scout_count": 0},
        )
        self.assertIn("event", rows[team_post.public_id])

    def test_erasing_the_author_takes_it_away(self):
        gallery.erase_users([self.author])
        self.assertFalse(GalleryPost.objects.filter(pk=self.post_row.pk).exists())


class PlanPostAlertTests(RouteFixture):

    def test_the_downvote_alert_names_a_plan_not_an_event(self):
        post = make_plan_post(self.person())
        voters = [self.person() for _ in range(10)]
        with mock.patch.object(gallery.discord_messages, "send") as send:
            for voter in voters:
                gallery.vote(voter, post, VoteValue.DOWN)
        content = send.call_args.kwargs["content"]
        self.assertTrue(content.startswith("A pull plan is down to -10 (0 up, 10 down)"), content)
        self.assertNotIn(post.caption, content)


@override_settings(DISCORD_BOT_TOKEN="test-token", DISCORD_MOD_QUEUE_CHANNEL_ID=CHANNEL)
class PlanPostModerationCardTests(RouteFixture):

    def test_the_card_names_a_plan_and_its_two_texts(self):
        post = make_plan_post(self.person(display_name="CaratSaver"))
        with mock.patch("requests.request", return_value=ok()) as call:
            with self.captureOnCommitCallbacks(execute=True):
                gallery.report(self.person(), reason=GalleryReportReason.SPAM, post=post)
        card = call.call_args.kwargs["json"]["embeds"][0]
        self.assertEqual(card["title"], "Plan reported")
        self.assertIn("Title: F2P road to the anniversary", card["description"])
        self.assertIn("About this plan: Skip everything until the anniversary.", card["description"])

    def test_a_plan_with_no_words_says_so(self):
        post = make_plan_post(self.person(), caption="", strategy="")
        self.assertEqual(moderation_cards.item_text(post), "(a plan with no title or description)")


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class PlanPostAdminTests(RouteFixture):

    def setUp(self):
        super().setUp()
        self.client.force_login(CustomUser.objects.create_superuser(username="boss", password="x"))
        user = self.person()
        self.post_row = make_plan_post(
            user,
            plan_range=make_scenario(),
            source_plan=Plan.objects.create(user=user, name="Main"),
        )

    def test_the_post_pages_render_with_a_plan_post(self):
        listing = self.client.get(reverse("admin:calculatorapi_gallerypost_changelist"))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, self.post_row.public_id)
        page = self.client.get(reverse("admin:calculatorapi_gallerypost_change", args=[self.post_row.pk]))
        self.assertEqual(page.status_code, 200)
