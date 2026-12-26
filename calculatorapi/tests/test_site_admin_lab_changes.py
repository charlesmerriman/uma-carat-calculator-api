"""The Lab's change sets (site_admin/lab_changes.py): a dry run that checks a
set with the forms and writes nothing, the one guard that keeps the Lab to
changing and adding, and the publish that saves a set as one batch."""

import datetime
import json
from pathlib import Path
from unittest import mock

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from calculatorapi import (
    free_card_event_import, gacha_import, game_data_values, public_payload_cache, story_event_import,
)
from calculatorapi.management.commands.import_game_data import skill_values, support_values
from calculatorapi.models import (
    AdminChange, BannerTimeline, CalculationConstants, ClubRank, GameGacha, Skill, StoryEvent, SupportCard, Uma,
)
from calculatorapi.site_admin import lab, lab_changes
from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import auth_client, make_champions_meeting, make_timeline, make_user

DRY_RUN = "/site-admin/lab/dry-run"
PUBLISH = "/site-admin/lab/publish"
SNAPSHOT_DIR = Path(__file__).resolve().parents[2] / "scripts" / "data" / "master_snapshot"
WRITING = ("INSERT", "UPDATE", "DELETE")


def _superuser(username="root"):
    user = make_user(username, is_staff=True)
    user.is_superuser = True
    user.save(update_fields=["is_superuser"])
    return user


def _when(text):
    return datetime.datetime.fromisoformat(text)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class LabChangesTestCase(CalculatorTestCase):  # pylint: disable=too-many-instance-attributes
    def setUp(self):
        self.api, _ = auth_client(_superuser())
        now = timezone.now().replace(microsecond=0)
        jp_anchor = now - datetime.timedelta(days=500)
        self.run = datetime.timedelta(days=10)
        # A confirmed window (the anchor) and two predicted ones after it.
        self.anchor = make_timeline(
            name="Anchor", jp_start_date=jp_anchor, jp_end_date=jp_anchor + self.run,
            global_start_date=now - datetime.timedelta(days=10), global_end_date=now,
        )
        first = jp_anchor + datetime.timedelta(days=30)
        self.first = make_timeline(name="First", jp_start_date=first, jp_end_date=first + self.run)
        second = jp_anchor + datetime.timedelta(days=60)
        self.second = make_timeline(name="Second", jp_start_date=second, jp_end_date=second + self.run)
        self.meeting = make_champions_meeting(name="CM", jp_start_date=second, jp_end_date=second + self.run)
        self.rank = ClubRank.objects.create(name="SS", income_amount=400)
        self.jp_anchor = jp_anchor
        # The constants row is made the first time anything reads it: here, so no test mistakes that for a write.
        CalculationConstants.load()

    def offset(self, window, days):
        return {"op": "update", "resource": "bannertimeline", "id": window.pk,
                "body": {"fields": {"schedule_offset_days": days}}}

    def dry_run(self, writes, status=200, **extra):
        response = self.api.post(DRY_RUN, {"writes": writes, **extra}, format="json")
        self.assertEqual(response.status_code, status, response.content[:600])
        return response.json()

    def publish(self, writes, status=200, **extra):
        response = self.api.post(PUBLISH, {"writes": writes, **extra}, format="json")
        self.assertEqual(response.status_code, status, response.content[:600])
        return response.json()

    def with_versions(self, writes):
        """What the Lab's Review does: each update takes the version its dry run answered."""
        checked = self.dry_run(writes)["writes"]
        return [
            {**write, "body": {**write["body"], "version": entry["version"]}} if write["op"] == "update" else write
            for write, entry in zip(writes, checked)
        ]


