"""
Editing a posted plan's words without posting the plan again
(plan_gallery.set_words, PATCH /gallery/posts/<id>).
"""

from unittest import mock

from rest_framework.test import APIClient

from calculatorapi import gallery, moderation_cards, plan_gallery
from calculatorapi.models import BlockedTerm, GalleryPost, Plan
from calculatorapi.tests.test_plan_gallery import PlanGalleryFixture


class EditWordsTests(PlanGalleryFixture):  # pylint: disable=too-many-ancestors
    """The author's Edit on an open post (plan_gallery.set_words): the words
    and picks change, and nothing else of the post does."""

    def setUp(self):
        super().setUp()
        self.author = self.member()
        self.posted = self.publish(
            self.author, self.plan(self.author, notes={0: "Stop at **one**"}), include_notes=True, sticker="advice",
        )
        self.url = f"/gallery/posts/{self.posted.public_id}"

    def patch(self, body, user=None, url=None):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client_for(user or self.author).patch(url or self.url, body, format="json")

    def test_the_words_change_and_the_banners_notes_and_dates_stay(self):
        before = GalleryPost.objects.values("plan_snapshot", "published_at", "content_updated_at", "plan_sticker").get(
            pk=self.posted.pk
        )
        response = self.patch(
            {"caption": "New title", "strategy": "New words", "spending": "whale", "sweat": "comp",
             "strategies": ["end", "front"]}
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            {key: response.data[key] for key in plan_gallery.WORD_KEYS},
            {"caption": "New title", "strategy": "New words", "spending": "whale", "sweat": "comp",
             "strategies": ["front", "end"]},
        )
        self.assertEqual(response.data["rows"][0]["note"], "Stop at **one**")
        self.assertEqual(GalleryPost.objects.values(*before).get(pk=self.posted.pk), before)
        # The remembered feed forgot the old picks.
        self.assertEqual(self.feed(sweat="comp").data["count"], 1)
        # Words alone never move the level, and a key left out is kept.
        self.assertEqual(self.patch({"strategy": ""}).data["caption"], "New title")
        self.assertEqual(self.patch({"strategy": ""}).data["visibility"], "public")

    def test_it_works_when_the_plan_behind_the_post_is_gone(self):
        Plan.objects.filter(pk=self.posted.source_plan_id).delete()
        response = self.patch({"caption": "Still mine"})
        self.assertEqual((response.status_code, response.data["caption"]), (200, "Still mine"))
        self.assertEqual(len(response.data["rows"]), 3)

    def test_nobody_else_can_and_they_see_no_edit(self):
        other = self.member()
        self.assertEqual(self.patch({"caption": "Mine now"}, user=other).status_code, 404)
        self.assertEqual(APIClient().patch(self.url, {"caption": "x"}, format="json").status_code, 404)
        with self.assertRaises(gallery.GalleryRefused) as refused:
            plan_gallery.set_words(other, self.posted, {"caption": "Mine now"})
        self.assertEqual(refused.exception.status, 403)
        self.posted.refresh_from_db()
        self.assertEqual(self.posted.caption, "F2P road to the anniversary")
        self.assertIs(self.client_for(other).get(self.url).data["can_edit"], False)
        self.assertIs(self.client_for(self.author).get(self.url).data["can_edit"], True)

    def test_a_refusal_names_its_box_and_changes_nothing(self):
        BlockedTerm.objects.create(term="wretch")
        for body, field in (
            ({"caption": ""}, "caption"),
            ({"caption": "a wretch"}, "caption"),
            ({"strategy": "see https://example.com"}, "strategy"),
            ({"spending": "lots"}, "spending"),
            ({"sweat": "lots"}, "sweat"),
            ({"strategies": ["sideways"]}, "strategies"),
        ):
            with self.subTest(body=body):
                response = self.patch({"sticker": "oshi", **body})
                self.assertEqual((response.status_code, response.data["field"]), (400, field))
                self.posted.refresh_from_db()
                self.assertEqual(self.posted.plan_sticker, "advice")

    def test_words_and_level_save_together(self):
        """Leaving the Library may drop the title; joining it brings one."""
        response = self.patch({"caption": "", "visibility": "link"})
        self.assertEqual((response.data["untitled"], response.data["visibility"]), (True, "link"))
        self.assertEqual(self.patch({"visibility": "public"}).status_code, 400)
        response = self.patch({"caption": "Back", "visibility": "public"})
        self.assertEqual((response.data["caption"], response.data["visibility"]), ("Back", "public"))

    def test_a_blocked_account_and_a_team_post_are_refused(self):
        team_author = self.person()
        team = self.post(team_author)
        response = self.patch({"caption": "x"}, user=team_author, url=f"/gallery/posts/{team.public_id}")
        self.assertEqual(response.status_code, 400)
        type(self.author).objects.filter(pk=self.author.pk).update(publishing_blocked=True)
        self.author.refresh_from_db()
        self.assertEqual(self.patch({"caption": "x"}).status_code, 403)

    def test_the_word_count_and_the_moderation_card_follow(self):
        with mock.patch.object(moderation_cards, "refresh") as refresh:
            self.patch({"strategy": "save every carat for the summer support then stop"})
        refresh.assert_called_once()
        longer = GalleryPost.objects.get(pk=self.posted.pk).written_words
        self.patch({"strategy": "short"})
        self.assertGreater(longer, GalleryPost.objects.get(pk=self.posted.pk).written_words)
