"""The limits a pledge raises (benefits.LIMITS): who has which number, and what
is still allowed once a pledge has ended. The rule under every test here: a
lapse never deletes, hides, cuts or refuses what is already there. Only the next
one, or a longer text, is refused.

A planner note's length has a module of its own (test_note_limits.py)."""

import datetime

from django.core import signing
from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from calculatorapi import benefits, gallery, plans
from calculatorapi.models import (
    GalleryComment,
    GalleryPostVisibility,
    GallerySave,
    PatreonSupporter,
    PatreonTier,
    Plan,
    PvpGuide,
    PvpTeam,
    TrainedUma,
)
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import auth_client, make_user
from calculatorapi.tests.test_gallery_plan_posts import make_plan_post
from calculatorapi.tests.test_gallery_saves import SaveFixture
from calculatorapi.tests.test_plan_gallery import PlanGalleryFixture
from calculatorapi.tests.test_pvp_gallery import RouteFixture
from calculatorapi.tests.test_pvp_teams import PvpTeamFixture
from calculatorapi.tests.test_trained_umas import VeteranFixture

ENTITLEMENT_TABLE = PatreonSupporter._meta.db_table  # pylint: disable=protected-access


def set_pledge(user, order, active=True):
    """`user` pledges on the tier at `order`, or used to (`active` False)."""
    tier, _ = PatreonTier.objects.get_or_create(order=order, defaults={"name": f"Tier {order}"})
    PatreonSupporter.objects.update_or_create(
        linked_user=user,
        defaults={"display_name": user.username, "patreon_user_id": f"p{user.pk}", "tier": tier, "is_active": active},
    )


def fill_plans(user, total):
    """Give `user` plans up to `total`, past any limit, as a pledge once did."""
    plans.get_active_plan(user)
    have = Plan.objects.filter(user=user).count()
    for number in range(have, total):
        Plan.objects.create(user=user, name=f"Plan {number + 1}")


class TableTests(CalculatorTestCase):
    """The approved table: free, Junior, Classic, Senior, Champion."""

    TABLE = {
        "note_length": (1000, 2000, 2000, 2000, 2000),
        "pvp_note_length": (1000, 2000, 2000, 2000, 2000),
        "comment_length": (500, 1000, 1000, 1000, 1000),
        "plans": (5, 10, 15, 30, 60),
        "library_plans": (5, 8, 10, 15, 20),
        "posted_plans": (10, 16, 20, 30, 40),
        "saved_posts": (200, 500, 500, 500, 500),
    }
    COLUMN_OF_ORDER = {3: 1, 2: 2, 1: 3, 0: 4}

    def sent(self, user):
        return auth_client(user)[0].get("/account").json()

    def column(self, index):
        return {name: row[index] for name, row in self.TABLE.items()}

    def test_the_account_is_sent_its_own_numbers_and_the_highest(self):
        free = self.sent(make_user("free"))
        self.assertEqual(free["limits"], self.column(0))
        self.assertEqual(free["highest_limits"], self.column(4))
        for order, index in self.COLUMN_OF_ORDER.items():
            with self.subTest(order=order):
                user = make_user(f"tier{order}")
                set_pledge(user, order)
                self.assertEqual(self.sent(user)["limits"], self.column(index))

    def test_an_added_or_moved_tier_lands_on_the_nearest_rung(self):
        for order, index in ((7, 1), (4, 1)):
            with self.subTest(order=order):
                user = make_user(f"tier{order}")
                set_pledge(user, order)
                self.assertEqual(self.sent(user)["limits"], self.column(index))
        above = PatreonSupporter(tier=PatreonTier(pk=1, order=-1), is_active=True)
        self.assertEqual(benefits.limits_for(above), self.column(4))
        self.assertEqual(benefits.limits_for(PatreonSupporter(tier=None, is_active=True)), self.column(0))

    def test_a_lapse_goes_back_to_free_and_staff_and_creators_hold_the_top(self):
        lapsed = make_user("lapsed")
        set_pledge(lapsed, 0, active=False)
        self.assertEqual(self.sent(lapsed)["limits"], self.column(0))
        creator = make_user("creator")
        creator.content_creator = True
        creator.save()
        for user in (make_user("staffer", is_staff=True), creator):
            with self.subTest(user=user.username):
                self.assertEqual(self.sent(user)["limits"], self.column(4))


class LadderShapeTests(SimpleTestCase):

    def test_a_higher_tier_never_gets_less(self):
        for name, (free, ladder) in benefits.LIMITS.items():
            with self.subTest(name=name):
                values = [value for _, value in ladder] + [free]
                self.assertEqual(values, sorted(values, reverse=True))
                *_, (last_order, _) = ladder
                self.assertIs(last_order, benefits.ANY_PAID_TIER)

    def test_posts_in_all_are_twice_the_librarys(self):
        in_library, in_all = (benefits.LIMITS[name] for name in (benefits.LIBRARY_PLANS, benefits.POSTED_PLANS))
        self.assertEqual(in_all[0], 2 * in_library[0])
        self.assertEqual(in_all[1], tuple((order, 2 * number) for order, number in in_library[1]))


