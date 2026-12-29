"""Selectors and packs on a Library post (plan_gallery.posted_purchases): what
ticking "Include my selectors and packs" shows, and everything it never does.
"""

# Every class here sits on RouteFixture's chain plus this module's own fixture.
# pylint: disable=too-many-ancestors

from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from calculatorapi import gallery, moderation_cards, plan_gallery, plans
from calculatorapi.models import (
    AnniversaryEventProduct,
    Plan,
    SupportCard,
    UserCampaignNote,
    UserPlannedPurchase,
    UserStepUpSelection,
)
from calculatorapi.tests.factories import make_anniversary_event, make_step_up_banner, make_timeline
from calculatorapi.tests.test_gallery_plan_posts import PLAN_FULL_KEYS, PLAN_ROW_KEYS
from calculatorapi.tests.test_plan_gallery import BALANCES, NEVER_POSTED, PlanGalleryFixture, days
from calculatorapi.tests.test_pvp_gallery import FORBIDDEN, all_keys

BASE_KEYS = {"rows", "ends"}
SHARED_KEYS = {"purchases", "step_up_picks"}
PURCHASE_KEYS = {"product", "quantity", "target_uma", "target_support"}
PICK_KEYS = {"banner_step_up", "uma", "support", "slot", "is_target"}
NOTE_KEYS = {"anniversary_event", "note"}
PLAN_BLOCK_KEYS = {
    "row_count", "pull_count", "step_count", "scout_count", "lead", "has_notes", "has_income", "has_purchases",
    "has_resources",
}


class PurchasePostFixture(PlanGalleryFixture):  # pylint: disable=too-many-instance-attributes
    """An author with a selector picked at the Anniversary, packs at New Year,
    a purchase at a campaign that has ended, and a step-up nobody touched."""

    def setUp(self):
        super().setUp()
        self.window = make_timeline("Anniversary", global_start_date=days(5), global_end_date=days(15))
        self.anniversary = self.campaign("Anniversary", self.window, "uma_selector")
        self.new_year = self.campaign(
            "New Year", make_timeline("NY", global_start_date=days(40), global_end_date=days(50)), "carat_pack"
        )
        self.ended = self.campaign(
            "Last Year", make_timeline("LY", global_start_date=days(-40), global_end_date=days(-30)), "carat_pack"
        )
        self.step_up = make_step_up_banner(event=self.anniversary, timeline=self.window)
        self.author = self.member()
        self.main = self.plan(self.author)
        self.selector = self.buy(self.anniversary, target_uma=self.umas[0])
        self.packs = self.buy(self.new_year, quantity=3)
        self.buy(self.ended)

    @staticmethod
    def campaign(name, window, product_type):
        return make_anniversary_event(
            name, parts=(window,), products=({"name": f"{name} item", "product_type": product_type},)
        )

    def buy(self, event, **fields):
        return UserPlannedPurchase.objects.create(
            **{"user": self.author, "product": event.products.first(), "quantity": 1, **fields}
        )

    def pick(self, count=2, step_up=None):
        """`count` picked cards, the first one guaranteed."""
        for index in range(count):
            UserStepUpSelection.objects.create(
                user=self.author, banner_step_up=step_up or self.step_up, support=self.cards[index],
                slot=index + 1, is_target=index == 0,
            )

    def write(self, event, note, profile=None):
        UserCampaignNote.objects.create(
            user=self.author, anniversary_event=event, note=note, income_profile=profile
        )

    def share(self, plan=None, **kwargs):
        """The post, with the purchases box ticked."""
        return self.publish(self.author, plan or self.main, **{"include_purchases": True, **kwargs})

    def opened(self, post, client=None):
        response = (client or APIClient()).get(f"/gallery/posts/{post.public_id}")
        self.assertEqual(response.status_code, 200)
        return response.data


