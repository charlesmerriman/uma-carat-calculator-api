"""PaidGameBanner: a paid banner as the game sells it, its picture and its cards."""

import os
import shutil
import tempfile

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from calculatorapi import image_library, public_payload_cache
from calculatorapi.models import AdminChange, CustomUser, PaidGameBanner, SupportCard, Uma
from calculatorapi.tests.base import PLAIN_TEST_STORAGES, CalculatorTestCase
from calculatorapi.tests.factories import (
    auth_client, make_paid_scout, make_planned_row, make_stamp_banner, make_step_up_banner, make_user,
)
from calculatorapi.tests.test_admin import PNG_1PX


def game_banner(banner, game_id, **fields):
    return PaidGameBanner.objects.create(banner=banner, game_id=game_id, **{"label": "Mile", **fields})


class PaidGameBannerModelTests(CalculatorTestCase):
    """clean() is all that checks the ids: a JSON list has no foreign keys."""

    def refused(self, banner, ids):
        with self.assertRaises(ValidationError) as refused:
            PaidGameBanner(banner=banner, game_id=50201, label="Mile", card_game_ids=ids).full_clean()
        return " ".join(refused.exception.message_dict["card_game_ids"])

    def test_cards_of_the_banners_own_pool_are_accepted(self):
        Uma.objects.create(name="Special Week", game_id=100101)
        banner = make_paid_scout(card_type="uma")
        PaidGameBanner(banner=banner, game_id=50201, label="Mile", card_game_ids=[100101]).full_clean()
        PaidGameBanner(banner=banner, game_id=50202, label="Medium").full_clean()

    def test_an_id_the_pool_does_not_have_is_named(self):
        SupportCard.objects.create(name="Kitasan Black", game_id=30028)
        self.assertIn("30028", self.refused(make_paid_scout(card_type="uma"), [30028]))

    def test_anything_but_a_list_of_different_ids_is_refused(self):
        SupportCard.objects.create(name="Kitasan Black", game_id=30028)
        banner = make_paid_scout()
        for ids in ({"a": 1}, "30028", ["30028"], [True], [30028, 30028]):
            with self.subTest(ids=ids):
                self.assertTrue(self.refused(banner, ids))


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class PaidGameBannerPayloadTests(CalculatorTestCase):
    def _get(self, client=None):
        response = (client or APIClient()).get("/calculator-data")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_a_paid_banner_carries_its_game_banners_in_order(self):
        scout = make_paid_scout(card_type="uma")
        game_banner(scout, 50202, label="Medium", order=2)
        game_banner(scout, 50201, order=1, image="paid_banners/50201.webp", card_game_ids=[100101])
        rows = self._get()["banner_step_up_data"][0]["game_banners"]
        self.assertEqual([row["label"] for row in rows], ["Mile", "Medium"])
        self.assertEqual(set(rows[0]), {"id", "game_id", "label", "image", "card_game_ids"})
        self.assertTrue(rows[0]["image"].endswith("paid_banners/50201.webp"))
        self.assertEqual(rows[0]["card_game_ids"], [100101])
        self.assertIsNone(rows[1]["image"])

    def test_nothing_entered_and_a_hidden_banner_keep_the_key(self):
        make_paid_scout()
        make_paid_scout(name="Hidden", is_shown=False)
        body = self._get()
        self.assertEqual(body["banner_step_up_data"][0]["game_banners"], [])
        self.assertEqual(body["banner_step_up_hidden_data"][0]["game_banners"], [])

    def test_a_planned_row_does_not_repeat_them(self):
        """A player's rows nest the banner they plan. The browser joins the pictures
        by id, so a plan of forty rows never carries forty copies."""
        user = make_user()
        scout = make_paid_scout()
        game_banner(scout, 50201)
        make_planned_row(user, banner_step_up=scout, number_of_pulls=1)
        row = self._get(auth_client(user)[0])["user_planned_banner_data"][0]
        self.assertNotIn("game_banners", row["banner_step_up"])

    def test_the_queries_do_not_grow_with_the_banners(self):
        def queries():
            public_payload_cache.invalidate()
            with CaptureQueriesContext(connection) as caught:
                self._get()
            return [query["sql"] for query in caught if "paidgamebanner" in query["sql"]]

        first = make_paid_scout(name="First")
        game_banner(first, 50201)
        self._get()  # warm-up
        self.assertEqual(len(queries()), 1)
        for index in range(3):
            scout = make_paid_scout(name=f"Scout {index}")
            game_banner(scout, 50300 + index)
        self.assertEqual(len(queries()), 1)

    def test_a_new_game_banner_shows_at_once(self):
        scout = make_paid_scout()
        self._get()
        with self.captureOnCommitCallbacks(execute=True):
            game_banner(scout, 50201)
        self.assertEqual(len(self._get()["banner_step_up_data"][0]["game_banners"]), 1)