class PlanCountTests(CalculatorTestCase):

    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)

    def add(self, **body):
        return self.client.post("/plans", {"name": "One more", **body}, format="json")

    def test_a_full_account_is_told_its_numbers_and_the_most(self):
        for order, limit in ((None, 5), (3, 10), (2, 15), (1, 30)):
            with self.subTest(order=order):
                if order is not None:
                    set_pledge(self.user, order)
                fill_plans(self.user, limit - 1)
                self.assertEqual(self.add().status_code, 201)
                refused = self.add()
                self.assertEqual(refused.status_code, 400)
                self.assertEqual(refused.json(), {
                    "error": f"You have {limit} of {limit} plans. Supporters can keep up to 60.",
                    "plans_full": {"count": limit, "limit": limit, "highest": 60},
                })

    def test_the_top_number_offers_nothing_more(self):
        set_pledge(self.user, 0)
        fill_plans(self.user, 60)
        self.assertEqual(self.add().json(), {
            "error": "You have 60 of 60 plans.", "plans_full": {"count": 60, "limit": 60, "highest": 60},
        })

    def test_after_a_lapse_every_plan_still_works_and_only_one_more_is_refused(self):
        fill_plans(self.user, 40)
        set_pledge(self.user, 0, active=False)
        listed = self.client.get("/plans").json()
        self.assertEqual(len(listed["plans"] if isinstance(listed, dict) else listed), 40)
        last = Plan.objects.filter(user=self.user).order_by("-id").first()
        self.assertEqual(self.client.get(f"/plans/{last.id}").status_code, 200)
        self.assertEqual(self.client.patch(f"/plans/{last.id}", {"is_active": True}, format="json").status_code, 200)
        self.assertEqual(self.client.patch(f"/plans/{last.id}", {"name": "Kept"}, format="json").status_code, 200)
        saved = self.client.patch(
            "/calculator-data", {"plan_id": last.id, "user_planned_banner_data": []}, format="json"
        )
        self.assertEqual(saved.status_code, 200)
        for body in ({}, {"copy_from": last.id}):
            with self.subTest(body=body):
                self.assertEqual(self.add(**body).json()["plans_full"], {"count": 40, "limit": 5, "highest": 60})
        # Deleting one of forty makes no room: the count is what matters.
        self.assertEqual(self.client.delete(f"/plans/{last.id}").status_code, 200)
        self.assertEqual(self.add().status_code, 400)

    def test_the_list_costs_the_same_queries_at_sixty(self):
        def queries():
            with CaptureQueriesContext(connection) as seen:
                self.assertEqual(self.client.get("/plans").status_code, 200)
            return len(seen)

        fill_plans(self.user, 2)
        queries()  # warm-up
        few = queries()
        fill_plans(self.user, 60)
        self.assertEqual(queries(), few)

    def test_the_pledge_is_only_looked_up_from_the_free_number(self):
        with CaptureQueriesContext(connection) as seen:
            self.assertEqual(self.add().status_code, 201)
        self.assertFalse([query for query in seen if ENTITLEMENT_TABLE in query["sql"]])


class PostCountTests(PlanGalleryFixture):  # pylint: disable=too-many-ancestors

    def refusal(self, user, plan, visibility):
        with self.assertRaises(gallery.GalleryRefused) as refused:
            self.publish(user, plan, visibility=visibility)
        return str(refused.exception)

    def test_the_librarys_number_and_the_number_in_all(self):
        for order, in_library, in_all in ((3, 8, 16), (0, 20, 40)):
            with self.subTest(order=order):
                user = self.member()
                plan = self.plan(user)
                set_pledge(user, order)
                for _ in range(in_library):
                    make_plan_post(user, visibility=GalleryPostVisibility.PUBLIC)
                self.assertIn(f"up to {in_library} plans in the Library", self.refusal(user, plan, "public"))
                for _ in range(in_all - in_library):
                    make_plan_post(user, visibility=GalleryPostVisibility.PRIVATE)
                self.assertIn(f"up to {in_all} plans posted or shared", self.refusal(user, plan, "private"))

    def test_after_a_lapse_the_posts_stay_and_one_already_there_can_be_posted_again(self):
        user = self.member()
        plan = self.plan(user)
        set_pledge(user, 0)
        post = self.publish(user, plan)
        for _ in range(19):
            make_plan_post(user, visibility=GalleryPostVisibility.PUBLIC)
        set_pledge(user, 0, active=False)
        listed = self.client_for(user).get("/plan-gallery").json()
        self.assertEqual(listed["count"], 20)
        self.assertEqual(self.publish(user, plan, caption="Changed").pk, post.pk)
        self.assertIn("up to 10 plans posted or shared", self.refusal(user, self.plan(user, name="Another"), "public"))


