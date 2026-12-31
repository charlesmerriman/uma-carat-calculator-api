"""The answers a browser is told it already has (calculatorapi/not_changed.py),
and the smaller shape of /calculator-data (?timeline=refs)."""

import datetime
import gzip
import json

from django.core.cache import cache
from rest_framework.test import APIClient

from calculatorapi import public_payload_cache
from calculatorapi.models import (
    ChangelogEntry, SupportCard, SupportsOnSupportBanner, Uma, UmasOnUmaBanner, UserPlannedBanner,
)
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import (
    auth_client, make_planned_row, make_support_banner, make_timeline, make_uma_banner, make_user,
)

REFS = "/calculator-data?timeline=refs"


class NotChangedTests(CalculatorTestCase):

    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.uma_banner = make_uma_banner(timeline=make_timeline(name="Kept Banner"))
        self.row = make_planned_row(self.user, banner_uma=self.uma_banner, number_of_pulls=7)

    def assert_not_changed(self, response, etag):
        self.assertEqual(response.status_code, 304)
        self.assertEqual(response.content, b"")
        self.assertEqual(response["ETag"], etag)
        self.assertEqual(response["Cache-Control"], "private, no-cache")
        self.assertIn("Authorization", response["Vary"])

    def test_every_answer_is_told_the_second_time(self):
        for who, client in (("guest", APIClient()), ("signed in", self.client)):
            for path in ("/calculator-data", REFS, "/pvp-catalogue"):
                with self.subTest(who=who, path=path):
                    first = client.get(path)
                    self.assertEqual(first.status_code, 200)
                    self.assertEqual(first["Cache-Control"], "private, no-cache")
                    self.assertIn("Authorization", first["Vary"])
                    self.assert_not_changed(
                        client.get(path, HTTP_IF_NONE_MATCH=first["ETag"]), first["ETag"])

    def test_the_tag_is_the_same_plain_and_gzipped(self):
        for client in (APIClient(), self.client):
            self.assertEqual(
                client.get(REFS)["ETag"], client.get(REFS, HTTP_ACCEPT_ENCODING="gzip")["ETag"])

    def test_a_rebuild_that_changes_nothing_keeps_the_tag(self):
        # The half-hourly rebuild (and a deploy) must not cost everyone a download.
        for client in (APIClient(), self.client):
            for path in (REFS, "/pvp-catalogue"):
                before = client.get(path)["ETag"]
                cache.clear()
                self.assertEqual(client.get(path)["ETag"], before)

    def test_a_guest_who_has_it_costs_no_queries(self):
        etag = APIClient().get(REFS)["ETag"]
        with self.assertNumQueries(0):
            self.assert_not_changed(APIClient().get(REFS, HTTP_IF_NONE_MATCH=etag), etag)

    def test_a_catalogue_edit_is_sent(self):
        for client in (APIClient(), self.client):
            etag = client.get(REFS)["ETag"]
            self.uma_banner.name += "!"
            self.uma_banner.save()
            self.assertEqual(client.get(REFS, HTTP_IF_NONE_MATCH=etag).status_code, 200)

    def test_the_persons_own_edit_is_sent(self):
        etag = self.client.get(REFS)["ETag"]
        UserPlannedBanner.objects.filter(pk=self.row.pk).update(number_of_pulls=8)
        answer = self.client.get(REFS, HTTP_IF_NONE_MATCH=etag)
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["user_planned_banner_data"][0]["number_of_pulls"], 8)

    def test_one_accounts_tag_is_nothing_to_anybody_else(self):
        # A shared browser: whoever asks next holds the last account's copy.
        etag = self.client.get(REFS)["ETag"]
        other, _ = auth_client(make_user("otheruser"))
        for client in (APIClient(), other):
            answer = client.get(REFS, HTTP_IF_NONE_MATCH=etag)
            self.assertEqual(answer.status_code, 200)
            self.assertEqual(answer.json()["user_planned_banner_data"], [])