class DryRunTests(LabChangesTestCase):
    def test_it_says_what_moves_and_writes_nothing(self):
        writes = [
            self.offset(self.first, 7),
            # A form that fails, in the same set: the rest is still checked.
            {"op": "update", "resource": "clubrank", "id": self.rank.pk, "body": {"fields": {"income_amount": "lots"}}},
        ]
        with (mock.patch.object(public_payload_cache, "invalidate") as invalidate,
              CaptureQueriesContext(connection) as queries):
            answer = self.dry_run(writes)
        written = [query["sql"] for query in queries if query["sql"].lstrip().upper().startswith(WRITING)]
        # The throttle and the session may write; the content tables never.
        self.assertEqual([sql for sql in written if "calculatorapi_" in sql], [], written)
        invalidate.assert_not_called()
        self.assertFalse(AdminChange.objects.exists())
        self.first.refresh_from_db()
        self.assertEqual(self.first.schedule_offset_days, 0)

        self.assertFalse(answer["ok"])
        ok, failed = answer["writes"]
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["changes"], [{"field": "schedule_offset_days", "before": 0, "after": 7}])
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["errors"][0]["path"], "fields.income_amount")

        moved = {(row["resource"], row["id"]): row for row in answer["dates"]["moved"]}
        # The Champions Meeting has no confirmed meeting to be measured from, so it has no date to move.
        self.assertEqual(set(moved), {("bannertimeline", self.first.pk), ("bannertimeline", self.second.pk)})
        for row in moved.values():
            self.assertEqual(_when(row["after"]["start"]) - _when(row["before"]["start"]), datetime.timedelta(days=7))
        # The whole calendar as it would be, in GET /site-admin/lab/dates' row shape.
        before = {(row["resource"], row["id"]): row for row in lab.dates(self.request_for_root())["rows"]}
        after = {(row["resource"], row["id"]): row for row in answer["dates"]["rows"]}
        self.assertEqual(set(after), set(before))
        self.assertEqual(set(after[("bannertimeline", self.first.pk)]), set(before[("bannertimeline", self.first.pk)]))
        self.assertEqual(after[("bannertimeline", self.first.pk)]["offset"], 7)
        self.assertEqual(after[("bannertimeline", self.anchor.pk)], before[("bannertimeline", self.anchor.pk)])

    def request_for_root(self):
        """A request the Lab's functions can ask `access.can` about."""
        from rest_framework.test import APIRequestFactory  # pylint: disable=import-outside-toplevel
        from calculatorapi.models import CustomUser  # pylint: disable=import-outside-toplevel
        request = APIRequestFactory().get("/site-admin/lab/dates")
        request.user = CustomUser.objects.get(username="root")
        return request

    def test_it_agrees_with_a_real_publish(self):
        writes = [self.offset(self.first, 7), self.offset(self.second, -2)]
        predicted = {(row["resource"], row["id"]): row for row in self.dry_run(writes)["dates"]["rows"]}
        self.publish(self.with_versions(writes))
        for row in lab.dates(self.request_for_root())["rows"]:
            said = predicted[(row["resource"], row["id"])]
            for key in ("starts", "ends", "predicted", "offset", "applied_offset_days"):
                self.assertEqual(said[key], row[key], (row["label"], key))

    def test_a_set_that_moves_no_date_reads_no_calendar(self):
        answer = self.dry_run([
            {"op": "update", "resource": "clubrank", "id": self.rank.pk, "body": {"fields": {"income_amount": 450}}},
        ])
        self.assertTrue(answer["ok"])
        self.assertEqual(answer["dates"], {"moved": [], "rows": None})
        self.assertEqual(answer["bot"], [])

    def test_a_value_of_the_wrong_kind_is_a_form_error_not_a_crash(self):
        answer = self.dry_run([self.offset(self.first, "abc")])
        entry = answer["writes"][0]
        self.assertFalse(entry["ok"])
        self.assertEqual(entry["errors"][0]["path"], "fields.schedule_offset_days")
        # A write whose form failed moves nothing.
        self.assertEqual(answer["dates"], {"moved": [], "rows": None})

    def test_a_column_the_form_does_not_have_is_a_field_error(self):
        entry = self.dry_run([
            {"op": "update", "resource": "bannertimeline", "id": self.first.pk,
             "body": {"fields": {"starts": "2030-01-01"}}},
        ])["writes"][0]
        self.assertFalse(entry["ok"])
        self.assertEqual(entry["errors"], [{"path": "fields.starts", "message": "Can't be changed here."}])

    def test_a_record_that_is_not_there_is_an_error_on_its_write(self):
        entry = self.dry_run([
            {"op": "update", "resource": "clubrank", "id": 99999, "body": {"fields": {"income_amount": 1}}},
        ])["writes"][0]
        self.assertFalse(entry["ok"])
        self.assertEqual(entry["errors"][0]["message"], "Not found.")

    def test_a_new_dated_row_is_listed_with_a_placeholder_id(self):
        start = self.jp_anchor + datetime.timedelta(days=45)
        answer = self.dry_run([
            self.offset(self.first, 1),
            {"op": "create", "resource": "bannertimeline", "body": {"fields": {
                "name": "Brand new", "jp_start_date": start.isoformat(), "jp_end_date": (start + self.run).isoformat(),
            }}},
        ])
        self.assertTrue(answer["writes"][1]["ok"], answer["writes"][1])
        new = next(row for row in answer["dates"]["moved"] if row["label"] == "Brand new")
        self.assertEqual(new["id"], -2)  # Minus its place in the set, counted from one.
        self.assertIsNone(new["before"])
        self.assertTrue(new["after"]["predicted"])
        self.assertFalse(BannerTimeline.objects.filter(name="Brand new").exists())

    def test_a_write_that_names_a_record_the_set_adds_waits_for_publish(self):
        answer = self.dry_run([
            {"op": "create", "resource": "bannertimeline", "body": {"fields": {"name": "Made first"}}},
            {"op": "update", "resource": "bannertimeline", "id": self.second.pk,
             "body": {"fields": {"offset_relative_to": {"$ref": 0}}}},
        ])
        entry = answer["writes"][1]
        self.assertTrue(entry["deferred"])
        self.assertFalse(entry["ok"])
        self.assertEqual(entry["errors"], [])
        self.assertIsNotNone(entry["version"])

    def test_it_flags_a_record_changed_since_the_snapshot(self):
        as_of = lab.as_of()
        version = self.dry_run([self.offset(self.first, 1)])["writes"][0]["version"]
        # Someone else saves the record after the Lab read it.
        response = self.api.patch(f"/site-admin/bannertimeline/{self.first.pk}",
                                  {"version": version, "fields": {"name": "Renamed"}}, format="json")
        self.assertEqual(response.status_code, 200, response.content[:400])
        answer = self.dry_run([self.offset(self.first, 1), self.offset(self.second, 1)], as_of=as_of)
        self.assertEqual([entry["stale"] for entry in answer["writes"]], [True, False])
        self.assertEqual([warning["index"] for warning in answer["warnings"] if warning["kind"] == "stale"], [0])
        # And the version it answers is the record's as it is now.
        self.assertNotEqual(answer["writes"][0]["version"], version)

    def test_the_busy_hour_is_a_warning(self):
        at = timezone.now().replace(hour=15, minute=5)
        self.assertEqual([w["kind"] for w in lab_changes._warnings([], at)], ["peak"])  # pylint: disable=protected-access
        self.assertEqual(lab_changes._warnings([], at.replace(hour=9)), [])  # pylint: disable=protected-access

    def test_who_gets_it(self):
        for user in (make_user("player"), make_user("bare", is_staff=True)):
            client, _ = auth_client(user)
            for path in (DRY_RUN, PUBLISH):
                response = client.post(path, {"writes": [self.offset(self.first, 1)]}, format="json")
                self.assertEqual(response.status_code, 404, (user.username, path))
        self.first.refresh_from_db()
        self.assertEqual(self.first.schedule_offset_days, 0)


