"""Community plans: posting a plan, the feed, copying (plan_gallery.py,
views/plan_gallery.py; notes/pull-plan-database-plan.md, PR 2).

A plan post on the gallery's SHARED routes (reading, votes, comments, reports,
take-down, the admin) is pinned in test_gallery_plan_posts.py.
"""

# Every class here sits on RouteFixture's chain plus this module's own fixture.
# pylint: disable=too-many-ancestors

import datetime
from io import StringIO
from unittest import mock

from django.core.management import call_command

from django.utils import timezone
from rest_framework.test import APIClient

from calculatorapi import gallery, gallery_moderation, moderation_cards, plan_gallery, plans
from calculatorapi.models import (
    BlockedTerm,
    PLAN_CAP,
    GalleryPost,
    GalleryPostVisibility,
    GalleryVote,
    Plan,
    UserPlannedBanner,
    VoteValue,
)
from calculatorapi.tests.factories import make_scenario, make_support_banner, make_timeline, make_uma_banner
from calculatorapi.tests.test_gallery_plan_posts import make_plan_post
from calculatorapi.tests.test_pvp_gallery import FORBIDDEN, RouteFixture, all_keys
from calculatorapi.views.plan_public import SharedPlannedBannerSerializer
from calculatorapi.views.user_planned_banner import NOTE_MAX_LENGTH
from calculatorapi.views.user import GameStatsSerializer

# What a person holds: on a post only with "Include my current resources"
# ticked (test_plan_post_resources.py). Written out here, not read from
# POSTED_BALANCE_FIELDS, so a field added there has to be added here on purpose.
BALANCES = {
    "current_carat", "current_paid_carat", "uma_ticket", "support_ticket",
    "sr_shards", "sr_crystals", "ssr_shards", "ssr_crystals",
}
# Every stat that may NOT go on a post, whatever is ticked: choices about
# spending, the selector tickets, which their owner can't see on the site, and
# the date the author's balances are from.
# With POSTED_INCOME_FIELDS and BALANCES this must be the whole stats block, so
# a new stat has to pick one of the three here.
NEVER_POSTED = {
    "spend_tickets_on_banners", "discounted_paid_pulls", "full_price_paid_pulls",
    "daily_pulls_other_uma_banners", "daily_pulls_other_support_banners",
    "include_purchases_in_projection", "webstore_bonus", "skipped_race_events",
    "uma_selector_ticket", "support_selector_ticket", "balances_at",
    "hint_books", "hint_textbooks", "rare_hint_books", "rare_hint_textbooks", "monthly_shop_books",
    "rainbow_cleat_books", "gold_cleat_books", "silver_cleat_books", "club_point_books",
    "careers_enabled", "careers_per_day", "races_per_career", "rerolls_per_career", "reroll_pack",
}
ROW_FIELDS = set(SharedPlannedBannerSerializer.Meta.fields)


def days(count):
    return timezone.now() + datetime.timedelta(days=count)


class PlanGalleryFixture(RouteFixture):

    def setUp(self):
        super().setUp()
        # Six uma banners ten days apart, the first ending in two days.
        self.banners = [
            make_uma_banner(
                make_timeline(
                    f"T{index}", global_start_date=days(10 * index - 5), global_end_date=days(10 * index + 2)
                ),
                name=f"Uma {index}",
            )
            for index in range(6)
        ]

    def member(self, **kwargs):
        """An account with early access, which Community plans needs."""
        user = self.person(**kwargs)
        user.early_access = True
        user.save()
        return user

    def plan(self, user, banners=None, notes=None, name="Main"):
        plan = plans.get_active_plan(user) if name == "Main" else Plan.objects.create(user=user, name=name)
        for index, banner in enumerate(banners if banners is not None else self.banners[:3]):
            UserPlannedBanner.objects.create(
                plan=plan, user=user, banner_uma=banner, number_of_pulls=200, note=(notes or {}).get(index, "")
            )
        return plan

    def feed(self, client=None, **params):  # pylint: disable=arguments-differ
        return (client or self.client_for(self.member())).get("/plan-gallery", params)

    def vote_at(self, post, count, when, value=VoteValue.UP):
        for _ in range(count):
            vote = GalleryVote.objects.create(post=post, user=self.person(), value=value)
            GalleryVote.objects.filter(pk=vote.pk).update(created_at=when)

    def publish(self, user, plan=None, **kwargs):
        fields = {"caption": "F2P road to the anniversary", "confirm_public_identity": True, **kwargs}
        post, _ = plan_gallery.publish_plan(user, plan if plan is not None else self.plan(user), **fields)
        return post


