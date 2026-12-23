"""What an author holds, on a Library post (plan_gallery.posted_balances): only
with "Include my current resources" ticked, only the ten balances, and only
where the post is sent in full.
"""

# Every class here sits on RouteFixture's chain plus this module's own fixture.
# pylint: disable=too-many-ancestors

from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from calculatorapi import moderation_cards, plan_gallery, plans
from calculatorapi.tests.test_gallery_plan_posts import PLAN_FULL_KEYS, PLAN_ROW_KEYS
from calculatorapi.tests.test_plan_gallery import BALANCES, NEVER_POSTED, PlanGalleryFixture
from calculatorapi.tests.test_plan_post_purchases import PLAN_BLOCK_KEYS
from calculatorapi.tests.test_pvp_gallery import FORBIDDEN, all_keys

BASE_KEYS = {"rows", "ends"}
# A number of its own for every balance, long enough that no id, count or date
# in a payload can be mistaken for one.
HELD = {field: 7_310_001 + index * 1_111 for index, field in enumerate(sorted(BALANCES))}


class ResourcePostFixture(PlanGalleryFixture):

    def setUp(self):
        super().setUp()
        self.author = self.member()
        self.hold(self.author, **HELD)
        self.main = self.plan(self.author)

    @staticmethod
    def hold(target, **amounts):
        """Set balances on a stats block (an account or an income profile)."""
        for field, amount in amounts.items():
            setattr(target, field, amount)
        target.save()

    def share(self, plan=None, **kwargs):
        """The post, with the resources box ticked."""
        return self.publish(self.author, plan or self.main, **{"include_resources": True, **kwargs})

    def assert_holds_nothing(self, response):
        """No balance in this response: no key of one, and no amount."""
        self.assertIn(response.status_code, (200, 201))
        self.assertFalse(all_keys(getattr(response, "data", None) or {}) & BALANCES)
        text = response.content.decode()
        for field, amount in HELD.items():
            self.assertNotIn(str(amount), text, field)


class WhatIsFrozenTests(ResourcePostFixture):

    def test_nothing_unless_the_box_is_literally_true(self):
        self.assertEqual(set(self.publish(self.author, self.main).plan_snapshot), BASE_KEYS)
        for value in (False, None, "true", "yes", 1, [True], {"include": True}):
            with self.subTest(value=value):
                self.assertEqual(set(self.share(include_resources=value).plan_snapshot), BASE_KEYS)

    def test_no_other_box_brings_them(self):
        """Every other box ticked, this one left out: today's key set, and not
        one balance anywhere in what was frozen."""
        post = self.publish(
            self.author, self.main, include_notes=True, include_income=True, include_purchases=True
        )
        self.assertEqual(set(post.plan_snapshot), BASE_KEYS | {"income"})
        self.assertFalse(all_keys(post.plan_snapshot) & BALANCES)

    def test_a_share_links_settings_never_tick_it(self):
        self.main.share_stats = self.main.is_shared = True
        self.main.save()
        self.assertEqual(set(self.publish(self.author, self.main).plan_snapshot), BASE_KEYS)

    def test_the_ten_balances_and_nothing_else(self):
        self.hold(self.author, webstore_bonus=True, include_purchases_in_projection=True)
        snapshot = self.share().plan_snapshot
        self.assertEqual(set(snapshot), BASE_KEYS | {"resources"})
        self.assertEqual(snapshot["resources"], HELD)
        both = self.share(include_income=True).plan_snapshot
        self.assertEqual(set(both), BASE_KEYS | {"resources", "income"})
        self.assertEqual(set(both["income"]), set(plan_gallery.POSTED_INCOME_FIELDS))
        self.assertFalse(all_keys(both) & NEVER_POSTED)

    def test_a_plan_with_its_own_resources_posts_that_blocks_numbers(self):
        plans.attach_income_profile(self.main)
        self.main.refresh_from_db()
        self.hold(self.main.income_profile, **{**dict.fromkeys(BALANCES, 0), "current_carat": 42})
        self.assertEqual(
            self.share().plan_snapshot["resources"], {**dict.fromkeys(BALANCES, 0), "current_carat": 42}
        )

    def test_holding_nothing_freezes_nothing(self):
        # A negative number is not something held either.
        self.hold(self.author, **{**dict.fromkeys(BALANCES, 0), "current_carat": -5})
        post = self.share()
        self.assertEqual(set(post.plan_snapshot), BASE_KEYS)

    def test_the_post_is_frozen(self):
        post = self.share()
        self.hold(self.author, **dict.fromkeys(BALANCES, 3))
        opened = APIClient().get(f"/gallery/posts/{post.public_id}")
        self.assertEqual(opened.data["resources"], HELD)


class UpdateTests(ResourcePostFixture):

    def test_ticking_it_alone_is_an_edit_and_posting_without_it_takes_them_off(self):
        plain = self.publish(self.author, self.main)
        ticked = self.share()
        self.assertEqual(ticked.pk, plain.pk)
        self.assertGreater(ticked.content_updated_at, plain.content_updated_at)
        # The same again, with other words, is not one.
        self.assertEqual(self.share(caption="New words").content_updated_at, ticked.content_updated_at)

        self.hold(self.author, current_carat=5)
        spent = self.share()
        self.assertGreater(spent.content_updated_at, ticked.content_updated_at)

        off = self.publish(self.author, self.main)
        self.assertEqual(off.pk, plain.pk)
        self.assertEqual(set(off.plan_snapshot), BASE_KEYS)
        self.assertGreater(off.content_updated_at, spent.content_updated_at)
        self.assertIsNone(APIClient().get(f"/gallery/posts/{off.public_id}").data["resources"])


