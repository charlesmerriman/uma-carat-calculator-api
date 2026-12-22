"""Veterans: the model's rules, the /trained-umas routes, the import, and the links from teams and runs."""

import datetime
import gzip
import json
import uuid
from unittest import mock

from django.db import IntegrityError, connection, transaction
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from calculatorapi import gallery, public_payload_cache, trained_umas
from calculatorapi.views import trained_uma as trained_uma_view
from calculatorapi.models import (
    PvpRunRunner,
    PvpTeam,
    PvpTeamMember,
    Spark,
    TeamTrialsLineup,
    TeamTrialsMatch,
    TeamTrialsMatchRunner,
    TeamTrialsPlannedParent,
    TeamTrialsPlannedRunner,
    TeamTrialsSlot,
    TrainedUma,
    TrainedUmaSkill,
)
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import auth_client, make_champions_meeting, make_user
from calculatorapi.tests.test_pvp_catalogue import make_skill
from calculatorapi.tests.test_pvp_teams import make_card, make_uma

STATS = {"speed": 1200, "stamina": 800, "power": 1000, "guts": 400, "wit": 900}


class VeteranFixture(CalculatorTestCase):  # pylint: disable=too-many-instance-attributes

    def setUp(self):
        self.user = make_user("trainer")
        self.client, _ = auth_client(self.user)
        self.oguri = make_uma("Oguri Cap", 100601)
        self.oguri_xmas = make_uma("Oguri Cap (Christmas)", 100602)
        self.maruzensky = make_uma("Maruzensky", 100401)
        self.skill = make_skill("Corner Adept", 200331)
        self.other_skill = make_skill("Straightaway Adept", 200341)
        self.cm = make_champions_meeting()

    def add(self, client=None, **body):
        body.setdefault("uma", self.oguri.id)
        for stat, value in STATS.items():
            body.setdefault(stat, value)
        return (client or self.client).post("/trained-umas", body, format="json")

    def item(self, key, uma=None, **extra):
        """One import item, as the page sends it after reading the game's file."""
        return {
            "import_key": key, "uma": (uma or self.oguri).id, **STATS, "rank_score": 12000,
            "apt": {"turf": 7, "mile": 8}, "skills": [{"skill": self.skill.id, "level": 2}], **extra,
        }

    def run_import(self, *items):
        return self.client.post("/trained-umas/import", {"items": list(items)}, format="json")

    def team_body(self, *members):
        return {"kind": "cm", "event": self.cm.id, "members": list(members)}