class SnapshotTests(PlanGalleryFixture):

    def test_rows_are_the_share_links_whitelist_and_nothing_about_the_author(self):
        post = self.publish(self.member())
        snapshot = post.plan_snapshot
        self.assertEqual(set(snapshot), {"rows", "ends"})
        self.assertEqual(len(snapshot["rows"]), 3)
        self.assertEqual(set(snapshot["rows"][0]), ROW_FIELDS - {"note"})
        self.assertEqual(len(snapshot["ends"]), 3)

    def test_notes_only_when_ticked_never_from_the_share_link(self):
        user = self.member()
        plan = self.plan(user, notes={0: "Stop at one copy"})
        plan.share_notes = plan.share_stats = plan.is_shared = True
        plan.save()
        post = self.publish(user, plan)
        self.assertNotIn("income", post.plan_snapshot)
        self.assertFalse(any("note" in row for row in post.plan_snapshot["rows"]))
        post = self.publish(user, plan, include_notes=True)
        self.assertEqual(post.plan_snapshot["rows"][0]["note"], "Stop at one copy")
        # Only a literal True counts.
        post = self.publish(user, plan, include_notes="yes", include_income=1)
        self.assertFalse(any("note" in row for row in post.plan_snapshot["rows"]))
        self.assertNotIn("income", post.plan_snapshot)

    def test_income_is_the_whitelist_and_every_stat_picks_a_side(self):
        income = set(plan_gallery.POSTED_INCOME_FIELDS)
        self.assertEqual(set(plan_gallery.POSTED_BALANCE_FIELDS), BALANCES)
        self.assertEqual(set(GameStatsSerializer.Meta.fields), income | BALANCES | NEVER_POSTED)
        # On one side only: the three add up with nothing counted twice.
        self.assertEqual(len(GameStatsSerializer.Meta.fields), len(income) + len(BALANCES) + len(NEVER_POSTED))
        user = self.member()
        user.current_carat = 126500
        user.daily_carat = True
        user.save()
        post = self.publish(user, include_income=True)
        self.assertEqual(set(post.plan_snapshot["income"]), set(plan_gallery.POSTED_INCOME_FIELDS))
        self.assertTrue(post.plan_snapshot["income"]["daily_carat"])
        self.assertNotIn(126500, post.plan_snapshot["income"].values())

    def test_a_plan_with_its_own_resources_posts_that_blocks_income(self):
        user = self.member()
        plan = self.plan(user)
        plans.attach_income_profile(plan)
        plan.refresh_from_db()
        plan.income_profile.training_pass = True
        plan.income_profile.save()
        post = self.publish(user, plan, include_income=True)
        self.assertTrue(post.plan_snapshot["income"]["training_pass"])

    def test_income_is_frozen_at_posting(self):
        user = self.member()
        post = self.publish(user, include_income=True)
        user.daily_carat = not post.plan_snapshot["income"]["daily_carat"]
        user.save()
        post.refresh_from_db()
        self.assertNotEqual(post.plan_snapshot["income"]["daily_carat"], user.daily_carat)

    def test_a_note_as_long_as_the_calculator_allows_can_be_posted(self):
        """The posting limit is the Calculator's: a note you could save, you
        can post (both 1,000 since 2026-11-23)."""
        self.assertEqual(plan_gallery.PLAN_NOTE_MAX_LENGTH, NOTE_MAX_LENGTH)
        user = self.member()
        post = self.publish(user, self.plan(user, notes={0: "x" * NOTE_MAX_LENGTH}), include_notes=True)
        self.assertEqual(post.plan_snapshot["rows"][0]["note"], "x" * NOTE_MAX_LENGTH)

    def test_a_note_that_may_not_be_posted_names_its_banner(self):
        user = self.member()
        for note, words in (("see https://example.com", "Links"), ("x" * 1001, "1,000 characters")):
            with self.subTest(words=words):
                plan = self.plan(user, notes={1: note}, name=words)
                with self.assertRaises(gallery.GalleryRefused) as refused:
                    self.publish(user, plan, include_notes=True)
                self.assertIn("Uma 1", refused.exception.message)
                self.assertIn(words, refused.exception.message)
                self.assertEqual(refused.exception.field, "notes")
                # Unticked, the same plan posts.
                self.publish(user, plan)

    def test_marks_inside_a_word_do_not_hide_it_from_the_filter(self):
        BlockedTerm.objects.create(term="wretch")
        user = self.member()
        for note in ("a wretch", "a [[wre]]tch", "a **wret**ch", "a ==wre==tch", "a ***wre***tch"):
            with self.subTest(note=note), self.assertRaises(gallery.GalleryRefused):
                self.publish(user, self.plan(user, notes={0: note}, name=note), include_notes=True)
        # What is posted is the note as typed, marks and all.
        post = self.publish(user, self.plan(user, notes={0: "**Take** one"}, name="Fine"), include_notes=True)
        self.assertEqual(post.plan_snapshot["rows"][0]["note"], "**Take** one")

    def test_nothing_to_post(self):
        user = self.member()
        with self.assertRaises(gallery.GalleryRefused):
            self.publish(user, self.plan(user, banners=[]))


class RangeTests(PlanGalleryFixture):

    def scenario(self, name, start):
        return make_scenario(name, banner_timeline=make_timeline(name, global_start_date=start, global_end_date=start))

    def test_the_newest_scenario_started_by_the_last_banner(self):
        self.scenario("Old", days(-100))
        middle = self.scenario("Middle", days(15))
        self.scenario("Later", days(200))
        user = self.member()
        # The plan's last banner (Uma 2) ends in 22 days.
        self.assertEqual(self.publish(user).plan_range, middle)

    def test_none_when_no_scenario_has_started_by_then(self):
        self.scenario("Later", days(200))
        self.assertIsNone(self.publish(self.member()).plan_range)

    def test_a_repost_works_it_out_again(self):
        user = self.member()
        plan = self.plan(user)
        self.assertIsNone(self.publish(user, plan).plan_range)
        later = self.scenario("New", days(1))
        self.assertEqual(self.publish(user, plan).plan_range, later)


