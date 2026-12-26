"""
A content creator's channel link: what is accepted, that only an address built
here is ever stored, where it shows, and that it goes when the switch goes.
"""

import json

from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission
from django.contrib.messages.storage.cookie import CookieStorage
from django.db import IntegrityError, connection, transaction
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from calculatorapi import channel_links, gallery, public_identity
from calculatorapi.models import (
    AdminChange, BlockedTerm, CustomUser, GalleryComment, GalleryPost, GalleryPostKind,
)
from calculatorapi.site_admin import engine
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import auth_client, make_champions_meeting, make_user
from calculatorapi.views.account import CREATORS_ONLY, AccountPreferencesSerializer

CHANNEL_ID = "UC" + "aB3_-xYz0123456789Qwer"
YOUTUBE = "https://www.youtube.com/@SomeName"
TWITCH = "https://www.twitch.tv/somename"


class CleanTests(SimpleTestCase):
    """channel_links.clean, a row of the plan's table at a time and past it."""

    ACCEPTED = {
        "youtube.com/@SomeName": YOUTUBE,
        "https://m.youtube.com/@SomeName/videos?si=abc": YOUTUBE,
        "http://www.youtube.com/@SomeName/": YOUTUBE,
        "  HTTPS://YouTube.com/@SomeName#about  ": YOUTUBE,
        "youtube.com/%40SomeName": YOUTUBE,
        # Whatever follows the name is dropped, an address included.
        "youtube.com/@SomeName?next=https://evil.example": YOUTUBE,
        "youtube.com/@SomeName/https://evil.example": YOUTUBE,
        "youtube.com/@some.na-me_1\u00b7x": "https://www.youtube.com/@some.na-me_1\u00b7x",
        f"https://www.youtube.com/channel/{CHANNEL_ID}": f"https://www.youtube.com/channel/{CHANNEL_ID}",
        f"youtube.com/channel/{CHANNEL_ID}/about": f"https://www.youtube.com/channel/{CHANNEL_ID}",
        "twitch.tv/SomeName/about": TWITCH,
        "https://m.twitch.tv/somename?sr=a": TWITCH,
        "https://www.twitch.tv/some_name1": "https://www.twitch.tv/some_name1",
        # A name in another script, typed and as a browser's address bar copies it.
        "youtube.com/@ウマ娘チャンネル": "https://www.youtube.com/@ウマ娘チャンネル",
        "https://www.youtube.com/@%E3%82%A6%E3%83%9E": "https://www.youtube.com/@ウマ",
        # Two ways of typing one name are stored one way.
        "youtube.com/@Cafe\u0301": "https://www.youtube.com/@Caf\u00e9",
        "": "",
        "   ": "",
    }

    REFUSED = (
        # another site, plain or in disguise
        "https://youtube.com.evil.example/@SomeName",
        "https://youtube.com@evil.example/@SomeName",
        "https://evil.example/youtube.com/@SomeName",
        "https://evil.example/?u=https://www.youtube.com/@SomeName",
        "https://notyoutube.com/@SomeName",
        "https://evil.youtube.com/@SomeName",
        "https://youtube.com./@SomeName",
        "https://user:pass@youtube.com/@SomeName",
        "https://youtube.com:8080/@SomeName",
        "https://youtube.com:@evil.example/@SomeName",
        "https://www.y\u043eutube.com/@SomeName",
        "https://youtube.com\\@evil.example/@SomeName",
        "https://youtube.com\\.evil.example/@SomeName",
        "https://evil.example\\youtube.com/@SomeName",
        "//youtube.com/@SomeName",
        "https:///youtube.com/@SomeName",
        "https:youtube.com/@SomeName",
        "linktr.ee/somename",
        "https://discord.gg/abc",
        # another scheme
        "javascript:alert(1)",
        "javascript://youtube.com/@SomeName",
        "javascript://youtube.com/%0aalert(1)",
        "data:text/html,youtube.com/@SomeName",
        "ftp://youtube.com/@SomeName",
        # the right site and not a channel
        "youtube.com",
        "https://www.youtube.com/",
        "https://www.youtube.com/redirect?q=https://evil.example",
        "https://www.youtube.com//evil.example/@SomeName",
        "https://youtu.be/abc",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/clip/abc",
        "https://www.youtube.com/playlist?list=PLabc",
        "https://www.youtube.com/shorts/abc",
        "youtube.com/c/Name",
        "youtube.com/user/Name",
        "youtube.com/SomeName",
        "youtube.com/@",
        "youtube.com/@...",
        "youtube.com/@" + "a" * 31,
        "youtube.com/channel/UCshort",
        f"youtube.com/channel/{CHANNEL_ID}x",
        f"youtube.com/channel/{CHANNEL_ID[:-1]}%41",
        "twitch.tv",
        "twitch.tv/",
        "twitch.tv/directory",
        "twitch.tv/Directory/game/x",
        "twitch.tv/videos/123",
        "twitch.tv/somename/clip/Abc",
        "twitch.tv/somename/v/123",
        "https://clips.twitch.tv/Abc",
        "twitch.tv/some-name",
        "twitch.tv/some%20name",
        "twitch.tv/" + "a" * 26,
        "twitch.tv/ｓｏｍｅ",
        # a name that hides something
        "youtube.com/@Some%2FName",
        "youtube.com/@Some%5CName",
        "youtube.com/@Some%252FName",
        "youtube.com/@Some%40evil.example",
        "youtube.com/@Some%0AName",
        "youtube.com/@Some%00Name",
        "youtube.com/@Some%20Name",
        "youtube.com/@Some%FFName",
        "youtube.com/@Some%Name",
        "youtube.com/@Some<b>Name",
        "youtube.com/@Some\"Name",
        "youtube.com/@Some'Name",
        "youtube.com/@Some\u200bName",
        "youtube.com/@Some\u202eName",
        "youtube.com/@Some%E2%80%AEName",
        "youtube.com/@Some\u3164Name",
        "youtube.com/@Some\ufe0fName",
        "youtube.com/@\u0301",
        "youtube.com/@Some\U0001f600Name",
        "youtube.com/@Some Name",
        "youtube.com/@SomeName https://evil.example",
        "youtube.com/@SomeName\nhttps://evil.example",
        "you\ttube.com/@SomeName",
        "youtube.com/@SomeName?" + "a" * 2000,
    )

    def test_accepted(self):
        for pasted, stored in self.ACCEPTED.items():
            with self.subTest(pasted):
                self.assertEqual(channel_links.clean(pasted), stored)

    def test_refused(self):
        for pasted in self.REFUSED:
            with self.subTest(pasted), self.assertRaisesMessage(
                    channel_links.NotAChannel, channel_links.NOT_A_CHANNEL):
                channel_links.clean(pasted)

    def test_what_comes_out_is_one_of_three_shapes_and_stays_as_it_is(self):
        column = CustomUser._meta.get_field("channel_url").max_length
        for stored in filter(None, self.ACCEPTED.values()):
            with self.subTest(stored):
                self.assertRegex(
                    stored,
                    r"\Ahttps://www\.(youtube\.com/(@[\w.·-]{1,30}|channel/UC[A-Za-z0-9_-]{22})"
                    r"|twitch\.tv/[a-z0-9_]{1,25})\Z")
                self.assertEqual(channel_links.clean(stored), stored)
                self.assertLessEqual(len(stored), column)

    def test_describe(self):
        for url, platform, label in (
            (YOUTUBE, "youtube", "@SomeName"),
            (f"https://www.youtube.com/channel/{CHANNEL_ID}", "youtube", ""),
            (TWITCH, "twitch", "somename"),
        ):
            with self.subTest(url):
                self.assertEqual(channel_links.describe(url), {"platform": platform, "label": label, "url": url})

    def test_describe_shows_nothing_for_an_address_this_module_did_not_build(self):
        """Only a hand-changed database row could hold one."""
        for url in (
            "", None, "javascript:alert(1)", "https://evil.example/@SomeName",
            "youtube.com/@SomeName", "https://www.youtube.com/@SomeName/videos", "https://www.twitch.tv/SomeName",
        ):
            with self.subTest(url):
                self.assertIsNone(channel_links.describe(url))


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class ChannelFixture(CalculatorTestCase):

    def setUp(self):
        self.creator = make_user("user_creator1")
        self.creator.display_name = "Moonlit Trainer"
        self.creator.content_creator = True
        self.creator.save()
        self.client_, _ = auth_client(self.creator)

    def give(self, url=YOUTUBE):
        CustomUser.objects.filter(pk=self.creator.pk).update(channel_url=url, content_creator=True)
        self.creator.refresh_from_db()

    def stored(self):
        """(switch, link) as the database holds them."""
        return CustomUser.objects.values_list("content_creator", "channel_url").get(pk=self.creator.pk)

    def patch(self, value, client=None):
        return (client or self.client_).patch("/account", {"channel_url": value}, format="json")


