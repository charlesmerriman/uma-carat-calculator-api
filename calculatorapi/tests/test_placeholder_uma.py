"""The stand-in uma ("NPC uma", Uma.is_placeholder): she fills a PvP team slot
when any filler will do, and is nowhere else on the site. Rankings leaving her
out is in test_rankings.py."""
# pylint: disable=too-many-ancestors

import io

from django.core.files.base import ContentFile
from django.test import override_settings
from PIL import Image
from rest_framework.test import APIClient

from calculatorapi import gallery, gallery_wins, pvp_catalogue_cache, share_card
from calculatorapi.models import GalleryPost, PvpRun, PvpTeam, PvpTeamMember, Uma, UmaKind
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import auth_client, make_user
from calculatorapi.tests.test_gallery_wins import WinFixture
from calculatorapi.tests.test_pvp_guide_editor import build_guide, doc_url, editor_client, put_body
from calculatorapi.tests.test_pvp_runs import PvpRunFixture
from calculatorapi.tests.test_pvp_teams import PvpTeamFixture, make_uma
from calculatorapi.tests.test_team_trials import LineupFixture


def make_npc():
    """The row as an editor makes it: a name, a picture and the tick."""
    return Uma.objects.create(name="NPC uma", image="umas/npc-uma.png", is_placeholder=True)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class ListsTests(CalculatorTestCase):
    """Which lists of umas she is in: one, under its own name."""

    def setUp(self):
        self.npc = make_npc()
        self.maruzensky = make_uma("Maruzensky", 100401)

    def catalogue(self):
        pvp_catalogue_cache.invalidate()
        return APIClient().get("/pvp-catalogue").json()

    def test_the_catalogue_sends_her_apart_from_the_umas(self):
        body = self.catalogue()
        self.assertEqual([uma["name"] for uma in body["umas"]], ["Maruzensky"])
        [npc] = body["placeholder_umas"]
        self.assertTrue(npc["placeholder"])
        self.assertTrue(npc["image"].endswith("umas/npc-uma.png"))
        self.assertEqual((npc["game_id"], npc["character_id"], npc["is_variant"]), (None, None, False))
        self.assertEqual(npc["skills"], [])
        self.assertEqual(set(npc["apt"].values()), {None})
        # Everything an uma has, so one component draws both.
        self.assertEqual(set(npc), set(body["umas"][0]) | {"placeholder"})

    def test_no_row_or_no_picture_and_nothing_is_offered(self):
        Uma.objects.filter(pk=self.npc.pk).update(image="")
        self.assertEqual(self.catalogue()["placeholder_umas"], [])
        self.npc.delete()
        self.assertEqual(self.catalogue()["placeholder_umas"], [])

    def test_she_is_no_favourite_and_no_trainee(self):
        self.assertEqual([uma["name"] for uma in APIClient().get("/umas").json()], ["Maruzensky"])
        self.assertFalse(Uma.trainees().filter(pk=self.npc.pk).exists())
        client, _ = auth_client(make_user("fan"))
        self.assertEqual(client.patch("/account", {"oshis": [self.npc.pk]}, format="json").status_code, 400)

    def test_her_kind(self):
        self.assertEqual(self.npc.kind, UmaKind.PLACEHOLDER)
        self.assertEqual(self.maruzensky.kind, UmaKind.TRAINEE)

    def test_the_encyclopedia_leaves_her_out(self):
        self.assertNotIn("NPC uma", APIClient().get("/encyclopedia/umas").content.decode())


class TeamTests(PvpTeamFixture):

    def setUp(self):
        super().setUp()
        self.npc = make_npc()

    def test_she_may_fill_more_than_one_spot(self):
        response = self.create(members=self.members(self.oguri, self.npc, self.npc))
        self.assertEqual(response.status_code, 201, response.data)
        umas = [member["uma"] for member in response.json()["members"]]
        self.assertEqual(umas, [self.oguri.id, self.npc.id, self.npc.id])
        # And again over itself, as an autosave does it.
        url = f"/pvp-teams/{response.json()['id']}"
        members = self.members(self.npc, self.npc, self.npc, cards=False)
        self.assertEqual(self.client.put(url, {"members": members}, format="json").status_code, 200)
        self.assertEqual(PvpTeamMember.objects.filter(uma=self.npc).count(), 3)

    def test_the_other_umas_keep_their_rules_beside_her(self):
        for umas, fragment in (
            ((self.npc, self.oguri, self.oguri), "same uma twice"),
            ((self.npc, self.oguri, self.oguri_xmas), "two outfits"),
        ):
            with self.subTest(fragment):
                response = self.create(members=self.members(*umas))
                self.assertEqual(response.status_code, 400)
                self.assertIn(fragment, response.json()["error"])

    def test_she_has_no_parents(self):
        members = self.members(self.npc)
        members[0]["parents"] = [{"position": 1, "uma": self.gold_ship.id, "trained_uma": None, "sparks": []}]
        response = self.create(members=members)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "A placeholder uma has no parents.")
        self.assertFalse(PvpTeam.objects.exists())


