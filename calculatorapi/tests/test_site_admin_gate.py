"""Admin mode's gate (calculatorapi/site_admin/): the tiers, the panel pages,
the one permission function, GET /account's `site_admin` block, the kill
switch, and the change trail every Django admin save now writes."""

from io import StringIO
from unittest import mock

from django.apps import apps
from django.contrib import admin
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import RequestFactory, override_settings
from django.urls import reverse
from rest_framework.authtoken.models import Token

from calculatorapi import gallery, public_payload_cache
from calculatorapi.admin import ClubRankAdmin
from calculatorapi.content_snapshot import CONTENT_MODELS, PRIVATE_MODELS
from calculatorapi.models import (
    AdminChange,
    AdminChangeSource,
    BannerUma,
    CalculationConstants,
    ClubRank,
    CustomUser,
    FaqCategory,
    FaqItem,
    GameDataVersion,
    PvpGuide,
    SitePage,
    Uma,
)
from calculatorapi.site_admin import access, registry, tiers, trail
from calculatorapi.site_admin.django_admin import ChangeTrailMixin
from . import test_admin
from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import auth_client, make_champions_meeting, make_user


def _request(user):
    """A request as a route would see it, signed in as `user`."""
    request = RequestFactory().get("/")
    request.user = user
    return request


def _superuser(username="root"):
    user = make_user(username, is_staff=True)
    user.is_superuser = True
    user.save(update_fields=["is_superuser"])
    return user


class TierTests(CalculatorTestCase):
    """Which tables the site may open at all."""

    def test_every_content_table_is_tier_a_but_the_constants(self):
        for name in CONTENT_MODELS:
            model = apps.get_model("calculatorapi", name)
            expected = tiers.PEOPLE if name == "CalculationConstants" else tiers.CONTENT
            self.assertEqual(tiers.tier_for(model), expected, name)

    def test_no_private_table_is_tier_a_but_the_trail(self):
        # The line the security split rests on: a table about a person can
        # never open on the sign-in token alone.
        for name in PRIVATE_MODELS:
            model = apps.get_model("calculatorapi", name)
            expected = tiers.CONTENT if name in tiers.ADMIN_OWN_TABLES else tiers.PEOPLE
            self.assertEqual(tiers.tier_for(model), expected, name)

    def test_other_apps_are_the_gate(self):
        self.assertEqual(tiers.tier_for(Group), tiers.GATE)
        self.assertEqual(tiers.tier_for(Token), tiers.GATE)

    def test_the_gate_fields_are_real_fields(self):
        for name in tiers.GATE_FIELDS["CustomUser"]:
            CustomUser._meta.get_field(name)  # pylint: disable=protected-access


class RegistryTests(CalculatorTestCase):
    def test_every_admin_page_of_this_app_is_on_exactly_one_panel_page(self):
        # A new Django admin page fails here until it is placed (registry.py).
        registered = {
            model.__name__ for model in admin.site._registry  # pylint: disable=protected-access
            if model._meta.app_label == "calculatorapi"  # pylint: disable=protected-access
        }
        listed = [name for section in registry.SECTIONS for name in section.model_names]
        self.assertEqual(len(listed), len(set(listed)), "a table is on two panel pages")
        self.assertEqual(set(listed), registered)

    def test_every_library_table_is_in_exactly_one_group(self):
        # A new content or site table fails here until the Library lists it (registry.GROUPS).
        grouped = [name for group in registry.GROUPS for name in group.model_names]
        self.assertEqual(len(grouped), len(set(grouped)), "a table is in two Library groups")
        on_the_library = {
            name for section in registry.SECTIONS if section.key in ("content", "site")
            for name in section.model_names
        }
        self.assertEqual(set(grouped), on_the_library)

    def test_a_table_is_listed_on_the_page_its_section_belongs_to(self):
        self.assertEqual(registry.page_of(Uma), "library")
        self.assertEqual(registry.page_of(SitePage), "library")
        self.assertEqual(registry.page_of(CustomUser), "people")
        self.assertEqual(registry.group_of(Uma), "characters")
        self.assertIsNone(registry.group_of(CustomUser))


