"""The gallery routes: posting a PvP team, the feed, one post, votes, views,
copies, and the account preferences the gallery adds.

The rules behind them are tested in test_gallery.py; this module checks the
routes apply them and send exactly the fields they should.
"""

from django.conf import settings
from django.contrib.auth.models import Group
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from calculatorapi import comment_flair, gallery
from calculatorapi.models import (
    BlockedTerm,
    CustomUser,
    GalleryReport,
    GalleryHiddenReason,
    GalleryPost,
    GalleryVote,
    PvpTeamCard,
)
from calculatorapi.tests.base import PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import auth_client, make_league_of_heroes
from calculatorapi.tests.test_gallery import CLASSIC, JUNIOR, SENIOR, GalleryFixture
from calculatorapi.views.gallery import GalleryCopyThrottle, GalleryReadThrottle, GalleryVoteThrottle
from calculatorapi.views.pvp_gallery import GALLERY_LIMIT_MAX, GALLERY_PAGE_SIZE, GalleryPublishThrottle

ROW_KEYS = {
    "public_id", "kind", "caption", "published_at", "content_updated_at", "is_mine", "umas", "win", "win_rates",
    "stats", "my_vote", "my_save", "poster",
}
# `strategy` only in full: the feed's rows never carry the long text.
FULL_KEYS = ROW_KEYS | {"team", "event", "hidden", "strategy"}
POSTER_KEYS = {
    "display_name", "portrait", "portrait_layers", "portrait_layers_small", "tier_name", "gallery_style", "creator"}
# Keys that must never appear anywhere in a gallery payload.
FORBIDDEN = {"username", "user", "author", "author_id", "name", "notes", "is_focus",
             "weight", "points", "order", "email", "source_team", "voters"}


def all_keys(value):
    """Every dict key anywhere inside `value`."""
    if isinstance(value, dict):
        return set(value) | {key for item in value.values() for key in all_keys(item)}
    if isinstance(value, list):
        return {key for item in value for key in all_keys(item)}
    return set()


class RouteFixture(GalleryFixture):

    def client_for(self, user):
        client, _ = auth_client(user)
        return client

    def feed(self, client=None, event=None, **params):
        event = event or self.cm
        return (client or APIClient()).get(f"/pvp-gallery/cm/{event.id}", params)


class PublishRouteTests(RouteFixture):

    def publish(self, user, team, body=None):
        body = {"confirm_public_identity": True} if body is None else body
        return self.client_for(user).post(f"/pvp-teams/{team.id}/publish", body, format="json")

    def test_guests_cannot_post(self):
        user = self.person()
        response = APIClient().post(f"/pvp-teams/{self.team(user).id}/publish", {}, format="json")
        self.assertEqual(response.status_code, 401)

    def test_someone_elses_team_is_a_404(self):
        response = self.publish(self.person(), self.team(self.person()))
        self.assertEqual(response.status_code, 404)

    def test_create_then_replace(self):
        user = self.person(SENIOR)
        team = self.team(user)
        created = self.publish(
            user, team, {"confirm_public_identity": True, "caption": "Mine", "strategy": "Why"}
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(set(created.data), FULL_KEYS)
        self.assertEqual(created.data["caption"], "Mine")
        self.assertEqual(created.data["strategy"], "Why")
        self.assertTrue(created.data["is_mine"])
        self.assertEqual(created.data["event"], {"kind": "cm", "id": self.cm.id, "label": self.cm.name})
        again = self.publish(user, team)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.data["public_id"], created.data["public_id"])

    def test_refusals_are_one_sentence(self):
        user = self.person()
        team = self.team(user)
        for body in ({"confirm_public_identity": "true"}, {"confirm_public_identity": True, "caption": 5},
                     {"confirm_public_identity": True, "strategy": ["a list"]}):
            with self.subTest(body=body):
                response = self.publish(user, team, body)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(set(response.data), {"error"})

    def test_a_refused_text_names_its_box(self):
        user = self.person()
        team = self.team(user)
        for field in ("caption", "strategy"):
            with self.subTest(field=field):
                response = self.publish(user, team, {"confirm_public_identity": True, field: "www.spam.example"})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data["field"], field)
                self.assertEqual(set(response.data), {"error", "field"})

    def test_a_blocked_account_gets_403(self):
        user = self.person()
        user.publishing_blocked = True
        user.save()
        self.assertEqual(self.publish(user, self.team(user)).status_code, 403)

    def test_the_team_list_says_which_team_is_posted(self):
        user = self.person()
        posted = self.team(user)
        other = self.team(user)
        post = self.publish(user, posted).data
        teams = {team["id"]: team["post"] for team in self.client_for(user).get("/pvp-teams").data}
        self.assertEqual(teams, {posted.id: post["public_id"], other.id: None})


