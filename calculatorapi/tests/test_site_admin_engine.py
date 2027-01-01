"""Admin mode's engine (calculatorapi/site_admin/engine.py and its routes in
views/site_admin.py): content read and written through the Django admin's own
forms, the version check, delete previews, batches, Undo, pickers, pictures."""

import datetime
import shutil
import tempfile
from io import BytesIO, StringIO

from django.contrib import admin
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from PIL import Image

from calculatorapi.models import (
    AdminChange,
    BannerTimeline,
    BannerUma,
    ChampionsMeeting,
    ClubRank,
    LeagueOfHeroes,
    Plan,
    Skill,
    StoryEvent,
    SupportCard,
    Uma,
    UmaSkill,
    UserPlannedBanner,
)
from calculatorapi.site_admin import registry
from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import _dt, _iso, _predicted, auth_client, make_timeline, make_uma_banner, make_user

UTC = datetime.timezone.utc


def _superuser(username="root"):
    user = make_user(username, is_staff=True)
    user.is_superuser = True
    user.save(update_fields=["is_superuser"])
    return user


def make_skill(name, game_id):
    return Skill.objects.create(
        name=name, game_id=game_id, rarity=1, group_id=game_id // 10, tier=1, icon_id=10011)


# Picture URLs go through default_storage, which is the production bucket
# unless swapped; every engine test reads pictures.
@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class EngineTestCase(CalculatorTestCase):
    """A superuser's API client, and helpers for the routes."""

    def setUp(self):
        self.root = _superuser()
        self.api, _ = auth_client(self.root)

    def read(self, resource, object_id, client=None):
        response = (client or self.api).get(f"/site-admin/{resource}/{object_id}")
        self.assertEqual(response.status_code, 200, response.content[:500])
        return response.json()

    def patch(self, resource, object_id, body, client=None):
        return (client or self.api).patch(f"/site-admin/{resource}/{object_id}", body, format="json")


class SpikeTests(EngineTestCase):
    """The plan's spike: one page with one inline, one with inlines and three
    mixins, and one edited as a grid. If these hold, the engine drives the
    Django admin's own forms."""

    def test_an_uma_reads_and_saves_unchanged(self):
        uma = Uma.objects.create(name="Kitasan Black", game_id=106801, image="umas/Kitasan.png")
        record = self.read("uma", uma.pk)
        self.assertEqual(record["values"]["name"], "Kitasan Black")
        self.assertEqual(record["values"]["image"], "umas/Kitasan.png")
        self.assertEqual(record["fields"]["image"]["type"], "image")
        self.assertTrue(record["fields"]["image"]["pickable"])
        self.assertTrue(record["display"]["image"]["image"].endswith("umas/Kitasan.png"))
        self.assertEqual([inline["prefix"] for inline in record["inlines"]], ["skills"])
        # A save that changes nothing leaves the record as it was, and no row.
        response = self.patch("uma", uma.pk, {"version": record["version"]})
        self.assertEqual(response.status_code, 200, response.content[:800])
        self.assertEqual(response.json()["values"], record["values"])
        self.assertFalse(AdminChange.objects.exists())

    def test_an_uma_saves_a_name_a_picture_and_a_skill_row(self):
        uma = Uma.objects.create(name="Kitasan Black", game_id=106801)
        skill = make_skill("Corner Recovery", 200331)
        record = self.read("uma", uma.pk)
        response = self.patch("uma", uma.pk, {
            "version": record["version"],
            "fields": {"name": "Kitasan Black (New Year)", "image": "umas/Kitasan NY.png"},
            "inlines": {"skills": {"add": [{"fields": {"skill": skill.pk, "source": "unique", "level": 1}}]}},
        })
        self.assertEqual(response.status_code, 200, response.content[:800])
        uma.refresh_from_db()
        self.assertEqual(uma.name, "Kitasan Black (New Year)")
        self.assertEqual(uma.image.name, "umas/Kitasan NY.png")
        self.assertTrue(UmaSkill.objects.filter(uma=uma, skill=skill).exists())
        row = AdminChange.objects.get()
        self.assertEqual(row.source, "site")
        self.assertEqual(row.after["name"], "Kitasan Black (New Year)")
        self.assertEqual([entry["op"] for entry in row.rows], ["add"])

    def test_a_banner_window_saves_its_dates_and_its_banner_rows(self):
        window = make_timeline(name="Kitasan's window", jp_start_date=datetime.datetime(2026, 1, 1, tzinfo=UTC))
        banner = make_uma_banner(timeline=window, name="Kitasan's banner")
        record = self.read("bannertimeline", window.pk)
        self.assertEqual(record["fields"]["global_start_date"]["type"], "datetime")
        self.assertEqual(record["values"]["jp_start_date"], "2026-01-01T00:00:00Z")
        prefixes = [inline["prefix"] for inline in record["inlines"]]
        self.assertEqual(prefixes, ["uma_banners", "support_banners"])
        response = self.patch("bannertimeline", window.pk, {
            "version": record["version"],
            "fields": {"global_start_date": "2026-03-05T22:00:00Z"},
            "inlines": {"uma_banners": {"change": [{"id": banner.pk, "fields": {"is_recommended": True}}]}},
        })
        self.assertEqual(response.status_code, 200, response.content[:800])
        window.refresh_from_db()
        banner.refresh_from_db()
        self.assertEqual(window.global_start_date, datetime.datetime(2026, 3, 5, 22, tzinfo=UTC))
        self.assertTrue(banner.is_recommended)
        self.assertEqual(response.json()["values"]["global_start_date"], "2026-03-05T22:00:00Z")

    def test_a_banner_window_is_placed_against_an_earlier_one(self):
        """The relative offset (notes/relative-offsets-plan.md) through the
        site's editor: the fields read, a rule saves, and the model's clean()
        answers as field errors."""
        earlier = make_timeline(name="Duramente", jp_start_date=datetime.datetime(2026, 2, 1, 22, tzinfo=UTC))
        window = make_timeline(name="Transcend", jp_start_date=datetime.datetime(2026, 2, 15, 22, tzinfo=UTC))
        record = self.read("bannertimeline", window.pk)
        self.assertEqual(record["fields"]["offset_relative_to"]["type"], "one")
        self.assertEqual(record["values"]["offset_own_point"], "end")
        self.assertIn("relative_offset_now", record["display"])

        response = self.patch("bannertimeline", window.pk, {
            "version": record["version"],
            "fields": {"offset_relative_to": earlier.pk, "offset_relative_days": 0},
        })
        self.assertEqual(response.status_code, 200, response.content[:800])
        window.refresh_from_db()
        self.assertEqual(window.offset_relative_to_id, earlier.pk)

        # A rule and a plain number together, and a reference that starts later.
        record = self.read("bannertimeline", window.pk)
        response = self.patch("bannertimeline", window.pk, {
            "version": record["version"], "fields": {"schedule_offset_days": 3},
        })
        self.assertEqual(response.status_code, 400, response.content[:800])
        self.assertIn("fields.schedule_offset_days", [error["path"] for error in response.json()["errors"]])
        record = self.read("bannertimeline", earlier.pk)
        response = self.patch("bannertimeline", earlier.pk, {
            "version": record["version"], "fields": {"offset_relative_to": window.pk},
        })
        self.assertEqual(response.status_code, 400, response.content[:800])
        self.assertIn("fields.offset_relative_to", [error["path"] for error in response.json()["errors"]])

        # The banner the rule points at can't be deleted while the rule stands.
        response = self.api.delete(f"/site-admin/bannertimeline/{earlier.pk}", {"confirm": 1}, format="json")
        self.assertEqual(response.status_code, 400, response.content[:800])

    def test_the_rank_grid_lists_and_saves_a_cell(self):
        rank = ClubRank.objects.create(name="SS", income_amount=400)
        listing = self.api.get("/site-admin/clubrank").json()
        self.assertEqual(listing["editable"], ["income_amount"])
        names = [column["name"] for column in listing["columns"]]
        self.assertEqual(names, ["name", "income_amount"])
        record = self.read("clubrank", rank.pk)
        response = self.patch("clubrank", rank.pk, {
            "version": record["version"], "fields": {"income_amount": 450}})
        self.assertEqual(response.status_code, 200)
        rank.refresh_from_db()
        self.assertEqual(rank.income_amount, 450)


def plan_row(username, banner):
    """A player's planned row on an uma banner."""
    user = make_user(username)
    plan = Plan.objects.create(user=user, name="Main plan", is_active=True)
    return UserPlannedBanner.objects.create(plan=plan, banner_uma=banner, number_of_pulls=10)


class GateTests(EngineTestCase):
    """Who reaches the routes at all: the same 404 for every refusal."""

    def test_a_player_gets_404_everywhere(self):
        player, _ = auth_client(make_user("player"))
        for path in ("/site-admin/schema", "/site-admin/uma", "/site-admin/changes"):
            self.assertEqual(player.get(path).status_code, 404, path)

    def test_signed_out_is_refused(self):
        self.assertEqual(self.client.get("/site-admin/schema").status_code, 401)

    @override_settings(SITE_ADMIN_ENABLED=False)
    def test_the_kill_switch_hides_every_route(self):
        self.assertEqual(self.api.get("/site-admin/schema").status_code, 404)
        self.assertEqual(self.api.get("/site-admin/uma").status_code, 404)

    def test_people_settings_and_the_gate_are_not_resources_yet(self):
        # Tier B waits for the unlock (release 3); tier C never comes.
        for resource in ("customuser", "calculationconstants", "plan", "patreonsupporter", "group", "nothing"):
            self.assertEqual(self.api.get(f"/site-admin/{resource}").status_code, 404, resource)

    def test_the_schema_lists_what_this_account_can_open(self):
        schema = self.api.get("/site-admin/schema").json()
        names = {item["name"] for item in schema["resources"]}
        self.assertIn("uma", names)
        self.assertNotIn("customuser", names)
        uma = next(item for item in schema["resources"] if item["name"] == "uma")
        self.assertEqual(uma["section"], "content")
        self.assertEqual(uma["can"], {"view": True, "add": True, "change": True, "delete": True})

    def test_the_schema_carries_the_overhauls_pages_and_groups(self):
        # Beside the old keys, which the live web still reads (registry.py).
        schema = self.api.get("/site-admin/schema").json()
        self.assertEqual(schema["sections"], ["today", "content", "site", "history"])
        self.assertEqual(schema["pages"], ["today", "schedule", "library", "lab", "history"])
        self.assertEqual(
            [group["label"] for group in schema["groups"]],
            ["Banners", "Events", "Characters", "PvP", "Income", "Site"])
        banners = schema["groups"][0]
        self.assertEqual(
            banners["resources"], ["bannertimeline", "banneruma", "bannersupport", "bannerstepup", "gamegacha"])
        # The constants are tier B: no resource yet, so not in their group's list.
        income = next(group for group in schema["groups"] if group["key"] == "income")
        self.assertNotIn("calculationconstants", income["resources"])
        uma = next(item for item in schema["resources"] if item["name"] == "uma")
        self.assertEqual((uma["page"], uma["group"]), ("library", "characters"))
        self.assertEqual(uma["count"], Uma.objects.count())


class PermissionParityTests(EngineTestCase):
    """An account does on the site exactly what the Django admin lets it."""

    def setUp(self):
        super().setUp()
        call_command("create_content_editor_group", stdout=StringIO())
        self.pvp_group = Group.objects.create(name="PvP")
        from django.contrib.auth.models import Permission  # pylint: disable=import-outside-toplevel
        self.pvp_group.permissions.set(Permission.objects.filter(
            content_type__app_label="calculatorapi",
            content_type__model__in=["pvpguide", "championsmeeting", "leagueofheroes"],
            codename__regex=r"^(view|change)_",
        ))

    def account(self, username, group=None, staff=True):
        user = make_user(username, is_staff=staff)
        if group:
            user.groups.add(Group.objects.get(name=group))
        return user

    def test_the_schema_matches_the_django_admins_own_answers(self):
        from django.test import RequestFactory  # pylint: disable=import-outside-toplevel
        for user in (self.root, self.account("editor", "Content editors"), self.account("pvp", "PvP")):
            client, _ = auth_client(user)
            schema = {item["name"]: item["can"] for item in client.get("/site-admin/schema").json()["resources"]}
            request = RequestFactory().get("/")
            request.user = user
            for model, model_admin in admin.site._registry.items():  # pylint: disable=protected-access
                name = registry.resource_name(model)
                if name not in schema:
                    continue
                self.assertEqual(schema[name]["change"], model_admin.has_change_permission(request), (user, name))
                self.assertEqual(schema[name]["add"], model_admin.has_add_permission(request), (user, name))

    def test_the_pvp_group_edits_events_and_not_umas(self):
        client, _ = auth_client(self.account("pvp", "PvP"))
        self.assertEqual(client.get("/site-admin/championsmeeting").status_code, 200)
        self.assertEqual(client.get("/site-admin/uma").status_code, 404)

    def test_staff_with_no_permissions_open_nothing(self):
        client, _ = auth_client(self.account("bare"))
        self.assertEqual(client.get("/site-admin/uma").status_code, 404)
        self.assertEqual(client.get("/site-admin/schema").json()["resources"], [])


class RoundTripTests(EngineTestCase):
    """Every content resource reads, and saves unchanged with nothing moving."""

    def test_every_content_record_saves_unchanged(self):
        from calculatorapi.tests import factories  # pylint: disable=import-outside-toplevel
        window = factories.make_timeline()
        factories.make_uma_banner(timeline=window)
        factories.make_support_banner(timeline=window)
        factories.make_step_up_banner(timeline=window)
        cm = factories.make_champions_meeting()
        factories.make_league_of_heroes()
        factories.make_daily_legend_race(banner_timeline=window)
        from calculatorapi.models import PvpGuide  # pylint: disable=import-outside-toplevel
        PvpGuide.objects.create(champions_meeting=cm, visibility="private")
        SupportCard.objects.create(name="Kitasan Black", game_id=30028)
        factories.make_scenario(banner_timeline=window)
        factories.make_anniversary_event()
        Uma.objects.create(name="Kitasan Black", game_id=106801)
        make_skill("Corner Recovery", 200331)
        schema = self.api.get("/site-admin/schema").json()["resources"]
        covered = []
        for item in schema:
            model = registry.resource_model(item["name"])
            obj = model._default_manager.order_by("pk").first()  # pylint: disable=protected-access
            if obj is None:
                continue
            with self.subTest(resource=item["name"]):
                record = self.read(item["name"], obj.pk)
                if not record["can"]["change"]:
                    continue
                response = self.patch(item["name"], obj.pk, {"version": record["version"]})
                self.assertEqual(response.status_code, 200, response.content[:600])
                self.assertEqual(response.json()["values"], record["values"])
                covered.append(item["name"])
        self.assertFalse(AdminChange.objects.exists(), list(AdminChange.objects.values("object_label", "after")))
        self.assertGreaterEqual(len(covered), 19, covered)  # 20 until GameEvent went (2026-12-02)

    def test_every_content_add_form_reads(self):
        schema = self.api.get("/site-admin/schema").json()["resources"]
        for item in schema:
            if item["can"]["add"]:
                with self.subTest(resource=item["name"]):
                    response = self.api.get(f"/site-admin/{item['name']}/new")
                    self.assertEqual(response.status_code, 200, response.content[:400])


class AddAndDeleteTests(EngineTestCase):
    """The owner's named cases: umas, cards, skills, CMs and LoHs, added and
    removed from the site."""

    def create(self, resource, fields):
        response = self.api.post(f"/site-admin/{resource}", {"fields": fields}, format="json")
        self.assertEqual(response.status_code, 201, response.content[:800])
        return response.json()

    def delete(self, resource, object_id):
        preview = self.api.get(f"/site-admin/{resource}/{object_id}/delete").json()
        refused = self.api.delete(f"/site-admin/{resource}/{object_id}", {"confirm": 0}, format="json")
        self.assertEqual(refused.status_code, 409)
        response = self.api.delete(
            f"/site-admin/{resource}/{object_id}", {"confirm": preview["total"]}, format="json")
        self.assertEqual(response.status_code, 200, response.content[:400])

    def test_an_uma(self):
        record = self.create("uma", {"name": "Durandal", "game_id": 109901})
        self.assertTrue(Uma.objects.filter(name="Durandal").exists())
        self.delete("uma", record["id"])
        self.assertFalse(Uma.objects.filter(name="Durandal").exists())
        self.assertEqual(
            list(AdminChange.objects.order_by("id").values_list("action", "source")),
            [("add", "site"), ("delete", "site")],
        )

    def test_a_support_card(self):
        record = self.create("supportcard", {"name": "Kitasan Black", "game_id": 30028})
        self.delete("supportcard", record["id"])
        self.assertFalse(SupportCard.objects.exists())

    def test_a_skill(self):
        record = self.create("skill", {"name": "Groundwork", "rarity": 1, "group_id": 20001, "tier": 1,
                                       "icon_id": 10011, "game_id": 200012})
        self.delete("skill", record["id"])
        self.assertFalse(Skill.objects.filter(name="Groundwork").exists())

    def test_a_champions_meeting_and_a_league_of_heroes(self):
        course = {"track": "Tokyo", "surface_type": "Turf", "distance": "Mile", "length": "1600m",
                  "track_condition": "Firm", "season": "Spring", "weather": "Sunny", "direction": "Left"}
        cm = self.create("championsmeeting", {"name": "Taurus Cup", "cm_number": 7, **course})
        self.assertTrue(ChampionsMeeting.objects.filter(name="Taurus Cup").exists())
        self.delete("championsmeeting", cm["id"])
        loh = self.create("leagueofheroes", {"name": "League 3", "loh_number": 3})
        self.assertTrue(LeagueOfHeroes.objects.filter(name="League 3").exists())
        self.delete("leagueofheroes", loh["id"])

    def test_a_refused_add_says_which_field(self):
        response = self.api.post("/site-admin/clubrank", {"fields": {"name": "X", "income_amount": "lots"}},
                                 format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["errors"][0]["path"], "fields.income_amount")


class ConflictTests(EngineTestCase):
    """Two people on one record."""

    def test_an_old_version_gets_409_and_the_current_record(self):
        rank = ClubRank.objects.create(name="SS", income_amount=400)
        record = self.read("clubrank", rank.pk)
        self.patch("clubrank", rank.pk, {"version": record["version"], "fields": {"income_amount": 450}})
        response = self.patch("clubrank", rank.pk, {"version": record["version"], "fields": {"name": "SS+"}})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["current"]["values"]["income_amount"], 450)
        rank.refresh_from_db()
        self.assertEqual(rank.name, "SS")

    def test_a_row_changed_by_someone_else_is_a_conflict_too(self):
        window = make_timeline()
        banner = make_uma_banner(timeline=window)
        record = self.read("bannertimeline", window.pk)
        banner.free_pulls = 10
        banner.save()
        response = self.patch("bannertimeline", window.pk, {"version": record["version"],
                                                            "fields": {"name": "Renamed"}})
        self.assertEqual(response.status_code, 409)

    def test_a_field_the_page_shows_read_only_is_refused(self):
        uma = Uma.objects.create(name="Kitasan Black")
        record = self.read("uma", uma.pk)
        locked = [name for name, spec in record["fields"].items() if spec["locked"]]
        self.assertTrue(locked)
        response = self.patch("uma", uma.pk, {"version": record["version"], "fields": {locked[0]: "x"}})
        self.assertEqual(response.status_code, 400)