class WhatIsFrozenTests(PurchasePostFixture):

    def test_nothing_unless_the_box_is_literally_true(self):
        self.pick()
        self.write(self.anniversary, "Kitasan first")
        self.assertEqual(set(self.publish(self.author, self.main).plan_snapshot), BASE_KEYS)
        for value in (False, None, "true", "yes", 1):
            with self.subTest(value=value):
                post = self.share(include_purchases=value, include_notes=True)
                self.assertEqual(set(post.plan_snapshot), BASE_KEYS)
        opened = self.opened(post)
        self.assertEqual({opened[key] for key in SHARED_KEYS | {"campaign_notes"}}, {None})
        self.assertFalse(opened["plan"]["has_purchases"])

    def test_the_key_set_of_every_combination_of_boxes(self):
        self.write(self.anniversary, "Kitasan first")
        for boxes, keys in (
            ({}, SHARED_KEYS),
            ({"include_notes": True}, SHARED_KEYS | {"campaign_notes"}),
            ({"include_income": True}, SHARED_KEYS | {"income"}),
            ({"include_notes": True, "include_income": True}, SHARED_KEYS | {"campaign_notes", "income"}),
        ):
            with self.subTest(boxes=boxes):
                self.assertEqual(set(self.share(**boxes).plan_snapshot), BASE_KEYS | keys)

    def test_the_ids_and_choices_and_nothing_else(self):
        self.pick()
        snapshot = self.share().plan_snapshot
        # Product order, and no purchase from the campaign that has ended.
        self.assertEqual(snapshot["purchases"], [
            {"product": self.selector.product_id, "quantity": 1, "target_uma": self.umas[0].id,
             "target_support": None},
            {"product": self.packs.product_id, "quantity": 3, "target_uma": None, "target_support": None},
        ])
        self.assertEqual(snapshot["step_up_picks"], [
            {"banner_step_up": self.step_up.id, "uma": None, "support": self.cards[0].id, "slot": 1,
             "is_target": True},
            {"banner_step_up": self.step_up.id, "uma": None, "support": self.cards[1].id, "slot": 2,
             "is_target": False},
        ])

    def test_a_card_picked_for_a_later_climb_says_which(self):
        self.pick()
        UserStepUpSelection.objects.filter(slot=2).update(later_pick=2)
        post = self.share()
        for rows in (post.plan_snapshot["step_up_picks"], self.opened(post)["step_up_picks"]):
            self.assertNotIn("later_pick", rows[0])
            self.assertEqual((rows[1]["support"], rows[1]["later_pick"]), (self.cards[1].id, 2))

    def test_a_step_up_nobody_touched_posts_no_default_ten(self):
        self.assertEqual(self.share().plan_snapshot["step_up_picks"], [])

    def test_a_quantity_of_nothing_is_not_posted(self):
        self.packs.quantity = 0
        self.packs.save()
        self.assertEqual(
            [row["product"] for row in self.share().plan_snapshot["purchases"]], [self.selector.product_id]
        )

    def test_an_ended_campaigns_picks_and_note_stay_home_too(self):
        old = make_step_up_banner(event=self.ended, timeline=self.ended.banner_timelines.first(), name="Old")
        self.pick(step_up=old)
        self.write(self.ended, "Bought two")
        snapshot = self.share(include_notes=True).plan_snapshot
        self.assertEqual(snapshot["step_up_picks"], [])
        self.assertNotIn("campaign_notes", snapshot)

    def test_a_campaign_with_no_dates_is_not_ended(self):
        undated = make_anniversary_event("Someday", products=({"name": "Pack"},))
        self.buy(undated)
        self.assertIn(
            undated.products.first().id, [row["product"] for row in self.share().plan_snapshot["purchases"]]
        )

    def test_ticked_with_nothing_to_show_is_a_post_without_them(self):
        UserPlannedPurchase.objects.exclude(product__anniversary_event=self.ended).delete()
        self.assertEqual(set(self.share().plan_snapshot), BASE_KEYS)

    def test_a_plan_with_its_own_resources_posts_that_blocks_purchases_and_notes(self):
        """And the account's step-up picks: there is one set of them, the one
        the Selectors page shows whichever plan is open."""
        self.pick()
        self.write(self.anniversary, "the account's")
        alt = Plan.objects.create(user=self.author, name="Alt")
        self.plan(self.author, name="Rows").banners.update(plan=alt)
        plans.attach_income_profile(alt)
        profile = alt.income_profile
        UserPlannedPurchase.objects.filter(income_profile=profile).exclude(product=self.packs.product).delete()
        UserPlannedPurchase.objects.filter(income_profile=profile).update(quantity=7)
        UserCampaignNote.objects.filter(income_profile=profile).update(note="the alt's")

        snapshot = self.share(alt, include_notes=True).plan_snapshot
        self.assertEqual(
            [(row["product"], row["quantity"]) for row in snapshot["purchases"]], [(self.packs.product_id, 7)]
        )
        self.assertEqual(snapshot["campaign_notes"], [{"anniversary_event": self.anniversary.id, "note": "the alt's"}])
        self.assertEqual(len(snapshot["step_up_picks"]), 2)
        # The account's own plan still posts its own.
        self.assertEqual(self.share(include_notes=True).plan_snapshot["campaign_notes"][0]["note"], "the account's")

    def test_nobody_elses_purchases(self):
        stranger = self.member()
        post = self.publish(stranger, include_purchases=True, include_notes=True)
        self.assertEqual(set(post.plan_snapshot), BASE_KEYS)


