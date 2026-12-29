"""The bell's comment notifications (notes/comment-notifications-plan.md,
Design 1, 2, 4, 5, 6 and 8): who is told, what the list shows, the switches,
and that erasing an account takes its rows."""
from unittest import mock

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from calculatorapi import gallery, gallery_access, notifications
from calculatorapi.models import (
    GalleryComment,
    GalleryPost,
    GalleryPostKind,
    Notification,
    NotificationReason,
    PvpGuide,
)
from calculatorapi.tests.base import PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import auth_client
from calculatorapi.tests.test_gallery import GalleryFixture
from calculatorapi.tests.test_gallery_plan_posts import make_plan_post


def told(comment):
    """{username: reason} of the rows a comment wrote."""
    return {
        row.recipient.username: row.reason
        for row in Notification.objects.filter(comment=comment).select_related("recipient")
    }


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class WhoIsToldTests(GalleryFixture):

    def setUp(self):
        super().setUp()
        self.author = self.person()
        self.post_row = self.post(self.author)
        self.alice = self.person()
        self.bob = self.person()

    def test_a_comment_tells_the_post_author(self):
        comment = gallery.add_comment(self.alice, self.post_row, "Nice team")
        self.assertEqual(told(comment), {self.author.username: NotificationReason.POST})

    def test_a_reply_tells_the_top_comment_and_the_post_author(self):
        top = gallery.add_comment(self.alice, self.post_row, "Why Pace?")
        reply = gallery.add_comment(self.bob, self.post_row, "Agreed", top.pk)
        self.assertEqual(told(reply), {
            self.author.username: NotificationReason.POST,
            self.alice.username: NotificationReason.REPLY,
        })

    def test_a_reply_to_a_reply_tells_the_one_answered(self):
        top = gallery.add_comment(self.alice, self.post_row, "Why Pace?")
        middle = gallery.add_comment(self.bob, self.post_row, "Because the course", top.pk)
        carol = self.person()
        answer = gallery.add_comment(carol, self.post_row, "Bob, which course?", middle.pk)
        # Stored under the top comment, yet Bob, the one answered, hears too.
        self.assertEqual(answer.parent_id, top.pk)
        self.assertEqual(told(answer), {
            self.author.username: NotificationReason.POST,
            self.alice.username: NotificationReason.REPLY,
            self.bob.username: NotificationReason.REPLY,
        })

    def test_the_post_author_answered_gets_one_reply_row(self):
        top = gallery.add_comment(self.author, self.post_row, "Ask me anything")
        reply = gallery.add_comment(self.alice, self.post_row, "Why Pace?", top.pk)
        self.assertEqual(told(reply), {self.author.username: NotificationReason.REPLY})

    def test_nobody_hears_about_their_own_words(self):
        own = gallery.add_comment(self.author, self.post_row, "Edit: swapped a card")
        self.assertEqual(told(own), {})
        top = gallery.add_comment(self.alice, self.post_row, "Why Pace?")
        self_reply = gallery.add_comment(self.alice, self.post_row, "Never mind", top.pk)
        self.assertEqual(told(self_reply), {self.author.username: NotificationReason.POST})

    def test_an_edit_or_a_vote_tells_nobody(self):
        comment = gallery.add_comment(self.alice, self.post_row, "Nice team")
        before = Notification.objects.count()
        gallery.edit_comment(comment, "Nice team!")
        gallery.vote_comment(self.bob, comment)
        gallery.vote(self.bob, self.post_row)
        self.assertEqual(Notification.objects.count(), before)

    def test_a_reply_on_an_official_guide_tells_the_one_answered(self):
        guide = PvpGuide.objects.create(champions_meeting=self.cm, visibility="public")
        top = gallery.add_comment(self.alice, None, "Why Pace first?", guide=guide, section="pace")
        self.assertEqual(told(top), {})
        reply = gallery.add_comment(self.bob, None, "The course", top.pk, guide=guide, section="pace")
        self.assertEqual(told(reply), {self.alice.username: NotificationReason.REPLY})

    def test_a_comment_on_an_official_guide_tells_every_guide_editor(self):
        # The team, board 2026-12-04: a ping for every comment on a guide.
        editor = self.person()
        other_editor = self.person()
        retired = self.person()
        type(editor).objects.filter(pk__in=[editor.pk, other_editor.pk, retired.pk]).update(is_staff=True)
        type(editor).objects.filter(pk=retired.pk).update(is_active=False)
        guide = PvpGuide.objects.create(champions_meeting=self.cm, visibility="public")
        top = gallery.add_comment(self.alice, None, "Why Pace first?", guide=guide, section="pace")
        self.assertEqual(
            told(top),
            {editor.username: NotificationReason.GUIDE, other_editor.username: NotificationReason.GUIDE},
        )
        # An editor answered gets one "replied to you"; the one answering hears nothing.
        reply = gallery.add_comment(other_editor, None, "The course", top.pk, guide=guide, section="pace")
        self.assertEqual(
            told(reply), {self.alice.username: NotificationReason.REPLY, editor.username: NotificationReason.GUIDE}
        )
        answer = gallery.add_comment(self.bob, None, "Agreed", reply.pk, guide=guide, section="pace")
        self.assertEqual(told(answer)[other_editor.username], NotificationReason.REPLY)
        # A post's comment is not a guide's: editors hear nothing about it.
        on_post = gallery.add_comment(self.alice, self.post_row, "Nice team")
        self.assertEqual(told(on_post), {self.author.username: NotificationReason.POST})

    def test_an_editor_with_comments_off_hears_nothing_from_a_guide(self):
        editor = self.person()
        type(editor).objects.filter(pk=editor.pk).update(is_staff=True, notifications_off=[notifications.COMMENTS])
        guide = PvpGuide.objects.create(champions_meeting=self.cm, visibility="public")
        self.assertEqual(told(gallery.add_comment(self.alice, None, "Hi", guide=guide)), {})

    def test_the_comments_switch_off_writes_nothing(self):
        self.author.notifications_off = [notifications.COMMENTS]
        self.author.save()
        comment = gallery.add_comment(self.alice, self.post_row, "Nice team")
        self.assertEqual(told(comment), {})

    def test_each_person_keeps_their_newest(self):
        with mock.patch.object(notifications, "KEEP_PER_PERSON", 3):
            for n in range(5):
                gallery.add_comment(self.person(), self.post_row, f"Comment {n}")
        kept = Notification.objects.filter(recipient=self.author).order_by("created_at", "id")
        self.assertEqual([row.comment.body for row in kept], ["Comment 2", "Comment 3", "Comment 4"])


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class BellRouteTests(GalleryFixture):

    def setUp(self):
        super().setUp()
        self.author = self.person()
        self.post_row = self.post(self.author)
        self.alice = self.person(display_name="Alice")
        self.client_, _ = auth_client(self.author)

    def items(self):
        """The comment items only: the fixture's CM and banners are site news
        too (test_site_news covers those)."""
        items = self.client_.get("/notifications").json()["items"]
        return [item for item in items if item["kind"] == "comments"]

    def test_signed_out_gets_401(self):
        for method, url in (("get", "/notifications"), ("get", "/notifications/count"),
                            ("post", "/notifications/read")):
            with self.subTest(url=url):
                self.assertEqual(getattr(APIClient(), method)(url).status_code, 401)

    def test_the_list_reads_the_comment_and_its_post(self):
        comment = gallery.add_comment(self.alice, self.post_row, "x" * 200)
        body = self.client_.get("/notifications").json()
        self.assertEqual(body["unread"], 1)
        [item] = self.items()
        self.assertEqual(item["reason"], "post")
        self.assertFalse(item["read"])
        self.assertEqual(item["who"]["display_name"], "Alice")
        self.assertEqual(item["snippet"], "x" * 140 + "…")
        self.assertEqual(item["where"], {"kind": "team", "own": True, "event": str(self.cm), "section": ""})
        self.assertEqual(item["link"], f"{gallery.app_path(self.post_row)}&comment={comment.pk}")
        self.assertIn(f"post={self.post_row.public_id}", item["link"])

    def test_every_kind_of_post_links_to_the_comment_itself(self):
        # A row opens its thread at the comment it is about: a reply names the
        # reply, never the comment it answers.
        guide_post = GalleryPost.objects.create(
            public_id=gallery.generate_unique_post_id(), kind=GalleryPostKind.PVP_GUIDE, author=self.author,
            champions_meeting=self.cm, caption="My guide",
        )
        plan_post = make_plan_post(self.author)
        # Not the plan's own page: a tab opened before those pages existed reads this list too.
        self.assertEqual(gallery.app_path_for_any_build(plan_post), f"/app/plans?post={plan_post.public_id}")
        for post in (self.post_row, plan_post, guide_post):
            with self.subTest(kind=post.kind):
                top = gallery.add_comment(self.alice, post, f"Top {post.kind}")
                reply = gallery.add_comment(self.person(), post, "Reply", top.pk)
                links = {item["snippet"]: item["link"] for item in self.items()}
                path = gallery.app_path_for_any_build(post)
                self.assertEqual(links[top.body], f"{path}&comment={top.pk}")
                self.assertEqual(links["Reply"], f"{path}&comment={reply.pk}")
                Notification.objects.all().delete()

    def test_the_account_carries_the_count_and_the_switches(self):
        gallery.add_comment(self.alice, self.post_row, "Nice team")
        account = self.client_.get("/account").json()
        self.assertEqual(account["unread_notifications"], 1)
        self.assertEqual(account["notifications_off"], [])
        self.assertEqual(self.client_.get("/notifications/count").json(), {"unread": 1})

    def test_opening_the_bell_marks_everything_read(self):
        gallery.add_comment(self.alice, self.post_row, "One")
        gallery.add_comment(self.person(), self.post_row, "Two")
        self.assertEqual(self.client_.post("/notifications/read").json(), {"unread": 0})
        self.assertEqual(self.client_.get("/notifications/count").json(), {"unread": 0})
        self.assertTrue(all(item["read"] for item in self.items()))
        self.author.refresh_from_db()
        self.assertIsNotNone(self.author.notifications_seen_at)

    def test_a_hidden_deleted_or_blocked_comment_drops_out(self):
        hidden = gallery.add_comment(self.alice, self.post_row, "Hidden")
        GalleryComment.objects.filter(pk=hidden.pk).update(is_hidden=True, hidden_reason="moderator")
        blocked_person = self.person()
        gallery.add_comment(blocked_person, self.post_row, "Blocked")
        blocked_person.publishing_blocked = True
        blocked_person.save()
        gone = gallery.add_comment(self.person(), self.post_row, "Gone")
        gallery.delete_comment(gone)
        kept = gallery.add_comment(self.person(), self.post_row, "Kept")
        self.assertEqual([item["snippet"] for item in self.items()], [kept.body])

    def test_a_placeholder_comment_drops_out(self):
        top = gallery.add_comment(self.alice, self.post_row, "Top")
        gallery.add_comment(self.person(), self.post_row, "Reply", top.pk)
        gallery.delete_comment(top)  # has a reply, so it stays as "[deleted]"
        self.assertEqual([item["snippet"] for item in self.items()], ["Reply"])

    def test_a_hidden_post_takes_its_rows_off_the_list(self):
        gallery.add_comment(self.alice, self.post_row, "Nice team")
        self.post_row.is_hidden = True
        self.post_row.hidden_reason = "moderator"
        self.post_row.save()
        self.assertEqual(self.items(), [])

    def test_a_lapsed_reader_loses_a_row_on_someone_elses_plan_post(self):
        plan_author = self.person()
        plan_post = make_plan_post(plan_author)
        top = gallery.add_comment(self.author, plan_post, "Where's Kitasan?")
        gallery.add_comment(plan_author, plan_post, "Next month", top.pk)
        # The post author always reaches their own post.
        own_client, _ = auth_client(plan_author)
        own = own_client.get("/notifications").json()["items"]
        self.assertEqual(len([item for item in own if item["kind"] == "comments"]), 1)
        # A plan post closed to the reader (the Library is open to everyone
        # since 2026-11-30, so the gate is closed by hand here) drops out.
        with mock.patch.dict(gallery_access._GATES, {GalleryPostKind.PLAN: lambda user: False}):  # pylint: disable=protected-access
            self.assertEqual(self.items(), [])
        [item] = self.items()
        self.assertEqual(item["where"]["kind"], "plan")
        self.assertFalse(item["where"]["own"])

    def test_an_official_guide_row_links_to_its_section(self):
        guide = PvpGuide.objects.create(champions_meeting=self.cm, visibility="public")
        top = gallery.add_comment(self.author, None, "Why Pace first?", guide=guide, section="pace")
        answer = gallery.add_comment(self.alice, None, "The course", top.pk, guide=guide, section="pace")
        [item] = self.items()
        self.assertEqual(item["where"], {"kind": "official_guide", "own": False, "event": str(self.cm),
                                         "section": "pace"})
        # The guide's own path (what moderators' cards open) with the reply on it.
        self.assertEqual(item["link"], f"{top.link_path()}&comment={answer.pk}")
        # The whole guide's thread is the one with no style in its link.
        whole = gallery.add_comment(self.author, None, "Thanks for this", guide=guide)
        self_answer = gallery.add_comment(self.alice, None, "Any time", whole.pk, guide=guide)
        newest = self.items()[0]
        self.assertEqual(newest["link"], f"/app/pvp?event=cm-{self.cm.id}&comment={self_answer.pk}")
        # A guide made Private (a draft again) closes its rows.
        PvpGuide.objects.filter(pk=guide.pk).update(visibility="private")
        self.assertEqual(self.items(), [])

    def test_switching_comments_off_empties_the_list_and_the_count(self):
        gallery.add_comment(self.alice, self.post_row, "Nice team")
        response = self.client_.patch("/account", {"notifications_off": ["comments"]}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["notifications_off"], ["comments"])
        self.assertEqual(response.json()["unread_notifications"], 0)
        self.assertEqual(self.items(), [])

    def test_the_switches_take_known_kinds_only_in_a_fixed_order(self):
        response = self.client_.patch("/account", {"notifications_off": ["nope"]}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("notifications_off", response.json())
        response = self.client_.patch(
            "/account", {"notifications_off": ["changelog", "comments", "changelog"]}, format="json"
        )
        self.assertEqual(response.json()["notifications_off"], ["comments", "changelog"])
        # The newest kind, Henry's videos, is a switch like the rest, and last.
        response = self.client_.patch(
            "/account", {"notifications_off": ["new_video", "comments"]}, format="json"
        )
        self.assertEqual(response.json()["notifications_off"], ["comments", "new_video"])

    def test_the_list_is_a_fixed_number_of_queries(self):
        def queries():
            with CaptureQueriesContext(connection) as captured:
                self.assertEqual(self.client_.get("/notifications").status_code, 200)
            return len(captured)

        for _ in range(2):
            gallery.add_comment(self.person(), self.post_row, "Hello")
        queries()  # warm-up: the token lookup's first-time costs
        few = queries()
        for _ in range(6):
            gallery.add_comment(self.person(), self.post_row, "More")
        self.assertEqual(queries(), few)

    def test_erasing_an_account_takes_what_the_bell_told_them(self):
        gallery.add_comment(self.alice, self.post_row, "Nice team")
        gallery.erase_users([self.author])
        self.assertFalse(Notification.objects.filter(recipient=self.author).exists())
