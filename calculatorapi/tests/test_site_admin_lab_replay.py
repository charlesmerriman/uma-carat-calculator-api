"""The Lab's time machine (site_admin/lab_replay.py): a past day rebuilt by
playing the change trail backwards. The first test is the one that matters:
it saves a snapshot, makes every kind of trailed write through the real
routes, replays, and gets the saved snapshot back. That holds the trail's
JSON and the snapshot's to one format; the rest pin what a replay admits it
cannot know, and what it refuses."""

import datetime

from django.contrib.auth.models import Permission
from django.test import override_settings
from django.utils import timezone

from calculatorapi.models import (
    AdminChange, AdminChangeSource, BannerTimeline, BannerUma, CalculationConstants, ChampionsMeeting, StoryEvent,
)
from calculatorapi.site_admin import lab_replay, trail
from calculatorapi.site_admin.django_admin import NO_FIELDS_RECORDED
from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import auth_client, make_champions_meeting, make_timeline, make_uma_banner, make_user

SNAPSHOT = "/site-admin/lab/snapshot"
DATES = "/site-admin/lab/dates"
UTC = datetime.timezone.utc


def _superuser(username="root"):
    user = make_user(username, is_staff=True)
    user.is_superuser = True
    user.save(update_fields=["is_superuser"])
    return user


