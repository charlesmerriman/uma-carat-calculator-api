"""A player's pull history (models/pull_record.py, pull_records.py, /pull-records):
whose it is, what a record may hold, and what an editor's changes leave alone.
Every number and card here is invented."""

import datetime
import json

from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.models import ProtectedError
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from calculatorapi import pull_draws, public_payload_cache
from calculatorapi.models import (
    AnniversaryEventProduct, GameGacha, PullRecord, SupportCard, Uma,
)

from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import auth_client, make_anniversary_event, make_planned_row, make_uma_banner, make_user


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

    def test_a_refusal_names_what_is_wrong_whichever_card_it_is(self):
        good, bad = {"card": 100101, "pulled": 1}, {"card": 100101, "pulled": -1}
        answers = [self.put(cards=cards) for cards in ([bad], [good, bad], [good, good, bad])]
        self.assertEqual([answer.status_code for answer in answers], [400] * 3)
        self.assertEqual({answer.json()["error"] for answer in answers},
                         {"Ensure this value is greater than or equal to 0."})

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
        row = make_planned_row(self.user, banner_uma=banner, number_of_pulls=50,
                                               pulls_already_made=30)
        APIClient().get("/calculator-data")
        self.put(full_price_pulls=40)
        self.assertIsNotNone(public_payload_cache.read())
        row.refresh_from_db()
        self.assertEqual((row.number_of_pulls, row.pulls_already_made), (50, 30))
        self.assertEqual(self.records()[0]["full_price_pulls"], 40)


# How a draw counts, by its place in pull_draws.COUNTS.
FULL, DAILY, FREE, TICKET = range(4)
NOON = int(datetime.datetime(2026, 5, 10, 12, tzinfo=datetime.timezone.utc).timestamp())


def draw(minute, count=10, kind=FULL, cards=()):
    """One draw, `minute` minutes past an invented noon."""
    carats = {FULL: 150 * count, DAILY: 50}.get(kind, 0)
    return [NOON + 60 * minute, count, kind, carats, list(cards)]


class ImportTestCase(PullRecordTestCase):
    def send(self, *banners, api=None):
        return (api or self.api).post("/pull-records/import", {"banners": list(banners)}, format="json")

    def file(self, *draws, gacha=30002, api=None, **extra):
        """Import one banner's draws; what the answer says of that banner."""
        answer = self.send({"gacha": gacha, "draws": list(draws), **extra}, api=api)
        self.assertEqual(answer.status_code, 200, answer.content)
        return answer.json()["banners"][0]

    def pulls(self, api=None):
        """The one record: its source, its four counts, its cards as (id, pulled, exchanged)."""
        [record] = self.records(api)
        return (record["source"], [record[name] for name in pull_draws.COUNTS],
                [(card["card"], card["pulled"], card["exchanged"]) for card in record["cards"]])


