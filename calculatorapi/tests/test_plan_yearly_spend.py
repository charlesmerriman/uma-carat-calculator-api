"""The yearly amount on a pull plan post (plan_gallery.clean_spend, set_spend,
filtered; notes/yearly-spend-plan.md)."""

# PlanGalleryFixture sits on RouteFixture's chain.
# pylint: disable=too-many-ancestors

from calculatorapi import gallery, moderation_cards, plan_gallery
from calculatorapi.models import GalleryPostVisibility
from calculatorapi.tests.test_plan_gallery import PlanGalleryFixture


class YearlySpendTests(PlanGalleryFixture):
    """The yearly amount an author types (notes/yearly-spend-plan.md), which
    replaced the spending labels."""

    def test_an_amount_posts_as_typed_and_a_bad_one_is_refused(self):
        user = self.member()
        for value, stored in ((120, 120), (0, 0), (100_000, 100_000), (None, None), ("", None)):
            with self.subTest(value=value):
                post = self.publish(user, yearly_spend=value, as_new=True, visibility="private")
                post.refresh_from_db()
                self.assertEqual(post.plan_yearly_spend, stored)
        # True is 1 to Python, so it is refused by name; "120" is not a number.
        for value in (True, False, 12.5, -1, 100_001, "120", "lots", [120]):
            with self.subTest(value=value):
                with self.assertRaises(gallery.GalleryRefused) as refused:
                    self.publish(user, yearly_spend=value)
                self.assertEqual(refused.exception.field, "yearly_spend")
                self.assertEqual(refused.exception.message, "Use a whole number from 0 to 100,000.")

    def test_an_update_that_does_not_name_it_keeps_the_amount(self):
        user = self.member()
        plan = self.plan(user)
        client = self.client_for(user)

        def publish(**body):
            response = client.post(
                f"/plans/{plan.id}/publish", {"caption": "Mine", "confirm_public_identity": True, **body}, format="json"
            )
            self.assertIn(response.status_code, (200, 201), response.data)
            return response.data["yearly_spend"]

        self.assertEqual(publish(yearly_spend=120), 120)
        self.assertEqual(publish(), 120)
        self.assertEqual(publish(yearly_spend=0), 0)
        self.assertIsNone(publish(yearly_spend=None))

    def test_a_tab_from_before_the_amounts_still_works(self):
        """It sends its label on an update and in the feed's address, both ignored,
        and loops over `filters.spending`, so the list is there and empty."""
        user = self.member()
        self.publish(user, yearly_spend=120)
        response = self.client_for(user).post(
            f"/plans/{self.plan(user).id}/publish",
            {"caption": "Mine", "confirm_public_identity": True, "spending": "whale"}, format="json",
        )
        self.assertEqual((response.status_code, response.data["yearly_spend"]), (200, 120), response.data)
        self.assertNotIn("spending", response.data)
        feed = self.feed(spending="whale").data
        self.assertEqual((feed["count"], feed["filters"]["spending"]), (1, []))

    def test_the_author_changes_it_on_the_post_and_no_date_moves(self):
        author = self.member()
        post = self.publish(author)
        before = (post.published_at, post.content_updated_at)
        client = self.client_for(author)
        url = f"/gallery/posts/{post.public_id}"
        self.assertEqual(self.feed(spend_min=0).data["count"], 0)
        response = client.patch(url, {"yearly_spend": 120}, format="json")
        self.assertEqual((response.status_code, response.data["yearly_spend"]), (200, 120))
        post.refresh_from_db()
        self.assertEqual((post.published_at, post.content_updated_at), before)
        self.assertEqual(post.visibility, GalleryPostVisibility.PUBLIC)
        # The remembered feed forgot that it had none.
        self.assertEqual(self.feed(spend_min=0).data["count"], 1)
        self.assertEqual(client.patch(url, {"yearly_spend": True}, format="json").status_code, 400)
        self.assertIsNone(client.patch(url, {"yearly_spend": None}, format="json").data["yearly_spend"])
        # None of the keys is still read as a level, public when left out.
        self.assertEqual(client.patch(url, {}, format="json").status_code, 200)

    def test_nobody_else_can_change_it(self):
        post = self.publish(self.member(), yearly_spend=120)
        response = self.client_for(self.member()).patch(
            f"/gallery/posts/{post.public_id}", {"yearly_spend": 5}, format="json"
        )
        self.assertEqual(response.status_code, 404)
        with self.assertRaises(gallery.GalleryRefused):
            plan_gallery.set_spend(self.member(), post, 5)
        post.refresh_from_db()
        self.assertEqual(post.plan_yearly_spend, 120)

    def test_the_range_takes_both_ends_and_leaves_out_a_post_without_an_amount(self):
        for caption, amount in (("Nothing", 0), ("Some", 120), ("More", 600), ("Lots", 30_000), ("Unsaid", None)):
            self.publish(self.member(), caption=caption, yearly_spend=amount)

        def captions(**params):
            return [row["caption"] for row in self.feed(sort="new", **params).data["results"]]

        self.assertEqual(captions(), ["Unsaid", "Lots", "More", "Some", "Nothing"])
        self.assertEqual(captions(spend_min=0, spend_max=0), ["Nothing"])
        self.assertEqual(captions(spend_max=0), ["Nothing"])
        self.assertEqual(captions(spend_min=0), ["Lots", "More", "Some", "Nothing"])
        self.assertEqual(captions(spend_min=100, spend_max=1000), ["More", "Some"])
        self.assertEqual(captions(spend_min=120, spend_max=600), ["More", "Some"])
        self.assertEqual(captions(spend_min=5000), ["Lots"])
        # Unreadable is no filter at all.
        self.assertEqual(len(captions(spend_min="lots", spend_max="")), 5)

    def test_the_slider_has_stops_only_once_a_listed_plan_has_an_amount(self):
        self.publish(self.member())
        self.publish(self.member(), yearly_spend=50, visibility="link")
        self.assertEqual(self.feed().data["filters"]["spend_stops"], [])
        self.publish(self.member(), yearly_spend=0)
        self.assertEqual(self.feed().data["filters"]["spend_stops"], list(plan_gallery.SPEND_STOPS))

    def test_it_shows_on_the_post_and_nowhere_else(self):
        author = self.member()
        post = self.publish(author, yearly_spend=98_765)
        self.assertEqual(self.feed().data["results"][0]["yearly_spend"], 98_765)
        reader = self.client_for(self.member())
        self.assertEqual(reader.get(f"/gallery/posts/{post.public_id}").data["yearly_spend"], 98_765)
        copy = reader.post(f"/plan-gallery/posts/{post.public_id}/copy", {"name": "Copied"}, format="json")
        self.assertEqual(copy.status_code, 201, copy.data)
        for response in (
            copy, reader.get(f"/post/{post.public_id}"), reader.get(f"/profile-cards/post/{post.public_id}")
        ):
            self.assertEqual(response.status_code // 100, 2)
            self.assertNotIn("98765", response.content.decode())
            self.assertNotIn("98,765", response.content.decode())
        self.assertNotIn("98765", moderation_cards.item_text(post))