class FeedTests(RouteFixture):

    def test_rows_carry_exactly_the_public_fields(self):
        self.post(self.person(CLASSIC, display_name="Turf"), )
        response = self.feed()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.data), {
            "count", "sort", "limit", "has_more", "results", "umas", "cards", "styles", "supporters", "won",
        })
        row = response.data["results"][0]
        self.assertEqual(set(row), ROW_KEYS)
        self.assertEqual(row["kind"], "pvp_team")
        self.assertEqual(set(row["poster"]), POSTER_KEYS)
        self.assertEqual(row["poster"]["gallery_style"], "sr")
        self.assertEqual(set(row["stats"]), {"views", "score", "comments"})
        self.assertEqual(set(row["umas"][0]), {"uma", "style"})
        # No win is shown unless its player asked (test_gallery_wins.py).
        self.assertIsNone(row["win"])
        self.assertIsNone(row["win_rates"])
        self.assertFalse(all_keys(response.data) & FORBIDDEN)

    def test_a_debuffers_row_says_so(self):
        user = self.person()
        team = self.team(user)
        team.members.filter(position=1).update(is_debuffer=True)
        gallery.publish_team(user, team, confirm_public_identity=True)
        umas = self.feed().data["results"][0]["umas"]
        self.assertEqual([entry.get("is_debuffer", False) for entry in umas], [False, True, False])
        self.assertEqual(set(umas[1]), {"uma", "style", "is_debuffer"})

    def test_my_vote_is_null_for_a_guest(self):
        post = self.post(self.person())
        voter = self.person()
        GalleryVote.objects.create(post=post, user=voter)
        self.assertIsNone(self.feed().data["results"][0]["my_vote"])
        self.assertEqual(self.feed(self.client_for(voter)).data["results"][0]["my_vote"], "up")
        self.assertEqual(self.feed(self.client_for(self.person())).data["results"][0]["my_vote"], "none")

    def test_one_event_only_and_hidden_or_blocked_left_out(self):
        shown = self.post(self.person())
        self.post(self.person(), event={"league_of_heroes": make_league_of_heroes()})
        hidden = self.post(self.person())
        GalleryPost.objects.filter(pk=hidden.pk).update(
            is_hidden=True, hidden_reason=GalleryHiddenReason.REPORTS
        )
        blocked = self.person()
        self.post(blocked)
        blocked.publishing_blocked = True
        blocked.save()
        ids = [row["public_id"] for row in self.feed().data["results"]]
        self.assertEqual(ids, [shown.public_id])

    def test_sort_and_limit(self):
        authors = [self.person() for _ in range(GALLERY_PAGE_SIZE + 1)]
        for author in authors:
            self.post(author)
        first = self.feed(sort="new")
        self.assertEqual(first.data["count"], GALLERY_PAGE_SIZE + 1)
        self.assertEqual(first.data["limit"], GALLERY_PAGE_SIZE)
        self.assertTrue(first.data["has_more"])
        self.assertEqual(len(first.data["results"]), GALLERY_PAGE_SIZE)
        # "Load more" asks for a longer list from the top, so the rows it
        # already had come back first, in the same order.
        longer = self.feed(sort="new", limit=GALLERY_PAGE_SIZE * 2)
        self.assertFalse(longer.data["has_more"])
        self.assertEqual(len(longer.data["results"]), GALLERY_PAGE_SIZE + 1)
        self.assertEqual(
            [row["public_id"] for row in longer.data["results"][:GALLERY_PAGE_SIZE]],
            [row["public_id"] for row in first.data["results"]],
        )
        self.assertEqual(self.feed(sort="bogus").data["sort"], "hot")

    def test_limit_is_clamped(self):
        self.post(self.person())
        self.assertEqual(self.feed(limit=0).data["limit"], 1)
        self.assertEqual(self.feed(limit=10_000).data["limit"], GALLERY_LIMIT_MAX)
        self.assertEqual(self.feed(limit="lots").data["limit"], GALLERY_PAGE_SIZE)

    def test_uma_filter_and_tally(self):
        maruzensky, oguri, gold_ship, christmas = (uma.id for uma in self.umas)
        both = self.post(self.person())                                       # Maruzensky, Oguri, Gold Ship
        self.post(self.person(), umas=[self.umas[0], self.umas[2], self.umas[3]])  # Maruzensky, Gold Ship, Christmas

        everything = self.feed()
        self.assertEqual(everything.data["count"], 2)
        self.assertEqual(everything.data["umas"], [
            {"uma": maruzensky, "count": 2},
            {"uma": gold_ship, "count": 2},
            {"uma": oguri, "count": 1},
            {"uma": christmas, "count": 1},
        ])

        filtered = self.feed(uma=oguri)
        self.assertEqual([row["public_id"] for row in filtered.data["results"]], [both.public_id])
        self.assertEqual(filtered.data["count"], 1)
        # The tally is the whole event's, so the menu does not shrink to the
        # one uma already picked.
        self.assertEqual(filtered.data["umas"], everything.data["umas"])

        self.assertEqual(self.feed(uma=999_999).data["count"], 0)
        self.assertEqual(self.feed(uma="oguri").data["count"], 2)

    def test_the_tally_leaves_out_umas_gone_from_the_catalogue(self):
        self.post(self.person())
        gone = self.umas[2].id
        self.umas[2].delete()
        self.assertNotIn(gone, [entry["uma"] for entry in self.feed().data["umas"]])

    def test_an_unknown_event_is_a_404(self):
        self.assertEqual(APIClient().get("/pvp-gallery/cm/9999").status_code, 404)
        self.assertEqual(APIClient().get(f"/pvp-gallery/xx/{self.cm.id}").status_code, 404)


