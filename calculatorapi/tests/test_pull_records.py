"""A player's pull history (models/pull_record.py, pull_records.py, /pull-records):
whose it is, what a record may hold, and what an editor's changes leave alone.
Every number and card here is invented."""

import datetime
import json

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from calculatorapi import public_payload_cache
from calculatorapi.models import (
    AnniversaryEventProduct, GameGacha, PullRecord, SupportCard, Uma, UserPlannedBanner,
)

from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import auth_client, make_anniversary_event, make_uma_banner, make_user


class PullRecordTestCase(CalculatorTestCase):  # pylint: disable=too-many-instance-attributes
    def setUp(self):
        self.user = make_user()
        self.api, _ = auth_client(self.user)
        self.star3 = Uma.objects.create(name="Alpha", game_id=100101, rarity=3)
        self.star2 = Uma.objects.create(name="Beta", game_id=100201, rarity=2)
        self.ssr = SupportCard.objects.create(name="Card", game_id=30001)
        self.banner = GameGacha.objects.create(id=30002, card_type="uma", title="A banner")
        self.ticket = GameGacha.objects.create(id=20003, card_type="uma", kind="ticket", title="A ticket")
        event = make_anniversary_event(products=[
            {"product_type": "support_selector", "name": "SSR selector"},
            {"product_type": "carat_pack", "name": "Pack"},
        ])
        self.selector, self.pack = event.products.all()

    def put(self, target="gacha/30002", api=None, **body):
        return (api or self.api).put(f"/pull-records/{target}", body, format="json")

    def records(self, api=None):
        return (api or self.api).get("/pull-records").json()["records"]


class SavingTests(PullRecordTestCase):
    def test_a_record_is_written_whole_and_twice_is_one_row(self):
        cards = [{"card": 100101, "pulled": 2, "exchanged": 1}]
        answer = self.put(full_price_pulls=60, daily_pulls=4, free_pulls=10, ticket_pulls=20, cards=cards)
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(self.records(), [answer.json()])
        self.assertEqual((answer.json()["gacha"], answer.json()["product"]), (30002, None))
        self.assertEqual(answer.json()["cards"], cards)
        # What a second save leaves out is gone, not kept.
        self.put(full_price_pulls=30)
        record = PullRecord.objects.get()
        self.assertEqual((record.full_price_pulls, record.daily_pulls, record.cards), (30, 0, []))

    def test_a_selector_holds_the_card_and_no_pulls(self):
        target = f"product/{self.selector.id}"
        self.assertEqual(self.put(target, cards=[{"card": 30001, "pulled": 1}]).status_code, 200)
        self.assertEqual(self.records()[0]["product"], self.selector.id)
        self.assertEqual(self.put(target, ticket_pulls=1).status_code, 400)
        self.assertEqual(self.put(target, cards=[{"card": 100101, "pulled": 1}]).status_code, 400)

    def test_what_is_no_target_is_a_404(self):
        GameGacha.objects.create(id=39999, card_type="uma", starts_at=timezone.now() + datetime.timedelta(days=2))
        for target in ("gacha/1", "gacha/39999", f"product/{self.pack.id}", "product/99999", f"gacha/{10**20}"):
            self.assertEqual(self.put(target).status_code, 404, target)
        self.assertFalse(PullRecord.objects.exists())

    def test_a_card_must_be_one_the_banner_can_give(self):
        for card in (30001, 100201, 999999):  # the other kind, a ★2, one the site doesn't have
            answer = self.put(cards=[{"card": card, "pulled": 1}])
            self.assertEqual((answer.status_code, answer.json()),
                             (400, {"error": "One of those cards isn't on that banner."}))
        # A ticket scout gives ★2 too.
        self.assertEqual(self.put("gacha/20003", cards=[{"card": 100201, "pulled": 1}]).status_code, 200)

    def test_a_card_taken_back_out_is_not_kept(self):
        self.put(cards=[{"card": 100101, "pulled": 0, "exchanged": 0}])
        self.assertEqual(self.records()[0]["cards"], [])