class PublishTests(PlanGalleryFixture):

    def test_needs_the_agree_box_a_name_and_a_title_not_early_access(self):
        # Any account may post since the opening release (2026-11-30).
        self.assertIsNotNone(self.publish(self.person()))
        user = self.member()
        for fields, field in (({"confirm_public_identity": False}, None), ({"caption": "  "}, "caption")):
            with self.subTest(fields=fields):
                with self.assertRaises(gallery.GalleryRefused) as refused:
                    self.publish(user, **fields)
                self.assertEqual(refused.exception.field, field)
        nameless = self.member()
        nameless.display_name = ""
        nameless.save()
        with self.assertRaises(gallery.GalleryRefused):
            self.publish(nameless)

    def test_the_title_and_words_go_through_the_filters(self):
        with self.assertRaises(gallery.GalleryRefused) as refused:
            self.publish(self.member(), caption="visit https://spam.example")
        self.assertEqual(refused.exception.message, gallery_moderation.LINKS_REFUSED)

    def test_the_three_picks(self):
        user = self.member()
        post = self.publish(user, spending="dolphin", sweat="no_life", strategies=["end", "front"])
        self.assertEqual(
            (post.plan_spending, post.plan_sweat, post.plan_strategies), ("dolphin", "no_life", "front,end")
        )
        for fields, field in (({"spending": "rich"}, "spending"), ({"sweat": "x"}, "sweat"),
                              ({"strategies": ["runaway"]}, "strategies"), ({"strategies": "front"}, "strategies")):
            with self.subTest(fields=fields):
                with self.assertRaises(gallery.GalleryRefused) as refused:
                    self.publish(user, **fields)
                self.assertEqual(refused.exception.field, field)

    def test_five_posts_at_once(self):
        user = self.member()
        for _ in range(plan_gallery.PLAN_POST_CAP):
            make_plan_post(user)
        with self.assertRaises(gallery.GalleryRefused) as refused:
            self.publish(user)
        self.assertIn("up to 5 plans in the Library", refused.exception.message)

    def test_a_repost_keeps_the_link_and_votes_and_marks_edits_only_when_the_plan_changed(self):
        user = self.member()
        plan = self.plan(user)
        post = self.publish(user, plan)
        gallery.vote(self.person(), post, VoteValue.UP)
        first_edit = post.content_updated_at
        again = self.publish(user, plan, caption="New words only")
        self.assertEqual((again.pk, again.public_id), (post.pk, post.public_id))
        self.assertEqual(again.content_updated_at, first_edit)
        self.assertEqual(again.votes.count(), 1)
        UserPlannedBanner.objects.create(plan=plan, user=user, banner_uma=self.banners[4], number_of_pulls=133)
        changed = self.publish(user, plan)
        self.assertGreater(changed.content_updated_at, first_edit)
        self.assertEqual(GalleryPost.objects.filter(author=user).count(), 1)

    def test_as_new_posts_the_same_plan_again(self):
        # Several posts per plan (owner, 2026-11-24): Henry, with one plan,
        # could only ever update the one post.
        user = self.member()
        plan = self.plan(user)
        first = self.publish(user, plan)
        second = self.publish(user, plan, caption="Second take", as_new=True)
        self.assertNotEqual(first.public_id, second.public_id)
        self.assertEqual(GalleryPost.objects.filter(author=user, source_plan=plan).count(), 2)
        first.refresh_from_db()
        self.assertEqual(first.caption, "F2P road to the anniversary")

    def test_an_update_goes_to_the_plans_newest_post(self):
        user = self.member()
        plan = self.plan(user)
        first = self.publish(user, plan)
        second = self.publish(user, plan, caption="Second take", as_new=True)
        updated = self.publish(user, plan, caption="Second take, edited")
        self.assertEqual(updated.pk, second.pk)
        first.refresh_from_db()
        self.assertEqual(first.caption, "F2P road to the anniversary")
        listed = {row["id"]: row for row in self.client_for(user).get("/plans").data}
        self.assertEqual(listed[plan.id]["post_public_id"], second.public_id)

    def test_as_new_still_counts_against_the_cap(self):
        user = self.member()
        plan = self.plan(user)
        for _ in range(plan_gallery.PLAN_POST_CAP):
            self.publish(user, plan, as_new=True)
        with self.assertRaises(gallery.GalleryRefused) as refused:
            self.publish(user, plan, as_new=True)
        self.assertIn("up to 5 plans in the Library", refused.exception.message)
        # An update of a posted plan is not a new post, so it still goes through.
        self.assertIsNotNone(self.publish(user, plan, caption="Edited"))

    def test_the_route_takes_as_new(self):
        user = self.member()
        plan = self.plan(user)
        client = self.client_for(user)
        body = {"caption": "Hi", "confirm_public_identity": True}
        self.assertEqual(client.post(f"/plans/{plan.id}/publish", body, format="json").status_code, 201)
        self.assertEqual(client.post(f"/plans/{plan.id}/publish", body, format="json").status_code, 200)
        again = client.post(f"/plans/{plan.id}/publish", {**body, "as_new": True}, format="json")
        self.assertEqual(again.status_code, 201)
        # Only a real true counts: a string is not a yes.
        self.assertEqual(
            client.post(f"/plans/{plan.id}/publish", {**body, "as_new": "yes"}, format="json").status_code, 200
        )
        self.assertEqual(GalleryPost.objects.filter(author=user, source_plan=plan).count(), 2)

    def test_deleting_the_plan_leaves_the_post(self):
        user = self.member()
        plan = self.plan(user, name="Spare")
        post = self.publish(user, plan)
        plans.delete_plan(plan)
        post.refresh_from_db()
        self.assertIsNone(post.source_plan)

    def test_the_route(self):
        user = self.member()
        plan = self.plan(user)
        client = self.client_for(user)
        created = client.post(f"/plans/{plan.id}/publish",
                              {"caption": "Hi", "confirm_public_identity": True, "strategies": ["pace"]}, format="json")
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.data["kind"], "plan")
        self.assertEqual(created.data["strategies"], ["pace"])
        again = client.post(
            f"/plans/{plan.id}/publish", {"caption": "Hi", "confirm_public_identity": True}, format="json"
        )
        self.assertEqual(again.status_code, 200)
        other = self.member()
        self.assertEqual(self.client_for(other).post(f"/plans/{plan.id}/publish", {}, format="json").status_code, 404)

    def test_the_plan_list_says_which_plan_is_posted(self):
        user = self.member()
        plan = self.plan(user)
        post = self.publish(user, plan)
        listed = {row["id"]: row for row in self.client_for(user).get("/plans").data}
        self.assertEqual(listed[plan.id]["post_public_id"], post.public_id)