class SavedPostTests(SaveFixture):  # pylint: disable=too-many-ancestors

    def test_saves_past_the_free_number_stay_listed_after_a_lapse(self):
        author = self.person()
        set_pledge(self.saver, 2)
        posts = [make_plan_post(author) for _ in range(203)]
        saved_at = timezone.now() - datetime.timedelta(days=1)
        GallerySave.objects.bulk_create(
            GallerySave(user=self.saver, post=post, created_at=saved_at + datetime.timedelta(seconds=number))
            for number, post in enumerate(posts[:202])
        )
        self.assertEqual(self.save(posts[202]).status_code, 200)
        set_pledge(self.saver, 2, active=False)
        listed = [post for page in self.pages(limit=50) for post in page]
        self.assertEqual(listed, [post.public_id for post in reversed(posts)])
        # One it already holds is fine, a new one is not, removing always works.
        self.assertEqual(self.save(posts[0]).status_code, 200)
        refused = self.save(self.post(self.person()))
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(refused.data["error"], "You can save up to 200 posts. Remove one to save another.")
        self.assertEqual(self.client.delete(f"/gallery/posts/{posts[0].public_id}/save").status_code, 200)


class CommentLengthTests(RouteFixture):
    """The same rule on a post's comments and on a site guide's."""

    def setUp(self):
        super().setUp()
        PvpGuide.objects.create(champions_meeting=self.cm, visibility="public")
        self.urls = (
            f"/gallery/posts/{self.post(self.person()).public_id}/comments",
            f"/pvp-guides/cm/{self.cm.id}/comments",
        )
        self.user = self.person()
        self.user.date_joined -= datetime.timedelta(days=30)  # a new account may only comment slowly
        self.user.save()
        self.client = self.client_for(self.user)

    def say(self, url, length):
        # A letter for each thread: the same words twice are refused as a repeat.
        return self.client.post(url, {"body": str(self.urls.index(url)) * length, "section": ""}, format="json")

    def test_free_and_supporter_lengths(self):
        for url in self.urls:
            with self.subTest(url=url):
                said = self.say(url, 500)
                self.assertEqual(said.status_code, 201, said.data)
                refused = self.say(url, 501)
                self.assertEqual(refused.status_code, 400)
                self.assertEqual(refused.data["error"], "Keep comments to 500 characters.")
        set_pledge(self.user, 3)
        for url in self.urls:
            with self.subTest(url=url, pledge=True):
                self.assertEqual(self.say(url, 1000).status_code, 201)
                refused = self.say(url, 1001)
                self.assertEqual(refused.data["error"], "Keep comments to 1,000 characters.")

    def test_after_a_lapse_a_long_comment_can_be_kept_or_shortened(self):
        set_pledge(self.user, 3)
        comment = self.say(self.urls[0], 900).data
        set_pledge(self.user, 3, active=False)

        def edit(length):
            return self.client.patch(f"/gallery/comments/{comment['id']}", {"body": "y" * length}, format="json")

        self.assertEqual(edit(900).status_code, 200)
        self.assertEqual(edit(901).status_code, 400)
        self.assertEqual(edit(700).status_code, 200)
        self.assertEqual(edit(800).data["error"], "Keep comments to 700 characters.")
        self.assertEqual(len(GalleryComment.objects.get(pk=comment["id"]).body), 700)