class WireFormatTests(LabChangesTestCase):
    """The Sheet sends a cell back in the snapshot's own shape, and edits only
    the columns the snapshot calls editable. Both are pinned here."""

    def snapshot_table(self, name):
        response = self.api.get(f"/site-admin/lab/snapshot?tables={name}")
        self.assertEqual(response.status_code, 200, response.content[:400])
        return response.json()["tables"][0]

    def test_a_rows_own_values_sent_back_change_nothing(self):
        for name in ("bannertimeline", "championsmeeting", "clubrank"):
            table = self.snapshot_table(name)
            editable = [field["name"] for field in table["fields"]
                        if field["editable"] and field["type"] not in ("image", "file")]
            self.assertTrue(editable, name)
            writes = [{"op": "update", "resource": name, "id": row["id"],
                       "body": {"fields": {key: row[key] for key in editable}}} for row in table["rows"]]
            answer = self.dry_run(writes)
            for entry in answer["writes"]:
                self.assertEqual(entry["errors"], [], (name, entry["label"]))
                self.assertEqual(entry["changes"], [], (name, entry["label"]))

    def test_a_column_the_form_does_not_take_is_not_editable(self):
        # The engine's own refusal is the reference: a column is editable in
        # the snapshot exactly when the form takes it.
        for name in ("bannertimeline", "championsmeeting", "clubrank"):
            table = self.snapshot_table(name)
            row = table["rows"][0]
            for field in table["fields"]:
                if field["type"] in ("image", "file"):
                    continue
                entry = self.dry_run([{"op": "update", "resource": name, "id": row["id"],
                                       "body": {"fields": {field["name"]: row[field["name"]]}}}])["writes"][0]
                refused = any(error["message"] == "Can't be changed here." for error in entry["errors"])
                self.assertEqual(field["editable"], not refused, (name, field["name"]))