class CampaignNoteTests(PurchasePostFixture):

    def test_only_with_both_boxes_and_only_where_something_is_planned(self):
        quiet = self.campaign(
            "Quiet", make_timeline("Q", global_start_date=days(60), global_end_date=days(70)), "carat_pack"
        )
        self.write(self.anniversary, "Kitasan first")
        # Nothing planned at Quiet, so its note is neither posted nor checked:
        # the link in it would refuse the post otherwise.
        self.write(quiet, "see https://example.com")
        self.assertNotIn("campaign_notes", self.share().plan_snapshot)
        self.assertEqual(
            self.share(include_notes=True).plan_snapshot["campaign_notes"],
            [{"anniversary_event": self.anniversary.id, "note": "Kitasan first"}],
        )

    def test_a_campaign_with_only_step_up_picks_shows_with_its_note(self):
        UserPlannedPurchase.objects.all().delete()
        self.pick()
        self.write(self.anniversary, "SSR step-up")
        opened = self.opened(self.share(include_notes=True))
        self.assertEqual(opened["purchases"], [])
        self.assertEqual(len(opened["step_up_picks"]), 2)
        self.assertEqual(opened["campaign_notes"][0]["note"], "SSR step-up")
        self.assertTrue(opened["plan"]["has_purchases"])

    def test_a_note_that_may_not_be_posted_names_its_campaign(self):
        self.write(self.new_year, "")
        for note, words in (("see https://example.com", "Links"), ("x" * 2001, "2,000 characters")):
            with self.subTest(words=words):
                UserCampaignNote.objects.filter(anniversary_event=self.new_year).update(note=note)
                with self.assertRaises(gallery.GalleryRefused) as refused:
                    self.share(include_notes=True)
                self.assertIn("New Year", refused.exception.message)
                self.assertIn(words, refused.exception.message)
                self.assertEqual(refused.exception.field, "notes")
                # With either box unticked the same plan posts.
                self.share()
                self.publish(self.author, self.main, include_notes=True)

    def test_a_moderator_sees_them_on_a_report(self):
        self.write(self.anniversary, "Kitasan first")
        self.assertIn("Notes: Kitasan first", moderation_cards.item_text(self.share(include_notes=True)))
        self.assertNotIn("Kitasan", moderation_cards.item_text(self.share()))


