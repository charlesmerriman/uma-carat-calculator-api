"""Saving a gallery post, and the account page's Saved and Upvoted lists
(notes/saved-posts-plan.md).

What these pin, beyond "it works": a save is the saver's alone (nothing about
it reaches anyone else's payload), and the lists never reveal a post the
reader could not open by its address (a private, hidden or blocked one drops
out without a trace and comes back when it is readable again).
"""

# Every class here sits on RouteFixture's chain plus this module's own fixture.
# pylint: disable=too-many-ancestors

from unittest import mock

from rest_framework.test import APIClient

from calculatorapi import benefits, gallery
from calculatorapi.models import (
    GalleryHiddenReason,
    GalleryPost,
    GalleryPostVisibility,
    GallerySave,
    VoteValue,
)
from calculatorapi.tests.test_gallery_plan_posts import make_plan_post
from calculatorapi.tests.test_guide_gallery import make_guide_post
from calculatorapi.tests.test_pvp_gallery import RouteFixture, all_keys


class SaveFixture(RouteFixture):

    def setUp(self):
        super().setUp()
        self.saver = self.person()
        self.client = self.client_for(self.saver)

    def save(self, post, client=None):
        return (client or self.client).put(f"/gallery/posts/{post.public_id}/save")

    def saved(self, **params):
        response = self.client.get("/gallery/saved", params)
        self.assertEqual(response.status_code, 200)
        return response.data

    def saved_ids(self):
        return [row["public_id"] for row in self.saved()["results"]]


class SaveRouteTests(SaveFixture):

    def test_save_twice_then_remove(self):
        post = self.post(self.person())
        self.assertEqual(self.save(post).data, {"my_save": True})
        self.assertEqual(self.save(post).data, {"my_save": True})
        self.assertEqual(GallerySave.objects.filter(user=self.saver).count(), 1)
        response = self.client.delete(f"/gallery/posts/{post.public_id}/save")
        self.assertEqual(response.data, {"my_save": False})
        self.assertFalse(GallerySave.objects.exists())
        # Removing what isn't saved is not an error.
        self.assertEqual(self.client.delete(f"/gallery/posts/{post.public_id}/save").status_code, 200)

    def test_a_guest_cannot_save(self):
        post = self.post(self.person())
        self.assertEqual(APIClient().put(f"/gallery/posts/{post.public_id}/save").status_code, 401)
        self.assertEqual(APIClient().get("/gallery/saved").status_code, 401)
        self.assertEqual(APIClient().get("/gallery/upvoted").status_code, 401)

    def test_a_post_nobody_may_open_is_a_404(self):
        private = make_plan_post(self.person(), visibility=GalleryPostVisibility.PRIVATE)
        self.assertEqual(self.save(private).status_code, 404)
        self.assertEqual(self.client.put("/gallery/posts/nothere1/save").status_code, 404)

    def test_you_can_save_your_own_post(self):
        self.assertEqual(self.save(self.post(self.saver)).status_code, 200)

    def test_the_cap(self):
        post = self.post(self.person())
        with mock.patch.dict(benefits.LIMITS, {benefits.SAVED_POSTS: (1, ((0, 500),))}):
            self.assertEqual(self.save(post).status_code, 200)
            # Saving the same post again is not a new save.
            self.assertEqual(self.save(post).status_code, 200)
            refused = self.save(make_plan_post(self.person()))
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(refused.data["error"], "You can save up to 1 posts. Remove one to save another.")

    def test_my_save_rides_every_post_and_is_null_for_a_guest(self):
        post = self.post(self.person())
        self.save(post)
        self.assertTrue(self.feed(self.client).data["results"][0]["my_save"])
        self.assertFalse(self.feed(self.client_for(self.person())).data["results"][0]["my_save"])
        self.assertIsNone(self.feed().data["results"][0]["my_save"])
        detail = self.client.get(f"/gallery/posts/{post.public_id}").data
        self.assertTrue(detail["my_save"])