class OnTheWireTests(ResourcePostFixture):

    def test_the_route_takes_the_flag_and_answers_the_open_post(self):
        client = self.client_for(self.author)
        body = {"caption": "Hi", "confirm_public_identity": True}
        url = f"/plans/{self.main.id}/publish"
        for extra in ({}, {"include_resources": "true"}, {"include_resources": 1}, {"include_income": True}):
            with self.subTest(extra=extra):
                answer = client.post(url, {**body, **extra}, format="json")
                self.assert_holds_nothing(answer)
                self.assertIsNone(answer.data["resources"])
                self.assertFalse(answer.data["plan"]["has_resources"])
        ticked = client.post(url, {**body, "include_resources": True}, format="json")
        self.assertEqual(ticked.status_code, 200)
        self.assertEqual(set(ticked.data), PLAN_FULL_KEYS)
        self.assertEqual(ticked.data["resources"], HELD)
        self.assertTrue(ticked.data["plan"]["has_resources"])

    def test_unticked_no_payload_holds_one(self):
        post = self.publish(
            self.author, self.main, include_notes=True, include_income=True, include_purchases=True
        )
        client = self.client_for(self.author)
        for url in ("/plan-gallery", f"/gallery/posts/{post.public_id}", "/gallery/my-posts",
                    f"/profile-cards/post/{post.public_id}", f"/post/{post.public_id}"):
            with self.subTest(url=url):
                self.assert_holds_nothing(client.get(url))

    def test_ticked_the_open_post_does_and_the_feed_card_and_report_do_not(self):
        post = self.share(include_income=True)
        reader = self.client_for(self.member())
        opened = reader.get(f"/gallery/posts/{post.public_id}")
        self.assertEqual(set(opened.data), PLAN_FULL_KEYS)
        self.assertEqual(opened.data["resources"], HELD)
        self.assertFalse(all_keys(opened.data) & (FORBIDDEN | NEVER_POSTED))
        # The list says so with a flag, and carries none of it.
        feed = self.feed()
        row = feed.data["results"][0]
        self.assertEqual(set(row), PLAN_ROW_KEYS)
        self.assertEqual(set(row["plan"]), PLAN_BLOCK_KEYS)
        self.assertTrue(row["plan"]["has_resources"])
        self.assert_holds_nothing(feed)
        self.assert_holds_nothing(reader.get(f"/profile-cards/post/{post.public_id}"))
        self.assertNotIn(str(HELD["current_carat"]), moderation_cards.item_text(post))

    def test_the_link_preview_gains_nothing(self):
        plain = self.publish(self.author, self.main)
        url = f"/post/{plain.public_id}"
        page = APIClient().get(url).content
        self.share()
        self.assertEqual(APIClient().get(url).content, page)

    def test_a_private_post_shows_them_to_its_author_alone(self):
        post = self.share(visibility="private", confirm_public_identity=False)
        url = f"/gallery/posts/{post.public_id}"
        self.assertEqual(self.client_for(self.author).get(url).data["resources"], HELD)
        self.assertEqual(self.client_for(self.member()).get(url).status_code, 404)

    def test_a_readers_saved_list_sends_whole_posts_until_they_may_not_open_one(self):
        """The saved and upvoted lists send posts in full, balances included,
        and only the ones the reader could open anyway."""
        post = self.share()
        reader = self.client_for(self.member())
        reader.put(f"/gallery/posts/{post.public_id}/save")
        saved = reader.get("/gallery/saved")
        self.assertEqual([row["resources"] for row in saved.data["results"]], [HELD])
        # Taken off the post: gone from the list too.
        self.publish(self.author, self.main)
        self.assert_holds_nothing(reader.get("/gallery/saved"))
        # Shown again, then made private: the post itself leaves the list.
        self.share(visibility="private", confirm_public_identity=False)
        hidden = reader.get("/gallery/saved")
        self.assertEqual(hidden.data["results"], [])
        self.assert_holds_nothing(hidden)

    def test_a_copy_brings_none_of_it(self):
        post = self.share(include_income=True)
        url = f"/plan-gallery/posts/{post.public_id}/copy"
        guest = APIClient().post(url)
        self.assert_holds_nothing(guest)
        self.assertIsNone(guest.data["user_stats_data"])

        copier = self.member()
        self.hold(copier, current_carat=12)
        client = self.client_for(copier)
        taken = client.post(url, {"name": "Borrowed"}, format="json")
        self.assertEqual(taken.status_code, 201)
        # The answer carries the plan's stats, which are the copier's own.
        self.assertEqual(taken.data["user_stats_data"]["current_carat"], 12)
        for amount in HELD.values():
            self.assertNotIn(str(amount), taken.content.decode())
        copy = copier.plans.get(name="Borrowed")
        self.assertIsNone(copy.income_profile)
        copier.refresh_from_db()
        self.assertEqual(copier.current_carat, 12)

    def test_the_feed_and_the_open_post_cost_the_same(self):
        client = self.client_for(self.member())
        post = self.publish(self.author, self.main)

        def count(url):
            client.get(url)  # warm whatever is remembered
            with CaptureQueriesContext(connection) as queries:
                client.get(url)
            return len(queries)

        urls = ("/plan-gallery", f"/gallery/posts/{post.public_id}")
        before = [count(url) for url in urls]
        self.share()
        self.assertEqual([count(url) for url in urls], before)