class AccessTests(CalculatorTestCase):
    """access.can: staff, then the tier, then the Django admin's own answer."""

    @classmethod
    def setUpTestData(cls):
        cls.root = _superuser()
        cls.player = make_user("player")
        cls.bare_staff = make_user("bare_staff", is_staff=True)
        call_command("create_content_editor_group", stdout=StringIO())
        cls.editor = make_user("editor", is_staff=True)
        cls.editor.groups.add(Group.objects.get(name="Content editors"))

    def can(self, user, model, action):
        return access.can(_request(user), model, action)

    def test_a_superuser_can_change_content(self):
        for action in (access.VIEW, access.ADD, access.CHANGE, access.DELETE):
            self.assertTrue(self.can(self.root, Uma, action), action)

    def test_a_player_can_do_nothing(self):
        self.assertFalse(self.can(self.player, Uma, access.VIEW))

    def test_staff_without_permissions_open_nothing(self):
        # The staff flag is needed, not enough: the permissions decide.
        self.assertFalse(self.can(self.bare_staff, Uma, access.VIEW))

    def test_an_inactive_superuser_can_do_nothing(self):
        self.root.is_active = False
        self.assertFalse(self.can(self.root, Uma, access.VIEW))

    def test_a_permission_without_the_staff_flag_opens_nothing(self):
        self.player.groups.add(Group.objects.get(name="Content editors"))
        self.assertFalse(self.can(self.player, BannerUma, access.VIEW))

    def test_the_content_editors_get_what_the_django_admin_gives_them(self):
        self.assertTrue(self.can(self.editor, BannerUma, access.CHANGE))
        self.assertTrue(self.can(self.editor, ClubRank, access.VIEW))

    def test_tier_b_stays_closed_even_to_a_superuser(self):
        # Until the authenticator unlock exists (release 3).
        self.assertFalse(self.can(self.root, CustomUser, access.VIEW))
        self.assertFalse(self.can(self.root, CalculationConstants, access.CHANGE))

    def test_the_gate_never_opens(self):
        self.assertFalse(self.can(self.root, Group, access.VIEW))

    def test_a_change_only_page_stays_change_only(self):
        self.assertTrue(self.can(self.root, SitePage, access.CHANGE))
        self.assertFalse(self.can(self.root, SitePage, access.ADD))
        self.assertFalse(self.can(self.root, SitePage, access.DELETE))

    @override_settings(SITE_ADMIN_ENABLED=False)
    def test_the_kill_switch_closes_everything(self):
        self.assertFalse(access.is_site_admin(self.root))
        self.assertFalse(self.can(self.root, Uma, access.VIEW))

    def test_an_unknown_action_is_a_mistake_not_a_no(self):
        with self.assertRaises(ValueError):
            self.can(self.root, Uma, "publish")

    def test_panel_pages_follow_the_permissions(self):
        self.assertEqual(
            access.sections_for(_request(self.root)), ["today", "content", "site", "history"])
        editor_pages = access.sections_for(_request(self.editor))
        self.assertIn("content", editor_pages)
        self.assertNotIn("people", editor_pages)
        self.assertEqual(access.sections_for(_request(self.bare_staff)), ["today", "history"])
        self.assertEqual(access.sections_for(_request(self.player)), [])

    def test_the_overhauls_pages_follow_the_same_permissions(self):
        # The same answer in the new shape (registry.PAGES): Schedule and Library
        # open with the content tables, and no page opens that a section did not.
        self.assertEqual(
            access.pages_for(_request(self.root)), ["today", "schedule", "library", "lab", "history"])
        self.assertNotIn("people", access.pages_for(_request(self.editor)))
        self.assertEqual(access.pages_for(_request(self.bare_staff)), ["today", "history"])
        self.assertEqual(access.pages_for(_request(self.player)), [])


