"""
Admin mode's needs-attention checks (site_admin/attention.py, notes/admin-mode-plan.md
PR 10): what each check lists, that a save takes a fixed row off at once,
"Mark as fine" and its Undo, the Library's `?attention=<key>`, the missing-
from-the-game-files check, who sees which check, the query cost, and Today's
bot preview.
"""

import datetime
import json
import tempfile
from pathlib import Path
from unittest import mock

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from calculatorapi import game_data_sources
from calculatorapi.models import AttentionDismissal, BannerTimeline, DiscordMessage, Uma
from calculatorapi.site_admin import attention
from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import auth_client, make_game_event, make_timeline, make_uma_banner, make_user

PICTURE = "banner_timelines/window.png"


def _superuser(username="root"):
    user = make_user(username, is_staff=True)
    user.is_superuser = True
    user.save(update_fields=["is_superuser"])
    return user


def _check(answer, key):
    return next(entry for entry in answer["checks"] if entry["key"] == key)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class AttentionTests(CalculatorTestCase):
    def setUp(self):
        self.root = _superuser()
        self.api, _ = auth_client(self.root)
        # A real snapshot is in the repo; these tests name their own (none).
        patcher = mock.patch.object(game_data_sources, "SNAPSHOT_DIR", Path(tempfile.mkdtemp()))
        patcher.start()
        self.addCleanup(patcher.stop)

    def checks(self, client=None):
        response = (client or self.api).get("/site-admin/attention")
        self.assertEqual(response.status_code, 200, response.content[:300])
        return response.json()

    def test_a_window_with_no_picture_is_listed_and_a_save_takes_it_off_at_once(self):
        bare = make_timeline(name="Bare window")
        BannerTimeline.objects.filter(pk=make_timeline(name="Pictured").pk).update(image=PICTURE)
        listed = _check(self.checks(), "window-no-picture")
        self.assertEqual([item["label"] for item in listed["items"]], ["Bare window"])
        self.assertEqual((listed["resource"], listed["issue"], listed["can_dismiss"]),
                         ("bannertimeline", "No picture", True))
        version = self.api.get(f"/site-admin/bannertimeline/{bare.pk}").json()["version"]
        saved = self.api.patch(f"/site-admin/bannertimeline/{bare.pk}",
                               {"version": version, "fields": {"image": PICTURE}}, format="json")
        self.assertEqual(saved.status_code, 200, saved.content[:300])
        # The save's trail row dropped the cached answer: no five-minute wait.
        self.assertEqual(_check(self.checks(), "window-no-picture")["count"], 0)

    def test_the_library_lists_a_check_by_its_key(self):
        bare = make_timeline(name="Bare window")
        pictured = make_timeline(name="Pictured")
        BannerTimeline.objects.filter(pk=pictured.pk).update(image=PICTURE)
        listing = self.api.get("/site-admin/bannertimeline?attention=window-no-picture").json()
        self.assertEqual([row["id"] for row in listing["rows"]], [bare.pk])
        self.assertEqual(listing["attention"], "window-no-picture")
        # A filter picked on the check's list keeps the key, never the ids.
        queries = [choice["query"] for spec in listing["filters"] for choice in spec["choices"]]
        self.assertTrue(queries and all("attention=window-no-picture" in query for query in queries))
        self.assertFalse(any("id__in" in query for query in queries))
        # Another table's check, or none at all, is refused.
        self.assertEqual(self.api.get("/site-admin/bannertimeline?attention=uma-no-borderless").status_code, 400)
        self.assertEqual(self.api.get("/site-admin/bannertimeline?attention=nope").status_code, 400)

    def test_mark_as_fine_and_its_undo(self):
        bare = make_timeline(name="Bare window")
        url = f"/site-admin/attention/window-no-picture/{bare.pk}"
        self.assertEqual(self.api.post(url).status_code, 201)
        self.assertEqual(_check(self.checks(), "window-no-picture")["count"], 0)
        dismissed = self.api.get("/site-admin/attention?dismissed=1").json()["dismissed"]
        self.assertEqual(
            [(row["check"], row["object_id"], row["label"], row["by"]) for row in dismissed],
            [("window-no-picture", str(bare.pk), "Bare window", self.root.username)],
        )
        # Twice is still once.
        self.assertEqual(self.api.post(url).status_code, 201)
        self.assertEqual(AttentionDismissal.objects.count(), 1)
        self.assertEqual(self.api.delete(url).status_code, 204)
        self.assertEqual(_check(self.checks(), "window-no-picture")["count"], 1)
        self.assertEqual(self.api.post("/site-admin/attention/nope/1").status_code, 404)

    def test_who_sees_which_check(self):
        from django.contrib.auth.models import Permission  # pylint: disable=import-outside-toplevel
        editor = make_user("viewer", is_staff=True)
        editor.user_permissions.add(Permission.objects.get(codename="view_bannertimeline"))
        client, _ = auth_client(editor)
        bare = make_timeline(name="Bare window")
        keys = {entry["key"]: entry["can_dismiss"] for entry in self.checks(client)["checks"]}
        self.assertEqual(keys, {"window-no-picture": False, "window-predicted-running": False,
                                "window-global-dates-known": False})
        self.assertEqual(client.post(f"/site-admin/attention/window-no-picture/{bare.pk}").status_code, 404)
        player, _ = auth_client(make_user("player"))
        self.assertEqual(player.get("/site-admin/attention").status_code, 404)

    def test_upcoming_events_with_no_rewards_and_the_purpose_line_window(self):
        now = timezone.now()
        soon = make_timeline(name="Soon", global_start_date=now + datetime.timedelta(days=3),
                             global_end_date=now + datetime.timedelta(days=13))
        later = make_timeline(name="Later", global_start_date=now + datetime.timedelta(days=60),
                              global_end_date=now + datetime.timedelta(days=70))
        past = make_timeline(name="Past", global_start_date=now - datetime.timedelta(days=60),
                             global_end_date=now - datetime.timedelta(days=50))
        make_game_event("Nothing yet", banner_timeline=soon)
        make_game_event("Has carats", banner_timeline=soon, carat_amount=50)
        make_game_event("Long over", banner_timeline=past)
        make_game_event("No banner")
        answer = self.checks()
        self.assertEqual([item["label"] for item in _check(answer, "event-no-rewards")["items"]], ["Nothing yet"])
        on_soon = Uma.objects.create(name="Kitasan Black", game_id=106801)
        on_later = Uma.objects.create(name="Satono Diamond", game_id=106701)
        make_uma_banner(soon).umas.add(on_soon)
        make_uma_banner(later).umas.add(on_later)
        attention.forget()
        items = _check(self.checks(), "uma-no-purpose")["items"]
        self.assertEqual([item["label"] for item in items], ["Kitasan Black"])

    def test_each_check_says_whether_it_is_about_something_soon(self):
        # Today lists the checks in two groups; the group is the check's own word.
        urgency = {check["key"]: check["urgency"] for check in self.checks()["checks"]}
        self.assertEqual(set(urgency.values()), {"soon", "backlog"})
        self.assertEqual(urgency["window-predicted-running"], "soon")
        self.assertEqual(urgency["uma-no-purpose"], "soon")
        self.assertEqual(urgency["card-no-borderless"], "backlog")
        self.assertEqual(urgency["window-no-picture"], "backlog")

    def test_missing_from_the_game_files(self):
        folder = Path(tempfile.mkdtemp())
        (folder / "cards.json").write_text(json.dumps([
            {"id": 109901, "name": "[Test] Durandal", "chara_name": "Durandal"},
            {"id": 106801, "name": "[Wild] Kitasan Black", "chara_name": "Kitasan Black"},
        ]))
        Uma.objects.create(name="Kitasan Black", game_id=106801)
        unlinked = Uma.objects.create(name="Durandal (Test)", game_id=None)
        with mock.patch.object(game_data_sources, "SNAPSHOT_DIR", folder):
            items = _check(self.checks(), "uma-missing")["items"]
        self.assertEqual(items, [{"game_id": 109901, "name": "[Test] Durandal",
                                  "existing": {"id": unlinked.pk, "label": "Durandal (Test)"}}])
        # No snapshot at all: an empty list, never an error.
        attention.forget()
        self.assertEqual(_check(self.checks(), "card-missing")["items"], [])

    def test_the_answer_is_built_in_a_bounded_number_of_queries_then_cached(self):
        for index in range(5):
            make_timeline(name=f"Window {index}")
        self.checks()  # Warm-up: content types and the like, paid once per process.
        attention.forget()
        with CaptureQueriesContext(connection) as built:
            attention.answer()
        # About one per check, the shared date maps, the dismissals: never one per row.
        self.assertLessEqual(len(built.captured_queries), 25, [query["sql"][:80] for query in built.captured_queries])
        with CaptureQueriesContext(connection) as cached:
            attention.answer()
        self.assertEqual(len(cached.captured_queries), 0)

    def test_the_bot_preview_says_which_posts_are_already_claimed(self):
        now = timezone.now()
        window = make_timeline(name="Tomorrow's banner", global_start_date=now + datetime.timedelta(days=2),
                               global_end_date=now + datetime.timedelta(days=12))
        moments = self.api.get("/site-admin/bot-preview").json()["moments"]
        mine = [moment for moment in moments if moment["key"].startswith(f"banner-{window.pk}-")]
        self.assertTrue(mine)
        self.assertFalse(any(moment["claimed"] for moment in mine))
        DiscordMessage.objects.create(key=f"announce:{mine[0]['key']}", channel_id="1")
        again = self.api.get("/site-admin/bot-preview").json()["moments"]
        self.assertTrue(next(moment for moment in again if moment["key"] == mine[0]["key"])["claimed"])