class FeedTests(PlanGalleryFixture):

    def test_open_to_everyone(self):
        self.assertEqual(APIClient().get("/plan-gallery").status_code, 200)
        self.assertEqual(self.client_for(self.person()).get("/plan-gallery").status_code, 200)
        self.assertEqual(self.feed().status_code, 200)

    def test_a_row_carries_the_plan_and_nothing_about_the_author(self):
        user = self.member(display_name="CaratSaver")
        user.current_carat = 126500
        user.save()
        self.publish(user, spending="f2p", include_income=True, include_notes=True)
        response = self.feed()
        self.assertEqual(set(response.data), {"count", "sort", "window", "limit", "has_more", "results", "filters"})
        row = response.data["results"][0]
        self.assertEqual(row["kind"], "plan")
        self.assertEqual(row["plan"]["row_count"], 3)
        self.assertEqual(row["plan"]["pull_count"], 600)
        self.assertTrue(row["plan"]["has_income"])
        self.assertEqual(len(row["plan"]["lead"]), 3)
        self.assertEqual(row["spending"], "f2p")
        # The list's Copies column: a plan row carries the count.
        self.assertEqual(row["stats"]["copies"], 0)
        self.assertNotIn("rows", row)
        self.assertNotIn("income", row)
        hidden = FORBIDDEN | BALANCES | NEVER_POSTED | {"source_plan", "plan_snapshot"}
        self.assertFalse(all_keys(response.data) & hidden)

    def test_the_open_post_adds_rows_and_income_never_a_balance(self):
        user = self.member()
        user.current_carat = 126500
        user.save()
        post = self.publish(user, include_income=True)
        response = self.client_for(self.member()).get(f"/gallery/posts/{post.public_id}")
        self.assertEqual(len(response.data["rows"]), 3)
        self.assertEqual(set(response.data["income"]), set(plan_gallery.POSTED_INCOME_FIELDS))
        self.assertIsNone(response.data["resources"])
        self.assertFalse(all_keys(response.data) & (BALANCES | NEVER_POSTED))
        self.assertNotIn("126500", response.content.decode())

    def test_lead_banners_are_the_ones_still_ahead(self):
        user = self.member()
        ended = make_uma_banner(
            make_timeline("Gone", global_start_date=days(-20), global_end_date=days(-10)), name="Gone"
        )
        self.publish(user, self.plan(user, banners=[ended, *self.banners[:5]]))
        lead = self.feed().data["results"][0]["plan"]["lead"]
        self.assertEqual([row["banner_uma"] for row in lead], [banner.id for banner in self.banners[:4]])

    def test_top_by_window_and_new(self):
        a, b, c = (self.publish(self.member(), caption=name) for name in "ABC")
        for post, age in ((a, 40), (b, 10), (c, 0)):
            GalleryPost.objects.filter(pk=post.pk).update(published_at=days(-age))
        self.vote_at(a, 3, days(-20))
        self.vote_at(b, 2, days(-3))
        self.vote_at(c, 1, days(0) - datetime.timedelta(hours=2))

        def order(**params):
            return [row["caption"] for row in self.feed(**params).data["results"]]

        self.assertEqual(order(sort="top", window="day"), ["C", "B", "A"])
        self.assertEqual(order(sort="top", window="week"), ["B", "C", "A"])
        self.assertEqual(order(sort="top", window="month"), ["A", "B", "C"])
        self.assertEqual(order(sort="top", window="all"), ["A", "B", "C"])
        self.assertEqual(order(sort="new"), ["C", "B", "A"])
        # Unknown values fall back, as the gallery's do.
        self.assertEqual(self.feed(sort="hot", window="year").data["window"], "week")

    def test_downvotes_count_and_the_score_never_reads_below_zero(self):
        post = self.publish(self.member())
        self.vote_at(post, 2, days(0), VoteValue.DOWN)
        self.assertEqual(self.feed().data["results"][0]["stats"]["score"], 0)

    def test_filters(self):
        early = make_scenario("Early", banner_timeline=make_timeline("E", global_start_date=days(-100)))
        late = make_scenario("Late", banner_timeline=make_timeline("L", global_start_date=days(30)))
        short = self.publish(self.member(), caption="Short", spending="f2p", sweat="casual", strategies=["front"])
        user = self.member()
        long_plan = self.publish(user, self.plan(user, banners=self.banners), caption="Long", spending="whale",
                                 strategies=["late", "end"])
        self.assertEqual((short.plan_range, long_plan.plan_range), (early, late))

        def captions(**params):
            return [row["caption"] for row in self.feed(sort="new", **params).data["results"]]

        self.assertEqual(captions(spending="f2p"), ["Short"])
        self.assertEqual(captions(sweat="casual"), ["Short"])
        self.assertEqual(captions(sweat="comp"), [])
        self.assertEqual(captions(strategy="end,front"), ["Long", "Short"])
        self.assertEqual(captions(strategy="pace"), [])
        self.assertEqual(captions(range=early.id), ["Short"])
        self.assertEqual(captions(range=late.id), ["Long", "Short"])
        self.assertEqual(captions(spending="whale", strategy="end", range=late.id), ["Long"])
        # An unknown value is no filter at all.
        self.assertEqual(captions(spending="rich", strategy="runaway"), ["Long", "Short"])
        filters = self.feed().data["filters"]
        self.assertEqual([choice["label"] for choice in filters["ranges"]], ["Early", "Late"])
        self.assertEqual(
            filters["spending"][1], {"value": "minnow", "label": "Minnow", "meaning": "Daily Carat Pack only"}
        )
        self.assertEqual([choice["value"] for choice in filters["strategies"]], ["front", "pace", "late", "end"])