class RemovalTests(EngineTestCase):
    """Deleting, and removing a row other records hang off."""

    def setUp(self):
        super().setUp()
        self.window = make_timeline()
        self.banner = make_uma_banner(timeline=self.window)
        plan_row("player_one", self.banner)
        plan_row("player_two", self.banner)

    def test_the_delete_preview_counts_the_players_rows(self):
        preview = self.api.get(f"/site-admin/bannertimeline/{self.window.pk}/delete").json()
        counts = {row["label"]: row["count"] for row in preview["counts"]}
        self.assertEqual(counts["user planned banners"], 2)
        self.assertEqual(preview["players"], 2)

    def test_removing_a_banner_from_its_window_waits_for_the_count(self):
        record = self.read("bannertimeline", self.window.pk)
        body = {"version": record["version"], "inlines": {"uma_banners": {"delete": [self.banner.pk]}}}
        response = self.patch("bannertimeline", self.window.pk, body)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["code"], "confirm_removals")
        self.assertTrue(BannerUma.objects.filter(pk=self.banner.pk).exists())
        self.assertEqual(UserPlannedBanner.objects.count(), 2)

        body["confirm_removals"] = response.json()["preview"]["others"]
        response = self.patch("bannertimeline", self.window.pk, body)
        self.assertEqual(response.status_code, 200, response.content[:400])
        self.assertFalse(BannerUma.objects.filter(pk=self.banner.pk).exists())
        self.assertEqual(UserPlannedBanner.objects.count(), 0)
        self.assertNotEqual(AdminChange.objects.get().undo_blocked, "")