class AccountTests(ChannelFixture):

    def test_a_pasted_link_is_stored_rebuilt_and_read_back(self):
        response = self.patch("m.youtube.com/@SomeName/videos?si=tracking")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["channel"], {"platform": "youtube", "label": "@SomeName", "url": YOUTUBE})
        self.assertEqual(self.stored(), (True, YOUTUBE))
        self.assertEqual(self.client_.get("/account").data["channel"], response.data["channel"])
        # The one key, never the column's own.
        self.assertNotIn("channel_url", response.data)
        self.assertNotIn(b"tracking", response.content)

    def test_a_long_encoded_paste_is_judged_by_what_it_becomes(self):
        # Ten characters, ninety once a browser has encoded them.
        response = self.patch("https://www.youtube.com/@" + "%E3%82%A6" * 10)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.stored()[1], "https://www.youtube.com/@" + "ウ" * 10)

    def test_blank_removes_it(self):
        self.give()
        response = self.patch("")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["channel"])
        self.assertEqual(self.stored(), (True, ""))

    def test_a_refusal_says_what_to_paste_and_changes_nothing(self):
        self.give()
        for pasted in ("https://evil.example/@SomeName", "javascript:alert(1)", "youtube.com/@Some\x00Name"):
            with self.subTest(pasted):
                response = self.patch(pasted)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(self.stored(), (True, YOUTUBE))
        self.assertEqual(
            self.patch("https://evil.example/@SomeName").json(), {"channel_url": [channel_links.NOT_A_CHANNEL]})

    def test_only_text_is_read(self):
        for value in (None, {"url": YOUTUBE}, [YOUTUBE], True):
            with self.subTest(value):
                self.assertEqual(self.patch(value).status_code, 400)
        self.assertEqual(self.stored(), (True, ""))

    def test_a_blocked_word_in_the_name_is_refused(self):
        BlockedTerm.objects.create(term="badword", match="anywhere")
        self.assertEqual(self.patch("twitch.tv/xbadwordx").status_code, 400)
        self.assertEqual(self.patch("youtube.com/@BadWord").status_code, 400)
        self.assertEqual(self.stored(), (True, ""))

    def test_a_channel_id_is_not_read_for_words(self):
        BlockedTerm.objects.create(term="qwer", match="anywhere")
        self.assertEqual(self.patch(f"youtube.com/channel/{CHANNEL_ID}").status_code, 200)

    def test_someone_else_can_only_send_a_blank(self):
        user = make_user("user_player1")
        client, _ = auth_client(user)
        response = self.patch("youtube.com/@SomeName", client)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"channel_url": [CREATORS_ONLY]})
        self.assertEqual(self.patch("", client).status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.channel_url, "")
        self.assertIsNone(client.get("/account").data["channel"])

    def test_the_switch_cannot_be_sent_along_with_the_link(self):
        user = make_user("user_player2")
        client, _ = auth_client(user)
        response = client.patch(
            "/account", {"content_creator": True, "channel_url": "youtube.com/@SomeName"}, format="json")
        self.assertEqual(response.status_code, 400)
        user.refresh_from_db()
        self.assertEqual((user.content_creator, user.channel_url), (False, ""))

    def test_the_stats_save_cannot_reach_it(self):
        self.client_.patch(
            "/calculator-data",
            {"user_stats_data": {"current_carat": 5, "channel_url": "https://evil.example"}}, format="json")
        self.assertEqual(self.stored(), (True, ""))

    def test_a_removal_while_a_link_is_being_saved_wins(self):
        """The request loaded a creator; staff took the switch off before its
        save. The constraint refuses the link, and the answer is about the
        link, not the display name."""
        real = AccountPreferencesSerializer.update

        def update(serializer, instance, values):
            CustomUser.objects.filter(pk=self.creator.pk).update(content_creator=False, channel_url="")
            return real(serializer, instance, values)

        AccountPreferencesSerializer.update = update
        self.addCleanup(setattr, AccountPreferencesSerializer, "update", real)
        response = self.patch("youtube.com/@SomeName")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"channel_url": [CREATORS_ONLY]})
        self.assertEqual(self.stored(), (False, ""))