class SavedListTests(SaveFixture):

    def test_every_kind_newest_save_first(self):
        team = self.post(self.person())
        plan = make_plan_post(self.person(), caption="A plan")
        guide = make_guide_post(self.person(), self.cm)
        for post in (team, plan, guide):
            self.save(post)
        data = self.saved()
        self.assertEqual(
            [row["public_id"] for row in data["results"]], [guide.public_id, plan.public_id, team.public_id]
        )
        self.assertEqual([row["kind"] for row in data["results"]], ["pvp_guide", "plan", "pvp_team"])
        self.assertFalse(data["has_more"])
        # In full, as "Your posts" is: the account page draws a team's umas.
        self.assertIn("team", data["results"][2])
        limited = self.saved(limit=2)
        self.assertEqual(len(limited["results"]), 2)
        self.assertTrue(limited["has_more"])

    def test_a_link_only_plan_is_listed_for_its_saver(self):
        link = make_plan_post(self.person(), visibility=GalleryPostVisibility.LINK)
        self.assertEqual(self.save(link).status_code, 200)
        self.assertEqual(self.saved_ids(), [link.public_id])

    def test_a_post_drops_out_without_a_trace_and_comes_back(self):
        """The plan's worked example: private, hidden, blocked, then restored."""
        friend = self.person()
        link = make_plan_post(friend, visibility=GalleryPostVisibility.LINK)
        team_author = self.person()
        team = self.post(team_author)
        for post in (link, team):
            self.save(post)
        self.assertEqual(set(self.saved_ids()), {link.public_id, team.public_id})

        GalleryPost.objects.filter(pk=link.pk).update(visibility=GalleryPostVisibility.PRIVATE)
        self.assertEqual(self.saved_ids(), [team.public_id])
        GalleryPost.objects.filter(pk=team.pk).update(is_hidden=True, hidden_reason=GalleryHiddenReason.REPORTS)
        self.assertEqual(self.saved_ids(), [])
        data = self.saved()
        # Nothing says two posts are missing.
        self.assertEqual(set(data), {"results", "has_more"})

        GalleryPost.objects.filter(pk=team.pk).update(is_hidden=False, hidden_reason="")
        GalleryPost.objects.filter(pk=link.pk).update(visibility=GalleryPostVisibility.LINK)
        self.assertEqual(set(self.saved_ids()), {link.public_id, team.public_id})

        team_author.publishing_blocked = True
        team_author.save()
        self.assertEqual(self.saved_ids(), [link.public_id])

        # Taken down: the save goes with the post, for good.
        link.delete()
        self.assertFalse(GallerySave.objects.filter(post_id=link.pk).exists())

    def test_nobody_else_learns_of_a_save(self):
        author = self.person()
        post = make_plan_post(author, caption="Mine")
        self.save(post)
        staff = self.person()
        staff.is_staff = True
        staff.save()
        for client in (self.client_for(author), self.client_for(staff), APIClient()):
            with self.subTest(client=client):
                data = client.get(f"/gallery/posts/{post.public_id}").data
                self.assertNotIn("saves", all_keys(data))
                self.assertNotEqual(data.get("my_save"), True)
        self.assertEqual(self.client_for(author).get("/gallery/saved").data["results"], [])

    def test_erase_users_takes_the_saves(self):
        post = self.post(self.person())
        self.save(post)
        gallery.erase_users([self.saver])
        self.assertFalse(GallerySave.objects.exists())


class UpvotedListTests(SaveFixture):

    def test_upvotes_only_newest_first_through_the_same_filter(self):
        first = self.post(self.person())
        second = make_plan_post(self.person(), caption="Second")
        downed = make_plan_post(self.person(), caption="Down")
        gallery.vote(self.saver, first, VoteValue.UP)
        gallery.vote(self.saver, second, VoteValue.UP)
        gallery.vote(self.saver, downed, VoteValue.DOWN)
        data = self.client.get("/gallery/upvoted").data
        self.assertEqual([row["public_id"] for row in data["results"]], [second.public_id, first.public_id])
        self.assertEqual(data["results"][0]["my_vote"], "up")
        GalleryPost.objects.filter(pk=second.pk).update(visibility=GalleryPostVisibility.PRIVATE)
        data = self.client.get("/gallery/upvoted").data
        self.assertEqual([row["public_id"] for row in data["results"]], [first.public_id])
        # Taking one off the list is taking the vote back.
        self.client.delete(f"/gallery/posts/{first.public_id}/vote")
        self.assertEqual(self.client.get("/gallery/upvoted").data["results"], [])
