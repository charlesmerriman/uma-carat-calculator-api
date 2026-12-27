"""Parents on a gallery post (gallery_parents.py): what a post may say about
them, that nothing is said without the tick, and that a team copied from a post
can always be saved.

A posted parent is checked by its EXACT keys on every route and in the stored
row, never by a list of words that must not appear: a new leak would have a new
name.
"""

# pylint: disable=too-many-ancestors

import json

from rest_framework.test import APIClient

from calculatorapi import gallery
from calculatorapi.models import GalleryPost, PvpTeam, PvpTeamMember, PvpTeamParent, Spark
from calculatorapi.tests.factories import auth_client, make_user
from calculatorapi.tests.test_pvp_team_parents import (
    MILE_2, RIGHT_HANDED_1, SHIP_GREEN_2, SPEED_3, STAMINA_2, ParentFixture,
)
from calculatorapi.tests.test_pvp_teams import make_uma

PARENT_KEYS = {"position", "uma", "sparks"}
MEMBER_KEYS = {"position", "uma", "style", "cards"}
# What only a borrowed or a renamed veteran would carry, in no payload anywhere.
SECRETS = ("Somebody Else", "987654321", "My best one", "Third try", "KEEP THIS")


def factors(*ids):
    return [{"factor_id": spark_id, "level": 0} for spark_id in ids]


class PostFixture(ParentFixture):

    def setUp(self):
        super().setUp()
        self.user.display_name = "Trainer"
        self.user.save()
        # A borrowed Gold Ship with her two parents and one grandparent in her
        # file, and every mark on her a post must not repeat.
        self.borrowed = self.veteran(
            self.gold_ship, source="lookup", label="My best one", note="Third try", is_borrowed=True,
            game_data={
                "card_id": 100701, "viewer_id": 987654321, "owner_viewer_id": 987654321, "use_type": 1,
                "owner_trainer_name": "Somebody Else", "memo": "KEEP THIS", "rank": 17, "win_saddle_id_array": [1, 2],
                "factor_info_array": factors(RIGHT_HANDED_1, SHIP_GREEN_2, STAMINA_2),
                "succession_chara_array": [
                    {"position_id": 10, "card_id": 104101, "owner_viewer_id": 987654321, "rank": 9,
                     "win_saddle_id_array": [3], "factor_info_array": factors(MILE_2, SPEED_3)},
                    {"position_id": 20, "card_id": 102301, "factor_info_array": factors(STAMINA_2)},
                    {"position_id": 11, "card_id": 104501, "factor_info_array": factors(SPEED_3)},
                ],
            },
        )
        self.family = [
            self.parent(1, self.tamamo, sparks=[RIGHT_HANDED_1, MILE_2, SPEED_3]),
            self.parent(11, self.creek, sparks=[STAMINA_2]),
            self.parent(2, self.gold_ship, veteran=self.borrowed),
        ]
        # What a post says about that family: sparks in one order (blue, pink,
        # green, white), whichever way each parent was filled in.
        self.posted = [
            {"position": 1, "uma": self.tamamo.id, "sparks": [SPEED_3, MILE_2, RIGHT_HANDED_1]},
            {"position": 2, "uma": self.gold_ship.id, "sparks": [STAMINA_2, SHIP_GREEN_2, RIGHT_HANDED_1]},
            {"position": 11, "uma": self.creek.id, "sparks": [STAMINA_2]},
            {"position": 21, "uma": self.inari.id, "sparks": [SPEED_3, MILE_2]},
            {"position": 22, "uma": self.biwa.id, "sparks": [STAMINA_2]},
        ]

    def full_team(self, *parents, veteran=None):
        """A finished team, Oguri Cap first with these parents; its id."""
        members = self.members(self.oguri, self.maruzensky, self.gold_ship)
        members[0].update(parents=list(parents), trained_uma=veteran.id if veteran else None)
        response = self.create(members=members)
        self.assertEqual(response.status_code, 201, response.data)
        return response.json()["id"]

    def publish(self, team_id, **body):
        response = self.client.post(
            f"/pvp-teams/{team_id}/publish", {"confirm_public_identity": True, **body}, format="json"
        )
        self.assertIn(response.status_code, (200, 201), response.data)
        return response

    def post_with(self, *parents, veteran=None):
        """The parents a ticked post of this family stores, or None."""
        post = self.publish(self.full_team(*parents, veteran=veteran), show_parents=True).json()
        return self.stored(post["public_id"])[0].get("parents")

    @staticmethod
    def stored(public_id):
        return GalleryPost.objects.get(public_id=public_id).team_snapshot

    @staticmethod
    def teams_in(route, body):
        """The whole team in an answer that carries one, else None. Saved,
        upvoted and my posts send each post as it opens."""
        if route in ("saved", "upvoted"):
            return body["results"][0]["team"]
        if route == "my posts":
            return body[0]["team"]
        return body.get("members" if route == "copy" else "team")

    def every_answer(self, public_id):
        """{route: body} for every route that answers with a team post, as a
        stranger who saved and upvoted it, and as its player."""
        reader, _ = auth_client(make_user("reader"))
        for action in ("save", "vote"):
            self.assertLess(reader.put(f"/gallery/posts/{public_id}/{action}", {}, format="json").status_code, 300)
        answers = {
            "open": reader.get(f"/gallery/posts/{public_id}"),
            "open as a guest": APIClient().get(f"/gallery/posts/{public_id}"),
            "copy": reader.post(f"/gallery/posts/{public_id}/copy"),
            "feed": reader.get(f"/pvp-gallery/cm/{self.cm.id}"),
            "saved": reader.get("/gallery/saved"),
            "upvoted": reader.get("/gallery/upvoted"),
            "my posts": self.client.get("/gallery/my-posts"),
            "rankings": APIClient().get(f"/rankings/gallery/cm/{self.cm.id}"),
            "share page": APIClient().get(f"/post/{public_id}"),
        }
        for route, answer in answers.items():
            self.assertEqual(answer.status_code, 200, route)
            # The copy is the team alone and the rankings are counts; every
            # other body names the post, so none of them is empty.
            self.assertEqual(public_id in answer.content.decode(), route not in ("copy", "rankings"), route)
        return {route: answer.content.decode() for route, answer in answers.items()}