class AccountBlockTests(CalculatorTestCase):
    """GET /account's `site_admin`: the same shape for everyone."""

    def get_block(self, user):
        client, _ = auth_client(user)
        response = client.get("/account")
        self.assertEqual(response.status_code, 200)
        return response.json()["site_admin"]

    def test_a_player_gets_it_switched_off(self):
        self.assertEqual(
            self.get_block(make_user("player")),
            {"on": False, "sections": [], "pages": [], "code": "off", "unlock": "none"})

    def test_staff_get_it_on_with_their_pages(self):
        self.assertEqual(
            self.get_block(_superuser()),
            {"on": True, "sections": ["today", "content", "site", "history"],
             "pages": ["today", "schedule", "library", "lab", "history"], "code": "on", "unlock": "none"},
        )

    @override_settings(SITE_ADMIN_ENABLED=False)
    def test_the_kill_switch_turns_it_off_for_staff_too(self):
        self.assertEqual(
            self.get_block(_superuser()),
            {"on": False, "sections": [], "pages": [], "code": "off", "unlock": "none"})


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class DjangoAdminTrailTests(CalculatorTestCase):
    """Every save and delete in the Django admin writes an AdminChange row."""

    def setUp(self):
        self.root = _superuser()
        self.client.force_login(self.root)

    def test_every_admin_page_of_this_app_writes_the_trail(self):
        for model, model_admin in admin.site._registry.items():  # pylint: disable=protected-access
            ours = model._meta.app_label == "calculatorapi"  # pylint: disable=protected-access
            self.assertEqual(isinstance(model_admin, ChangeTrailMixin), ours, model.__name__)

    def test_the_admin_class_keeps_its_name(self):
        self.assertEqual(type(admin.site.get_model_admin(Uma)).__name__, "UmaAdmin")

    def test_a_change_records_the_fields_before_and_after(self):
        rank = ClubRank.objects.create(name="Silver", income_amount=100)
        url = reverse("admin:calculatorapi_clubrank_change", args=[rank.pk])
        response = self.client.post(url, {"name": "Silver", "income_amount": 150})
        self.assertEqual(response.status_code, 302)
        row = AdminChange.objects.get()
        self.assertEqual(row.actor, self.root)
        self.assertEqual(row.source, AdminChangeSource.DJANGO)
        self.assertEqual((row.action, row.object_id, row.object_label), ("change", str(rank.pk), "Silver"))
        self.assertEqual((row.before, row.after), ({"income_amount": 100}, {"income_amount": 150}))
        self.assertEqual(row.undo_blocked, "")

    def test_an_add_records_the_whole_record(self):
        url = reverse("admin:calculatorapi_clubrank_add")
        self.client.post(url, {"name": "Gold", "income_amount": 300})
        row = AdminChange.objects.get()
        self.assertEqual(row.action, "add")
        self.assertEqual(row.after, {"name": "Gold", "income_amount": 300})

    def test_saving_with_nothing_changed_writes_no_row(self):
        rank = ClubRank.objects.create(name="Silver", income_amount=100)
        url = reverse("admin:calculatorapi_clubrank_change", args=[rank.pk])
        self.client.post(url, {"name": "Silver", "income_amount": 100})
        self.assertFalse(AdminChange.objects.exists())

    def test_the_list_grid_records_each_row_it_saves(self):
        silver = ClubRank.objects.create(name="Silver", income_amount=100)
        gold = ClubRank.objects.create(name="Gold", income_amount=300)
        self.client.post(reverse("admin:calculatorapi_clubrank_changelist"), {
            "form-TOTAL_FORMS": 2, "form-INITIAL_FORMS": 2,
            "form-0-id": silver.pk, "form-0-income_amount": 110,
            "form-1-id": gold.pk, "form-1-income_amount": 300,
            "_save": "Save",
        })
        row = AdminChange.objects.get()
        self.assertEqual((row.object_label, row.before, row.after),
                         ("Silver", {"income_amount": 100}, {"income_amount": 110}))

    def test_inline_rows_added_changed_and_removed_are_kept_whole(self):
        category = FaqCategory.objects.create(slug="trail-test", title="The numbers", order=1)
        kept = FaqItem.objects.create(category=category, slug="kept", question="Kept?", answer="Yes.")
        gone = FaqItem.objects.create(category=category, slug="gone", question="Gone?", answer="Soon.")

        def item(index, **values):
            return {f"items-{index}-{key}": value for key, value in values.items()}

        url = reverse("admin:calculatorapi_faqcategory_change", args=[category.pk])
        response = self.client.post(url, {
            "title": "The numbers", "slug": "trail-test", "order": 1,
            "items-TOTAL_FORMS": 3, "items-INITIAL_FORMS": 2,
            "items-MIN_NUM_FORMS": 0, "items-MAX_NUM_FORMS": 1000,
            **item(0, id=kept.pk, category=category.pk, order=0, slug="kept",
                   question="Kept, reworded?", answer="Yes."),
            **item(1, id=gone.pk, category=category.pk, order=0, slug="gone",
                   question="Gone?", answer="Soon.", DELETE="on"),
            **item(2, category=category.pk, order=2, slug="new", question="New?", answer="Hi."),
        })
        self.assertEqual(response.status_code, 302)
        row = AdminChange.objects.get()
        self.assertEqual((row.before, row.after), ({}, {}))
        rows = {entry["op"]: entry for entry in row.rows}
        self.assertEqual(set(rows), {"add", "change", "delete"})
        self.assertEqual(rows["change"]["before"], {"question": "Kept?"})
        self.assertEqual(rows["change"]["after"], {"question": "Kept, reworded?"})
        # The removed row is kept whole, with its id, so it can be put back.
        self.assertEqual(rows["delete"]["id"], str(gone.pk))
        self.assertEqual(rows["delete"]["before"]["question"], "Gone?")
        self.assertEqual(rows["delete"]["before"]["answer"], "Soon.")
        new = FaqItem.objects.get(slug="new")
        self.assertEqual(rows["add"]["id"], str(new.pk))
        self.assertEqual(rows["add"]["after"]["question"], "New?")

    def test_a_delete_keeps_the_record_and_offers_no_undo(self):
        rank = ClubRank.objects.create(name="Silver", income_amount=100)
        url = reverse("admin:calculatorapi_clubrank_delete", args=[rank.pk])
        self.client.post(url, {"post": "yes"})
        self.assertFalse(ClubRank.objects.filter(pk=rank.pk).exists())
        row = AdminChange.objects.get()
        self.assertEqual(row.action, "delete")
        self.assertEqual(row.before, {"name": "Silver", "income_amount": 100})
        self.assertEqual(row.undo_blocked, trail.DELETE_IS_FINAL)

    def test_a_list_action_names_itself_and_offers_no_undo(self):
        tester = make_user("user_tester")
        self.client.post(reverse("admin:calculatorapi_customuser_changelist"), {
            "action": "grant_early_access", "_selected_action": [tester.pk],
        })
        row = AdminChange.objects.get()
        self.assertEqual((row.action, row.note), ("grant_early_access", "Granted early access."))
        self.assertEqual(row.object_label, f"User #{tester.pk}")
        self.assertNotEqual(row.undo_blocked, "")

    def test_a_library_picture_pick_is_recorded(self):
        # The pick arrives through a hidden input, so the form's own list of
        # changed fields never names `image`.
        uma = Uma.objects.create(name="Keeper", image="umas/Keeper.png")
        response = self.client.post(reverse("admin:calculatorapi_uma_change", args=[uma.pk]), {
            **test_admin.SpacesImagePickerFormTests.INLINE_FORMS,
            "name": "Keeper", "image": "", "image-library-key": "umas/Other.png",
        })
        self.assertEqual(response.status_code, 302)
        row = AdminChange.objects.get()
        self.assertEqual(row.before["image"], "umas/Keeper.png")
        self.assertEqual(row.after["image"], "umas/Other.png")

    def test_a_field_a_save_hook_sets_is_recorded(self):
        # As StoryEventAdmin sets rewards_edited: a value no form field shows.
        def hooked_save(_admin, _request, obj, _form, _change):
            obj.name = "Silver (edited)"
            obj.save()

        rank = ClubRank.objects.create(name="Silver", income_amount=100)
        with mock.patch.object(ClubRankAdmin, "save_model", hooked_save):
            self.client.post(
                reverse("admin:calculatorapi_clubrank_change", args=[rank.pk]),
                {"name": "Silver", "income_amount": 150},
            )
        row = AdminChange.objects.get()
        self.assertEqual(row.after, {"name": "Silver (edited)", "income_amount": 150})

    def test_actions_that_write_without_a_form_leave_a_row_each(self):
        # Mark live, Ignore, the moderation and guide visibility actions all
        # log for themselves; one stands for the rest.
        versions = [
            GameDataVersion.objects.create(version=f"1000{n}", master_size=1, master_hash=f"h{n}")
            for n in range(2)
        ]
        self.client.post(reverse("admin:calculatorapi_gamedataversion_changelist"), {
            "action": "mark_ignored", "_selected_action": [v.pk for v in versions],
        })
        rows = AdminChange.objects.all()
        self.assertEqual(rows.count(), 2)
        self.assertEqual({(row.action, row.note) for row in rows}, {("mark_ignored", "Ignored.")})

    def test_the_guide_visibility_action_leaves_a_row(self):
        guide = PvpGuide.objects.create(champions_meeting=make_champions_meeting(), visibility="private")
        self.client.post(reverse("admin:calculatorapi_pvpguide_changelist"), {
            "action": "make_public_selected", "_selected_action": [guide.pk],
        })
        row = AdminChange.objects.get()
        self.assertEqual((row.action, row.note), ("make_public_selected", "Set to Public."))
        self.assertNotEqual(row.undo_blocked, "")