class RememberedOrderTests(PlanGalleryFixture):

    def test_ranked_once_a_minute_and_again_after_a_post(self):
        self.publish(self.member())
        with mock.patch.object(plan_gallery, "_rank", wraps=plan_gallery._rank) as rank:  # pylint: disable=protected-access
            self.feed()
            self.feed(spending="f2p")
            self.assertEqual(rank.call_count, 1)
            self.publish(self.member())
            self.assertEqual(self.feed().data["count"], 2)
            self.assertEqual(rank.call_count, 2)

    def test_a_post_gone_since_the_order_was_made_drops_out_at_once(self):
        hidden, blocked, erased, kept = (self.publish(self.member(), caption=name)
                                         for name in ("Hidden", "Blocked", "Erased", "Kept"))
        self.assertEqual(self.feed().data["count"], 4)
        gallery_moderation.remove(hidden, None)
        blocked.author.publishing_blocked = True
        blocked.author.save()
        gallery.erase_users([erased.author])
        self.assertEqual([row["caption"] for row in self.feed().data["results"]], [kept.caption])


class CopyTests(PlanGalleryFixture):

    def setUp(self):
        super().setUp()
        self.author = self.member()
        self.post_row = self.publish(self.author, self.plan(self.author, notes={0: "Stop at one"}),
                                     include_notes=True, include_income=True)
        self.url = f"/plan-gallery/posts/{self.post_row.public_id}/copy"

    def test_an_account_copy_is_a_plain_plan_with_the_posted_rows(self):
        copier = self.member()
        response = self.client_for(copier).post(self.url, {"name": "Borrowed"}, format="json")
        self.assertEqual(response.status_code, 201)
        plan = Plan.objects.get(id=response.data["plan"]["id"])
        self.assertEqual(plan.user, copier)
        self.assertFalse(plan.is_active)
        self.assertIsNone(plan.income_profile)
        rows = list(plan.banners.order_by("id"))
        self.assertEqual([row.banner_uma_id for row in rows], [banner.id for banner in self.banners[:3]])
        self.assertEqual(rows[0].note, "Stop at one")
        self.post_row.refresh_from_db()
        self.assertEqual(self.post_row.copy_count, 1)

    def test_a_daily_pull_limit_is_posted_and_copied_free_pulls_left_never(self):
        author, copier = self.member(), self.member()
        plan = self.plan(author)
        plan.banners.update(free_pulls_left=50, daily_pulls_to_use=18)
        post = self.publish(author, plan)
        self.assertEqual(post.plan_snapshot["rows"][0]["daily_pulls_to_use"], 18)
        self.assertNotIn("free_pulls_left", post.plan_snapshot["rows"][0])
        # A post from before the field has no such key, and copies as "no limit".
        del post.plan_snapshot["rows"][1]["daily_pulls_to_use"]
        post.save(update_fields=["plan_snapshot"])
        response = self.client_for(copier).post(
            f"/plan-gallery/posts/{post.public_id}/copy", {"name": "Borrowed"}, format="json")
        rows = Plan.objects.get(id=response.data["plan"]["id"]).banners.order_by("id")
        self.assertEqual(
            [(row.free_pulls_left, row.daily_pulls_to_use) for row in rows], [(None, 18), (None, None), (None, 18)])

    def test_the_date_counted_to_is_posted_and_copied(self):
        author, copier = self.member(), self.member()
        plan = self.plan(author)
        plan.banners.update(count_to="start")
        post = self.publish(author, plan)
        self.assertEqual(post.plan_snapshot["rows"][0]["count_to"], "start")
        # A post from before the field has no such key, and copies as the end.
        del post.plan_snapshot["rows"][1]["count_to"]
        post.save(update_fields=["plan_snapshot"])
        response = self.client_for(copier).post(
            f"/plan-gallery/posts/{post.public_id}/copy", {"name": "Borrowed"}, format="json")
        rows = Plan.objects.get(id=response.data["plan"]["id"]).banners.order_by("id")
        self.assertEqual([row.count_to for row in rows], ["start", None, "start"])

    def test_the_authors_own_copy_is_not_counted(self):
        self.client_for(self.author).post(self.url, {"name": "Again"}, format="json")
        self.post_row.refresh_from_db()
        self.assertEqual(self.post_row.copy_count, 0)

    def test_the_plan_cap(self):
        copier = self.member()
        for index in range(PLAN_CAP):
            Plan.objects.create(user=copier, name=f"P{index}")
        response = self.client_for(copier).post(self.url, {"name": "One more"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data, {"error": "You can keep up to 5 plans."})

    def test_anyone_may_copy_and_a_get_makes_nothing(self):
        """Open to everyone since the opening release (2026-11-30): a guest
        and an account without early access both copy."""
        self.assertEqual(self.client_for(self.member()).get(self.url).status_code, 405)
        self.post_row.refresh_from_db()
        self.assertEqual(self.post_row.copy_count, 0)
        self.assertEqual(APIClient().post(self.url).status_code, 200)
        outsider = self.client_for(self.person()).post(self.url, {"name": "Their plan"}, format="json")
        self.assertLess(outsider.status_code, 300)

    def test_a_guest_copy_once_open_is_the_rows_and_never_the_income(self):
        with mock.patch.object(plan_gallery, "can_use", return_value=True):
            response = APIClient().post(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["user_planned_banner_data"]), 3)
        self.assertIsNone(response.data["user_stats_data"])

    def test_a_team_post_is_not_copied_here(self):
        team_post = self.post(self.person())
        self.assertEqual(
            self.client_for(self.member()).post(f"/plan-gallery/posts/{team_post.public_id}/copy").status_code, 404
        )