class GuardTests(LabChangesTestCase):
    """The Lab changes and adds. One guard, asked by both routes."""

    def refused(self, writes, path="writes.0"):
        for call in (self.dry_run, self.publish):
            answer = call(writes, status=400)
            self.assertIn(path, [error["path"] for error in answer["errors"]], call.__name__)
        self.assertFalse(AdminChange.objects.exists())

    def test_it_never_deletes_a_record(self):
        self.refused([{"op": "delete", "resource": "clubrank", "id": self.rank.pk, "confirm": 1}])
        self.assertTrue(ClubRank.objects.filter(pk=self.rank.pk).exists())

    def test_it_never_runs_an_action(self):
        self.refused([{"op": "action", "resource": "bannertimeline", "name": "anything", "ids": [self.first.pk]}])

    def test_it_never_removes_an_inline_row(self):
        self.refused([{"op": "update", "resource": "bannertimeline", "id": self.first.pk,
                       "body": {"inlines": {"uma_banners": {"delete": [1]}}}}])
        self.refused([{"op": "update", "resource": "bannertimeline", "id": self.first.pk,
                       "body": {"fields": {"name": "x"}, "confirm_removals": 3}}])

    def test_a_table_about_a_person_or_the_constants_refuses_the_whole_set(self):
        for resource in ("customuser", "calculationconstants", "plan", "nosuchtable"):
            with self.subTest(resource=resource):
                # A good write first: one bad write refuses the set, nothing is half done.
                self.refused([self.offset(self.first, 3),
                              {"op": "update", "resource": resource, "id": 1, "body": {"fields": {"x": 1}}}],
                             path="writes.1")
        self.first.refresh_from_db()
        self.assertEqual(self.first.schedule_offset_days, 0)

    def test_a_set_over_the_cap_is_refused(self):
        writes = [self.offset(self.first, 1)] * (lab_changes.CAP + 1)
        for call in (self.dry_run, self.publish):
            answer = call(writes, status=400)
            self.assertEqual(answer["code"], "cap")
            self.assertEqual(answer["cap"], lab_changes.CAP)

    def test_an_empty_set_is_refused(self):
        for call in (self.dry_run, self.publish):
            call([], status=400)


class PublishTests(LabChangesTestCase):
    def test_a_set_is_one_batch_with_its_note(self):
        writes = self.with_versions([
            self.offset(self.first, 7),
            {"op": "create", "resource": "clubrank", "body": {"fields": {"name": "SSS", "income_amount": 500}}},
        ])
        answer = self.publish(writes, note="Shift after First")
        rows = AdminChange.objects.all()
        self.assertEqual(rows.count(), 2)
        self.assertEqual({str(row.batch) for row in rows}, {answer["batch"]})
        self.assertEqual({row.note for row in rows}, {"Lab: Shift after First"})
        self.first.refresh_from_db()
        self.assertEqual(self.first.schedule_offset_days, 7)

    def test_a_write_can_point_at_a_record_the_same_set_adds(self):
        # What a script's `add` then `other.set({offset_relative_to: added})` becomes:
        # the create first, the link as {"$ref": the create's place in the set}.
        # The form's own rule still runs on the link: the other banner starts earlier on JP.
        starts = self.jp_anchor + datetime.timedelta(days=40)
        writes = self.with_versions([
            {"op": "create", "resource": "bannertimeline", "body": {"fields": {
                "name": "Made first", "jp_start_date": starts.isoformat(),
                "jp_end_date": (starts + self.run).isoformat()}}},
            {"op": "update", "resource": "bannertimeline", "id": self.second.pk,
             "body": {"fields": {"offset_relative_to": {"$ref": 0}}}},
        ])
        answer = self.publish(writes)
        made = BannerTimeline.objects.get(name="Made first")
        self.second.refresh_from_db()
        self.assertEqual(self.second.offset_relative_to_id, made.pk)
        self.assertEqual(AdminChange.objects.filter(batch=answer["batch"]).count(), 2)

    def test_a_link_to_a_write_that_has_not_run_saves_nothing(self):
        writes = self.with_versions([
            {"op": "update", "resource": "bannertimeline", "id": self.second.pk,
             "body": {"fields": {"offset_relative_to": {"$ref": 1}}}},
            {"op": "create", "resource": "bannertimeline", "body": {"fields": {"name": "Made late"}}},
        ])
        self.publish(writes, status=400)
        self.assertFalse(BannerTimeline.objects.filter(name="Made late").exists())
        self.assertFalse(AdminChange.objects.exists())

    def test_with_no_note_it_still_says_the_lab(self):
        self.publish(self.with_versions([self.offset(self.first, 7)]))
        self.assertEqual(AdminChange.objects.get().note, "Lab")

    def test_an_update_needs_the_version_its_dry_run_answered(self):
        answer = self.publish([self.offset(self.first, 7)], status=409)
        self.assertEqual(answer["index"], 0)
        self.assertFalse(AdminChange.objects.exists())

    def test_a_failing_write_saves_nothing_of_the_set(self):
        writes = self.with_versions([
            self.offset(self.first, 7),
            {"op": "create", "resource": "clubrank", "body": {"fields": {"name": "X", "income_amount": "lots"}}},
        ])
        self.assertEqual(self.publish(writes, status=400)["index"], 1)
        self.first.refresh_from_db()
        self.assertEqual(self.first.schedule_offset_days, 0)
        self.assertFalse(AdminChange.objects.exists())

    def test_an_ordinary_batch_carries_no_note(self):
        version = self.dry_run([self.offset(self.first, 1)])["writes"][0]["version"]
        response = self.api.post("/site-admin/batch", {"writes": [
            {**self.offset(self.first, 1), "body": {"version": version, "fields": {"schedule_offset_days": 1}}},
        ]}, format="json")
        self.assertEqual(response.status_code, 200, response.content[:400])
        self.assertEqual(AdminChange.objects.get().note, "")