class GoesWithTheSwitchTests(ChannelFixture):
    """However the switch is taken off, and Django's admin and Admin mode take
    it off in different ways."""

    def setUp(self):
        super().setUp()
        self.give()
        self.root = CustomUser.objects.create_superuser(username="root", password="x")
        self.client.force_login(self.root)
        self.change_url = reverse("admin:calculatorapi_customuser_change", args=[self.creator.pk])

    def post_form(self, **changes):
        """The change form as a browser sends it, with `changes` laid over it.
        None leaves a box unticked."""
        context = self.client.get(self.change_url).context
        data = {}
        forms_ = [context["adminform"].form]
        for inline in context["inline_admin_formsets"]:
            forms_ += [inline.formset.management_form, *inline.formset.initial_forms]
        for form in forms_:
            for bound in form:
                value = bound.value()
                if value is None or value is False:
                    continue
                if hasattr(value, "year"):
                    data[f"{bound.html_name}_0"] = value.strftime("%Y-%m-%d")
                    data[f"{bound.html_name}_1"] = value.strftime("%H:%M:%S")
                else:
                    data[bound.html_name] = value
        data.update(changes)
        return self.client.post(self.change_url, {key: value for key, value in data.items() if value is not None})

    def test_the_constraint_refuses_a_link_without_the_switch(self):
        for values in ({"content_creator": False}, {"content_creator": False, "channel_url": TWITCH}):
            with self.subTest(values), self.assertRaises(IntegrityError), transaction.atomic():
                CustomUser.objects.filter(pk=self.creator.pk).update(**values)

    def test_a_plain_save(self):
        self.creator.content_creator = False
        self.creator.save()
        self.assertEqual(self.stored(), (False, ""))

    def test_a_save_of_the_switch_alone_from_a_copy_older_than_the_link(self):
        CustomUser.objects.filter(pk=self.creator.pk).update(channel_url="")
        stale = CustomUser.objects.get(pk=self.creator.pk)
        self.give()
        stale.content_creator = False
        stale.save(update_fields=["content_creator"])
        self.assertEqual(self.stored(), (False, ""))

    def test_the_list_action(self):
        self.client.post(
            reverse("admin:calculatorapi_customuser_changelist"),
            {"action": "remove_content_creator", "_selected_action": [self.creator.pk]})
        self.assertEqual(self.stored(), (False, ""))

    def test_the_admin_form(self):
        self.assertEqual(self.post_form(content_creator=None).status_code, 302)
        self.assertEqual(self.stored(), (False, ""))

    def test_the_admin_form_leaves_it_alone_otherwise(self):
        self.assertEqual(self.post_form(display_name="Renamed").status_code, 302)
        self.assertEqual(self.stored(), (True, YOUTUBE))

    def test_admin_mode_sending_only_the_switch(self):
        """Admin mode puts back every field its editor did not send, after the
        form's own clean() has blanked the link. Its People pages are not open
        yet, so this calls the engine they will use."""
        request = RequestFactory().patch("/")
        request.user = self.root
        request.session = self.client.session
        request._messages = CookieStorage(request)  # pylint: disable=protected-access
        version = engine.read(request, CustomUser, self.creator)["version"]
        engine.save(request, CustomUser, self.creator, {"version": version, "fields": {"content_creator": False}})
        self.assertEqual(self.stored(), (False, ""))

    def test_giving_the_switch_back_does_not_bring_the_link_back(self):
        self.creator.content_creator = False
        self.creator.save(update_fields=["content_creator"])
        self.creator.content_creator = True
        self.creator.save(update_fields=["content_creator"])
        self.assertEqual(self.stored(), (True, ""))

    def test_staff_can_blank_or_correct_it(self):
        self.assertEqual(self.post_form(channel_url="m.twitch.tv/SomeName?x=1").status_code, 302)
        self.assertEqual(self.stored(), (True, TWITCH))
        self.assertEqual(self.post_form(channel_url="").status_code, 302)
        self.assertEqual(self.stored(), (True, ""))

    def test_the_admin_form_holds_staff_to_the_same_rule(self):
        response = self.post_form(channel_url="https://evil.example/@SomeName")
        self.assertContains(response, channel_links.NOT_A_CHANNEL)
        response = self.post_form(content_creator=None, channel_url=TWITCH)
        self.assertContains(response, "Turn on content creator first.")
        self.assertEqual(self.stored(), (True, YOUTUBE))

    def test_the_list_shows_staff_the_link_as_text(self):
        response = self.client.get(reverse("admin:calculatorapi_customuser_changelist"))
        self.assertContains(response, YOUTUBE)

    def test_an_account_that_may_only_view_users_opens_the_page_and_changes_nothing(self):
        viewer = make_user("viewer", is_staff=True)
        viewer.user_permissions.add(Permission.objects.get(codename="view_customuser"))
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(self.change_url).status_code, 200)
        self.assertEqual(self.client.post(self.change_url, {"channel_url": ""}).status_code, 403)
        self.assertEqual(self.stored(), (True, YOUTUBE))

    def test_no_history_keeps_a_copy_of_the_link(self):
        """A removed link has to be gone, not kept in the change trail."""
        self.post_form(channel_url="twitch.tv/othername")
        self.post_form(content_creator=None)
        self.assertTrue(AdminChange.objects.exists())
        kept = json.dumps([
            list(AdminChange.objects.values()), list(LogEntry.objects.values()),
        ], default=str)
        self.assertNotIn("SomeName", kept)
        self.assertNotIn("othername", kept)