class PlanPostAroundTheSiteTests(PlanGalleryFixture):

    def test_the_moderation_card_lists_posted_notes_never_income(self):
        user = self.member()
        plan = self.plan(user, notes={0: "Stop at one copy"})
        post = self.publish(user, plan, include_notes=True, include_income=True)
        text = moderation_cards.item_text(post)
        self.assertIn("Notes: Stop at one copy", text)
        self.assertNotIn("daily_carat", text)

    def test_the_link_preview_draws_the_first_banners(self):
        post = self.publish(self.member())
        page = APIClient().get(f"/post/{post.public_id}").content.decode()
        self.assertIn("Pull Plan Library: 600 pulls on 3 banners", page)
        self.assertIn("Uma 0, Uma 1 and Uma 2", page)
        self.assertNotIn(post.caption, page)


class DemoCommandTests(PlanGalleryFixture):

    def test_posts_the_cast_and_replaces_itself(self):
        for index in range(4):
            make_support_banner(make_timeline(f"S{index}", global_start_date=days(3 * index),
                                              global_end_date=days(3 * index + 5)), name=f"Card {index}")
        def demo():
            # A fresh queryset each time: an iterated one keeps its rows.
            return GalleryPost.objects.filter(author__username__startswith="demoplan_")

        call_command("seed_plan_gallery_demo", stdout=StringIO())
        self.assertEqual(demo().count(), 10)
        self.assertTrue(all(post.is_plan for post in demo()))
        call_command("seed_plan_gallery_demo", stdout=StringIO())
        self.assertEqual(demo().count(), 10)
        call_command("seed_plan_gallery_demo", "--clear", stdout=StringIO())
        self.assertEqual(demo().count(), 0)