class ImportTests(ImportTestCase):
    """The plan's "Typed and from a file never add up", row by row, and what a draw is."""

    def test_nothing_typed_is_filled_from_the_file(self):
        answer = self.file(
            draw(0, cards=[100101, 100101]), draw(1, 1, DAILY), draw(2, 10, FREE), draw(3, 4, TICKET, [100101]),
        )
        self.assertEqual(answer, {"gacha": 30002, "new": 4, "typed": False})
        self.assertEqual(self.pulls(), ("file", [10, 1, 10, 4], [(100101, 3, 0)]))

    def test_the_carats_are_what_the_game_charged(self):
        discounted = [NOON, 10, FULL, 500, []]
        self.file(discounted, draw(1, 1, DAILY), draw(2, 3, TICKET))
        self.assertEqual(self.records()[0]["carats"], 550)
        # Typed, the page works it out.
        self.assertIsNone(self.put(full_price_pulls=10).json()["carats"])

    def test_the_same_file_twice_and_a_smaller_one_change_nothing(self):
        draws = [draw(0, cards=[100101]), draw(1), draw(2)]
        self.file(*draws)
        before = self.records()
        for again in (draws, draws[1:], draws[:1], draws[::-1]):
            self.assertEqual(self.file(*again)["new"], 0)
        # Not even written: `updated_at` is the same.
        self.assertEqual(self.records(), before)

    def test_a_new_computers_file_adds_only_what_is_newer(self):
        self.file(draw(0), draw(1), draw(2))
        self.assertEqual(self.file(draw(2), draw(3), draw(4, 2, TICKET))["new"], 2)
        self.assertEqual(self.pulls(), ("file", [40, 0, 0, 2], []))

    def test_typed_stays_until_the_player_says_the_file(self):
        self.put(full_price_pulls=40, cards=[{"card": 100101, "pulled": 3, "exchanged": 1}])
        self.assertEqual(self.file(draw(0)), {"gacha": 30002, "new": 0, "typed": True})
        self.assertEqual(self.pulls(), ("hand", [40, 0, 0, 0], [(100101, 3, 1)]))
        self.assertEqual(self.file(draw(0, cards=[100101]), use_file=True), {"gacha": 30002, "new": 1, "typed": False})
        # Their exchange stays: no file could say it.
        self.assertEqual(self.pulls(), ("file", [10, 0, 0, 0], [(100101, 1, 1)]))
        # From then on it follows the file by itself.
        self.assertEqual(self.file(draw(0), draw(1))["new"], 1)

    def test_typed_as_nothing_pulled_is_typed_too(self):
        self.put()
        self.assertTrue(self.file(draw(0))["typed"])
        self.assertEqual(self.pulls(), ("hand", [0, 0, 0, 0], []))

    def test_typing_over_a_file_and_going_back_loses_nothing(self):
        self.file(draw(0, cards=[100101]), draw(1))
        self.put(full_price_pulls=15)
        self.assertEqual(self.pulls(), ("hand", [15, 0, 0, 0], []))
        self.assertTrue(self.file(draw(0), draw(1), draw(2))["typed"])
        # The file has only the newest left; the draws kept from before fill the rest.
        self.assertEqual(self.file(draw(2), use_file=True)["new"], 1)
        self.assertEqual(self.pulls(), ("file", [30, 0, 0, 0], [(100101, 1, 0)]))

    def test_an_exchange_typed_on_a_file_record_leaves_it_the_files(self):
        self.file(draw(0, cards=[100101]))
        self.put(full_price_pulls=10, cards=[{"card": 100101, "pulled": 1, "exchanged": 1}])
        self.assertEqual(self.pulls()[0], "file")
        self.file(draw(1, cards=[100101]))
        self.assertEqual(self.pulls(), ("file", [20, 0, 0, 0], [(100101, 2, 1)]))

    def test_one_card_missing_at_the_last_import_arrives_with_the_next(self):
        self.file(draw(0, cards=[100101]))
        self.assertEqual(self.file(draw(0, cards=[100101, 100101]))["new"], 0)
        self.assertEqual(self.pulls()[2], [(100101, 2, 0)])
        self.file(draw(0))
        self.assertEqual(self.pulls()[2], [(100101, 2, 0)])

    def test_two_banners_in_the_same_second_are_two_draws(self):
        answer = self.send(
            {"gacha": 30002, "draws": [draw(0)]}, {"gacha": 20003, "draws": [draw(0, 10, TICKET, [100201])]},
        )
        self.assertEqual([each["new"] for each in answer.json()["banners"]], [1, 1])
        self.assertEqual(len(self.records()), 2)

    def test_two_draws_in_one_second_count_as_often_as_the_file_has_them(self):
        self.assertEqual(self.file(draw(0), draw(0))["new"], 2)
        self.assertEqual(self.file(draw(0), draw(0))["new"], 0)
        self.assertEqual(self.file(draw(0))["new"], 0)
        self.assertEqual(self.pulls()[1], [20, 0, 0, 0])

    def test_a_banner_the_site_does_not_have_waits(self):
        GameGacha.objects.create(id=39999, card_type="uma", starts_at=timezone.now() + datetime.timedelta(days=2))
        body = [{"gacha": gacha, "draws": [draw(0)]} for gacha in (30002, 39998, 39999)]
        answer = self.send(*body).json()
        self.assertEqual((answer["unknown"], len(answer["records"])), ([39998, 39999], 1))
        GameGacha.objects.filter(pk=39999).update(starts_at=timezone.now())
        self.assertEqual(self.send(*body).json()["unknown"], [39998])

    def test_removing_the_record_takes_its_draws(self):
        self.file(draw(0), draw(1))
        self.api.delete("/pull-records/gacha/30002")
        self.assertEqual(self.file(draw(1))["new"], 1)
        self.assertEqual(self.pulls()[1], [10, 0, 0, 0])

    def test_only_the_callers_records_are_written(self):
        self.file(draw(0))
        api, _ = auth_client(make_user("other"))
        self.assertEqual(self.file(draw(1), draw(2), api=api)["new"], 2)
        self.assertEqual((self.pulls()[1][0], self.pulls(api)[1][0]), (10, 20))
        self.assertEqual(self.send(api=APIClient()).status_code, 401)