class ModelTests(VeteranFixture):

    def test_an_import_needs_its_key_and_a_hand_entry_has_none(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            TrainedUma.objects.create(user=self.user, uma=self.oguri, source="import", **STATS)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TrainedUma.objects.create(user=self.user, uma=self.oguri, source="manual", import_key=5, **STATS)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TrainedUma.objects.create(user=self.user, uma=self.oguri, source="lookup", import_key=5, **STATS)
        TrainedUma.objects.create(user=self.user, uma=self.oguri, source="lookup", **STATS)

    def test_one_veteran_per_game_id_per_account(self):
        TrainedUma.objects.create(user=self.user, uma=self.oguri, source="import", import_key=5, **STATS)
        TrainedUma.objects.create(user=make_user("rival"), uma=self.oguri, source="import", import_key=5, **STATS)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TrainedUma.objects.create(user=self.user, uma=self.oguri, source="import", import_key=5, **STATS)

    def test_an_aptitude_is_one_to_eight_or_unknown(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            TrainedUma.objects.create(user=self.user, uma=self.oguri, source="manual", apt_turf=9, **STATS)


class ByHandTests(VeteranFixture):

    def test_add_returns_the_veteran_as_sent(self):
        response = self.add(label="CM 21 Oguri", apt={"turf": 8, "long": None}, skills=[{"skill": self.skill.id}])
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(
            (body["uma"], body["label"], body["source"], body["import_key"]),
            (self.oguri.id, "CM 21 Oguri", "manual", None),
        )
        self.assertEqual({stat: body[stat] for stat in STATS}, STATS)
        self.assertEqual(body["apt"]["turf"], 8)
        self.assertIsNone(body["apt"]["long"])
        self.assertEqual(body["skills"], [{"skill": self.skill.id, "level": 1}])

    def test_refusals(self):
        cases = [
            {"speed": 2001},
            {"apt": {"turf": 9}},
            {"uma": 9999},
            {"skills": [{"skill": 9999}]},
            {"skills": [{"skill": self.skill.id}, {"skill": self.skill.id}]},
            {"label": "x" * 41},
        ]
        for body in cases:
            with self.subTest(body=body):
                response = self.add(**body)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn("error", response.json())
        self.assertFalse(TrainedUma.objects.exists())

    def test_there_is_no_cap(self):
        """Owner, 2026-10-26: no limit. 300 is past every cap this route ever had."""
        TrainedUma.objects.bulk_create(
            TrainedUma(user=self.user, uma=self.oguri, source="manual", **STATS) for _ in range(300)
        )
        self.assertEqual(self.add().status_code, 201)

    def test_edit_changes_what_is_sent_and_replaces_skills(self):
        veteran_id = self.add(skills=[{"skill": self.skill.id}]).json()["id"]
        response = self.client.patch(
            f"/trained-umas/{veteran_id}",
            {"speed": 1100, "skills": [{"skill": self.other_skill.id, "level": 3}]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["speed"], 1100)
        self.assertEqual(response.json()["stamina"], STATS["stamina"])
        self.assertEqual(response.json()["skills"], [{"skill": self.other_skill.id, "level": 3}])

    def test_a_veteran_cannot_change_uma(self):
        veteran_id = self.add().json()["id"]
        response = self.client.patch(f"/trained-umas/{veteran_id}", {"uma": self.maruzensky.id}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_someone_elses_veteran_is_a_404(self):
        veteran_id = self.add().json()["id"]
        rival, _ = auth_client(make_user("rival"))
        self.assertEqual(rival.get(f"/trained-umas/{veteran_id}").status_code, 404)
        self.assertEqual(rival.delete(f"/trained-umas/{veteran_id}").status_code, 404)
        self.assertEqual(rival.get("/trained-umas").json(), [])

    def test_guests_cannot_reach_any_of_it(self):
        guest = APIClient()
        self.assertEqual(guest.get("/trained-umas").status_code, 401)
        self.assertEqual(self.add(client=guest).status_code, 401)


class ImportTests(VeteranFixture):

    def test_a_first_import_adds_every_veteran(self):
        response = self.run_import(self.item(12), self.item(13, uma=self.maruzensky))
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual({key: body[key] for key in ("created", "updated", "removed", "kept")},
                         {"created": 2, "updated": 0, "removed": 0, "kept": 0})
        veteran = TrainedUma.objects.get(import_key=12)
        self.assertEqual((veteran.source, veteran.rank_score, veteran.apt_mile), ("import", 12000, 8))
        self.assertEqual(list(veteran.skills.values_list("skill_id", "level")), [(self.skill.id, 2)])

    def test_a_re_import_updates_in_place_keeps_labels_and_never_touches_hand_entries(self):
        self.run_import(self.item(12))
        veteran = TrainedUma.objects.get(import_key=12)
        self.client.patch(f"/trained-umas/{veteran.id}", {"label": "Main Oguri"}, format="json")
        manual_id = self.add().json()["id"]

        body = self.run_import(self.item(12, speed=1150, skills=[{"skill": self.other_skill.id, "level": 1}])).json()
        self.assertEqual((body["created"], body["updated"]), (0, 1))
        veteran.refresh_from_db()
        self.assertEqual((veteran.id, veteran.speed, veteran.label), (veteran.id, 1150, "Main Oguri"))
        self.assertEqual(list(veteran.skills.values_list("skill_id", flat=True)), [self.other_skill.id])
        self.assertTrue(TrainedUma.objects.filter(id=manual_id).exists())

    def test_a_veteran_gone_from_the_game_is_removed_unless_a_logged_run_links_it(self):
        self.run_import(self.item(12), self.item(13, uma=self.maruzensky))
        linked = TrainedUma.objects.get(import_key=12)
        put = self.client.put(
            f"/pvp-runs/cm/{self.cm.id}/day/1/ticket/1",
            {"runners": [{"position": 0, "uma": self.oguri.id, "style": "pace", "trained_uma": linked.id}]},
            format="json",
        )
        self.assertEqual(put.status_code, 200, put.content)

        body = self.run_import(self.item(14)).json()
        self.assertEqual(
            {key: body[key] for key in ("created", "removed", "kept")}, {"created": 1, "removed": 1, "kept": 1}
        )
        linked.refresh_from_db()
        self.assertTrue(linked.missing_from_import)
        self.assertFalse(TrainedUma.objects.filter(import_key=13).exists())
        self.assertEqual(PvpRunRunner.objects.get().trained_uma_id, linked.id)

        # Back in the next file: no longer flagged.
        self.run_import(self.item(12), self.item(14))
        linked.refresh_from_db()
        self.assertFalse(linked.missing_from_import)

    def test_an_import_has_no_count_limit(self):
        response = self.run_import(*[self.item(key) for key in range(1, 301)])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(TrainedUma.objects.filter(source="import").count(), 300)

    def test_a_game_veteran_keeps_the_games_numbers(self):
        self.run_import(self.item(12))
        veteran = TrainedUma.objects.get(import_key=12)
        self.assertEqual(self.client.patch(f"/trained-umas/{veteran.id}", {"speed": 1}, format="json").status_code, 400)
        relabel = self.client.patch(f"/trained-umas/{veteran.id}", {"label": "Ace"}, format="json")
        self.assertEqual(relabel.status_code, 200)

    def test_the_same_game_id_twice_is_refused(self):
        self.assertEqual(self.run_import(self.item(12), self.item(12)).status_code, 400)


class LinkTests(VeteranFixture):

    def member(self, uma, veteran=None, position=0):
        return {"position": position, "uma": uma.id, "style": "pace", "cards": [], "trained_uma": veteran}

    def test_a_team_member_links_a_veteran_of_her_own_outfit(self):
        veteran_id = self.add().json()["id"]
        response = self.client.post(
            "/pvp-teams", self.team_body(self.member(self.oguri, veteran_id)), format="json"
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["members"][0]["trained_uma"], veteran_id)

    def test_a_link_to_another_outfit_or_someone_elses_veteran_is_refused(self):
        veteran_id = self.add().json()["id"]
        rival, _ = auth_client(make_user("rival"))
        for client, member in [
            (self.client, self.member(self.oguri_xmas, veteran_id)),
            (rival, self.member(self.oguri, veteran_id)),
        ]:
            with self.subTest(member=member):
                response = client.post(
                    "/pvp-teams", {"kind": "cm", "event": self.cm.id, "members": [member]}, format="json"
                )
                self.assertEqual(response.status_code, 400, response.content)

    def test_deleting_a_veteran_keeps_the_uma_on_teams_and_runs(self):
        veteran_id = self.add().json()["id"]
        self.client.post("/pvp-teams", self.team_body(self.member(self.oguri, veteran_id)), format="json")
        self.client.put(
            f"/pvp-runs/cm/{self.cm.id}/day/1/ticket/1",
            {"runners": [{"position": 0, "uma": self.oguri.id, "style": "pace", "trained_uma": veteran_id}]},
            format="json",
        )
        self.assertEqual(self.client.delete(f"/trained-umas/{veteran_id}").status_code, 204)
        self.assertIsNone(PvpTeamMember.objects.get().trained_uma_id)
        self.assertEqual(PvpRunRunner.objects.get().uma_id, self.oguri.id)
        self.assertIsNone(PvpRunRunner.objects.get().trained_uma_id)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class NoteTests(VeteranFixture):
    """The site's own note on a veteran (notes/team-trials-plan-3.md, T13): the
    player's text, separate from the game's memo, and never an import's to write."""

    def test_a_hand_entry_takes_a_note_and_every_read_sends_it(self):
        body = self.add(note="Needs more stamina.\nTry Long.").json()
        self.assertEqual(body["note"], "Needs more stamina.\nTry Long.")
        self.assertEqual(self.add().json()["note"], "")
        listed = {veteran["id"]: veteran["note"] for veteran in self.client.get("/trained-umas").json()}
        self.assertEqual(listed[body["id"]], "Needs more stamina.\nTry Long.")
        detail = self.client.get(f"/trained-umas/{body['id']}").json()
        self.assertEqual(detail["note"], "Needs more stamina.\nTry Long.")
        batch = self.client.get("/trained-umas/details", {"ids": str(body["id"])}).json()
        self.assertEqual(batch[0]["note"], "Needs more stamina.\nTry Long.")

    def test_a_note_is_capped(self):
        self.assertEqual(self.add(note="x" * 1000).status_code, 201)
        self.assertEqual(self.add(note="x" * 1001).status_code, 400)
        veteran_id = self.add().json()["id"]
        too_long = self.client.patch(f"/trained-umas/{veteran_id}", {"note": "x" * 1001}, format="json")
        self.assertEqual(too_long.status_code, 400)

    def test_a_game_veteran_takes_a_note_and_still_refuses_its_numbers(self):
        self.run_import(self.item(12, game_data=game_object()))
        veteran = TrainedUma.objects.get(import_key=12)
        response = self.client.patch(f"/trained-umas/{veteran.id}", {"note": "Ace for Mile"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((response.json()["note"], response.json()["memo"]), ("Ace for Mile", "Ace"))
        refused = self.client.patch(f"/trained-umas/{veteran.id}", {"note": "x", "speed": 1}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(
            refused.json()["error"],
            "A veteran from the game keeps the game's numbers. You can change its label and note.",
        )
        veteran.refresh_from_db()
        self.assertEqual((veteran.note, veteran.speed), ("Ace for Mile", STATS["speed"]))

    def test_a_patch_without_a_note_keeps_it(self):
        veteran_id = self.add(note="Keep me").json()["id"]
        self.client.patch(f"/trained-umas/{veteran_id}", {"label": "Main"}, format="json")
        self.assertEqual(TrainedUma.objects.get(id=veteran_id).note, "Keep me")
        self.client.patch(f"/trained-umas/{veteran_id}", {"note": ""}, format="json")
        self.assertEqual(TrainedUma.objects.get(id=veteran_id).note, "")

    def test_an_import_never_writes_a_note_and_a_re_import_keeps_it(self):
        # A note in a file's item is ignored, on a new veteran and on one already here.
        self.run_import(self.item(12, note="from a file"))
        veteran = TrainedUma.objects.get(import_key=12)
        self.assertEqual(veteran.note, "")
        self.client.patch(f"/trained-umas/{veteran.id}", {"note": "Mine"}, format="json")
        body = self.run_import(self.item(12, speed=1150, note="from a file")).json()
        self.assertEqual(body["updated"], 1)
        veteran.refresh_from_db()
        self.assertEqual((veteran.speed, veteran.note), (1150, "Mine"))
        self.assertEqual(body["veterans"][0]["note"], "Mine")

    def test_nobody_else_reads_or_writes_it(self):
        veteran_id = self.add(note="private").json()["id"]
        rival, _ = auth_client(make_user("rival"))
        taken = rival.patch(f"/trained-umas/{veteran_id}", {"note": "mine now"}, format="json")
        self.assertEqual(taken.status_code, 404)
        self.assertEqual(rival.get("/trained-umas/details", {"ids": str(veteran_id)}).json(), [])
        self.assertEqual(TrainedUma.objects.get(id=veteran_id).note, "private")


class LifecycleTests(VeteranFixture):

    def test_veteran_writes_keep_the_public_payload(self):
        APIClient().get("/calculator-data")
        veteran_id = self.add().json()["id"]
        self.run_import(self.item(12))
        self.client.delete(f"/trained-umas/{veteran_id}")
        self.assertIsNotNone(public_payload_cache.read(), "a veteran save dropped /calculator-data")

    def test_deleting_the_account_deletes_its_veterans(self):
        self.add(skills=[{"skill": self.skill.id}])
        self.assertEqual(self.client.delete("/account").status_code, 204)
        self.assertFalse(TrainedUma.objects.exists())
        self.assertFalse(TrainedUmaSkill.objects.exists())

    def test_a_gallery_post_never_carries_a_veteran(self):
        """A post is a plan, not a brag sheet: the snapshot names umas and cards only."""
        veteran_id = self.add().json()["id"]
        cards = [make_card(f"Card {n}", 30000 + n) for n in range(1, 7)]
        deck = [{"slot": slot, "support_card": card.id} for slot, card in enumerate(cards, start=1)]
        members = [
            {"position": position, "uma": uma.id, "style": "pace", "cards": deck,
             "trained_uma": veteran_id if uma == self.oguri else None}
            for position, uma in enumerate([self.oguri, self.maruzensky, make_uma("Gold Ship", 100701)])
        ]
        response = self.client.post("/pvp-teams", self.team_body(*members), format="json")
        team_id = response.json()["id"]
        snapshot = gallery.snapshot_from_team(PvpTeam.objects.get(id=team_id))
        self.assertTrue(all("trained_uma" not in member for member in snapshot))


OWN = 311943848596
OTHER = 206074645533


def game_object(**extra):
    """One veteran's raw game object, in umadump's shape, trimmed."""
    return {
        "viewer_id": OWN, "trained_chara_id": 12, "card_id": 100601, "memo": "Ace", "use_type": 0,
        "owner_viewer_id": 0, "factor_info_array": [{"factor_id": 101, "level": 3}],
        "succession_chara_array": [
            {"position_id": 10, "card_id": 100901, "owner_viewer_id": OWN},
            {"position_id": 20, "card_id": 100101, "owner_viewer_id": OTHER, "owner_trainer_name": "Someone"},
        ],
        "race_result_list": [{"turn": 12, "result_rank": 1}],
        **extra,
    }


class RawGameDataTests(VeteranFixture):
    # DRF's client.generic returns a response; pylint reads Django's stub as a request.
    # pylint: disable=no-member

    def test_strip_keeps_your_id_and_drops_other_players_at_any_depth(self):
        cleaned, borrowed = trained_umas.strip_other_players(game_object())
        self.assertFalse(borrowed)
        self.assertEqual(cleaned["viewer_id"], OWN)
        self.assertEqual(cleaned["succession_chara_array"][0]["owner_viewer_id"], OWN)
        self.assertNotIn("owner_viewer_id", cleaned["succession_chara_array"][1])
        self.assertNotIn("owner_trainer_name", cleaned["succession_chara_array"][1])
        self.assertNotIn(str(OTHER), json.dumps(cleaned))
        # Everything else is kept as given.
        self.assertEqual(cleaned["factor_info_array"], [{"factor_id": 101, "level": 3}])
        self.assertEqual(cleaned["race_result_list"], [{"turn": 12, "result_rank": 1}])

    def test_a_borrowed_veteran_is_kept_and_flagged_without_its_owner(self):
        cleaned, borrowed = trained_umas.strip_other_players(game_object(use_type=1, owner_viewer_id=OTHER))
        self.assertTrue(borrowed)
        self.assertNotIn("owner_viewer_id", cleaned)

    def test_an_import_keeps_the_raw_object_memo_and_flag_but_never_another_players_id(self):
        response = self.run_import(self.item(12, game_data=game_object(use_type=1, owner_viewer_id=OTHER)))
        self.assertEqual(response.status_code, 200, response.content)
        veteran = TrainedUma.objects.get(import_key=12)
        self.assertEqual((veteran.memo, veteran.is_borrowed), ("Ace", True))
        self.assertEqual(veteran.game_data["viewer_id"], OWN)
        self.assertNotIn(str(OTHER), json.dumps(veteran.game_data))

        listed = self.client.get("/trained-umas").json()[0]
        self.assertNotIn("game_data", listed)
        self.assertEqual((listed["memo"], listed["is_borrowed"], listed["has_game_data"]), ("Ace", True, True))
        detail = self.client.get(f"/trained-umas/{veteran.id}").json()
        self.assertEqual(detail["game_data"]["race_result_list"], [{"turn": 12, "result_rank": 1}])

    def test_the_games_lock_is_sent_on_every_read_without_loading_game_data(self):
        self.run_import(
            self.item(12, game_data=game_object(trained_chara_id=12, is_locked=1)),
            self.item(13, game_data=game_object(trained_chara_id=13, is_locked=0)),
            # An older file, or one the key is missing from, reads as unlocked.
            self.item(14, game_data=game_object(trained_chara_id=14)),
        )
        by_hand = self.add().json()
        self.assertIs(by_hand["is_locked"], False)
        # The token and the veterans, then their skills: the lock adds no query,
        # and it is read in SQL, so game_data stays deferred (no query a row).
        with self.assertNumQueries(3):
            veterans = self.client.get("/trained-umas").json()
        listed = {veteran["import_key"]: veteran["is_locked"] for veteran in veterans}
        self.assertEqual(listed, {12: True, 13: False, 14: False, None: False})
        locked = TrainedUma.objects.get(import_key=12)
        self.assertIs(self.client.get(f"/trained-umas/{locked.id}").json()["is_locked"], True)
        batch = self.client.get("/trained-umas/details", {"ids": str(locked.id)}).json()
        self.assertIs(batch[0]["is_locked"], True)

    def test_a_favorite_sends_its_icon_as_the_games_asset_number_and_anything_else_none(self):
        """The lock is the game's favorite; `icon_type` 0..14 picks asset 01..15. Whatever
        else the file holds reads as no icon, and the read stays in SQL."""
        cases = {
            # import_key: (is_locked, icon_type) as the file has them, and the icon sent
            12: ((1, 0), 1),
            13: ((1, 14), 15),
            14: ((1, 7), 8),
            15: ((0, 3), None),      # no favorite: the game keeps an icon_type, it draws none
            16: ((1, 15), None),     # past the fifteen icons
            17: ((1, -1), None),
            18: ((1, "3"), None),    # not a number: never cast
            19: ((1, None), None),
            20: ((1, 2.5), None),
        }
        items = [
            self.item(key, game_data=game_object(trained_chara_id=key, is_locked=locked, icon_type=icon))
            for key, ((locked, icon), _sent) in cases.items()
        ]
        # A favorite from a file with no icon_type at all.
        items.append(self.item(21, game_data=game_object(trained_chara_id=21, is_locked=1)))
        self.assertEqual(self.run_import(*items).status_code, 200)
        by_hand = self.add().json()
        self.assertIsNone(by_hand["favorite_icon"])

        with self.assertNumQueries(3):
            veterans = self.client.get("/trained-umas").json()
        sent = {veteran["import_key"]: veteran["favorite_icon"] for veteran in veterans}
        self.assertEqual(sent, {**{key: icon for key, (_file, icon) in cases.items()}, 21: None, None: None})

        favorite = TrainedUma.objects.get(import_key=13)
        self.assertEqual(self.client.get(f"/trained-umas/{favorite.id}").json()["favorite_icon"], 15)
        batch = self.client.get("/trained-umas/details", {"ids": str(favorite.id)}).json()
        self.assertEqual(batch[0]["favorite_icon"], 15)

    def test_a_veteran_too_large_to_keep_is_refused(self):
        huge = game_object(race_result_list=[{"turn": n, "note": "x" * 100} for n in range(1000)])
        self.assertEqual(self.run_import(self.item(12, game_data=huge)).status_code, 400)
        self.assertFalse(TrainedUma.objects.exists())

    def gzipped(self, body):
        return self.client.generic(
            "POST", "/trained-umas/import", gzip.compress(json.dumps(body).encode()),
            content_type="application/json", HTTP_CONTENT_ENCODING="gzip",
        )

    def test_a_gzipped_import_is_read(self):
        response = self.gzipped({"items": [self.item(12, game_data=game_object())]})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(TrainedUma.objects.get().memo, "Ace")

    def test_a_broken_or_oversized_gzip_is_refused(self):
        broken = self.client.generic(
            "POST", "/trained-umas/import", b"not gzip", content_type="application/json", HTTP_CONTENT_ENCODING="gzip"
        )
        self.assertEqual(broken.status_code, 400)
        with mock.patch.object(trained_uma_view, "IMPORT_MAX_BYTES", 100):
            self.assertEqual(self.gzipped({"items": [self.item(12)]}).status_code, 400)
        self.assertFalse(TrainedUma.objects.exists())

    def test_a_cross_origin_page_may_send_a_gzipped_import(self):
        preflight = self.client.options(
            "/trained-umas/import",
            HTTP_ORIGIN="http://localhost:5173",
            HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
            HTTP_ACCESS_CONTROL_REQUEST_HEADERS="content-encoding,content-type,authorization",
        )
        self.assertIn("content-encoding", preflight.headers.get("access-control-allow-headers", ""))

    def test_the_list_is_newest_trained_first_after_one_import(self):
        """One import saves every row at the same instant; the game's time orders them."""
        self.run_import(
            self.item(1, game_data=game_object(trained_chara_id=1, create_time="2025-08-01 10:00:00")),
            self.item(2, game_data=game_object(trained_chara_id=2, create_time="2026-09-01 10:00:00")),
            self.item(3, game_data=game_object(trained_chara_id=3, create_time="2025-12-01 10:00:00")),
        )
        listed = self.client.get("/trained-umas").json()
        self.assertEqual([veteran["import_key"] for veteran in listed], [2, 3, 1])
        self.assertEqual(listed[0]["trained_at"], "2026-09-01T10:00:00Z")

    def test_an_import_keeps_the_games_grade_beside_the_score(self):
        self.run_import(self.item(12, rank_score=13815, game_data=game_object(rank=14)))
        listed = self.client.get("/trained-umas").json()[0]
        self.assertEqual((listed["rank_score"], listed["rank_grade"]), (13815, 14))

    def test_a_hand_entry_takes_the_score_but_never_invents_a_grade(self):
        body = self.add(rank_score=12000).json()
        self.assertEqual((body["rank_score"], body["rank_grade"]), (12000, None))
        changed = self.client.patch(f"/trained-umas/{body['id']}", {"rank_score": 12500}, format="json").json()
        self.assertEqual(changed["rank_score"], 12500)


class SparkNameTests(VeteranFixture):
    """One veteran's GET names her sparks and her lineage's (trained_umas.spark_names)."""

    def setUp(self):
        super().setUp()
        Spark.objects.bulk_create([
            Spark(id=103, kind="stat", stars=3, name="Speed"),
            Spark(id=3402, kind="aptitude", stars=2, name="Long"),
            Spark(id=1000401, kind="race", stars=1, name="Oka Sho"),
        ])

    def test_her_sparks_and_her_lineages_are_named_and_unknown_ones_left_out(self):
        lineage = [
            {"position_id": 10, "card_id": 100901, "factor_info_array": [{"factor_id": 3402, "level": 0}]},
            {"position_id": 11, "card_id": 100101, "factor_info_array": [{"factor_id": 1000401, "level": 0}]},
        ]
        self.run_import(self.item(12, game_data=game_object(
            factor_info_array=[{"factor_id": 103, "level": 0}, {"factor_id": 999, "level": 0}],
            succession_chara_array=lineage,
        )))
        veteran = TrainedUma.objects.get(import_key=12)
        # The token, the ownership check, the veteran with her skills (two), then
        # ONE query for every spark, however many relatives she has.
        with self.assertNumQueries(5):
            detail = self.client.get(f"/trained-umas/{veteran.id}").json()
        self.assertEqual(detail["sparks"], {
            "103": {"name": "Speed", "kind": "stat", "stars": 3},
            "3402": {"name": "Long", "kind": "aptitude", "stars": 2},
            "1000401": {"name": "Oka Sho", "kind": "race", "stars": 1},
        })
        self.assertNotIn("sparks", self.client.get("/trained-umas").json()[0])

    def test_a_hand_entry_or_a_strange_file_has_no_sparks(self):
        self.assertEqual(trained_umas.spark_names(None), {})
        self.assertEqual(trained_umas.spark_names({
            "factor_info_array": "103", "succession_chara_array": [None, {"factor_info_array": [{"factor_id": True}]}],
        }), {})
        body = self.add().json()
        self.assertEqual(self.client.get(f"/trained-umas/{body['id']}").json()["sparks"], {})


class BatchReadTests(VeteranFixture):
    """GET /trained-umas/details?ids=: many veterans in one request, each as
    GET /trained-umas/<id> serves her, under that route's own access rule."""

    def setUp(self):
        super().setUp()
        # A spark of her own for each of twelve veterans (ids 9001..9012), and
        # one they all share (103), so a per-veteran spark query would show.
        Spark.objects.bulk_create(
            [Spark(id=103, kind="stat", stars=3, name="Speed")]
            + [Spark(id=9000 + n, kind="skill", stars=1, name=f"Spark {n}") for n in range(1, 13)]
        )

    def game_item(self, key, **extra):
        """An import item with skills and game data whose sparks are her own."""
        return self.item(key, game_data=game_object(
            trained_chara_id=key,
            factor_info_array=[{"factor_id": 103, "level": 0}, {"factor_id": 9000 + key, "level": 0}],
            **extra,
        ))

    def import_veterans(self, count):
        """`count` game veterans for the fixture's player; their ids, oldest first."""
        response = self.run_import(*(self.game_item(key) for key in range(1, count + 1)))
        self.assertEqual(response.status_code, 200, response.content)
        return list(TrainedUma.objects.filter(user=self.user).order_by("import_key").values_list("id", flat=True))

    def details(self, ids, client=None):
        return (client or self.client).get("/trained-umas/details", {"ids": ",".join(str(each) for each in ids)})

    def test_each_veteran_is_the_one_veteran_routes_own_answer(self):
        ids = self.import_veterans(3)
        by_hand = self.add().json()["id"]  # no game data: `game_data` null, `sparks` {}
        response = self.details([*ids, by_hand])
        self.assertEqual(response.status_code, 200, response.content)
        batch = response.json()
        self.assertEqual(len(batch), 4)
        for veteran in batch:
            self.assertEqual(veteran, self.client.get(f"/trained-umas/{veteran['id']}").json())
        # Her own spark and the shared one, named: the batch's one spark query serves every veteran.
        first = next(veteran for veteran in batch if veteran["id"] == ids[0])
        self.assertEqual(first["sparks"], {
            "103": {"name": "Speed", "kind": "stat", "stars": 3},
            "9001": {"name": "Spark 1", "kind": "skill", "stars": 1},
        })
        # Newest first, like the list, whatever order was asked.
        listed = self.client.get("/trained-umas").json()
        self.assertEqual([veteran["id"] for veteran in batch], [veteran["id"] for veteran in listed])

    def test_someone_elses_veteran_and_a_missing_one_are_left_out(self):
        mine = self.import_veterans(2)
        rival_user = make_user("rival")
        rival, _ = auth_client(rival_user)
        imported = rival.post(
            "/trained-umas/import", {"items": [self.game_item(7, memo="Rival's own memo")]}, format="json"
        )
        self.assertEqual(imported.status_code, 200, imported.content)
        theirs = TrainedUma.objects.get(user=rival_user).id
        gone = theirs + 1000

        response = self.details([mine[0], theirs, gone, mine[1]])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(sorted(veteran["id"] for veteran in response.json()), sorted(mine))
        # Nothing of the rival's veteran is anywhere in the answer, not just absent from the ids.
        self.assertNotIn("Rival's own memo", response.content.decode())
        # Her spark (9007) was never named for this caller: the one spark query
        # only covers the veterans the ownership rule let through.
        self.assertTrue(all("9007" not in veteran["sparks"] for veteran in response.json()))

        # Asked for ONLY somebody else's and a missing one: an empty list, the same for both,
        # where the one-veteran route answers both with the same 404.
        self.assertEqual(self.details([theirs]).json(), [])
        self.assertEqual(self.details([gone]).json(), [])
        self.assertEqual(self.client.get(f"/trained-umas/{theirs}").status_code, 404)
        # And the other way round: the rival reads their own, never the player's.
        self.assertEqual([veteran["id"] for veteran in self.details([*mine, theirs], client=rival).json()], [theirs])

    def test_a_guest_cannot_reach_it(self):
        ids = self.import_veterans(1)
        self.assertEqual(self.details(ids, client=APIClient()).status_code, 401)

    def test_more_ids_than_the_cap_is_refused(self):
        cap = trained_uma_view.DETAILS_MAX_IDS
        self.assertEqual(cap, 100)
        ids = self.import_veterans(1)
        over = self.details(range(1, cap + 2))
        self.assertEqual(over.status_code, 400)
        self.assertIn("100", over.json()["error"])
        self.assertEqual(self.details(range(1, cap + 1)).status_code, 200)
        # The same id many times is one veteran: it counts once, and comes back once.
        repeated = self.details(ids * (cap + 50))
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual([veteran["id"] for veteran in repeated.json()], ids)

    def test_ids_that_are_not_a_list_of_whole_numbers_are_refused(self):
        self.import_veterans(1)
        for bad in ("abc", "1,abc", "1,,2", "1, 2", "1,", "-1", "1.5", "9" * 19):
            with self.subTest(ids=bad):
                response = self.client.get("/trained-umas/details", {"ids": bad})
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.json())
        # Nothing asked for is nothing answered, and an id far past any real one is just not there.
        self.assertEqual(self.client.get("/trained-umas/details").json(), [])
        self.assertEqual(self.client.get("/trained-umas/details", {"ids": ""}).json(), [])
        huge = self.client.get("/trained-umas/details", {"ids": "9" * 18})
        self.assertEqual((huge.status_code, huge.json()), (200, []))

    def test_the_query_count_is_the_same_for_one_veteran_and_for_many(self):
        ids = self.import_veterans(12)
        # The token, the veterans, their skills (one prefetch), every spark named once.
        with self.assertNumQueries(4):
            one = self.details(ids[:1]).json()
        with self.assertNumQueries(4):
            many = self.details(ids).json()
        self.assertEqual((len(one), len(many)), (1, 12))
        # Each really carried what a per-veteran query would have fetched: skills and her own spark.
        self.assertTrue(all(veteran["skills"] and len(veteran["sparks"]) == 2 for veteran in many))


# Made up, like every id in this file: nobody's account.
STRANGER = 900000000001
STRANGERS_FRIEND = 900000000002


def keys_at_any_depth(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from keys_at_any_depth(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys_at_any_depth(item)


class LookupFixture(VeteranFixture):
    """An early-access player, and a veteran found by her Partner ID."""

    def setUp(self):
        super().setUp()
        self.user.early_access = True
        self.user.save(update_fields=["early_access"])

    def found(self, key=501, game=None, **extra):
        """One item for a looked-up veteran, with her owner still all over the
        game object, as if neither the client nor the page had stripped it."""
        return self.item(key, game_data=game_object(**{
            "viewer_id": STRANGER, "trained_chara_id": key, "owner_viewer_id": 0,
            "create_time": "2026-05-04 03:02:01", "running_style": 3, "rank": 14, **(game or {}),
        }), **extra)

    def look_up(self, item, client=None):
        return (client or self.client).post("/trained-umas/lookup", item, format="json")

    def added(self, item=None):
        response = self.look_up(item or self.found())
        self.assertEqual(response.status_code, 201, response.content)
        return TrainedUma.objects.get(id=response.json()["id"])


class LookupTests(LookupFixture):
    """A veteran found by her Partner ID (notes/partner-lookup-plan.md), added by
    POST /trained-umas/lookup."""

    def test_she_is_saved_with_the_games_numbers_and_no_import_key(self):
        response = self.look_up(self.found())
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        wanted = {
            "uma": self.oguri.id, **STATS, "source": "lookup", "import_key": None, "has_game_data": True,
            "rank_score": 12000, "rank_grade": 14, "running_style": 3, "trained_at": "2026-05-04T03:02:01Z",
            "missing_from_import": False, "is_borrowed": False, "label": "", "note": "",
            "skills": [{"skill": self.skill.id, "level": 2}],
        }
        self.assertEqual({key: body[key] for key in wanted}, wanted)
        self.assertIsNone(TrainedUma.objects.get().imported_at)
        detail = self.client.get(f"/trained-umas/{body['id']}").json()
        self.assertEqual(detail["game_data"]["race_result_list"], [{"turn": 12, "result_rank": 1}])

    def test_nobody_is_left_in_what_is_stored_at_any_depth(self):
        veteran = self.added(self.found(game={
            "viewer_id": STRANGER, "owner_viewer_id": STRANGER, "use_type": 1,
            "memo": "a stranger's words", "is_locked": 1, "icon_type": 4,
            "practice_partner_owner_info": {"owner_name": "Made-up Trainer", "owner_viewer_id": STRANGER},
            "succession_chara_array": [
                {"position_id": 10, "card_id": 100901, "owner_viewer_id": STRANGER, "owner_name": "Made-up Trainer"},
                {"position_id": 20, "card_id": 100101, "owner_viewer_id": STRANGERS_FRIEND,
                 "owner_trainer_name": "Made-up Friend", "deeper": [{"viewer_id": 0}, {"friend_viewer_id": None}]},
            ],
        }))
        stored = json.dumps(veteran.game_data)
        for text in (str(STRANGER), str(STRANGERS_FRIEND), "Made-up", "a stranger's words"):
            self.assertNotIn(text, stored)
        self.assertEqual([key for key in keys_at_any_depth(veteran.game_data) if key.endswith("viewer_id")], [])
        # Whose she is is never stored, and her owner's marks are not the player's.
        self.assertEqual((veteran.is_borrowed, veteran.memo), (False, ""))
        listed = self.client.get("/trained-umas").json()[0]
        self.assertEqual((listed["is_locked"], listed["favorite_icon"]), (False, None))
        # Everything about HER is kept.
        self.assertEqual([row["card_id"] for row in veteran.game_data["succession_chara_array"]], [100901, 100101])
        self.assertEqual(veteran.game_data["trained_chara_id"], 501)

    def test_added_twice_is_one_row(self):
        first = self.added()
        self.client.patch(f"/trained-umas/{first.id}", {"label": "Mine"}, format="json")
        again = self.look_up(self.found())
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual((again.json()["id"], again.json()["label"]), (first.id, "Mine"))
        self.assertEqual(TrainedUma.objects.count(), 1)

    def test_the_account_is_locked_before_looking_for_her(self):
        """What makes two adds at once one row. SQLite has no row locks, so this
        pins the ORDER: the account row is read before the held veterans."""
        item = self.found()
        with CaptureQueriesContext(connection) as queries:
            self.look_up(item)
        reads = [query["sql"] for query in queries if query["sql"].startswith("SELECT")]
        held = next(n for n, sql in enumerate(reads) if 'FROM "calculatorapi_traineduma"' in sql)
        self.assertIn('FROM "calculatorapi_customuser"', reads[held - 1])

    def test_one_already_held_from_a_file_is_the_answer(self):
        self.run_import(self.found(game={"viewer_id": OWN}))
        imported = TrainedUma.objects.get()
        response = self.look_up(self.found())
        self.assertEqual((response.status_code, response.json()["id"]), (200, imported.id))
        self.assertEqual(response.json()["source"], "import")
        imported.refresh_from_db()
        self.assertEqual(imported.game_data["viewer_id"], OWN)  # nothing was written

    def test_her_numbers_are_locked_and_her_label_and_note_are_not(self):
        veteran = self.added()
        for change in ({"speed": 1}, {"skills": []}, {"apt": {"turf": 1}}, {"rank_score": 1}):
            with self.subTest(change=change):
                refused = self.client.patch(f"/trained-umas/{veteran.id}", change, format="json")
                self.assertEqual(refused.status_code, 400)
        changed = self.client.patch(f"/trained-umas/{veteran.id}", {"label": "Ace", "note": "Hers"}, format="json")
        self.assertEqual((changed.status_code, changed.json()["speed"]), (200, STATS["speed"]))

    def test_refusals(self):
        cases = {
            "another id": {**self.found(), "import_key": 502},
            "no game object": self.item(501),
            "no id in it": self.found(game={"trained_chara_id": None}),
            "an id that is no number": self.found(game={"trained_chara_id": "501"}),
            "true is not 1": {**self.found(game={"trained_chara_id": True}), "import_key": 1},
            "unknown uma": {**self.found(), "uma": 9999},
            "unknown skill": self.found(skills=[{"skill": 9999}]),
            "the import's shape": {"items": [self.found()]},
            "a list": [self.found()],
        }
        for name, item in cases.items():
            with self.subTest(name):
                response = self.look_up(item)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIsInstance(response.json()["error"], str)
        self.assertFalse(TrainedUma.objects.exists())

    def test_it_is_early_access_and_signed_in(self):
        rival, _ = auth_client(make_user("rival"))
        response = self.look_up(self.found(), client=rival)
        self.assertEqual(response.status_code, 403)
        self.assertIn("early access", response.json()["error"])
        self.assertEqual(self.look_up(self.found(), client=APIClient()).status_code, 401)
        self.assertFalse(TrainedUma.objects.exists())

    def test_a_match_file_never_links_her_by_the_games_id_alone(self):
        self.added()
        response = self.client.post("/team-trials/matches", {"matches": [{
            "played_at": (timezone.now() - datetime.timedelta(minutes=5)).isoformat(),
            "score": 500000, "races_won": 3, "class_name": "Class 6",
            "runners": [{"race": "mile", "position": 1, "card": 100601, "import_key": 501, "style": "pace",
                         "place": 1, "score": 40000, "base": 30000}],
        }]}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIsNone(TeamTrialsMatchRunner.objects.get().trained_uma_id)


class LookupImportTests(LookupFixture):
    """What an import does with a looked-up veteran: leaves her alone when the
    file lacks her, and turns her row into the import row when it has her."""

    def test_an_import_that_lacks_her_leaves_her_as_she_is(self):
        veteran = self.added()
        body = self.run_import(self.item(12, uma=self.maruzensky)).json()
        self.assertEqual({key: body[key] for key in ("created", "updated", "removed", "kept")},
                         {"created": 1, "updated": 0, "removed": 0, "kept": 0})
        # And one that empties the file's list entirely.
        self.assertEqual(self.run_import().json()["removed"], 1)
        veteran.refresh_from_db()
        self.assertEqual((veteran.source, veteran.missing_from_import), ("lookup", False))

    def link_everywhere(self, veteran):
        """`veteran` in all five places that can link one; the five rows."""
        team = self.client.post("/pvp-teams", self.team_body(
            {"position": 0, "uma": self.oguri.id, "style": "pace", "cards": [], "trained_uma": veteran.id}
        ), format="json")
        self.assertEqual(team.status_code, 201, team.content)
        run = self.client.put(
            f"/pvp-runs/cm/{self.cm.id}/day/1/ticket/1",
            {"runners": [{"position": 0, "uma": self.oguri.id, "style": "pace", "trained_uma": veteran.id}]},
            format="json",
        )
        self.assertEqual(run.status_code, 200, run.content)
        place = {"race": "mile", "uma": self.oguri, "style": "pace"}
        plan = TeamTrialsPlannedRunner.objects.create(user=self.user, key=uuid.uuid4(), **place)
        match = TeamTrialsMatch.objects.create(user=self.user, played_at=timezone.now(), score=1, races_won=1)
        return [
            PvpTeamMember.objects.get(),
            PvpRunRunner.objects.get(),
            TeamTrialsSlot.objects.create(
                lineup=TeamTrialsLineup.objects.create(user=self.user, kind="current"),
                position=1, trained_uma=veteran, **place,
            ),
            TeamTrialsPlannedParent.objects.create(
                planned_runner=plan, position=1, uma=self.oguri, trained_uma=veteran
            ),
            TeamTrialsMatchRunner.objects.create(
                match=match, position=1, card=100601, trained_uma=veteran, place=1, score=1, base=1, **place
            ),
        ]

    def test_an_import_that_has_her_adopts_the_row_and_everything_on_it(self):
        veteran = self.added()
        self.client.patch(f"/trained-umas/{veteran.id}", {"label": "Ace", "note": "For Mile"}, format="json")
        links = self.link_everywhere(veteran)

        body = self.run_import(
            self.item(12, uma=self.maruzensky),
            self.found(game={"viewer_id": OWN, "memo": "my memo", "is_locked": 1, "icon_type": 2},
                       skills=[{"skill": self.other_skill.id, "level": 1}]),
        ).json()
        self.assertEqual((body["created"], body["updated"]), (1, 1))
        veteran.refresh_from_db()
        self.assertEqual((veteran.source, veteran.import_key, veteran.label, veteran.note),
                         ("import", 501, "Ace", "For Mile"))
        self.assertIsNotNone(veteran.imported_at)
        # From here she is the file's: the player's own id and memo, and her skills once.
        self.assertEqual((veteran.game_data["viewer_id"], veteran.memo), (OWN, "my memo"))
        self.assertEqual(list(veteran.skills.values_list("skill_id", flat=True)), [self.other_skill.id])
        for link in links:
            with self.subTest(link=type(link).__name__):
                link.refresh_from_db()
                self.assertEqual(link.trained_uma_id, veteran.id)
        self.assertEqual(TrainedUma.objects.count(), 2)
        # The next import finds her by key, like any other.
        self.assertEqual(self.run_import(self.found(game={"viewer_id": OWN})).json()["updated"], 1)
        # Gone from the file, a logged run keeps her: she is an import now.
        self.assertEqual(self.run_import().json()["kept"], 1)

    def test_the_same_game_id_on_another_accounts_veteran_is_not_her(self):
        """trained_chara_id is unique inside one game account only."""
        veteran = self.added()
        different = {
            "second": self.found(game={"create_time": "2026-05-04 03:02:02"}),
            "stats": self.found(speed=1199),
            "outfit": self.found(uma=self.oguri_xmas),
            "no time": self.found(game={"create_time": None}),
            "no game object": self.item(501),
        }
        for name, item in different.items():
            with self.subTest(name):
                TrainedUma.objects.filter(source="import").delete()
                self.assertEqual(self.run_import(item).json()["created"], 1)
                veteran.refresh_from_db()
                self.assertEqual((veteran.source, veteran.import_key), ("lookup", None))
        # The other way round: the file's 501 is not this 501, so both are kept.
        TrainedUma.objects.filter(source="lookup").delete()
        self.run_import(different["second"])
        self.added()
        self.assertEqual(TrainedUma.objects.count(), 2)

    def test_another_players_rows_are_never_matched(self):
        rival_user = make_user("rival", is_staff=True)
        rival, _ = auth_client(rival_user)
        theirs = self.look_up(self.found(), client=rival).json()["id"]
        self.added()
        self.run_import(self.found(game={"viewer_id": OWN}))
        self.assertEqual(TrainedUma.objects.get(id=theirs).source, "lookup")

    def test_an_import_row_with_her_key_already_leaves_both_rows(self):
        """An old import with no game object can't be matched, so looking her up
        made a second row. The next full file updates the import row and leaves
        the looked-up one, with whatever the player put on it."""
        self.run_import(self.item(501))
        old = TrainedUma.objects.get()
        veteran = self.added()
        self.client.patch(f"/trained-umas/{veteran.id}", {"label": "Ace"}, format="json")
        response = self.run_import(self.found(game={"viewer_id": OWN}))
        self.assertEqual((response.status_code, response.json()["updated"]), (200, 1))
        old.refresh_from_db()
        veteran.refresh_from_db()
        self.assertEqual((old.source, old.import_key), ("import", 501))
        self.assertEqual((veteran.source, veteran.label), ("lookup", "Ace"))
        # Looked up again, the file's row is the answer.
        self.assertEqual(self.look_up(self.found()).json()["id"], old.id)

    def import_queries(self, count, first):
        """How many queries an import of `count` veterans takes when every one
        adopts a looked-up row."""
        items = [self.found(key) for key in range(first, first + count)]
        for item in items:
            self.added(item)
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(self.run_import(*items).json()["updated"], count)
        return len(queries)

    def test_only_the_file_says_which_game_account_the_collection_is(self):
        # game_account.py: a looked-up veteran is anybody's, so alone she never
        # refuses an import, and one refused import leaves her as she was.
        veteran = self.added()
        self.assertEqual(self.run_import(self.item(12, game_data=game_object(trained_chara_id=12))).status_code, 200)
        another = self.item(501, game_data={**self.found()["game_data"], "viewer_id": STRANGERS_FRIEND})
        self.assertEqual(self.run_import(another).json()["code"], "different_account")
        veteran.refresh_from_db()
        self.assertEqual(veteran.source, "lookup")
        # Replacing the account with a file that has her adopts her row.
        replaced = self.client.post(
            "/trained-umas/import", {"items": [another], "replace_account": True}, format="json",
        ).json()
        self.assertEqual({key: replaced[key] for key in ("created", "updated", "removed")},
                         {"created": 0, "updated": 1, "removed": 1})
        veteran.refresh_from_db()
        self.assertEqual((veteran.source, veteran.import_key), ("import", 501))

    def test_adopting_costs_the_same_queries_for_one_and_for_many(self):
        one = self.import_queries(1, first=600)
        # Start again, so the second import also removes nothing.
        TrainedUma.objects.all().delete()
        self.assertEqual(self.import_queries(12, first=700), one)