class StickerTests(PlanGalleryFixture):
    """A plan post's sticker (notes/plan-post-stickers-plan.md): one at most,
    picked when posting, changed on the post without re-posting, filtered."""

    def test_each_sticker_posts_and_a_bad_one_is_refused(self):
        user = self.member()
        for value in ("advice", "plan_guide", "oshi", ""):
            with self.subTest(value=value):
                post = self.publish(user, sticker=value, as_new=True, visibility="private")
                self.assertEqual(post.plan_sticker, value)
        with self.assertRaises(gallery.GalleryRefused) as refused:
            self.publish(user, sticker="guide")
        self.assertEqual(refused.exception.field, "sticker")

    def test_an_update_that_sends_no_sticker_keeps_it(self):
        user = self.member()
        plan = self.plan(user)
        post = self.publish(user, plan, sticker="advice")
        self.assertEqual(self.publish(user, plan).plan_sticker, "advice")
        self.assertEqual(self.publish(user, plan, sticker="").plan_sticker, "")
        post.refresh_from_db()
        self.assertEqual(post.plan_sticker, "")

    def test_the_author_changes_it_on_the_post_and_no_date_moves(self):
        author = self.member()
        post = self.publish(author, sticker="advice")
        before = (post.published_at, post.content_updated_at)
        client = self.client_for(author)
        url = f"/gallery/posts/{post.public_id}"
        self.assertEqual(self.feed(sticker="advice").data["count"], 1)
        response = client.patch(url, {"sticker": "plan_guide"}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["sticker"], "plan_guide")
        post.refresh_from_db()
        self.assertEqual((post.published_at, post.content_updated_at), before)
        # The remembered feed forgot the old sticker.
        self.assertEqual(self.feed(sticker="advice").data["count"], 0)
        self.assertEqual(self.feed(sticker="plan_guide").data["count"], 1)
        response = client.patch(url, {"sticker": ""}, format="json")
        self.assertIsNone(response.data["sticker"])
        response = client.patch(url, {"sticker": "nope"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(post.visibility, GalleryPostVisibility.PUBLIC)

    def test_the_sticker_and_the_level_change_together(self):
        author = self.member()
        post = self.publish(author, visibility="link")
        response = self.client_for(author).patch(
            f"/gallery/posts/{post.public_id}", {"sticker": "oshi", "visibility": "private"}, format="json"
        )
        self.assertEqual((response.data["sticker"], response.data["visibility"]), ("oshi", "private"))

    def test_nobody_else_can_change_it(self):
        post = self.publish(self.member(), sticker="advice")
        response = self.client_for(self.member()).patch(
            f"/gallery/posts/{post.public_id}", {"sticker": "oshi"}, format="json"
        )
        self.assertEqual(response.status_code, 404)
        post.refresh_from_db()
        self.assertEqual(post.plan_sticker, "advice")
        with self.assertRaises(gallery.GalleryRefused):
            plan_gallery.set_sticker(self.member(), post, "oshi")

    def test_the_feed_filters_by_it_and_offers_the_three(self):
        self.publish(self.member(), caption="Help", sticker="advice")
        self.publish(self.member(), caption="Fave", sticker="oshi")
        self.publish(self.member(), caption="Plain")

        def captions(**params):
            return [row["caption"] for row in self.feed(sort="new", **params).data["results"]]

        self.assertEqual(captions(sticker="advice"), ["Help"])
        self.assertEqual(captions(sticker="plan_guide"), [])
        # An unknown value is no filter at all.
        self.assertEqual(captions(sticker="guide"), ["Plain", "Fave", "Help"])
        rows = {row["caption"]: row for row in self.feed().data["results"]}
        self.assertEqual((rows["Fave"]["sticker"], rows["Plain"]["sticker"]), ("oshi", None))
        self.assertEqual(
            self.feed().data["filters"]["stickers"],
            [
                {"value": "advice", "label": "Advice Wanted"},
                {"value": "plan_guide", "label": "Guide"},
                {"value": "oshi", "label": "Oshi Player"},
            ],
        )


class PlanLevelTests(PlanGalleryFixture):  # pylint: disable=too-many-public-methods
    """The three levels (notes/pull-plan-database-plan-3.md): what each needs
    to post, the caps, and every reader that must keep a link-only plan out
    of its lists and a private one out of everything but its author's view."""

    def level_post(self, visibility, user=None, **kwargs):
        author = user or self.member()
        return author, self.publish(author, visibility=visibility, **kwargs)

    # ── posting ──────────────────────────────────────────────────────────

    def test_an_older_client_posts_to_the_library(self):
        _, post = self.level_post(None)
        self.assertEqual(post.visibility, GalleryPostVisibility.PUBLIC)

    def test_an_unknown_level_is_refused(self):
        with self.assertRaises(gallery.GalleryRefused) as refused:
            self.level_post("everyone")
        self.assertEqual(refused.exception.field, "visibility")

    def test_only_the_library_needs_a_title(self):
        with self.assertRaises(gallery.GalleryRefused) as refused:
            self.level_post("public", caption="")
        self.assertEqual(refused.exception.field, "caption")
        for level in ("link", "private"):
            with self.subTest(level=level):
                _, post = self.level_post(level, caption="")
                self.assertEqual(post.caption, "")

    def test_an_untitled_post_reads_as_its_banner_count(self):
        author, post = self.level_post("link", caption="")
        data = self.client_for(self.person()).get(f"/gallery/posts/{post.public_id}").data
        self.assertEqual(data["caption"], "Pull plan, 3 banners")
        self.assertTrue(data["untitled"])
        self.assertEqual(data["visibility"], "link")
        titled = self.publish(author, visibility="link", caption="Mine", as_new=True)
        self.assertFalse(self.client_for(author).get(f"/gallery/posts/{titled.public_id}").data["untitled"])

    def test_only_a_draft_skips_the_agree_box(self):
        _, post = self.level_post("private", confirm_public_identity=False)
        self.assertEqual(post.visibility, GalleryPostVisibility.PRIVATE)
        for level in ("link", "public"):
            with self.subTest(level=level):
                with self.assertRaises(gallery.GalleryRefused):
                    self.level_post(level, confirm_public_identity=False)

    def test_five_in_the_library_ten_in_all(self):
        user = self.member()
        plan = self.plan(user)
        for _ in range(plan_gallery.PLAN_POST_CAP):
            self.publish(user, plan, as_new=True)
        with self.assertRaises(gallery.GalleryRefused):
            self.publish(user, plan, as_new=True)
        # Full in the Library, not in all: links and drafts still go.
        for _ in range(plan_gallery.PLAN_POST_TOTAL_CAP - plan_gallery.PLAN_POST_CAP):
            self.publish(user, plan, as_new=True, visibility="link")
        with self.assertRaises(gallery.GalleryRefused) as refused:
            self.publish(user, plan, as_new=True, visibility="private")
        self.assertIn("up to 10 plans", refused.exception.message)

    def test_a_link_cant_join_a_full_library(self):
        user = self.member()
        for _ in range(plan_gallery.PLAN_POST_CAP):
            make_plan_post(user)
        _, link = self.level_post("link", user=user)
        with self.assertRaises(gallery.GalleryRefused):
            plan_gallery.set_visibility(user, link, "public", confirm_public_identity=True)

    # ── changing level ──────────────────────────────────────────────────

    def test_joining_the_library_starts_fresh_and_keeps_the_votes(self):
        author, post = self.level_post("link")
        gallery.vote(self.person(), post, VoteValue.UP)
        GalleryPost.objects.filter(pk=post.pk).update(published_at=timezone.now() - datetime.timedelta(days=30))
        post.refresh_from_db()
        moved = plan_gallery.set_visibility(author, post, "public", confirm_public_identity=True)
        self.assertEqual(moved.visibility, GalleryPostVisibility.PUBLIC)
        self.assertGreater(moved.published_at, timezone.now() - datetime.timedelta(minutes=1))
        self.assertEqual(moved.votes.count(), 1)

    def test_listing_again_is_never_a_bump(self):
        author, post = self.level_post("link")
        listed = plan_gallery.set_visibility(author, post, "public", confirm_public_identity=True)
        GalleryPost.objects.filter(pk=post.pk).update(published_at=timezone.now() - datetime.timedelta(days=30))
        listed.refresh_from_db()
        plan_gallery.set_visibility(author, listed, "link")
        again = plan_gallery.set_visibility(author, listed, "public")
        self.assertEqual(again.published_at, listed.published_at)

    def test_an_update_that_names_no_level_keeps_the_level(self):
        # An old tab's "Update my post" sends no level: it must never list a
        # link-only plan in the Library.
        user = self.member()
        plan = self.plan(user)
        self.publish(user, plan, visibility="link", caption="")
        updated = self.publish(user, plan, caption="Pull plan, 3 banners")
        self.assertEqual(updated.visibility, GalleryPostVisibility.LINK)
        self.assertIsNone(updated.listed_at)

    def test_a_new_post_in_the_library_is_listed_from_the_start(self):
        _, post = self.level_post("public")
        self.assertEqual(post.listed_at, post.published_at)

    def test_leaving_the_library_keeps_the_date(self):
        author, post = self.level_post("public")
        moved = plan_gallery.set_visibility(author, post, "link")
        self.assertEqual((moved.visibility, moved.published_at), ("link", post.published_at))

    def test_joining_the_library_needs_a_title(self):
        author, post = self.level_post("link", caption="")
        with self.assertRaises(gallery.GalleryRefused) as refused:
            plan_gallery.set_visibility(author, post, "public", confirm_public_identity=True)
        self.assertEqual(refused.exception.field, "caption")

    def test_the_route_moves_only_the_authors_own_post(self):
        author, post = self.level_post("public")
        url = f"/gallery/posts/{post.public_id}"
        stranger = self.client_for(self.member()).patch(url, {"visibility": "private"}, format="json")
        self.assertEqual(stranger.status_code, 404)
        self.assertEqual(APIClient().patch(url, {"visibility": "private"}, format="json").status_code, 404)
        response = self.client_for(author).patch(url, {"visibility": "link"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["visibility"], "link")

    def test_a_team_post_has_no_levels(self):
        author = self.member()
        team_post = self.post(author)
        with self.assertRaises(gallery.GalleryRefused):
            plan_gallery.set_visibility(author, team_post, "link")

    def test_the_plan_menu_says_the_level(self):
        user = self.member()
        plan = self.plan(user)
        self.publish(user, plan, visibility="link")
        listed = {row["id"]: row for row in self.client_for(user).get("/plans").data}
        self.assertEqual(listed[plan.id]["post_visibility"], "link")

    # ── who reads what ──────────────────────────────────────────────────

    def test_a_private_post_is_a_missing_post_to_everyone_but_its_author(self):
        author, post = self.level_post("private")
        missing = "/gallery/posts/nothere1"
        for client in (APIClient(), self.client_for(self.member())):
            for suffix in ("", "/comments"):
                with self.subTest(suffix=suffix):
                    response = client.get(f"/gallery/posts/{post.public_id}{suffix}")
                    self.assertEqual(response.status_code, 404)
                    self.assertEqual(response.data, client.get(f"{missing}{suffix}").data)
            self.assertEqual(client.get(f"/profile-cards/post/{post.public_id}").status_code, 404)
            self.assertEqual(client.post(f"/plan-gallery/posts/{post.public_id}/copy").status_code, 404)
        vote = self.client_for(self.member()).put(
            f"/gallery/posts/{post.public_id}/vote", {"value": "up"}, format="json"
        )
        self.assertEqual(vote.status_code, 404)
        self.assertEqual(self.client_for(author).get(f"/gallery/posts/{post.public_id}").status_code, 200)

    def test_its_comments_close_when_a_post_goes_private(self):
        author, post = self.level_post("link")
        reader = self.member()
        comment = gallery.add_comment(reader, post, "Nice plan")
        plan_gallery.set_visibility(author, post, "private")
        other = self.client_for(self.member())
        self.assertEqual(other.put(f"/gallery/comments/{comment.pk}/vote", {"value": "up"},
                                   format="json").status_code, 404)
        for target in ({"comment": comment.pk}, {"post": post.public_id}):
            with self.subTest(target=target):
                report = other.post("/gallery/reports", {**target, "reason": "spam"}, format="json")
                self.assertGreaterEqual(report.status_code, 400)
        self.assertEqual(other.get(f"/profile-cards/comment/{comment.pk}").status_code, 404)

    def test_a_private_posts_share_page_is_the_sites_own(self):
        _, private = self.level_post("private")
        page = APIClient().get(f"/post/{private.public_id}").content.replace(private.public_id.encode(), b"ID")
        missing = APIClient().get("/post/nothere1").content.replace(b"nothere1", b"ID")
        self.assertEqual(page, missing)

    def test_a_link_post_opens_by_its_address_and_is_listed_nowhere(self):
        author, link = self.level_post("link", caption="By link only")
        public = self.publish(author, visibility="public", caption="In the Library", as_new=True)
        reader = self.client_for(self.member())
        self.assertEqual(reader.get(f"/gallery/posts/{link.public_id}").status_code, 200)
        comment = reader.post(f"/gallery/posts/{link.public_id}/comments", {"body": "Nice"}, format="json")
        self.assertEqual(comment.status_code, 201)
        self.assertEqual(APIClient().get(f"/post/{link.public_id}").status_code, 200)
        plan_gallery.forget_ranking()
        for params in ({"sort": "new"}, {"sort": "top", "window": "all"}):
            with self.subTest(params=params):
                listed = [row["public_id"] for row in self.feed(**params).data["results"]]
                self.assertEqual(listed, [public.public_id])
        card = reader.get(f"/profile-cards/post/{public.public_id}").data["posts"]
        self.assertEqual([row["public_id"] for row in card], [public.public_id])

    def test_the_author_lists_every_level_as_their_own(self):
        author, link = self.level_post("link")
        private = self.publish(author, visibility="private", as_new=True)
        mine = {row["public_id"]: row["visibility"] for row in self.client_for(author).get("/gallery/my-posts").data}
        self.assertEqual(mine, {link.public_id: "link", private.public_id: "private"})

    def test_a_reply_on_a_post_gone_private_leaves_the_bell(self):
        author, post = self.level_post("link")
        commenter = self.member()
        first = gallery.add_comment(commenter, post, "Question")
        gallery.add_comment(author, post, "Answer", parent_id=first.pk)
        bell = self.client_for(commenter)
        # The bell's LIST applies the gates; its count is a plain indexed
        # count by design (views/notifications.py), as for a hidden post.
        before = len(bell.get("/notifications").data["items"])
        plan_gallery.set_visibility(author, post, "private")
        self.assertEqual(len(bell.get("/notifications").data["items"]), before - 1)