class BatchTests(EngineTestCase):
    def test_a_batch_that_fails_on_its_last_write_writes_nothing(self):
        rank = ClubRank.objects.create(name="SS", income_amount=400)
        version = self.read("clubrank", rank.pk)["version"]
        response = self.api.post("/site-admin/batch", {"writes": [
            {"op": "update", "resource": "clubrank", "id": rank.pk,
             "body": {"version": version, "fields": {"income_amount": 450}}},
            {"op": "create", "resource": "clubrank", "body": {"fields": {"name": "X", "income_amount": "lots"}}},
        ]}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["index"], 1)
        rank.refresh_from_db()
        self.assertEqual(rank.income_amount, 400)
        self.assertFalse(AdminChange.objects.exists())

    def test_a_later_write_can_name_what_an_earlier_one_made(self):
        window = make_timeline()
        version = self.read("bannertimeline", window.pk)["version"]
        response = self.api.post("/site-admin/batch", {"writes": [
            {"op": "create", "resource": "uma", "body": {"fields": {"name": "Durandal"}}},
            {"op": "update", "resource": "bannertimeline", "id": window.pk,
             "body": {"version": version, "fields": {"name": "Durandal's window"}}},
        ]}, format="json")
        self.assertEqual(response.status_code, 200, response.content[:400])
        rows = AdminChange.objects.all()
        self.assertEqual(rows.count(), 2)
        self.assertEqual(len({row.batch for row in rows}), 1)