class UpdateTests(PurchasePostFixture):

    def test_ticking_the_box_alone_is_an_edit_and_the_same_again_is_not(self):
        self.pick()
        self.write(self.anniversary, "Kitasan first")
        plain = self.publish(self.author, self.main)
        ticked = self.share()
        self.assertEqual(ticked.pk, plain.pk)
        self.assertGreater(ticked.content_updated_at, plain.content_updated_at)
        self.assertEqual(self.share(caption="New words").content_updated_at, ticked.content_updated_at)
        with_notes = self.share(include_notes=True)
        self.assertGreater(with_notes.content_updated_at, ticked.content_updated_at)

        # Every later change of what is shown is one too.
        last = with_notes.content_updated_at
        for change in (
            lambda: UserPlannedPurchase.objects.filter(pk=self.selector.pk).update(target_uma=self.umas[1]),
            lambda: UserStepUpSelection.objects.filter(slot=2).delete(),
            lambda: UserCampaignNote.objects.update(note="Changed"),
        ):
            change()
            edited = self.share(include_notes=True).content_updated_at
            self.assertGreater(edited, last)
            last = edited

        # Unticking takes everything off the post.
        post = self.publish(self.author, self.main)
        self.assertEqual(set(post.plan_snapshot), BASE_KEYS)
        self.assertGreater(post.content_updated_at, last)

    def test_the_post_is_frozen(self):
        post = self.share()
        UserPlannedPurchase.objects.all().delete()
        self.assertEqual(len(self.opened(post)["purchases"]), 2)