class WhereItShowsTests(ChannelFixture):

    def setUp(self):
        super().setUp()
        self.give()
        self.event = make_champions_meeting(name="Capricorn Cup", cm_number=21)
        self.post = GalleryPost.objects.create(
            author=self.creator, kind=GalleryPostKind.PVP_TEAM, champions_meeting=self.event, caption="Pace core")
        self.comment = GalleryComment.objects.create(post=self.post, author=self.creator, body="Mine")
        self.guest = APIClient()

    def test_on_the_card_from_a_post_and_from_a_comment(self):
        expected = {"platform": "youtube", "label": "@SomeName", "url": YOUTUBE}
        for path in (f"/profile-cards/post/{self.post.public_id}", f"/profile-cards/comment/{self.comment.pk}"):
            with self.subTest(path):
                self.assertEqual(self.guest.get(path).json()["channel"], expected)

    def test_a_card_without_one_says_null(self):
        self.give("")
        self.assertIsNone(self.guest.get(f"/profile-cards/post/{self.post.public_id}").json()["channel"])

    def test_the_switch_is_asked_again_before_it_shows(self):
        # Not saved: the constraint would refuse the pair.
        self.creator.content_creator = False
        self.assertIsNone(public_identity.channel_for(self.creator))

    def test_a_blocked_persons_card_is_gone_with_it(self):
        CustomUser.objects.filter(pk=self.creator.pk).update(publishing_blocked=True)
        response = self.guest.get(f"/profile-cards/post/{self.post.public_id}")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(b"SomeName", response.content)

    def test_nowhere_else(self):
        """Every answer that draws this person's name for somebody else."""
        person = make_user("user_reader1")
        CustomUser.objects.filter(pk=person.pk).update(display_name="Reader")
        person.refresh_from_db()
        reader, _ = auth_client(person)
        # The creator answers the reader, so the reader's bell names them.
        question = gallery.add_comment(person, self.post, "Why Pace?")
        gallery.add_comment(self.creator, self.post, "The course", question.pk)
        self.assertIn(b"Moonlit Trainer", reader.get("/notifications").content)
        for path in (
            f"/pvp-gallery/cm/{self.event.pk}",
            f"/gallery/posts/{self.post.public_id}",
            f"/gallery/posts/{self.post.public_id}/comments",
            f"/pvp-guide-gallery/cm/{self.event.pk}",
            f"/post/{self.post.public_id}",
            "/notifications",
            "/supporters",
        ):
            for client in (self.guest, reader):
                with self.subTest(path, guest=client is self.guest):
                    response = client.get(path)
                    if path == "/notifications" and client is self.guest:
                        self.assertEqual(response.status_code, 401)
                        continue
                    self.assertEqual(response.status_code, 200)
                    self.assertNotIn("SomeName", response.content.decode())
        self.assertNotIn("channel", public_identity.poster_block(self.creator))


class SchemaTests(ChannelFixture):

    def test_the_column_defaults_in_the_database(self):
        """Old code, still running while a deploy migrates, names neither column."""
        table = connection.introspection.get_table_description
        with connection.cursor() as cursor:
            columns = {column.name: column for column in table(cursor, CustomUser._meta.db_table)}
        self.assertFalse(columns["channel_url"].null_ok)
        self.assertIsNotNone(columns["channel_url"].default)