class UndoTests(EngineTestCase):
    def change_rank(self, rank, **fields):
        version = self.read("clubrank", rank.pk)["version"]
        response = self.patch("clubrank", rank.pk, {"version": version, "fields": fields})
        self.assertEqual(response.status_code, 200)
        return AdminChange.objects.latest("id")

    def test_undo_puts_the_old_value_back_and_says_so(self):
        rank = ClubRank.objects.create(name="SS", income_amount=400)
        change = self.change_rank(rank, income_amount=450)
        response = self.api.post(f"/site-admin/changes/{change.pk}/revert")
        self.assertEqual(response.status_code, 200, response.content[:400])
        rank.refresh_from_db()
        self.assertEqual(rank.income_amount, 400)
        undo = AdminChange.objects.latest("id")
        self.assertEqual((undo.action, undo.reverts_id), ("revert", change.pk))
        again = self.api.post(f"/site-admin/changes/{change.pk}/revert")
        self.assertEqual(again.status_code, 409)

    def test_a_save_names_the_trail_row_it_wrote_and_a_no_op_names_none(self):
        rank = ClubRank.objects.create(name="SS", income_amount=400)
        version = self.read("clubrank", rank.pk)["version"]
        saved = self.patch("clubrank", rank.pk, {"version": version, "fields": {"income_amount": 450}}).json()
        self.assertEqual(saved["saved_change"], AdminChange.objects.latest("id").pk)
        # Saving the same value again changes nothing, so writes no row to undo.
        again = self.patch("clubrank", rank.pk, {"version": saved["version"], "fields": {"income_amount": 450}}).json()
        self.assertIsNone(again["saved_change"])

    def test_undo_refuses_to_overwrite_a_later_edit(self):
        rank = ClubRank.objects.create(name="SS", income_amount=400)
        change = self.change_rank(rank, income_amount=450)
        self.change_rank(rank, income_amount=500)
        response = self.api.post(f"/site-admin/changes/{change.pk}/revert")
        self.assertEqual(response.status_code, 409)
        rank.refresh_from_db()
        self.assertEqual(rank.income_amount, 500)

    def test_undo_puts_a_removed_row_back(self):
        uma = Uma.objects.create(name="Kitasan Black")
        skill = make_skill("Corner Recovery", 200331)
        row = UmaSkill.objects.create(uma=uma, skill=skill, source="unique", level=1)
        version = self.read("uma", uma.pk)["version"]
        self.patch("uma", uma.pk, {"version": version, "inlines": {"skills": {"delete": [row.pk]}}})
        self.assertFalse(UmaSkill.objects.exists())
        change = AdminChange.objects.latest("id")
        response = self.api.post(f"/site-admin/changes/{change.pk}/revert")
        self.assertEqual(response.status_code, 200, response.content[:600])
        self.assertTrue(UmaSkill.objects.filter(uma=uma, skill=skill, source="unique").exists())

    def test_a_delete_cannot_be_undone(self):
        rank = ClubRank.objects.create(name="SS", income_amount=400)
        self.api.delete(f"/site-admin/clubrank/{rank.pk}", {"confirm": 1}, format="json")
        change = AdminChange.objects.get(action="delete")
        response = self.api.post(f"/site-admin/changes/{change.pk}/revert")
        self.assertEqual(response.status_code, 400)

    def test_the_trail_lists_content_changes_only(self):
        rank = ClubRank.objects.create(name="SS", income_amount=400)
        self.change_rank(rank, income_amount=450)
        listing = self.api.get("/site-admin/changes").json()
        self.assertEqual(listing["count"], 1)
        self.assertEqual(listing["results"][0]["by"], self.root.username)
        self.assertTrue(listing["results"][0]["is_you"])

    def test_a_change_names_its_fields_as_the_admin_words_them(self):
        rank = ClubRank.objects.create(name="SS", income_amount=400)
        self.change_rank(rank, income_amount=450)
        change = self.api.get("/site-admin/changes").json()["results"][0]
        # The key is the column's; the label is the form's, so a rename in the
        # Django admin reaches History with nothing to change on the site.
        expected = str(ClubRank._meta.get_field("income_amount").verbose_name)  # pylint: disable=protected-access
        self.assertEqual(change["labels"], {"income_amount": expected[:1].upper() + expected[1:]})

    def test_history_filters_narrow_and_never_widen(self):
        rank = ClubRank.objects.create(name="SS", income_amount=400)
        self.change_rank(rank, income_amount=450)
        uma = Uma.objects.create(name="Kitasan Black", game_id=106801)
        record = self.read("uma", uma.pk)
        self.patch("uma", uma.pk, {"version": record["version"], "fields": {"purpose": "Front runner"}})

        def count(query):
            return self.api.get(f"/site-admin/changes{query}").json()["count"]

        self.assertEqual(count(""), 2)
        self.assertEqual(count("?q=kitasan"), 1)
        self.assertEqual(count(f"?by={self.root.username}"), 2)
        self.assertEqual(count("?by=nobody"), 0)
        self.assertEqual(count("?source=site"), 2)
        self.assertEqual(count("?source=django"), 0)
        self.assertEqual(count("?since=2000-01-01"), 2)
        self.assertEqual(count("?since=2999-01-01"), 0)
        # A date that is not a date matches nothing, it is not ignored.
        self.assertEqual(count("?since=yesterday"), 0)