class ImportOwnedTests(LabChangesTestCase):
    """The columns the deploy's import puts back: held to the import's own functions."""

    def snapshot(self, name):
        return json.loads((SNAPSHOT_DIR / f"{name}.json").read_text(encoding="utf-8"))

    def test_every_listed_column_is_a_column(self):
        listed = {
            **lab.IMPORT_OWNED,
            StoryEvent: (*story_event_import.GAME_COLUMNS, *free_card_event_import.GAME_COLUMNS),
            GameGacha: gacha_import.GAME_COLUMNS,
        }
        for model, names in listed.items():
            columns = {field.name for field in model._meta.concrete_fields}  # pylint: disable=protected-access
            self.assertEqual(set(names) - columns, set(), model.__name__)

    def test_the_uma_list_is_what_the_import_writes(self):
        for card in self.snapshot("cards")[:20]:
            self.assertEqual(set(game_data_values.uma_values(card)), set(game_data_values.UMA_GAME_COLUMNS))

    def test_the_card_list_holds_what_the_import_writes(self):
        for card in self.snapshot("support_cards")[:20]:
            self.assertLessEqual(set(support_values(card)), set(lab.CARD_IMPORT_COLUMNS))
        effects = game_data_values.effect_values(self.snapshot("support_effects")[:5], [], {
            row["id"] for row in self.snapshot("support_effects")[:5]})
        for values in effects.values():
            self.assertLessEqual(set(values), set(lab.CARD_IMPORT_COLUMNS))

    def test_the_skill_list_holds_what_the_import_writes(self):
        for skill in self.snapshot("skills")[:20]:
            self.assertLessEqual(set(skill_values(skill, {skill["id"]: "detail"})), set(lab.SKILL_IMPORT_COLUMNS))

    def test_the_game_banner_list_is_what_the_import_writes(self):
        for gacha in self.snapshot("gachas"):
            self.assertEqual(set(gacha_import.game_values(gacha)), set(gacha_import.GAME_COLUMNS))
        self.assertEqual(lab.import_owned(GameGacha, GameGacha(id=30154)), gacha_import.GAME_COLUMNS)

    def test_only_a_record_the_import_matches_is_owned(self):
        matched = Uma(name="A", game_id=100101)
        loose = Uma(name="B")
        self.assertIn("title", lab.import_owned(Uma, matched))
        self.assertIsNone(lab.import_owned(Uma, loose))
        self.assertIsNone(lab.import_owned(ClubRank, self.rank))
        self.assertIn("effects", lab.import_owned(SupportCard, SupportCard(name="C", game_id=30001)))
        self.assertIn("condition", lab.import_owned(Skill, Skill(name="S", game_id=200011)))
        event = StoryEvent(kind=story_event_import.STORY, game_id=7)
        self.assertEqual(lab.import_owned(StoryEvent, event), story_event_import.GAME_COLUMNS)

    def test_the_dry_run_warns_on_an_owned_column_and_not_on_another(self):
        uma = Uma.objects.create(name="Durandal", game_id=100101)
        answer = self.dry_run([
            {"op": "update", "resource": "uma", "id": uma.pk,
             "body": {"fields": {"title": "Changed", "name": "Durandal 2"}}},
        ])
        entry = answer["writes"][0]
        self.assertTrue(entry["ok"], entry)
        self.assertEqual(entry["import_owned"], ["title"])
        self.assertEqual([w["fields"] for w in answer["warnings"] if w["kind"] == "import"], [["title"]])