class PaidGameBannerAdminTests(CalculatorTestCase):
    """The rows on the paid banner's own page. Uploads go to a temporary folder:
    default storage is the production bucket unless a test swaps it."""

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

    def setUp(self):
        self.root = CustomUser.objects.create_superuser(username="boss", password="x")
        self.client.force_login(self.root)
        self.scout = make_paid_scout(banner_count=2)

    def url(self, banner=None):
        return reverse("admin:calculatorapi_bannerstepup_change", args=[(banner or self.scout).pk])

    def save(self, *rows, saved=0):
        """POST the page with these inline rows, the first `saved` of them stored ones."""
        data = {
            "kind": "scout", "name": self.scout.name, "is_shown": "on",
            "banner_timeline": self.scout.banner_timeline_id, "order": "0",
            "card_type": "support", "banner_count": "2", "groups": "", "admin_comments": "",
            "game_banners-TOTAL_FORMS": str(len(rows)), "game_banners-INITIAL_FORMS": str(saved),
            "game_banners-MIN_NUM_FORMS": "0", "game_banners-MAX_NUM_FORMS": "1000",
        }
        for index, row in enumerate(rows):
            data |= {f"game_banners-{index}-{name}": value for name, value in {
                "banner": self.scout.pk, "order": "0", "label": "Mile", "card_game_ids": "[]", **row,
            }.items()}
        return self.client.post(self.url(), data)

    def test_each_row_has_the_picker(self):
        game_banner(self.scout, 50201)
        page = self.client.get(self.url())
        self.assertContains(page, 'name="game_banners-0-image-library-key"')
        self.assertContains(page, 'name="game_banners-__prefix__-image-library-key"')
        self.assertContains(page, 'data-prefix="paid_banners/"')

    def test_a_new_row_takes_a_picture_from_the_library(self):
        response = self.save({"game_id": "50201", "image-library-key": "paid_banners/50201.webp"})
        self.assertEqual(response.status_code, 302, response.content[:500])
        self.assertEqual(self.scout.game_banners.get().image.name, "paid_banners/50201.webp")

    def test_picking_a_picture_is_a_change_by_itself(self):
        row = game_banner(self.scout, 50201)
        response = self.save(
            {"id": row.pk, "game_id": "50201", "image-library-key": "paid_banners/50201.webp"}, saved=1,
        )
        self.assertEqual(response.status_code, 302, response.content[:500])
        row.refresh_from_db()
        self.assertEqual(row.image.name, "paid_banners/50201.webp")

    def test_a_row_left_alone_is_not_checked_again(self):
        """Its card left the site since, which is no reason to refuse the page."""
        row = game_banner(self.scout, 50201, card_game_ids=[30028])
        response = self.save({"id": row.pk, "game_id": "50201", "card_game_ids": "[30028]"}, saved=1)
        self.assertEqual(response.status_code, 302, response.content[:500])

    def test_a_key_outside_the_library_and_an_unknown_card_are_refused(self):
        for row in ({"image-library-key": "../../etc/passwd.png"}, {"card_game_ids": "[99]"}):
            with self.subTest(row=row):
                self.assertEqual(self.save({"game_id": "50201", **row}).status_code, 200)
        self.assertFalse(self.scout.game_banners.exists())

    def test_an_upload_forgets_the_folders_listing(self):
        os.makedirs(os.path.join(self._media, "paid_banners"))
        self.assertEqual(image_library.list_images("paid_banners/"), [])
        upload = SimpleUploadedFile("50201.png", PNG_1PX, content_type="image/png")
        response = self.save({"game_id": "50201", "image": upload})
        self.assertEqual(response.status_code, 302, response.content[:500])
        self.assertEqual(len(image_library.list_images("paid_banners/")), 1)

    def test_the_count_warns_only_when_it_does_not_fit(self):
        warning = "Check this"
        self.assertContains(self.client.get(self.url()), "None yet")
        game_banner(self.scout, 50201)  # a count of 2 from one banner: each sold twice
        self.assertNotContains(self.client.get(self.url()), warning)
        game_banner(self.scout, 50202)
        self.assertNotContains(self.client.get(self.url()), warning)
        game_banner(self.scout, 50203)
        self.assertContains(self.client.get(self.url()), warning)
        for index, banner in enumerate((make_step_up_banner(banner_count=2), make_stamp_banner())):
            game_banner(banner, 50300 + index)
            self.assertNotContains(self.client.get(self.url(banner)), warning)
            game_banner(banner, 50400 + index)
            self.assertContains(self.client.get(self.url(banner)), warning)

    def test_admin_mode_reads_and_saves_the_rows(self):
        row = game_banner(self.scout, 50201)
        api, _ = auth_client(self.root)
        record = api.get(f"/site-admin/bannerstepup/{self.scout.pk}").json()
        inline = next(inline for inline in record["inlines"] if inline["prefix"] == "game_banners")
        self.assertTrue(next(field for field in inline["fields"] if field["name"] == "image")["pickable"])
        response = api.patch(f"/site-admin/bannerstepup/{self.scout.pk}", {
            "version": record["version"],
            "inlines": {"game_banners": {"change": [
                {"id": row.pk, "fields": {"image": "paid_banners/50201.webp"}},
            ]}},
        }, format="json")
        self.assertEqual(response.status_code, 200, response.content[:800])
        row.refresh_from_db()
        self.assertEqual(row.image.name, "paid_banners/50201.webp")
        self.assertEqual(AdminChange.objects.filter(source="site").count(), 1)