class TeamNoteTests(PvpTeamFixture):

    def put(self, team, *lengths, **body):
        return self.client.put(f"/pvp-teams/{team['id']}", {
            "members": self.members(self.oguri), "notes": [self.note(length) for length in lengths], **body,
        }, format="json")

    @staticmethod
    def note(length):
        return {"text": "x" * length, "color": "yellow"}

    def lapsed_team(self, *lengths):
        """A team whose notes were written with a pledge that has since ended."""
        set_pledge(self.user, 3)
        team = self.create(members=self.members(self.oguri), notes=[self.note(length) for length in lengths])
        self.assertEqual(team.status_code, 201, team.data)
        set_pledge(self.user, 3, active=False)
        return team.json()

    def test_free_and_supporter_lengths(self):
        self.assertEqual(self.create(notes=[self.note(1000)]).status_code, 201)
        refused = self.create(notes=[self.note(1001)])
        self.assertEqual((refused.status_code, refused.json()["error"]), (400, "Keep notes to 1,000 characters."))
        set_pledge(self.user, 3)
        self.assertEqual(self.create(notes=[self.note(2000)]).status_code, 201)
        self.assertEqual(self.create(notes=[self.note(2001)]).status_code, 400)

    def test_after_a_lapse_the_long_ones_can_be_kept_or_shortened_not_lengthened(self):
        """Without a pass, as a tab from before it sends."""
        team = self.lapsed_team(1600, 1200, 50)
        self.assertEqual(self.put(team, 1600, 1200, 900).status_code, 200)
        self.assertEqual(self.put(team, 1200, 1600).status_code, 200)  # moved about
        self.assertEqual(self.put(team, 1600, 1300).status_code, 400)
        self.assertEqual(self.put(team, 1200, 1200, 1001).status_code, 400)
        self.assertEqual(self.put(team, 1500, 1200).status_code, 200)
        self.assertEqual(self.put(team, 1600, 1200).status_code, 400)
        # A save of the members alone never asks about the notes.
        members_only = self.client.put(
            f"/pvp-teams/{team['id']}", {"members": self.members(self.maruzensky)}, format="json"
        )
        self.assertEqual(members_only.status_code, 200)
        self.assertEqual([len(note["text"]) for note in members_only.json()["notes"]], [1500, 1200])

    def test_undo_brings_back_an_erased_long_note_through_the_pass(self):
        team = self.lapsed_team(1600)
        erased = self.put(team, note_pass=team["note_pass"]).json()
        self.assertEqual(erased["notes"], [])
        # The next save's pass still remembers it: Undo can come later.
        later = self.put(team, 10, note_pass=erased["note_pass"]).json()
        self.assertEqual(self.put(team, 1600).status_code, 400)
        self.assertEqual(self.put(team, 1601, note_pass=later["note_pass"]).status_code, 400)
        self.assertEqual(self.put(team, 1600, 1600, note_pass=later["note_pass"]).status_code, 400)
        self.assertEqual(self.put(team, 10, 1600, note_pass=later["note_pass"]).status_code, 200)

    def test_a_duplicate_keeps_its_long_notes_through_the_pass(self):
        team = self.lapsed_team(1600)
        body = {"members": self.members(self.oguri), "notes": [self.note(1600)]}
        self.assertEqual(self.create(**body).status_code, 400)
        copy = self.create(**body, note_pass=team["note_pass"])
        self.assertEqual(copy.status_code, 201, copy.data)
        self.assertIn("note_pass", copy.json())

    def test_a_pass_that_is_not_this_accounts_counts_for_nothing(self):
        team = self.lapsed_team(1600)
        stranger, _ = auth_client(make_user("stranger"))
        for name, client, note_pass in (
            ("another account's", stranger, team["note_pass"]),
            ("made up", self.client, signing.dumps([self.user.pk, 1600], salt="something else")),
            ("not text", self.client, [1600]),
            ("rubbish", self.client, "rubbish"),
        ):
            with self.subTest(name):
                refused = self.create(client, notes=[self.note(1600)], note_pass=note_pass)
                self.assertEqual(refused.status_code, 400)

    def test_a_team_without_a_long_note_costs_no_lookup_and_carries_no_pass(self):
        with CaptureQueriesContext(connection) as seen:
            team = self.create(notes=[self.note(1000)])
        self.assertNotIn("note_pass", team.json())
        self.assertFalse([query for query in seen if ENTITLEMENT_TABLE in query["sql"]])

    def test_the_teams_and_notes_themselves_stay_at_their_numbers(self):
        set_pledge(self.user, 0)
        for _ in range(5):
            self.assertEqual(self.create().status_code, 201)
        self.assertEqual(self.create().status_code, 400)
        self.assertEqual(PvpTeam.objects.filter(user=self.user).count(), 5)


class VeteranNoteTests(VeteranFixture):

    def test_lengths_and_what_a_lapse_leaves(self):
        self.assertEqual(self.add(note="x" * 1001).json(), {"error": "Keep notes to 1,000 characters."})
        set_pledge(self.user, 3)
        veteran_id = self.add(note="x" * 1600).json()["id"]
        self.assertEqual(self.add(note="x" * 2001).status_code, 400)
        set_pledge(self.user, 3, active=False)

        def edit(**body):
            return self.client.patch(f"/trained-umas/{veteran_id}", body, format="json").status_code

        self.assertEqual(edit(note="y" * 1600, label="Ace"), 200)
        self.assertEqual(edit(label="Ace 2"), 200)
        self.assertEqual(edit(note="y" * 1601), 400)
        self.assertEqual(edit(note="y" * 1500), 200)
        self.assertEqual(edit(note="y" * 1600), 400)
        self.assertEqual(len(TrainedUma.objects.get(pk=veteran_id).note), 1500)