class ListTests(EngineTestCase):
    def test_a_banner_list_answers_for_the_ids_on_a_page_with_planned_by(self):
        # "Figures on the page" reads the count from here (notes/admin-overhaul-plan.md):
        # the Django admin's own Planned by column, for the banners a page draws.
        # No route of its own, so there is one way to count and one gate.
        window = make_timeline()
        wanted = make_uma_banner(timeline=window, name="Wanted")
        make_uma_banner(timeline=window, name="Other")
        answer = self.api.get(f"/site-admin/banneruma?id__in={wanted.pk}").json()
        self.assertEqual([row["id"] for row in answer["rows"]], [wanted.pk])
        names = [column["name"] for column in answer["columns"]]
        self.assertEqual(answer["rows"][0]["cells"][names.index("planned_by")], "0 users")

    def test_a_list_asks_the_same_number_of_queries_for_5_rows_or_25(self):
        window = make_timeline()
        for index in range(5):
            make_uma_banner(timeline=window, name=f"Banner {index}")
        with CaptureQueriesContext(connection) as few:
            self.assertEqual(self.api.get("/site-admin/banneruma").status_code, 200)
        for index in range(5, 25):
            make_uma_banner(timeline=window, name=f"Banner {index}")
        with CaptureQueriesContext(connection) as many:
            self.assertEqual(self.api.get("/site-admin/banneruma").status_code, 200)
        self.assertEqual(len(few.captured_queries), len(many.captured_queries))

    def test_search_filters_and_columns_come_from_the_admin_page(self):
        Uma.objects.create(name="Kitasan Black")
        Uma.objects.create(name="Durandal")
        listing = self.api.get("/site-admin/uma", {"q": "Kita"}).json()
        self.assertEqual([row["label"] for row in listing["rows"]], ["Kitasan Black"])
        self.assertTrue(listing["search"])
        self.assertTrue(listing["filters"])

    def test_a_bad_filter_is_a_400(self):
        self.assertEqual(self.api.get("/site-admin/uma", {"nonsense__in": "x"}).status_code, 400)


