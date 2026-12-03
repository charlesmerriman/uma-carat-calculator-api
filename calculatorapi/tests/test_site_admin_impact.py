"""Admin mode's "what this save changes" (site_admin/impact.py): worked out in
memory, writing nothing, and agreeing with what a real save then does."""

import datetime

from django.test import override_settings
from django.utils import timezone

from calculatorapi.models import AdminChange, BannerTimeline, CalculationConstants, DiscordMessage
from calculatorapi.predictions import build_effective_date_maps
from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import auth_client, make_timeline, make_uma_banner, make_user


def _superuser():
    user = make_user("root", is_staff=True)
    user.is_superuser = True
    user.save(update_fields=["is_superuser"])
    return user


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class ImpactTests(CalculatorTestCase):
    def setUp(self):
        self.api, _ = auth_client(_superuser())
        now = timezone.now().replace(microsecond=0)
        factor = float(CalculationConstants.load().prediction_factor)
        jp_anchor = now - datetime.timedelta(days=500)
        # A confirmed window, the anchor every later window is predicted from.
        self.anchor = make_timeline(
            name="Anchor", jp_start_date=jp_anchor, jp_end_date=jp_anchor + datetime.timedelta(days=10),
            global_start_date=now - datetime.timedelta(days=10), global_end_date=now,
        )
        # Two predicted windows: the first starts about three days from now.
        gap = datetime.timedelta(days=13 / factor)
        run = datetime.timedelta(days=10)
        self.next = make_timeline(name="Next", jp_start_date=jp_anchor + gap, jp_end_date=jp_anchor + gap + run)
        later = jp_anchor + 2 * gap
        self.later = make_timeline(name="Later", jp_start_date=later, jp_end_date=later + run)

    def impact(self, obj, body):
        response = self.api.post(f"/site-admin/bannertimeline/{obj.pk}/impact", body, format="json")
        self.assertEqual(response.status_code, 200, response.content[:400])
        return response.json()

    def test_an_offset_moves_every_later_predicted_window_and_writes_nothing(self):
        answer = self.impact(self.next, {"fields": {"schedule_offset_days": 7}})
        moved = {row["id"]: row for row in answer["dates"]}
        self.assertEqual(set(moved), {self.next.pk, self.later.pk})
        for row in moved.values():
            before = datetime.datetime.fromisoformat(row["before"]["start"])
            after = datetime.datetime.fromisoformat(row["after"]["start"])
            self.assertEqual(after - before, datetime.timedelta(days=7))
        # Nothing was saved, and nothing left a history row.
        self.next.refresh_from_db()
        self.assertEqual(self.next.schedule_offset_days, 0)
        self.assertFalse(AdminChange.objects.exists())

    def test_the_preview_agrees_with_a_real_save(self):
        answer = self.impact(self.next, {"fields": {"schedule_offset_days": 7}})
        BannerTimeline.objects.filter(pk=self.next.pk).update(schedule_offset_days=7)
        saved = build_effective_date_maps()[BannerTimeline]
        for row in answer["dates"]:
            self.assertEqual(
                datetime.datetime.fromisoformat(row["after"]["start"]), saved[row["id"]]["start_date"], row["label"],
            )

    def test_a_relative_offset_previews_the_same_as_a_real_save(self):
        """"Later ends 2 days after Next ends": the preview reads the rule's
        columns (the foreign key arrives as an id under the field's name) and
        lands where the saved rule does."""
        rule = {"offset_relative_to": self.next.pk, "offset_reference_point": "end",
                "offset_own_point": "end", "offset_relative_days": 2}
        answer = self.impact(self.later, {"fields": rule})
        self.assertIn(self.later.pk, {row["id"] for row in answer["dates"]})
        BannerTimeline.objects.filter(pk=self.later.pk).update(
            offset_relative_to=self.next, offset_reference_point="end", offset_own_point="end",
            offset_relative_days=2,
        )
        saved = build_effective_date_maps()[BannerTimeline]
        self.assertTrue(saved[self.later.pk]["rule_met"])
        for row in answer["dates"]:
            self.assertEqual(
                datetime.datetime.fromisoformat(row["after"]["start"]), saved[row["id"]]["start_date"], row["label"],
            )

    def test_confirming_dates_moves_the_windows_predicted_from_it(self):
        start = (timezone.now() + datetime.timedelta(days=5)).replace(microsecond=0)
        answer = self.impact(self.next, {"fields": {
            "global_start_date": start.isoformat(),
            "global_end_date": (start + datetime.timedelta(days=10)).isoformat(),
        }})
        moved = {row["id"]: row for row in answer["dates"]}
        self.assertFalse(moved[self.next.pk]["after"]["predicted"])
        self.assertIn(self.later.pk, moved)

    def test_the_bot_post_that_moves_and_whether_it_was_claimed(self):
        DiscordMessage.objects.create(key=f"announce:banner-{self.next.pk}-tomorrow", channel_id="1")
        answer = self.impact(self.next, {"fields": {"schedule_offset_days": 2}})
        tomorrow = next(move for move in answer["bot"] if move["key"] == f"banner-{self.next.pk}-tomorrow")
        self.assertTrue(tomorrow["claimed"])
        self.assertEqual(
            datetime.datetime.fromisoformat(tomorrow["after"]) - datetime.datetime.fromisoformat(tomorrow["before"]),
            datetime.timedelta(days=2),
        )

    def test_a_removed_row_counts_what_goes_with_it(self):
        banner = make_uma_banner(timeline=self.next)
        answer = self.impact(self.next, {"inlines": {"uma_banners": {"delete": [banner.pk]}}})
        self.assertEqual(answer["removes"]["total"], 1)
        self.assertEqual(answer["dates"], [])

    def test_a_row_of_another_record_counts_nothing(self):
        banner = make_uma_banner(timeline=self.later)
        answer = self.impact(self.next, {"inlines": {"uma_banners": {"delete": [banner.pk]}}})
        self.assertIsNone(answer["removes"])

    def test_a_player_gets_404(self):
        player, _ = auth_client(make_user("player"))
        response = player.post(f"/site-admin/bannertimeline/{self.next.pk}/impact", {}, format="json")
        self.assertEqual(response.status_code, 404)