class WhatAPostSaysTests(PostFixture):

    def test_the_tick_shows_outfits_and_sparks_and_nothing_else(self):
        team_id = self.full_team(*self.family)
        post = self.publish(team_id, show_parents=True).json()
        member = self.stored(post["public_id"])[0]
        self.assertEqual(set(member), MEMBER_KEYS | {"parents"})
        self.assertEqual(member["parents"], self.posted)
        self.assertEqual(post["team"][0]["parents"], self.posted)
        for route, body in self.every_answer(post["public_id"]).items():
            with self.subTest(route=route):
                for secret in SECRETS:
                    self.assertNotIn(secret, body)
                shown = self.teams_in(route, json.loads(body)) if route != "share page" else None
                if shown is None:
                    # A feed row, the rankings and the share page never mention them.
                    self.assertNotIn("parents", body)
                    self.assertNotIn("sparks", body)
                    continue
                self.assertEqual(set(shown[0]), MEMBER_KEYS | {"parents"})
                for parent in shown[0]["parents"]:
                    self.assertEqual(set(parent), PARENT_KEYS)
                self.assertEqual(shown[0]["parents"], self.posted)
                # Her teammates have none, so they have no key.
                self.assertEqual([set(other) for other in shown[1:]], [MEMBER_KEYS, MEMBER_KEYS])

    def test_without_the_tick_nothing_leaves_the_account(self):
        """Whatever a hand-made request says about them."""
        team_id = self.full_team(*self.family)
        made_up = [{"position": 1, "uma": self.biwa.id, "sparks": [SPEED_3], "owner": "Somebody Else"}]
        for body in (
            {}, {"show_parents": False}, {"show_parents": None},
            {"parents": made_up, "team": [{"parents": made_up}], "team_snapshot": [{"parents": made_up}]},
        ):
            with self.subTest(body=body):
                post = self.publish(team_id, **body).json()
                self.assertEqual([set(member) for member in self.stored(post["public_id"])], [MEMBER_KEYS] * 3)
        for route, answer in self.every_answer(post["public_id"]).items():
            with self.subTest(route=route):
                self.assertNotIn("parents", answer)
                self.assertNotIn("sparks", answer)

    def test_the_request_never_names_a_parent(self):
        """Ticked, the post still says what the saved team says."""
        made_up = [{"position": 1, "uma": self.biwa.id, "sparks": [SPEED_3], "owner": "Somebody Else"}]
        post = self.publish(
            self.full_team(*self.family), show_parents=True, parents=made_up, members=[{"parents": made_up}],
        ).json()
        self.assertEqual(self.stored(post["public_id"])[0]["parents"], self.posted)

    def test_only_true_counts(self):
        team_id = self.full_team(*self.family)
        for value in ("true", 1, [True], {"parents": True}):
            with self.subTest(value=value):
                response = self.client.post(
                    f"/pvp-teams/{team_id}/publish", {"confirm_public_identity": True, "show_parents": value},
                    format="json",
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {"error": "Parents can be shown or hidden."})
        post, _ = gallery.publish_team(
            self.user, PvpTeam.objects.get(id=team_id), confirm_public_identity=True, show_parents="yes"
        )
        self.assertNotIn("parents", post.team_snapshot[0])

    def test_editing_a_post_cannot_add_them(self):
        post = self.publish(self.full_team(*self.family)).json()
        self.client.patch(
            f"/gallery/posts/{post['public_id']}", {"show_parents": True, "show_win": False}, format="json"
        )
        self.assertNotIn("parents", self.stored(post["public_id"])[0])

    def test_a_team_without_parents_posts_the_same_either_way(self):
        team_id = self.full_team()
        ticked = self.stored(self.publish(team_id, show_parents=True).json()["public_id"])
        self.assertEqual(ticked, self.stored(self.publish(team_id).json()["public_id"]))

    def test_a_file_and_typing_read_alike(self):
        """The same sparks from her file and typed by hand are the same bytes."""
        sparks = [STAMINA_2, SHIP_GREEN_2, RIGHT_HANDED_1]
        typed = self.post_with(self.parent(1, self.gold_ship, sparks=list(reversed(sparks))))
        PvpTeam.objects.all().delete()
        self.borrowed.game_data["succession_chara_array"] = []
        self.borrowed.save()
        self.assertEqual(self.post_with(self.parent(1, self.gold_ship, veteran=self.borrowed)), typed)

    def test_a_linked_veteran_shows_her_real_ones(self):
        """And the parents planned for her stay private."""
        oguri = self.veteran(self.oguri, source="import", import_key=5, game_data={
            "card_id": 100601, "succession_chara_array": [
                {"position_id": 20, "card_id": 104101, "factor_info_array": factors(SPEED_3)},
                {"position_id": 21, "card_id": 102301, "factor_info_array": []},
            ],
        })
        self.assertEqual(self.post_with(*self.family, veteran=oguri), [
            {"position": 2, "uma": self.inari.id, "sparks": [SPEED_3]},
            {"position": 21, "uma": self.biwa.id, "sparks": []},
        ])

    def test_a_linked_veteran_typed_by_hand_shows_none(self):
        self.assertIsNone(self.post_with(*self.family, veteran=self.veteran(self.oguri)))