class PickerTests(EngineTestCase):
    def test_a_picker_searches_like_the_admins_autocomplete(self):
        Uma.objects.create(name="Kitasan Black", image="umas/Kitasan.png")
        Uma.objects.create(name="Durandal")
        results = self.api.get("/site-admin/pick/uma", {"q": "kita"}).json()["results"]
        self.assertEqual([row["label"] for row in results], ["Kitasan Black"])
        self.assertTrue(results[0]["image"].endswith("Kitasan.png"))


class ActionTests(EngineTestCase):
    def test_a_list_action_runs_and_leaves_its_rows(self):
        from calculatorapi.models import PvpGuide  # pylint: disable=import-outside-toplevel
        from calculatorapi.tests.factories import make_champions_meeting  # pylint: disable=import-outside-toplevel
        guide = PvpGuide.objects.create(champions_meeting=make_champions_meeting(), visibility="private")
        response = self.api.post("/site-admin/pvpguide/actions/make_public_selected",
                                 {"ids": [guide.pk]}, format="json")
        self.assertEqual(response.status_code, 200, response.content[:400])
        self.assertEqual(response.json()["messages"], ["1 guide(s) set to Public."])
        guide.refresh_from_db()
        self.assertEqual(guide.visibility, "public")
        row = AdminChange.objects.get()
        self.assertEqual((row.source, row.action), ("site", "make_public_selected"))

    def test_delete_selected_is_not_an_action_here(self):
        response = self.api.post("/site-admin/uma/actions/delete_selected", {"ids": [1]}, format="json")
        self.assertEqual(response.status_code, 404)


def _png(width=4, height=4):
    buffer = BytesIO()
    Image.new("RGBA", (width, height), (255, 0, 0, 255)).save(buffer, "PNG")
    return buffer.getvalue()


class PictureTests(EngineTestCase):
    """Uploads go to a temporary folder: default storage is the production
    bucket unless a test swaps it."""

    @classmethod
    def setUpClass(cls):
        cls._media = tempfile.mkdtemp()
        cls._overrides = override_settings(STORAGES=PLAIN_TEST_STORAGES, MEDIA_ROOT=cls._media)
        cls._overrides.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._overrides.disable()
        shutil.rmtree(cls._media, ignore_errors=True)

    def upload(self, prefix, name, content):
        return self.api.post("/site-admin/images", {
            "prefix": prefix, "file": SimpleUploadedFile(name, content)}, format="multipart")

    def test_an_upload_lands_in_its_folder_and_comes_back_as_a_key(self):
        response = self.upload("umas/", "Durandal.png", _png())
        self.assertEqual(response.status_code, 201, response.content[:400])
        self.assertTrue(response.json()["key"].startswith("umas/Durandal"))

    def test_layered_art_is_stored_as_lossless_webp(self):
        response = self.upload("umas_layered/foreground/", "Durandal.png", _png())
        self.assertTrue(response.json()["key"].endswith(".webp"))

    def test_not_a_picture_and_not_a_folder_are_refused(self):
        self.assertEqual(self.upload("umas/", "notes.png", b"not an image").status_code, 400)
        self.assertEqual(self.upload("../secrets/", "x.png", _png()).status_code, 400)


class ThrottleTests(EngineTestCase):
    """The write budget is spent by writes alone: reading the library and
    opening records never brings an editor closer to a refused Save."""

    def test_reads_never_spend_the_write_budget(self):
        from unittest import mock  # pylint: disable=import-outside-toplevel
        from calculatorapi.views.site_admin import SiteAdminWriteThrottle  # pylint: disable=import-outside-toplevel
        rank = ClubRank.objects.create(name="SS", income_amount=400)
        with mock.patch.object(SiteAdminWriteThrottle, "rate", "2/hour", create=True):
            for _ in range(5):
                self.assertEqual(self.api.get("/site-admin/clubrank").status_code, 200)
                self.read("clubrank", rank.pk)
            for amount in (410, 420):
                version = self.read("clubrank", rank.pk)["version"]
                response = self.patch("clubrank", rank.pk, {"version": version, "fields": {"income_amount": amount}})
                self.assertEqual(response.status_code, 200)
            version = self.read("clubrank", rank.pk)["version"]
            response = self.patch("clubrank", rank.pk, {"version": version, "fields": {"income_amount": 430}})
            self.assertEqual(response.status_code, 429)