class CapTests(PullRecordTestCase):
    def refused(self, **body):
        answer = self.put(**body)
        self.assertEqual(answer.status_code, 400, body)
        self.assertIsInstance(answer.json()["error"], str)
        self.assertFalse(PullRecord.objects.exists())

    def test_counts(self):
        self.refused(full_price_pulls=10_000)
        self.refused(daily_pulls=-1)
        self.refused(free_pulls="many")
        self.refused(cards=[{"card": 100101, "pulled": 1000}])
        self.refused(cards=[{"card": 100101, "pulled": 1}, {"card": 100101, "exchanged": 1}])
        self.refused(cards=[{"card": 100101 + n, "pulled": 1} for n in range(61)])
        self.assertEqual(self.put(full_price_pulls=9_999).status_code, 200)

    def test_a_body_too_large_is_refused_before_it_is_read(self):
        body = json.dumps({"cards": [], "junk": "x" * 40_000})
        answer = self.api.put("/pull-records/gacha/30002", body, content_type="application/json")
        self.assertEqual((answer.status_code, answer.json()), (400, {"error": "That record is too large."}))

    def test_the_database_holds_one_record_per_banner_and_one_target(self):
        PullRecord.objects.create(user=self.user, gacha=self.banner)
        for fields in ({"gacha": self.banner}, {}, {"gacha": self.ticket, "product": self.selector}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                PullRecord.objects.create(user=self.user, **fields)


class WhoseTests(PullRecordTestCase):
    def test_only_the_caller_is_ever_read_or_written(self):
        self.put(full_price_pulls=60)
        other = make_user("other")
        api, _ = auth_client(other)
        self.assertEqual(self.records(api), [])
        self.put(api=api, full_price_pulls=5)
        api.delete("/pull-records/gacha/30002")
        self.put(api=api, full_price_pulls=5)
        api.delete("/pull-records")
        self.assertEqual([record["full_price_pulls"] for record in self.records()], [60])

    def test_a_guest_has_none(self):
        guest = APIClient()
        self.assertEqual(guest.get("/pull-records").status_code, 401)
        self.assertEqual(self.put(api=guest).status_code, 401)

    def test_removing_one_and_starting_over(self):
        self.put()
        self.put("gacha/20003")
        self.assertEqual(self.api.delete("/pull-records/gacha/30002").status_code, 204)
        self.assertEqual(self.api.delete("/pull-records/gacha/30002").status_code, 204)
        self.assertEqual([record["gacha"] for record in self.records()], [20003])
        self.assertEqual(self.api.delete("/pull-records").status_code, 204)
        self.assertEqual(self.records(), [])

    def test_the_account_takes_them_with_it(self):
        self.put(full_price_pulls=60)
        self.put(f"product/{self.selector.id}")
        self.assertEqual(self.api.delete("/account").status_code, 204)
        self.assertFalse(PullRecord.objects.exists())
        self.assertTrue(GameGacha.objects.filter(pk=30002).exists())

    def test_a_save_leaves_the_calculator_payload_and_the_plan_alone(self):
        banner = make_uma_banner()
        GameGacha.objects.filter(pk=30002).update(banner_uma=banner)
        row = UserPlannedBanner.objects.create(user=self.user, banner_uma=banner, number_of_pulls=50,
                                               pulls_already_made=30)
        APIClient().get("/calculator-data")
        self.put(full_price_pulls=40)
        self.assertIsNotNone(public_payload_cache.read())
        row.refresh_from_db()
        self.assertEqual((row.number_of_pulls, row.pulls_already_made), (50, 30))
        self.assertEqual(self.records()[0]["full_price_pulls"], 40)


class EditorTests(PullRecordTestCase):
    """A record outlives whatever an editor does to the site's own rows."""

    def test_the_site_banner_renamed_or_removed(self):
        banner = make_uma_banner()
        GameGacha.objects.filter(pk=30002).update(banner_uma=banner)
        self.put(full_price_pulls=60)
        before = self.records()
        banner.name = "Renamed"
        banner.save()
        banner.delete()
        self.assertEqual(self.records(), before)

    def test_a_card_merged_into_its_duplicate(self):
        self.put(cards=[{"card": 100101, "pulled": 1}])
        Uma.objects.filter(pk=self.star3.pk).update(game_id=None, image="umas/100101-Alpha-Rerun.png",
                                                    name="Alpha (Rerun)")
        kept = Uma.objects.create(name="Alpha", game_id=100101, rarity=3, image="umas/100101-Alpha.png")
        call_command("merge_duplicate_umas", "--no-input", verbosity=0)
        self.assertEqual(list(Uma.objects.filter(name__startswith="Alpha")), [kept])
        self.assertEqual(self.records()[0]["cards"], [{"card": 100101, "pulled": 1, "exchanged": 0}])

    def test_a_card_that_left_the_site_still_saves_with_its_record(self):
        cards = [{"card": 100101, "pulled": 1, "exchanged": 0}]
        self.put(cards=cards)
        self.star3.delete()
        self.assertEqual(self.put(full_price_pulls=10, cards=cards).status_code, 200)
        self.assertEqual(self.records()[0]["cards"], cards)

    def test_a_selector_somebody_has_a_record_on_cannot_be_deleted(self):
        self.put(f"product/{self.selector.id}")
        for row in (self.selector, self.selector.anniversary_event, self.banner):
            if row is self.banner:
                self.put()
            with self.assertRaises(ProtectedError), transaction.atomic():
                row.delete()
        # Turned into something else, it still opens and saves.
        AnniversaryEventProduct.objects.filter(pk=self.selector.pk).update(product_type="carat_pack")
        self.assertEqual(self.put(f"product/{self.selector.id}").status_code, 200)

    @override_settings(STORAGES=PLAIN_TEST_STORAGES)
    def test_admin_mode_says_so_and_never_says_whose(self):
        self.put(f"product/{self.selector.id}")
        root = make_user("root", is_staff=True)
        root.is_superuser = True
        root.save()
        api, _ = auth_client(root)
        event = self.selector.anniversary_event
        preview = api.get(f"/site-admin/anniversaryevent/{event.pk}/delete").json()
        self.assertEqual(preview["protected"], ["A player's pull record"])
        answer = api.delete(f"/site-admin/anniversaryevent/{event.pk}", {"confirm": preview["total"]}, format="json")
        self.assertEqual(answer.status_code, 400)
        self.client.force_login(root)
        page = self.client.get(f"/admin/calculatorapi/anniversaryevent/{event.pk}/delete/")
        self.assertContains(page, "pull record")
        self.assertNotContains(page, self.user.username)