class OnTheWireTests(PurchasePostFixture):

    def setUp(self):
        super().setUp()
        self.pick()
        self.write(self.anniversary, "Kitasan first")
        self.author.current_carat = 126500
        self.author.uma_selector_ticket = 4321
        self.author.webstore_bonus = True
        self.author.save()

    def test_the_route_takes_the_flag_and_answers_the_open_post(self):
        client = self.client_for(self.author)
        body = {"caption": "Hi", "confirm_public_identity": True}
        url = f"/plans/{self.main.id}/publish"
        self.assertIsNone(client.post(url, body, format="json").data["purchases"])
        res = client.post(url, {**body, "include_purchases": True, "include_notes": True}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(set(res.data), PLAN_FULL_KEYS)
        self.assertEqual({frozenset(row) for row in res.data["purchases"]}, {frozenset(PURCHASE_KEYS)})
        self.assertEqual({frozenset(row) for row in res.data["step_up_picks"]}, {frozenset(PICK_KEYS)})
        self.assertEqual({frozenset(row) for row in res.data["campaign_notes"]}, {frozenset(NOTE_KEYS)})
        self.assertIsNone(client.post(url, {**body, "include_purchases": "true"}, format="json").data["purchases"])

    def test_no_balance_or_switch_in_any_payload(self):
        post = self.share(include_notes=True, include_income=True)
        client = self.client_for(self.author)
        for url in ("/plan-gallery", f"/gallery/posts/{post.public_id}", "/gallery/my-posts",
                    f"/profile-cards/post/{post.public_id}", f"/post/{post.public_id}"):
            with self.subTest(url=url):
                response = client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertFalse(all_keys(getattr(response, "data", {})) & (FORBIDDEN | BALANCES | NEVER_POSTED))
                text = response.content.decode()
                self.assertNotIn("126500", text)
                self.assertNotIn("4321", text)

    def test_a_feed_row_says_so_and_carries_none_of_it(self):
        self.share(include_notes=True)
        response = self.feed()
        row = response.data["results"][0]
        self.assertEqual(set(row), PLAN_ROW_KEYS)
        self.assertEqual(set(row["plan"]), PLAN_BLOCK_KEYS)
        self.assertTrue(row["plan"]["has_purchases"])
        # No banner row has a note, but the post shows one.
        self.assertTrue(row["plan"]["has_notes"])
        self.assertNotIn("Kitasan", response.content.decode())

    def test_the_link_preview_gains_nothing(self):
        plain = self.publish(self.author, self.main)
        page = APIClient().get(f"/post/{plain.public_id}").content
        self.share(include_notes=True)
        self.assertEqual(APIClient().get(f"/post/{plain.public_id}").content, page)

    def test_a_copy_brings_none_of_it(self):
        post = self.share(include_notes=True)
        url = f"/plan-gallery/posts/{post.public_id}/copy"
        guest = APIClient().post(url)
        self.assertEqual(
            set(guest.data), {"user_planned_banner_data", "user_stats_data", "user_planned_purchase_data"}
        )
        self.assertIsNone(guest.data["user_planned_purchase_data"])
        copier = self.member()
        taken = self.client_for(copier).post(url, {"name": "Borrowed"}, format="json")
        self.assertEqual(taken.status_code, 201)
        self.assertEqual(taken.data["user_planned_purchase_data"], [])
        self.assertEqual(taken.data["user_campaign_note_data"], [])
        for response in (guest, taken):
            self.assertNotIn("Kitasan", response.content.decode())
        for model in (UserPlannedPurchase, UserCampaignNote, UserStepUpSelection):
            self.assertFalse(model.objects.filter(user=copier).exists())

    def test_what_left_the_catalogue_leaves_the_post(self):
        post = self.share(include_notes=True)
        self.umas[0].delete()
        self.cards[1].delete()
        opened = self.opened(post)
        # The selector stays, with nothing picked; the pick whose card is gone goes.
        self.assertEqual(
            opened["purchases"][0],
            {"product": self.selector.product_id, "quantity": 1, "target_uma": None, "target_support": None},
        )
        self.assertEqual([row["slot"] for row in opened["step_up_picks"]], [1])

        self.selector.product.delete()
        opened = self.opened(post)
        self.assertEqual([row["product"] for row in opened["purchases"]], [self.packs.product_id])
        # The Anniversary still shows through its step-up, so its note stays.
        self.assertEqual(len(opened["campaign_notes"]), 1)

        self.step_up.delete()
        opened = self.opened(post)
        self.assertEqual((opened["step_up_picks"], opened["campaign_notes"]), ([], None))

        self.anniversary.delete()
        self.new_year.delete()
        SupportCard.objects.all().delete()
        self.assertFalse(AnniversaryEventProduct.objects.exclude(anniversary_event=self.ended).exists())
        opened = self.opened(post)
        self.assertEqual(opened["purchases"], [])
        self.assertEqual(self.feed().status_code, 200)


class QueryCountTests(PurchasePostFixture):

    def count(self, client, url):
        client.get(url)  # warm whatever is remembered
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(client.get(url).status_code, 200)
        return len(queries)

    def test_the_feed_costs_the_same_and_an_open_post_four_more(self):
        self.buy(self.anniversary, target_support=self.cards[2])
        self.pick()
        client = self.client_for(self.member())
        post = self.publish(self.author, self.main)
        detail = f"/gallery/posts/{post.public_id}"
        feed, opened = self.count(client, "/plan-gallery"), self.count(client, detail)
        self.share()
        self.assertEqual(self.count(client, "/plan-gallery"), feed)
        # Products, step-ups, umas, supports.
        self.assertEqual(self.count(client, detail), opened + 4)

    def test_a_list_of_open_posts_asks_once(self):
        client = self.client_for(self.author)
        self.share()
        one = self.count(client, "/gallery/my-posts")
        for _ in range(2):
            self.share(as_new=True)
        self.assertEqual(self.count(client, "/gallery/my-posts"), one)

    def test_a_post_without_them_looks_nothing_up(self):
        with self.assertNumQueries(0):
            plan_gallery.known_purchases([{"rows": []}, {}])