class TimelineRefsTests(CalculatorTestCase):

    def setUp(self):
        self.timeline = make_timeline(name="Joined Banner")
        uma_banner = make_uma_banner(timeline=self.timeline)
        # The second one has the lower id, so the order isn't the ids'.
        second, first = Uma.objects.create(name="Second"), Uma.objects.create(name="First")
        UmasOnUmaBanner.objects.create(banner_uma=uma_banner, uma=first, recommendation="Pull her")
        UmasOnUmaBanner.objects.create(banner_uma=uma_banner, uma=second)
        support_banner = make_support_banner(timeline=self.timeline)
        for name, rarity, words in (("SSR", 3, "Pull this"), ("SR", 2, "Worth a copy"), ("R", 1, None)):
            card = SupportCard.objects.create(name=name, rarity=rarity)
            SupportsOnSupportBanner.objects.create(
                banner_support=support_banner, support_card=card, recommendation=words)

    @staticmethod
    def joined(answer):
        """What the client does with refs (frontend utils/timelineBanners.ts)."""
        umas = {banner["id"]: banner for banner in answer["banner_uma_data"]}
        supports = {banner["id"]: banner for banner in answer["banner_support_data"]}

        def nested(banner, ref, **card_lists):
            shown = {key: value for key, value in banner.items()
                     if key not in ("banner_timeline", "rate_up_picks", "rate_overrides")}
            return {**shown, **{
                key: [{**card, "recommendation": ref["recommendations"].get(str(card["id"]))} for card in cards]
                for key, cards in card_lists.items()
            }}

        rows = []
        for row in answer["banner_timeline_data"]:
            row = dict(row)
            uma_refs, support_refs = row.pop("banner_uma_refs"), row.pop("banner_support_refs")
            row["banner_umas"] = []
            for ref in uma_refs:
                banner = umas[ref["id"]]
                by_id = {uma["id"]: uma for uma in banner["umas"]}
                row["banner_umas"].append(nested(banner, ref, umas=[by_id[pk] for pk in ref["umas"]]))
            row["banner_supports"] = [
                nested(supports[ref["id"]], ref, **{
                    key: supports[ref["id"]][key] for key in ("support_cards", "other_rate_ups")})
                for ref in support_refs
            ]
            rows.append(row)
        return rows

    def test_the_refs_join_back_into_the_nested_banners(self):
        nested, refs = APIClient().get("/calculator-data").json(), APIClient().get(REFS).json()
        self.assertEqual(self.joined(refs), nested["banner_timeline_data"])
        [row] = nested["banner_timeline_data"]
        self.assertEqual(
            [uma["recommendation"] for uma in row["banner_umas"][0]["umas"]], ["Pull her", None])
        self.assertEqual(
            [card["recommendation"] for card in row["banner_supports"][0]["other_rate_ups"]], ["Worth a copy", None])

    def test_nothing_else_differs_between_the_shapes(self):
        user = make_user()
        make_planned_row(user, banner_uma=self.timeline.uma_banners.get(), number_of_pulls=7)
        for client in (APIClient(), auth_client(user)[0]):
            nested, refs = client.get("/calculator-data").json(), client.get(REFS).json()
            self.assertNotIn("banner_umas", refs["banner_timeline_data"][0])
            del nested["banner_timeline_data"], refs["banner_timeline_data"]
            self.assertEqual(nested, refs)

    def test_only_refs_asks_for_refs(self):
        # A tab from before the parameter, and any value this API doesn't know.
        for path in ("/calculator-data", "/calculator-data?timeline=", "/calculator-data?timeline=other"):
            row = APIClient().get(path).json()["banner_timeline_data"][0]
            self.assertIn("banner_umas", row)
            self.assertNotIn("banner_uma_refs", row)

    def test_one_rebuild_fills_both(self):
        APIClient().get("/calculator-data")
        with self.assertNumQueries(0):
            answer = APIClient().get(REFS, HTTP_ACCEPT_ENCODING="gzip")
        self.assertEqual(answer.content, public_payload_cache.read_entry().refs.guest_gzip)
        self.assertIn("banner_uma_refs", json.loads(gzip.decompress(answer.content))["banner_timeline_data"][0])


class ChangelogDateTests(CalculatorTestCase):

    def test_site_content_says_when_the_changelog_was_last_added_to(self):
        self.assertIsNone(APIClient().get("/site-content").json()["changelog_date"])
        for day in (3, 9, 5):
            ChangelogEntry.objects.create(title="Release", date=datetime.date(2026, 12, day))
        self.assertEqual(APIClient().get("/site-content").json()["changelog_date"], "2026-12-09")
        self.assertEqual(APIClient().get("/changelog").json()[0]["date"], "2026-12-09")