class SourceNotesTests(EngineTestCase):
    """Links and notes on windows, CMs and LoHs (models/source_notes.py):
    edited in both admins, never on a public route."""

    SOURCE_FIELDS = {"jp_link", "global_link", "extra_links", "editor_notes"}

    def test_a_window_saves_its_sources_and_notes(self):
        window = make_timeline()
        record = self.read("bannertimeline", window.pk)
        self.assertIn("Sources and notes", [section["title"] for section in record["layout"]])
        response = self.patch("bannertimeline", window.pk, {"version": record["version"], "fields": {
            "jp_link": "https://umamusume.jp/news/1",
            "extra_links": [{"label": "Sheet", "url": "https://docs.google.com/spreadsheets/d/x"}],
            "editor_notes": "Dates from the JP stream.",
        }})
        self.assertEqual(response.status_code, 200, response.content[:400])
        window.refresh_from_db()
        self.assertEqual(window.extra_links, [{"label": "Sheet", "url": "https://docs.google.com/spreadsheets/d/x"}])
        self.assertEqual(len(window.source_list()), 2)

    def test_an_admin_opens_a_source_exactly_as_it_was_saved(self):
        # Django would put "=" after a wiki's bare page name, which is another page.
        page = "https://example.com/index.php?%E3%82%BF%E3%82%A6%E3%83%A9%E3%82%B9%E6%9D%AF"
        for model in (BannerTimeline, ChampionsMeeting, LeagueOfHeroes, StoryEvent):
            with self.subTest(model=model.__name__):
                model_admin = admin.site._registry[model]  # pylint: disable=protected-access
                box = model_admin.formfield_for_dbfield(model._meta.get_field("jp_link"), None).widget
                self.assertIn(f'<a href="{page}"', box.render("jp_link", page))
                self.assertNotIn("<a ", box.render("jp_link", "javascript:alert(1)"))

    def test_every_list_has_a_jp_and_a_global_link(self):
        for model in (BannerTimeline, ChampionsMeeting, LeagueOfHeroes, StoryEvent):
            with self.subTest(model=model.__name__):
                model_admin = admin.site._registry[model]  # pylint: disable=protected-access
                columns = list(model_admin.list_display)
                at = columns.index("jp_source")
                self.assertEqual(columns[at + 1], "global_source")
                row = model(jp_link="https://example.com/?page")
                self.assertIn('<a href="https://example.com/?page" target="_blank"', model_admin.jp_source(row))
                self.assertEqual(model_admin.global_source(row), "–")

    def test_the_read_and_the_list_carry_the_links_for_the_site(self):
        window = make_timeline()
        window.jp_link = "https://umamusume.jp/news/1"
        window.extra_links = [{"label": "", "url": "https://example.com/a"}]
        window.save()
        record = self.read("bannertimeline", window.pk)
        # The extra links are drawn as label and address rows, not a JSON box.
        self.assertEqual(record["fields"]["extra_links"]["type"], "links")
        expected = [
            {"label": "JP source", "url": "https://umamusume.jp/news/1"},
            {"label": "Link", "url": "https://example.com/a"},
        ]
        self.assertEqual(record["sources"], expected)
        rows = self.api.get("/site-admin/bannertimeline").json()["rows"]
        self.assertEqual(next(row for row in rows if row["id"] == window.pk)["sources"], expected)
        # A table without SourceNotes carries no key at all.
        Uma.objects.create(name="Kitasan Black", game_id=106801)
        self.assertNotIn("sources", self.api.get("/site-admin/uma").json()["rows"][0])
        self.assertNotIn("sources", self.read("uma", Uma.objects.get(game_id=106801).pk))

    def test_a_link_that_is_not_a_web_address_is_refused_at_its_field(self):
        cm = ChampionsMeeting.objects.create(name="Taurus Cup", cm_number=7)
        record = self.read("championsmeeting", cm.pk)
        response = self.patch("championsmeeting", cm.pk, {"version": record["version"], "fields": {
            "extra_links": [{"label": "Oops", "url": "javascript:alert(1)"}],
        }})
        self.assertEqual(response.status_code, 400)
        # (A bare CM also lacks its required track details; those are refused too.)
        self.assertIn("fields.extra_links", [error["path"] for error in response.json()["errors"]])

    def test_the_public_payload_never_carries_them(self):
        window = make_timeline()
        window.editor_notes = "Private."
        window.jp_link = "https://example.com/jp"
        window.save()
        from calculatorapi.tests.factories import make_champions_meeting, make_league_of_heroes  # pylint: disable=import-outside-toplevel
        make_champions_meeting()
        make_league_of_heroes()
        payload = self.client.get("/calculator-data").json()
        for key in ("banner_timeline_data", "champions_meeting_data", "league_of_heroes_event_data"):
            for row in payload[key]:
                self.assertFalse(self.SOURCE_FIELDS & set(row), key)
        self.assertNotIn("Private.", self.client.get("/calculator-data").content.decode())