class ImportRefusalTests(ImportTestCase):
    def refused(self, body, error="That import couldn't be read."):
        answer = self.api.post("/pull-records/import", body, format="json")
        self.assertEqual((answer.status_code, answer.json()), (400, {"error": error}), body)
        self.assertFalse(PullRecord.objects.exists())

    def test_a_game_account_id_or_anything_else_extra_is_refused(self):
        banner = {"gacha": 30002, "draws": [draw(0)]}
        self.refused({"banners": [banner], "viewer_id": 1})
        self.refused({"banners": [{**banner, "viewer_id": 1}]})
        self.refused({"banners": [{**banner, "draws": [[*draw(0), 1]]}]})

    def test_a_shape_that_is_not_an_import(self):
        good = draw(0)
        for body in ([], {}, {"banners": []}, {"banners": {}}, {"banners": [1]}, {"banners": [{"gacha": 30002}]},
                     {"banners": [{"gacha": 30002, "draws": []}]}, {"banners": [{"gacha": "30002", "draws": [good]}]},
                     {"banners": [{"gacha": 30002, "draws": [good], "use_file": "yes"}]},
                     {"banners": [{"gacha": 30002, "draws": [good]}] * 2}):
            self.refused(body)
        tomorrow = int(timezone.now().timestamp()) + 3 * 24 * 60 * 60
        for at, value in ((0, "2026"), (0, 1), (0, tomorrow), (0, True), (1, 0), (1, 101), (2, 4), (2, -1), (3, -1),
                          (3, 1.5), (4, None), (4, [100101] * 11), (4, ["x"])):
            bad = list(good)
            bad[at] = value
            self.refused({"banners": [{"gacha": 30002, "draws": [good, bad]}]})

    def test_the_caps(self):
        many = "That import has too many draws in it."
        self.refused({"banners": [{"gacha": 30002, "draws": [draw(n) for n in range(2001)]}]}, many)
        full = [draw(minute) for minute in range(2000)]
        self.refused({"banners": [{"gacha": 30002 + n, "draws": full} for n in range(3)]}, many)
        self.refused({"banners": [{"gacha": 30002, "draws": [draw(n) for n in range(1000)]}]},
                     "One banner holds up to 9,999 pulls.")
        body = json.dumps({"banners": [], "junk": "x" * 1024 * 1024})
        answer = self.api.post("/pull-records/import", body, content_type="application/json")
        self.assertEqual(answer.json(), {"error": "That import is too large."})

    def test_a_card_the_banner_cannot_give_undoes_all_of_it(self):
        banners = [{"gacha": 20003, "draws": [draw(0)]}, {"gacha": 30002, "draws": [draw(0, cards=[100201])]}]
        self.refused({"banners": banners}, "One of those cards isn't on that banner.")

    def test_thirty_an_hour_apart_from_typing(self):
        for _ in range(30):
            self.assertNotEqual(self.send().status_code, 429)
        self.assertEqual(self.send().status_code, 429)
        self.assertEqual(self.put().status_code, 200)


class OldServerTests(ImportTestCase):
    """The release before runs beside this one during a deploy, and alone after a rollback."""

    def test_its_new_rows_name_neither_column(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO calculatorapi_pullrecord (user_id, gacha_id, full_price_pulls, daily_pulls, free_pulls, "
                "ticket_pulls, cards, updated_at) VALUES (%s, 30002, 5, 0, 0, 0, '[]', %s)",
                [self.user.pk, timezone.now()],
            )
        self.assertEqual(PullRecord.objects.get().draws, [])
        self.assertEqual(self.pulls(), ("hand", [5, 0, 0, 0], []))

    def test_what_it_typed_over_a_file_record_is_typed(self):
        self.file(draw(0))
        PullRecord.objects.update(full_price_pulls=25)  # its save, which leaves `source` as it was
        self.assertEqual(self.pulls()[0], "hand")
        self.assertTrue(self.file(draw(0), draw(1))["typed"])
        self.assertEqual(self.pulls()[1], [25, 0, 0, 0])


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