class TrailPrivacyTests(CalculatorTestCase):
    """The trail never holds a copy of anything personal."""

    def setUp(self):
        self.root = _superuser()
        self.player = make_user("user_a3f9c1")

    def record_about_the_player(self):
        return trail.record(
            actor=self.root, source=AdminChangeSource.DJANGO, obj=self.player, action="change",
            before={"display_name": "Rhondal", "early_access": False},
            after={"display_name": "Someone", "early_access": True},
            note="Granted early access.",
        )

    def test_an_account_keeps_field_names_and_switches_only(self):
        row = self.record_about_the_player()
        self.assertEqual(row.before, {"display_name": None, "early_access": False})
        self.assertEqual(row.after, {"display_name": None, "early_access": True})
        self.assertEqual(row.object_label, f"User #{self.player.pk}")
        self.assertNotIn("user_a3f9c1", row.object_label)

    def test_erasing_an_account_blanks_what_the_trail_says_about_it(self):
        row = self.record_about_the_player()
        gallery.erase_users([self.player])
        row.refresh_from_db()
        self.assertEqual((row.object_label, row.before, row.after, row.note), ("", {}, {}, ""))
        self.assertEqual(row.object_id, str(self.player.pk))

    def test_other_apps_tables_are_never_recorded(self):
        # A token's primary key is the token.
        token = Token.objects.create(user=self.player)
        self.assertIsNone(trail.record(
            actor=self.root, source=AdminChangeSource.DJANGO, obj=token, action="delete"))
        self.assertFalse(AdminChange.objects.exists())

    def test_the_trail_never_drops_the_public_payload(self):
        self.assertFalse(public_payload_cache.affects_public_payload(AdminChange))