def _rows(answer, resource):
    table = next(table for table in answer["tables"] if table["resource"] == resource)
    return {row["id"]: row for row in table["rows"]}


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class LabReplayTests(CalculatorTestCase):  # pylint: disable=too-many-instance-attributes
    def setUp(self):
        self.root = _superuser()
        self.api, _ = auth_client(self.root)
        now = timezone.now().replace(microsecond=0)
        jp_anchor = now - datetime.timedelta(days=500)
        run = datetime.timedelta(days=10)
        self.anchor = make_timeline(
            name="Anchor", jp_start_date=jp_anchor, jp_end_date=jp_anchor + run,
            global_start_date=now - datetime.timedelta(days=10), global_end_date=now,
        )
        first = jp_anchor + datetime.timedelta(days=30)
        self.first = make_timeline(name="First", jp_start_date=first, jp_end_date=first + run)
        second = jp_anchor + datetime.timedelta(days=40)
        self.second = make_timeline(name="Second", jp_start_date=second, jp_end_date=second + run)
        third = jp_anchor + datetime.timedelta(days=60)
        self.third = make_timeline(name="Third", jp_start_date=third, jp_end_date=third + run)
        self.banner = make_uma_banner(timeline=self.first, name="First's banner")
        self.meeting = make_champions_meeting(name="CM", jp_start_date=first, jp_end_date=first + run)
        # The trail began three days ago, with one edit.
        self.patch("championsmeeting", self.meeting.pk, {"name": "CM 1"})
        AdminChange.objects.update(created_at=timezone.now() - datetime.timedelta(days=3))
        self.day = (timezone.now().astimezone(UTC).date() - datetime.timedelta(days=1)).isoformat()

    def get(self, path, status=200):
        response = self.api.get(path)
        self.assertEqual(response.status_code, status, response.content[:600])
        return response.json()

    def patch(self, resource, object_id, fields=None, inlines=None):
        version = self.get(f"/site-admin/{resource}/{object_id}")["version"]
        body = {"version": version, "fields": fields or {}, "inlines": inlines or {}}
        response = self.api.patch(f"/site-admin/{resource}/{object_id}", body, format="json")
        self.assertEqual(response.status_code, 200, response.content[:800])
        return response.json()

    def test_every_kind_of_trailed_write_plays_back_to_the_snapshot_that_was_saved(self):  # pylint: disable=too-many-locals,too-many-statements
        saved = self.get(SNAPSHOT)
        saved_dates = self.get(DATES)

        # A change, then another to the same field; a change to a date (so the calendar moves).
        self.patch("bannertimeline", self.first.pk, {"schedule_offset_days": 5, "name": "First, renamed"})
        self.patch("bannertimeline", self.first.pk, {"schedule_offset_days": 7})
        # An inline row changed on its parent's page.
        self.patch("bannertimeline", self.first.pk, inlines={
            "uma_banners": {"change": [{"id": self.banner.pk, "fields": {"is_recommended": True}}]}})
        # An add.
        added = self.api.post("/site-admin/bannertimeline", {"fields": {
            "name": "Added since", "jp_start_date": "2026-01-01T22:00:00Z", "jp_end_date": "2026-01-10T21:59:59Z",
        }}, format="json")
        self.assertEqual(added.status_code, 201, added.content[:600])
        # A delete.
        preview = self.get(f"/site-admin/bannertimeline/{self.third.pk}/delete")
        gone = self.api.delete(
            f"/site-admin/bannertimeline/{self.third.pk}", {"confirm": preview["total"]}, format="json")
        self.assertEqual(gone.status_code, 200, gone.content[:600])
        # A change and its Undo.
        self.patch("championsmeeting", self.meeting.pk, {"name": "CM renamed"})
        newest = AdminChange.objects.order_by("-id").first().pk
        undone = self.api.post(f"/site-admin/changes/{newest}/revert", {}, format="json")
        self.assertEqual(undone.status_code, 200, undone.content[:600])
        self.patch("championsmeeting", self.meeting.pk, {"schedule_offset_days": 2})

        # The live data has moved.
        self.assertNotEqual(_rows(self.get(SNAPSHOT), "bannertimeline"), _rows(saved, "bannertimeline"))

        replayed = self.get(f"{SNAPSHOT}?as_of={self.day}")
        self.assertEqual(replayed["as_of"], 0)
        self.assertEqual(replayed["left_out"], saved["left_out"])
        self.assertEqual([table["resource"] for table in replayed["tables"]],
                         [table["resource"] for table in saved["tables"]])
        third = str(self.third.pk)
        partial = replayed["replay"]["gaps"]["partial"]
        self.assertEqual([(gap["resource"], str(gap["id"])) for gap in partial], [("bannertimeline", third)])
        missing = set(partial[0]["missing"])
        # A delete's row holds the editable columns: the dates are among them, so the calendar is whole.
        self.assertFalse(missing & {"name", "jp_start_date", "jp_end_date", "schedule_offset_days"}, missing)
        for was, now in zip(saved["tables"], replayed["tables"]):
            was_rows = {row["id"]: row for row in was["rows"]}
            now_rows = {row["id"]: row for row in now["rows"]}
            self.assertEqual(sorted(now_rows), sorted(was_rows), was["resource"])
            self.assertEqual(now["count"], was["count"])
            for row_id, row in was_rows.items():
                if was["resource"] == "bannertimeline" and row_id == self.third.pk:
                    # Put back from its delete row: every column that row held, and the dates worked out from them.
                    held = {key: value for key, value in row.items() if key not in missing and key != "picture"}
                    self.assertEqual({key: now_rows[row_id][key] for key in held}, held)
                else:
                    self.assertEqual(now_rows[row_id], row, (was["resource"], row_id))

        block = replayed["replay"]
        self.assertEqual(block["day"], self.day)
        self.assertEqual(block["gaps"]["mismatch"], [])
        self.assertEqual(block["gaps"]["no_values"], [])
        self.assertFalse(block["gaps"]["constants"])
        moved = {(entry["resource"], entry["id"]): entry for entry in block["changed"]}
        self.assertEqual(moved[("bannertimeline", self.first.pk)]["fields"], ["name", "schedule_offset_days"])
        self.assertEqual(moved[("bannertimeline", added.json()["id"])]["op"], "added")
        self.assertEqual(moved[("bannertimeline", self.third.pk)]["op"], "removed")
        self.assertEqual(moved[("banneruma", self.banner.pk)]["fields"], ["is_recommended"])
        self.assertEqual(moved[("championsmeeting", self.meeting.pk)]["fields"], ["name", "schedule_offset_days"])
        self.assertEqual(block["changed_total"], len(block["changed"]))

        # The Dates tool's answer for that day is the one it gave then, working included.
        dates = self.get(f"{DATES}?as_of={self.day}")
        self.assertEqual(dates["as_of"], 0)
        self.assertEqual(dates["rows"], saved_dates["rows"])
        self.assertEqual(dates["replay"]["day"], self.day)
        # Nothing was written by looking.
        self.assertEqual(BannerTimeline.objects.get(pk=self.first.pk).schedule_offset_days, 7)
        self.assertFalse(BannerTimeline.objects.filter(pk=self.third.pk).exists())

    def test_only_the_tables_asked_for_are_sent_and_their_dates_are_still_that_days(self):
        saved = self.get(f"{SNAPSHOT}?tables=championsmeeting")
        # The meeting's own row does not change; a banner before it gains an offset, which carries to it.
        self.patch("bannertimeline", self.anchor.pk, {"global_end_date": None, "global_start_date": None})
        replayed = self.get(f"{SNAPSHOT}?tables=championsmeeting&as_of={self.day}")
        self.assertEqual([table["resource"] for table in replayed["tables"]], ["championsmeeting"])
        self.assertEqual(_rows(replayed, "championsmeeting"), _rows(saved, "championsmeeting"))
        # The banner calendar was read for the dates' sake and is not reported on.
        self.assertEqual(replayed["replay"]["changed"], [])
        self.assertIn("bannertimeline", replayed["left_out"])

    def test_an_events_dates_are_that_days_whether_its_own_row_or_its_banner_moved(self):
        linked = StoryEvent.objects.create(name="Linked event", banner_timeline=self.first)
        own = StoryEvent.objects.create(name="Own dates", jp_start_at=self.first.jp_start_date,
                                        jp_end_at=self.first.jp_end_date)
        saved = _rows(self.get(SNAPSHOT), "storyevent")
        self.assertIsNotNone(saved[linked.pk]["computed"])
        # The banner the first hangs off moves; the second moves to another banner and gains dates.
        self.patch("bannertimeline", self.first.pk, {"schedule_offset_days": 12})
        self.patch("storyevent", linked.pk, {"banner_timeline": self.second.pk})
        self.patch("storyevent", own.pk, {"jp_start_at": "2026-03-01T03:00:00Z", "jp_end_at": "2026-03-09T03:00:00Z"})
        live = _rows(self.get(SNAPSHOT), "storyevent")
        self.assertNotEqual(live[linked.pk]["computed"], saved[linked.pk]["computed"])
        replayed = _rows(self.get(f"{SNAPSHOT}?as_of={self.day}"), "storyevent")
        self.assertEqual(replayed, saved)

    def test_a_write_that_left_no_trail_row_shows_as_a_mismatch(self):
        self.patch("bannertimeline", self.first.pk, {"schedule_offset_days": 5})
        # A deploy's import, a migration, a fix on the server: no trail row.
        BannerTimeline.objects.filter(pk=self.first.pk).update(schedule_offset_days=9)
        gaps = self.get(f"{SNAPSHOT}?as_of={self.day}")["replay"]["gaps"]
        self.assertEqual(gaps["mismatch"], [
            {"resource": "bannertimeline", "id": self.first.pk, "label": "First", "field": "schedule_offset_days"}])
        self.assertEqual(gaps["mismatch_total"], 1)
        # A record that went without a delete row is named too, with no field.
        self.patch("championsmeeting", self.meeting.pk, {"name": "Soon gone"})
        ChampionsMeeting.objects.filter(pk=self.meeting.pk).delete()
        gaps = self.get(f"{SNAPSHOT}?as_of={self.day}")["replay"]["gaps"]
        self.assertIn({"resource": "championsmeeting", "id": self.meeting.pk, "label": "Soon gone", "field": None},
                      gaps["mismatch"])

    def test_a_list_action_and_a_change_to_the_constants_are_said_not_guessed(self):
        trail.record(actor=self.root, source=AdminChangeSource.DJANGO, obj=self.first, action="confirm_dates",
                     note="Confirmed.", undo_blocked=NO_FIELDS_RECORDED)
        trail.record(actor=self.root, source=AdminChangeSource.DJANGO, obj=CalculationConstants.load(),
                     action=trail.CHANGE, before={"prediction_factor": "1.00"}, after={"prediction_factor": "0.90"})
        gaps = self.get(f"{SNAPSHOT}?as_of={self.day}")["replay"]["gaps"]
        self.assertEqual([(gap["resource"], gap["id"], gap["action"]) for gap in gaps["no_values"]],
                         [("bannertimeline", self.first.pk, "confirm_dates")])
        self.assertTrue(gaps["constants"])
        # The columns a deploy's import sets again are named for the tables in the answer.
        heavy = self.get(f"{SNAPSHOT}?tables=skill&as_of={self.day}")["replay"]["gaps"]["import_columns"]
        self.assertIn("name", heavy["skill"])

    def test_a_day_that_cannot_be_shown_is_refused(self):
        today = timezone.now().astimezone(UTC).date()
        for day, words in (
            (today.isoformat(), "not over yet"),
            ((today + datetime.timedelta(days=4)).isoformat(), "not over yet"),
            ("yesterday", "YYYY-MM-DD"),
            ((today - datetime.timedelta(days=9)).isoformat(), "The history starts on"),
        ):
            for path in (SNAPSHOT, DATES):
                answer = self.get(f"{path}?as_of={day}", status=400)
                self.assertIn(words, answer["error"], day)
        earliest = (today - datetime.timedelta(days=3)).isoformat()
        too_early = (today - datetime.timedelta(days=9)).isoformat()
        self.assertEqual(self.get(f"{SNAPSHOT}?as_of={too_early}", 400)["earliest_day"], earliest)
        # The earliest day itself can be shown, and the small route says which it is.
        self.get(f"{SNAPSHOT}?as_of={earliest}")
        self.assertEqual(self.get("/site-admin/lab/as-of")["earliest_day"], earliest)
        self.assertEqual(lab_replay.earliest_day(), earliest)
        AdminChange.objects.all().delete()
        self.assertIn("No change has been recorded", self.get(f"{SNAPSHOT}?as_of={self.day}", status=400)["error"])
        self.assertIsNone(self.get("/site-admin/lab/as-of")["earliest_day"])

    def test_too_long_a_history_is_refused_rather_than_built(self):
        original = lab_replay.REPLAY_CAP
        lab_replay.REPLAY_CAP = 1
        try:
            self.patch("bannertimeline", self.first.pk, {"schedule_offset_days": 5})
            self.patch("bannertimeline", self.first.pk, {"schedule_offset_days": 6})
            self.assertIn("Pick a later day", self.get(f"{SNAPSHOT}?as_of={self.day}", status=400)["error"])
        finally:
            lab_replay.REPLAY_CAP = original

    def test_a_table_the_caller_may_not_view_is_never_replayed(self):
        viewer = make_user("viewer", is_staff=True)
        viewer.user_permissions.add(Permission.objects.get(codename="view_bannertimeline"))
        client, _ = auth_client(viewer)
        self.patch("championsmeeting", self.meeting.pk, {"name": "Not for the viewer"})
        self.patch("bannertimeline", self.first.pk, inlines={
            "uma_banners": {"change": [{"id": self.banner.pk, "fields": {"is_recommended": True}}]}})
        response = client.get(f"{SNAPSHOT}?as_of={self.day}")
        self.assertEqual(response.status_code, 200, response.content[:400])
        answer = response.json()
        self.assertEqual([table["resource"] for table in answer["tables"]], ["bannertimeline"])
        # Neither the meeting's row nor the inline row on a table they cannot open.
        self.assertEqual(answer["replay"]["changed"], [])
        self.assertNotIn("Not for the viewer", response.content.decode())
        self.assertTrue(BannerUma.objects.get(pk=self.banner.pk).is_recommended)

    def test_a_guest_a_player_and_bare_staff_are_refused_like_the_rest_of_the_lab(self):
        for user in (make_user("player"), make_user("bare", is_staff=True)):
            client, _ = auth_client(user)
            for path in (SNAPSHOT, DATES):
                self.assertEqual(client.get(f"{path}?as_of={self.day}").status_code, 404, user.username)