class RepostTests(PostFixture):

    def test_showing_or_hiding_them_is_not_an_edit(self):
        team_id = self.full_team(*self.family)
        first = self.publish(team_id).json()
        for show in (True, True, False):
            with self.subTest(show=show):
                again = self.publish(team_id, show_parents=show).json()
                self.assertEqual(again["public_id"], first["public_id"])
                self.assertEqual(again["content_updated_at"], first["content_updated_at"])
                self.assertEqual("parents" in again["team"][0], show)

    def test_a_page_that_does_not_ask_takes_them_off(self):
        team_id = self.full_team(*self.family)
        self.publish(team_id, show_parents=True)
        self.assertNotIn("parents", self.publish(team_id).json()["team"][0])

    def test_other_parents_are_an_edit(self):
        team_id = self.full_team(*self.family)
        first = self.publish(team_id, show_parents=True).json()
        self.put(team_id, [
            {**member, "parents": [self.parent(1, self.biwa)] if member["position"] == 0 else []}
            for member in self.members(self.oguri, self.maruzensky, self.gold_ship)
        ])
        again = self.publish(team_id, show_parents=True).json()
        self.assertNotEqual(again["content_updated_at"], first["content_updated_at"])


class CopyTests(PostFixture):
    """Post, copy, save as somebody else: never a refusal."""

    def copy_and_save(self, public_id):
        """The parents a second player's new team has after copying the post."""
        client, _ = auth_client(make_user(f"copier of {public_id}"))
        copied = client.post(f"/gallery/posts/{public_id}/copy").json()
        response = client.post(
            "/pvp-teams", {"kind": "cm", "event": self.cm.id, "members": copied["members"]}, format="json"
        )
        self.assertEqual(response.status_code, 201, response.data)
        member = PvpTeamMember.objects.get(team_id=response.json()["id"], position=0)
        self.assertIsNone(member.trained_uma)
        parents = list(member.parents.all())
        self.assertTrue(all(parent.trained_uma_id is None for parent in parents))
        return [{"position": parent.position, "uma": parent.uma_id, "sparks": parent.sparks} for parent in parents]

    def test_a_copy_has_outfits_and_typed_sparks(self):
        post = self.publish(self.full_team(*self.family), show_parents=True).json()
        self.assertEqual(self.copy_and_save(post["public_id"]), self.posted)

    def test_a_file_the_rules_refuse_still_copies(self):
        """What a save would refuse is left out as she is posted."""
        whites = [2000200 + number for number in range(1, 40)]
        Spark.objects.bulk_create(
            Spark(id=spark_id, kind="skill", stars=1, name=f"Skill {spark_id}") for spark_id in whites
        )
        Spark.objects.create(id=101, kind="stat", stars=1, name="Speed")
        make_uma("Casual Oguri", 900601)
        family = [self.parent(1, self.gold_ship, veteran=self.borrowed), self.parent(2, self.tamamo)]
        good = {"position_id": 10, "card_id": 104101, "factor_info_array": factors(SPEED_3)}
        cases = {
            "two grandparents of one character": (
                [good, {**good, "position_id": 20}], [(1, self.gold_ship), (2, self.tamamo), (11, self.inari)],
            ),
            "a grandparent who is the parent herself": (
                [{**good, "card_id": 100701}, {**good, "position_id": 20}],
                [(1, self.gold_ship), (2, self.tamamo), (12, self.inari)],
            ),
            "an outfit the site doesn't have, and one nobody can train": (
                [{**good, "card_id": 109999}, {**good, "position_id": 20, "card_id": 900601}],
                [(1, self.gold_ship), (2, self.tamamo)],
            ),
            "nonsense": (
                [None, 7, {"position_id": True, "card_id": 104101}, {"position_id": 20, "card_id": "104101"},
                 {"position_id": 10, "card_id": 10**12}, {"position_id": 20, "card_id": 104501,
                 "factor_info_array": [None, {"factor_id": 10**12}, {"factor_id": "103"}, {"factor_id": -1}]}],
                [(1, self.gold_ship), (2, self.tamamo), (12, self.creek)],
            ),
        }
        # Every spark rule at once: unknown ids, a second Speed, somebody
        # else's green, and more whites than a parent can carry.
        self.borrowed.game_data["factor_info_array"] = factors(
            999999, 101, SPEED_3, 10040102, SHIP_GREEN_2, *reversed(whites), MILE_2
        )
        Spark.objects.create(id=10040102, kind="unique", stars=2, name="Red Shift")
        for name, (lineage, expected) in cases.items():
            with self.subTest(name):
                self.borrowed.game_data["succession_chara_array"] = lineage
                self.borrowed.save()
                PvpTeam.objects.all().delete()
                GalleryPost.objects.all().delete()
                post = self.publish(self.full_team(*family), show_parents=True).json()
                saved = self.copy_and_save(post["public_id"])
                self.assertEqual([(parent["position"], parent["uma"]) for parent in saved],
                                 [(position, uma.id) for position, uma in expected])
                self.assertEqual(saved[0]["sparks"], [101, MILE_2, SHIP_GREEN_2, *whites[:27]])

    def test_a_linked_umas_file_is_checked_too(self):
        """Her own character as her parent, in another outfit."""
        oguri = self.veteran(self.oguri, source="import", import_key=5, game_data={"succession_chara_array": [
            {"position_id": 10, "card_id": 100602}, {"position_id": 11, "card_id": 104101},
            {"position_id": 20, "card_id": 102301},
        ]})
        post = self.publish(self.full_team(veteran=oguri), show_parents=True).json()
        self.assertEqual(self.copy_and_save(post["public_id"]), [{"position": 2, "uma": self.biwa.id, "sparks": []}])

    def test_what_left_the_site_since_is_dropped(self):
        post = self.publish(self.full_team(*self.family), show_parents=True).json()
        self.tamamo.delete()
        Spark.objects.filter(id=STAMINA_2).delete()
        # Her own parent goes with her.
        places = [2, 21, 22]
        shown = APIClient().get(f"/gallery/posts/{post['public_id']}").json()["team"][0]["parents"]
        self.assertEqual([parent["position"] for parent in shown], places)
        copied = self.copy_and_save(post["public_id"])
        self.assertEqual([parent["position"] for parent in copied], places)
        self.assertEqual(copied[2]["sparks"], [])

    def test_the_players_own_team_keeps_its_links(self):
        team_id = self.full_team(*self.family)
        self.publish(team_id, show_parents=True)
        self.assertEqual(PvpTeamParent.objects.get(member__team_id=team_id, position=2).trained_uma, self.borrowed)