class PostRouteTests(RouteFixture):

    def setUp(self):
        super().setUp()
        self.author = self.person(JUNIOR)
        self.post_row = self.post(self.author)
        self.url = f"/gallery/posts/{self.post_row.public_id}"

    def hide(self):
        GalleryPost.objects.filter(pk=self.post_row.pk).update(
            is_hidden=True, hidden_reason=GalleryHiddenReason.REPORTS
        )

    def test_detail(self):
        response = APIClient().get(self.url)
        self.assertEqual(set(response.data), FULL_KEYS)
        self.assertEqual(set(response.data["stats"]), {"views", "score", "comments", "copies"})
        self.assertEqual(len(response.data["team"]), 3)
        self.assertFalse(all_keys(response.data) & FORBIDDEN)

    def test_a_hidden_post_is_a_404_except_to_its_author(self):
        self.hide()
        self.assertEqual(APIClient().get(self.url).status_code, 404)
        own = self.client_for(self.author).get(self.url)
        self.assertEqual(own.status_code, 200)
        self.assertTrue(own.data["hidden"])

    def test_only_the_author_takes_it_down(self):
        self.assertEqual(self.client_for(self.person()).delete(self.url).status_code, 404)
        self.assertEqual(APIClient().delete(self.url).status_code, 404)
        self.assertEqual(self.client_for(self.author).delete(self.url).status_code, 204)
        self.assertFalse(GalleryPost.objects.exists())

    def test_vote_and_take_it_back(self):
        voter = self.client_for(self.person())
        response = voter.put(f"{self.url}/vote")
        self.assertEqual(response.data, {"score": 1, "my_vote": "up"})
        self.assertEqual(voter.put(f"{self.url}/vote", {"value": "up"}, format="json").data["score"], 1)
        self.assertEqual(voter.delete(f"{self.url}/vote").data, {"score": 0, "my_vote": "none"})

    def test_a_downvote_switches_and_the_score_never_shows_below_zero(self):
        voter = self.client_for(self.person())
        voter.put(f"{self.url}/vote", {"value": "up"}, format="json")
        down = voter.put(f"{self.url}/vote", {"value": "down"}, format="json")
        self.assertEqual(down.data, {"score": 0, "my_vote": "down"})
        self.client_for(self.person()).put(f"{self.url}/vote", {"value": "down"}, format="json")
        self.assertEqual(self.client_for(self.person()).get(self.url).data["stats"]["score"], 0)

    def test_staff_see_the_split_and_nobody_else_does(self):
        for value in ("up", "down", "down"):
            self.client_for(self.person()).put(f"{self.url}/vote", {"value": value}, format="json")
        staff = self.person()
        staff.is_staff = True
        staff.save()
        self.assertEqual(self.client_for(staff).get(self.url).data["stats"]["split"], {"up": 1, "down": 2})
        self.assertNotIn("split", self.client_for(self.person()).get(self.url).data["stats"])
        self.assertNotIn("split", APIClient().get(self.url).data["stats"])

    def test_a_vote_is_up_or_down(self):
        response = self.client_for(self.person()).put(f"{self.url}/vote", {"value": "sideways"}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_vote_refusals(self):
        self.assertEqual(APIClient().put(f"{self.url}/vote").status_code, 401)
        own = self.client_for(self.author).put(f"{self.url}/vote")
        self.assertEqual(own.status_code, 403)
        self.hide()
        self.assertEqual(self.client_for(self.person()).put(f"{self.url}/vote").status_code, 404)

    def test_views_always_answer_204(self):
        client = APIClient(REMOTE_ADDR="203.0.113.7", HTTP_USER_AGENT="Mozilla/5.0")
        for _ in range(2):
            self.assertEqual(client.post(f"{self.url}/view").status_code, 204)
        self.assertEqual(client.post("/gallery/posts/nothere1/view").status_code, 204)
        self.post_row.refresh_from_db()
        self.assertEqual(self.post_row.view_count, 1)

    def test_copy_hands_out_the_team_and_counts(self):
        response = APIClient().post(f"{self.url}/copy")
        self.assertEqual(set(response.data), {"kind", "event", "members"})
        self.assertEqual(response.data["kind"], "cm")
        self.assertEqual(len(response.data["members"]), 3)
        self.assertFalse(all_keys(response.data) & FORBIDDEN)
        self.post_row.refresh_from_db()
        self.assertEqual(self.post_row.copy_count, 1)

    def test_my_posts_include_hidden_ones(self):
        self.hide()
        mine = self.client_for(self.author).get("/gallery/my-posts")
        self.assertEqual([row["public_id"] for row in mine.data], [self.post_row.public_id])
        self.assertTrue(mine.data[0]["hidden"])
        self.assertEqual(self.client_for(self.person()).get("/gallery/my-posts").data, [])

    def test_throttle_scopes(self):
        self.assertEqual(GalleryReadThrottle.scope, "gallery_read")
        self.assertEqual(GalleryVoteThrottle.scope, "gallery_vote")
        self.assertEqual(GalleryCopyThrottle.scope, "gallery_copy")
        self.assertEqual(GalleryPublishThrottle.scope, "gallery_publish")


class ReadThrottleTests(RouteFixture):
    """Reads are throttled per IP for a guest and per account, at a higher
    rate, once signed in. Asserted because a signed-in player reading one
    event's gallery ran out at 120 (2026-11-10). Against an unknown post, so
    each request is cheap: the throttle runs before the view."""

    POST = "/gallery/posts/unknown1"

    def test_both_read_scopes_have_a_rate(self):
        rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
        self.assertEqual(rates["gallery_read"], "120/hour")
        self.assertEqual(rates["gallery_read_account"], "600/hour")

    def test_a_guest_runs_out_at_the_guest_rate(self):
        guest = APIClient()
        for _ in range(120):
            guest.get(self.POST)
        self.assertEqual(guest.get(self.POST).status_code, 429)

    def test_a_signed_in_reader_reads_past_the_guest_rate(self):
        reader = self.client_for(self.person())
        for _ in range(120):
            reader.get(self.POST)
        self.assertEqual(reader.get(self.POST).status_code, 404)

    def test_comment_threads_spend_the_same_read_budget(self):
        # Half posts, half threads: one budget, so the guest is out at 120.
        guest = APIClient()
        for _ in range(60):
            guest.get(self.POST)
            guest.get(f"{self.POST}/comments")
        self.assertEqual(guest.get(f"{self.POST}/comments").status_code, 429)
        reader = self.client_for(self.person())
        for _ in range(60):
            reader.get(self.POST)
            reader.get(f"{self.POST}/comments")
        self.assertNotEqual(reader.get(f"{self.POST}/comments").status_code, 429)


class AccountPreferenceTests(RouteFixture):

    def test_the_badge_toggle(self):
        user = self.person()
        client = self.client_for(user)
        self.assertTrue(client.get("/account").data["show_supporter_badge"])
        response = client.patch("/account", {"show_supporter_badge": False}, format="json")
        self.assertFalse(response.data["show_supporter_badge"])
        user.refresh_from_db()
        self.assertFalse(user.show_supporter_badge)

    def test_blanking_the_name_is_refused_while_a_team_is_posted(self):
        user = self.person()
        self.post(user)
        response = self.client_for(user).patch("/account", {"display_name": ""}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["display_name"], ["Take your gallery posts down first."])
        GalleryPost.objects.all().delete()
        response = self.client_for(user).patch("/account", {"display_name": ""}, format="json")
        self.assertEqual(response.status_code, 200)

    def test_a_blocked_term_is_refused_in_a_display_name(self):
        BlockedTerm.objects.create(term="rude")
        user = self.person()
        response = self.client_for(user).patch("/account", {"display_name": "RudeOne Rude"}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_publishing_blocked_cannot_be_set_by_the_person(self):
        user = self.person()
        self.client_for(user).patch("/account", {"publishing_blocked": True}, format="json")
        user.refresh_from_db()
        self.assertFalse(user.publishing_blocked)


class CommentRouteTests(RouteFixture):

    def setUp(self):
        super().setUp()
        self.author = self.person(SENIOR)
        self.post_row = self.post(self.author)
        self.url = f"/gallery/posts/{self.post_row.public_id}/comments"
        self.commenter = self.person()

    def comment(self, user, body, parent=None):
        payload = {"body": body} if parent is None else {"body": body, "parent": parent}
        return self.client_for(user).post(self.url, payload, format="json")

    def test_thread_shape(self):
        top = self.comment(self.commenter, "Nice").data
        self.assertEqual(set(top), {"id", "state", "body", "created_at", "edited", "earlier_version",
                                    "is_author", "is_mine", "poster", "flair", "score", "my_vote", "replies"})
        reply = self.comment(self.author, "Thanks", top["id"]).data
        self.assertTrue(reply["is_author"])
        thread = APIClient().get(self.url).data
        self.assertEqual(set(thread), {"count", "page", "has_more", "results"})
        self.assertEqual(thread["results"][0]["replies"][0]["body"], "Thanks")
        self.assertEqual(thread["results"][0]["replies"][0]["poster"]["gallery_style"], "ssr")
        self.assertFalse(all_keys(thread) & FORBIDDEN)

    def title(self, user, title):
        user.groups.add(Group.objects.get_or_create(name=f"Comment title: {title}")[0])

    def test_a_title_marks_its_groups_comments_and_nobody_elses(self):
        self.title(self.commenter, "Web Developer")
        # Neither staff nor any other group is a title.
        self.author.is_staff = True
        self.author.save(update_fields=["is_staff"])
        self.author.groups.add(Group.objects.create(name="Content editors"))

        top = self.comment(self.author, "Ordinary").data
        self.assertIsNone(top["flair"])
        reply = self.comment(self.commenter, "Taped", top["id"]).data
        taped = {"title": "Web Developer", "look": comment_flair.HAZARD_TAPE}
        self.assertEqual(reply["flair"], taped)
        edited = self.client_for(self.commenter).patch(
            f"/gallery/comments/{reply['id']}", {"body": "Edited"}, format="json"
        )
        self.assertEqual(edited.data["flair"], taped)

        # Everyone sees it, a guest included, and only the title is sent.
        response = APIClient().get(self.url)
        row = response.data["results"][0]
        self.assertIsNone(row["flair"])
        self.assertEqual(row["replies"][0]["flair"], taped)
        self.assertNotIn(b"Comment title", response.content)
        self.assertNotIn(b"Content editors", response.content)

        # Out of the group, the next read is an ordinary comment.
        self.commenter.groups.clear()
        self.assertIsNone(APIClient().get(self.url).data["results"][0]["replies"][0]["flair"])

    def test_any_other_title_is_words_alone(self):
        self.title(self.commenter, "PvP Advisor")
        self.title(self.author, "Zookeeper")
        self.title(self.author, "Archivist")
        self.title(self.author, "")
        self.assertEqual(self.comment(self.commenter, "Hi").data["flair"], {"title": "PvP Advisor", "look": None})
        # Two titles: the first by name. A group with no words after the prefix is none.
        self.assertEqual(self.comment(self.author, "Hi").data["flair"], {"title": "Archivist", "look": None})

    def test_a_deleted_comment_wears_no_flair(self):
        self.title(self.commenter, "Web Developer")
        top = self.comment(self.commenter, "Oops").data
        self.comment(self.author, "Too late", top["id"])
        self.client_for(self.commenter).delete(f"/gallery/comments/{top['id']}")
        row = APIClient().get(self.url).data["results"][0]
        self.assertEqual(row["state"], "deleted")
        self.assertIsNone(row["flair"])

    def test_nobody_can_give_themselves_a_title(self):
        group = Group.objects.create(name="Comment title: Web Developer")
        self.client_for(self.commenter).patch(
            "/account", {"groups": [group.pk], "flair": {"title": "Web Developer"}}, format="json"
        )
        self.assertFalse(self.commenter.groups.exists())
        self.assertIsNone(self.comment(self.commenter, "Nice try").data["flair"])

    def test_guests_read_but_cannot_write(self):
        self.assertEqual(APIClient().get(self.url).status_code, 200)
        self.assertEqual(APIClient().post(self.url, {"body": "Hi"}, format="json").status_code, 401)

    def test_feed_counts_visible_comments(self):
        self.comment(self.commenter, "One")
        self.comment(self.person(), "Two")
        self.assertEqual(self.feed().data["results"][0]["stats"]["comments"], 2)

    def test_edit_and_delete_only_your_own(self):
        mine = self.comment(self.commenter, "Mine").data
        url = f"/gallery/comments/{mine['id']}"
        self.assertEqual(self.client_for(self.person()).patch(url, {"body": "x"}, format="json").status_code, 404)
        edited = self.client_for(self.commenter).patch(url, {"body": "Edited"}, format="json")
        self.assertTrue(edited.data["edited"])
        self.assertEqual(self.client_for(self.commenter).delete(url).status_code, 204)

    def test_an_earlier_version_is_flagged(self):
        self.comment(self.commenter, "Before")
        # A changed team: re-posting the same one with new words is not a
        # new version (gallery.publish_team).
        PvpTeamCard.objects.filter(
            member__team_id=self.post_row.source_team_id, slot=6
        ).update(support_card=self.cards[6])
        gallery_repost = self.client_for(self.author).post(
            f"/pvp-teams/{self.post_row.source_team_id}/publish",
            {"confirm_public_identity": True}, format="json",
        )
        self.assertEqual(gallery_repost.status_code, 200)
        self.comment(self.person(), "After")
        flags = [row["earlier_version"] for row in APIClient().get(self.url).data["results"]]
        self.assertEqual(flags, [True, False])


class ReportRouteTests(RouteFixture):

    def setUp(self):
        super().setUp()
        self.author = self.person()
        self.post_row = self.post(self.author)

    def report(self, user, body):
        return self.client_for(user).post("/gallery/reports", body, format="json")

    def test_report_a_post_then_a_repeat(self):
        reporter = self.person()
        body = {"post": self.post_row.public_id, "reason": "spam"}
        self.assertEqual(self.report(reporter, body).status_code, 201)
        self.assertEqual(self.report(reporter, body).status_code, 409)

    def test_report_a_comment(self):
        comment = gallery.add_comment(self.person(), self.post_row, "Bad words")
        response = self.report(self.person(), {"comment": comment.pk, "reason": "harassment", "note": "rude"})
        self.assertEqual(response.status_code, 201)

    def test_refusals(self):
        self.assertEqual(APIClient().post("/gallery/reports", {}, format="json").status_code, 401)
        self.assertEqual(self.report(self.person(), {"reason": "spam"}).status_code, 400)
        self.assertEqual(self.report(self.person(), {"post": "nothere1", "reason": "spam"}).status_code, 404)
        self.assertEqual(
            self.report(self.person(), {"post": self.post_row.public_id, "reason": "bogus"}).status_code, 400
        )
        self.assertEqual(
            self.report(self.author, {"post": self.post_row.public_id, "reason": "spam"}).status_code, 400
        )


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class ModerationAdminTests(RouteFixture):

    def setUp(self):
        super().setUp()
        self.boss = CustomUser.objects.create_superuser(username="boss", password="x")
        self.client.force_login(self.boss)
        self.post_row = self.post(self.person())
        comment = gallery.add_comment(self.person(), self.post_row, "Spam")
        for target in ({"post": self.post_row}, {"comment": comment}):
            for _ in range(3):
                gallery.report(self.person(), reason="spam", **target)
        BlockedTerm.objects.create(term="rude")

    def test_pages_render(self):
        for name in ("galleryreport", "gallerypost", "gallerycomment", "blockedterm"):
            with self.subTest(name=name):
                response = self.client.get(reverse(f"admin:calculatorapi_{name}_changelist"))
                self.assertEqual(response.status_code, 200)
        response = self.client.get(reverse("admin:calculatorapi_gallerypost_change", args=[self.post_row.pk]))
        self.assertEqual(response.status_code, 200)

    def test_keep_from_the_queue(self):
        reports = GalleryReport.objects.filter(post=self.post_row)
        self.client.post(reverse("admin:calculatorapi_galleryreport_changelist"), {
            "action": "keep_items", "_selected_action": [report.pk for report in reports],
        })
        self.post_row.refresh_from_db()
        self.assertFalse(self.post_row.is_hidden)
        self.assertEqual(set(reports.values_list("resolved_by", flat=True)), {self.boss.pk})

    def test_block_from_the_post_page(self):
        self.client.post(reverse("admin:calculatorapi_gallerypost_changelist"), {
            "action": "block_authors", "_selected_action": [self.post_row.pk],
        })
        self.post_row.refresh_from_db()
        self.assertTrue(self.post_row.author.publishing_blocked)
        self.assertEqual(self.post_row.hidden_reason, "moderator")