class EffectiveDateListTests(EngineTestCase):
    """The banner, CM and LoH lists carry the dates the SITE shows (admin.py
    EffectiveDatesMixin): a predicted row has them too, and the list sorts and
    filters on them through the Django admin's own query parameters."""

    def setUp(self):
        super().setUp()
        # The anchor: the newest confirmed window, JP and global both known.
        self.anchor_global = _dt(2026, 11, 4, 22)
        self.confirmed = make_timeline(
            "Confirmed", jp_start_date=_dt(2023, 1, 20, 22), jp_end_date=_dt(2023, 1, 30, 21, 59, 59),
            global_start_date=self.anchor_global, global_end_date=_dt(2026, 11, 14, 21, 59, 59))
        # 40 JP days later, global not announced: the site predicts it.
        self.predicted = make_timeline(
            "Predicted", jp_start_date=_dt(2023, 3, 1, 22), jp_end_date=_dt(2023, 3, 11, 21, 59, 59))

    def rows(self, query=""):
        answer = self.api.get(f"/site-admin/bannertimeline{query}").json()
        names = [column["name"] for column in answer["columns"]]
        return answer, [dict(zip(names, row["cells"]), label=row["label"]) for row in answer["rows"]]

    def test_a_predicted_row_has_the_date_the_site_shows(self):
        _, rows = self.rows()
        by_name = {row["label"]: row for row in rows}
        self.assertEqual(by_name["Predicted"]["global_dates_status"], "Predicted")
        self.assertEqual(by_name["Predicted"]["starts"], _iso(_predicted(self.anchor_global, 40)))
        self.assertEqual(by_name["Confirmed"]["starts"], _iso(self.anchor_global))
        self.assertEqual(by_name["Confirmed"]["ends"], _iso(_dt(2026, 11, 14, 21, 59, 59)))

    def test_the_first_three_columns_hold_so_the_live_webs_sort_by_position_holds(self):
        # The site's Confirm dates tool sends o=3 and means the JP start.
        answer, _ = self.rows()
        index = {column["name"]: column["order_index"] for column in answer["columns"]}
        self.assertEqual(index["jp_start_date"], 3)
        self.assertEqual(
            [column["name"] for column in answer["columns"]],
            ["name", "banner_category", "jp_start_date", "starts", "ends",
             "global_dates_status", "schedule_offset_display", "jp_source", "global_source", "image_preview"])
        self.assertTrue(next(column for column in answer["columns"] if column["name"] == "starts")["sortable"])

    def test_the_list_opens_newest_first_by_that_date(self):
        _, rows = self.rows()
        self.assertEqual([row["label"] for row in rows], ["Predicted", "Confirmed"])

    def test_it_sorts_on_starts_both_ways(self):
        answer, _ = self.rows()
        starts = next(column for column in answer["columns"] if column["name"] == "starts")["order_index"]
        _, up = self.rows(f"?o={starts}")
        _, down = self.rows(f"?o=-{starts}")
        self.assertEqual([row["label"] for row in up], ["Confirmed", "Predicted"])
        self.assertEqual([row["label"] for row in down], ["Predicted", "Confirmed"])

    def test_the_when_filter_reads_the_same_dates(self):
        answer, _ = self.rows()
        when = next(spec for spec in answer["filters"] if spec["title"] == "when")
        self.assertEqual([choice["label"] for choice in when["choices"]],
                         ["All", "Around today", "Running now", "Upcoming", "Past"])
        far = make_timeline("Far off", jp_start_date=_dt(2030, 1, 1, 22), jp_end_date=_dt(2030, 1, 10, 21, 59, 59))
        _, upcoming = self.rows("?when=upcoming")
        self.assertIn(far.name, [row["label"] for row in upcoming])
        _, past = self.rows("?when=past")
        self.assertNotIn(far.name, [row["label"] for row in past])

    def test_a_records_version_ignores_the_dates_the_list_works_out(self):
        # The annotation rides on every queryset of this admin, the record's
        # included. If the version hashed it, an offset saved on an EARLIER
        # window would move this one's predicted dates and hand its editor a
        # false "someone else changed this".
        before = self.read("bannertimeline", self.predicted.pk)["version"]
        earlier = make_timeline(
            "Earlier", jp_start_date=_dt(2023, 2, 1, 22), jp_end_date=_dt(2023, 2, 10, 21, 59, 59),
            schedule_offset_days=7)
        _, rows = self.rows()
        moved = next(row for row in rows if row["label"] == "Predicted")["starts"]
        self.assertEqual(moved, _iso(_predicted(self.anchor_global, 40, offset_days=7)))
        self.assertEqual(self.read("bannertimeline", self.predicted.pk)["version"], before)
        self.assertNotEqual(earlier.pk, self.predicted.pk)

    def test_champions_meetings_carry_them_too(self):
        from calculatorapi.tests.factories import make_champions_meeting  # pylint: disable=import-outside-toplevel
        make_champions_meeting("Taurus Cup", cm_number=7)
        answer = self.api.get("/site-admin/championsmeeting").json()
        names = [column["name"] for column in answer["columns"]]
        self.assertEqual(names[:5], ["name", "cm_number", "jp_start_date", "starts", "ends"])

    def test_the_list_asks_nothing_per_row(self):
        url = "/site-admin/bannertimeline"
        self.api.get(url)  # warm the per-process caches first
        with CaptureQueriesContext(connection) as two:
            self.assertEqual(self.api.get(url).status_code, 200)
        for number in range(12):
            make_timeline(
                f"More {number}", jp_start_date=_dt(2023, 4, 1 + number, 22), jp_end_date=_dt(2023, 4, 20, 21, 59, 59))
        with CaptureQueriesContext(connection) as fourteen:
            self.assertEqual(len(self.api.get(url).json()["rows"]), 14)
        self.assertEqual(len(two), len(fourteen))

    def test_an_empty_table_still_lists(self):
        self.assertEqual(LeagueOfHeroes.objects.count(), 0)
        self.assertEqual(self.api.get("/site-admin/leagueofheroes").json()["rows"], [])


class LayoutTests(EngineTestCase):
    """A record's layout is the Django admin's fieldsets, in its order, and a
    fieldset says itself when it is a tab on the site (registry.SITE_TAB_CLASS)."""

    def test_global_dates_come_before_jp_dates_and_only_sources_is_a_tab(self):
        window = make_timeline()
        layout = self.read("bannertimeline", window.pk)["layout"]
        titles = [section["title"] for section in layout]
        self.assertLess(
            titles.index("Global server dates (fill when confirmed)"), titles.index("JP server dates (always known)"))
        self.assertEqual([section["title"] for section in layout if section["tab"]], ["Sources and notes"])

    def test_a_fieldset_row_says_where_it_starts(self):
        # Each Django admin row's first field, so the site's editor can put JP's
        # start under Global's (a teammate, 2026-12-04). A bare field opens nothing.
        layout = self.api.get("/site-admin/storyevent/new").json()["layout"]
        dates = next(section for section in layout if section["title"] == "Dates from the game")
        self.assertEqual(dates["row_starts"], ["global_start_at", "jp_start_at"])
        self.assertEqual(dates["fields"][-2:], ["jp_start_at", "jp_end_at"])
        self.assertEqual(layout[0]["row_starts"], [])

    def test_a_table_with_no_marked_fieldset_has_no_tab(self):
        uma = Uma.objects.create(name="Kitasan Black", game_id=106801)
        self.assertFalse(any(section["tab"] for section in self.read("uma", uma.pk)["layout"]))