class RunTests(PvpRunFixture):

    def setUp(self):
        super().setUp()
        self.npc = make_npc()

    def test_a_ticket_logs_a_team_holding_her_twice(self):
        response = self.put(
            self.ticket_url(), runners=self.runners(self.oguri, self.npc, self.npc), races=self.races(0, 2, None),
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([runner["uma"] for runner in response.json()["runners"]],
                         [self.oguri.id, self.npc.id, self.npc.id])

    def test_an_unraced_ticket_follows_its_team_to_her(self):
        team = PvpTeam.objects.create(user=self.user, champions_meeting=self.cm)
        umas = (self.maruzensky, self.oguri, self.gold_ship)
        for position, uma in enumerate(umas):
            PvpTeamMember.objects.create(team=team, position=position, uma=uma, style="front")
        self.put(self.ticket_url(), runners=self.runners(*umas), team=team.id)
        members = [{"position": position, "uma": uma.id, "style": "front", "cards": []}
                   for position, uma in enumerate((self.oguri, self.npc, self.npc))]
        response = self.client.put(f"/pvp-teams/{team.id}", {"members": members}, format="json")
        self.assertEqual(response.json()["tickets_followed"], 1)
        runners = PvpRun.objects.get(user=self.user).runners.order_by("position")
        self.assertEqual([runner.uma_id for runner in runners], [self.oguri.id, self.npc.id, self.npc.id])

    def test_nobody_loses_to_her(self):
        response = self.put(self.ticket_url(), races=[{"race": 1, "winner": None, "lost_to": self.npc.id}])
        self.assertEqual(response.status_code, 400)


class GalleryTests(WinFixture):
    """A posted team with her in it twice: Maruzensky and two stand-ins."""

    def setUp(self):
        super().setUp()
        self.npc = make_npc()
        self.my_team = self.team(self.player, [self.umas[0], self.npc, self.npc])
        GalleryPost.objects.all().delete()
        self.post_row, _ = gallery.publish_team(self.player, self.my_team, confirm_public_identity=True)
        self.url = f"/gallery/posts/{self.post_row.public_id}"

    def runners(self, *umas, styles=("front", "front", "front")):
        return super().runners(*(umas or (self.umas[0], self.npc, self.npc)), styles=styles)

    def test_the_post_shows_and_copies(self):
        body = APIClient().get(self.url).json()
        self.assertEqual([member["uma"] for member in body["team"]], [self.umas[0].id, self.npc.id, self.npc.id])

    def test_a_finals_win_is_the_other_umas_to_show(self):
        self.log(0, finals_group="A", placement=1)
        self.assertEqual(self.show().status_code, 200)
        self.assertEqual(self.shown(), ("Maruzensky", "A"))
        # Corrected to her: the win comes off the post, and can't be asked for.
        self.log(1, finals_group="A", placement=1)
        self.assertIsNone(self.shown())
        self.assertEqual(self.show().status_code, 400)

    def test_her_wins_are_not_shown_but_the_races_count(self):
        response = self.api.put(
            f"/pvp-runs/cm/{self.cm.id}/day/1/ticket/1",
            {"runners": self.runners(), "races": [
                {"race": number, "winner": winner} for number, winner in enumerate((0, 1, 2, None), start=1)
            ]}, format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)
        rates = self.api.patch(self.url, {"show_win_rates": True}, format="json").json()["win_rates"]
        self.assertEqual(rates, {"races": 4, "umas": [{"uma": self.umas[0].id, "wins": 1}]})

    def test_one_of_her_is_not_two(self):
        """The lineup is matched by how many, not by which umas appear."""
        two = gallery_wins.lineup_of(self.post_row.team_snapshot)
        self.assertEqual(len(two), 3)
        self.assertFalse(gallery_wins.same_lineup(self.post_row.team_snapshot, two[:2]))


class RefusedElsewhereTests(LineupFixture):

    def test_team_trials_refuses_her(self):
        npc = make_npc()
        response = self.put({"mile": [self.slot(npc)]})
        self.assertEqual(response.status_code, 400)
        self.assertIn("can't race", response.json()["error"])

    def test_a_guide_does_not_star_her(self):
        npc = make_npc()
        client, _ = editor_client()
        guide = build_guide().guide
        document = client.get(doc_url(guide)).json()
        stars = [{"style": "front", "uma": npc.id, "stars": 3, "role": "", "note": ""}]
        response = client.put(doc_url(guide), put_body(document, uma_recommendations=stars), format="json")
        self.assertEqual(response.status_code, 400, response.content)


class PictureTests(CalculatorTestCase):

    @override_settings(STORAGES=PLAIN_TEST_STORAGES)
    def test_a_see_through_picture_previews_as_the_silhouette(self):
        """Until she has art, a link preview must not show an empty slot."""
        def drawn(uma):
            image = Image.new("RGB", (240, 240), "white")
            share_card.draw_uma(image, uma, 20, 20, 200)
            return image.tobytes()

        picture = io.BytesIO()
        Image.new("RGBA", (64, 64), (0, 0, 0, 0)).save(picture, "PNG")
        npc = Uma(name="NPC uma", is_placeholder=True)
        npc.image.save("npc-uma-test.png", ContentFile(picture.getvalue()), save=False)
        self.addCleanup(npc.image.storage.delete, npc.image.name)
        self.assertEqual(drawn(npc), drawn(None))
