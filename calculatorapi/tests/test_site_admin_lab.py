"""The Lab's snapshot (site_admin/lab.py): every content table the caller may
view in one read, the worked-out dates beside the stored ones, and never a
table about a person."""

import datetime
from io import StringIO

from django.apps import apps
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from calculatorapi.content_snapshot import PRIVATE_MODELS
from calculatorapi.models import AdminChange, CalculationConstants, Skill, SkillEvolutionCondition, SupportCard, Uma
from calculatorapi.models import BannerTimeline
from calculatorapi.predictions import build_effective_date_maps
from calculatorapi.site_admin import lab, registry, tiers
from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import auth_client, make_champions_meeting, make_timeline, make_user

SNAPSHOT = "/site-admin/lab/snapshot"


def _superuser(username="root"):
    user = make_user(username, is_staff=True)
    user.is_superuser = True
    user.save(update_fields=["is_superuser"])
    return user


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class LabSnapshotTests(CalculatorTestCase):
    def setUp(self):
        self.root = _superuser()
        self.api, _ = auth_client(self.root)
        now = timezone.now().replace(microsecond=0)
        jp_anchor = now - datetime.timedelta(days=500)
        run = datetime.timedelta(days=10)
        # A confirmed window (the anchor) and two predicted ones; the second
        # predicted one ends with the first, by a rule.
        self.anchor = make_timeline(
            name="Anchor", jp_start_date=jp_anchor, jp_end_date=jp_anchor + run,
            global_start_date=now - datetime.timedelta(days=10), global_end_date=now,
        )
        first = jp_anchor + datetime.timedelta(days=30)
        self.first = make_timeline(name="First", jp_start_date=first, jp_end_date=first + run)
        second = jp_anchor + datetime.timedelta(days=40)
        self.second = make_timeline(name="Second", jp_start_date=second, jp_end_date=second + run)
        BannerTimeline.objects.filter(pk=self.second.pk).update(
            offset_relative_to=self.first, offset_reference_point="end", offset_own_point="end",
            offset_relative_days=0,
        )
        self.meeting = make_champions_meeting(
            name="CM", jp_start_date=first, jp_end_date=first + run)

    def snapshot(self, query=""):
        response = self.api.get(SNAPSHOT + query)
        self.assertEqual(response.status_code, 200, response.content[:400])
        return response.json()

    def table(self, answer, resource):
        return next(table for table in answer["tables"] if table["resource"] == resource)

    # ── Who gets it ──────────────────────────────────────────────────────────

    def test_a_guest_a_player_and_bare_staff_get_the_same_404(self):
        from rest_framework.test import APIClient  # pylint: disable=import-outside-toplevel
        self.assertEqual(APIClient().get(SNAPSHOT).status_code, 401)
        for user in (make_user("player"), make_user("bare", is_staff=True)):
            client, _ = auth_client(user)
            for path in (SNAPSHOT, "/site-admin/lab/as-of"):
                self.assertEqual(client.get(path).status_code, 404, (user.username, path))

    @override_settings(SITE_ADMIN_ENABLED=False)
    def test_the_kill_switch_closes_it(self):
        self.assertEqual(self.api.get(SNAPSHOT).status_code, 404)

    def test_the_account_block_lists_the_lab_page(self):
        self.assertIn("lab", self.api.get("/account").json()["site_admin"]["pages"])

    # ── What is in it ────────────────────────────────────────────────────────

    def test_no_table_about_a_person_and_no_constants_are_ever_in_it(self):
        # Tier B never, even named: a script works on this, and a script never
        # reads a person (plan, Design 7).
        private = {apps.get_model("calculatorapi", name)._meta.model_name for name in PRIVATE_MODELS}
        private.add("calculationconstants")
        names = ",".join(sorted(private))
        for answer in (self.snapshot(), self.snapshot(f"?tables={names}")):
            listed = {table["resource"] for table in answer["tables"]} | set(answer["left_out"])
            self.assertFalse(listed & private, listed & private)
        for model in lab.models_for(self._request()):
            self.assertEqual(tiers.tier_for(model), tiers.CONTENT)

    def _request(self):
        from django.test import RequestFactory  # pylint: disable=import-outside-toplevel
        request = RequestFactory().get("/")
        request.user = self.root
        return request

    def test_a_table_the_caller_cannot_view_is_absent(self):
        call_command("create_content_editor_group", stdout=StringIO())
        editor = make_user("editor", is_staff=True)
        editor.groups.add(Group.objects.get(name="Content editors"))
        client, _ = auth_client(editor)
        answer = client.get(SNAPSHOT + "?tables=bannertimeline,changelogentry,sitepage").json()
        from calculatorapi.site_admin import access  # pylint: disable=import-outside-toplevel
        request = self._request()
        request.user = editor
        may = {
            name for name in ("bannertimeline", "changelogentry", "sitepage")
            if access.can(request, registry.resource_model(name), access.VIEW)
        }
        self.assertIn("bannertimeline", may)
        self.assertEqual({table["resource"] for table in answer["tables"]}, may)

    def test_the_heavy_tables_wait_to_be_named(self):
        answer = self.snapshot()
        listed = {table["resource"] for table in answer["tables"]}
        self.assertFalse(listed & lab.HEAVY)
        self.assertEqual(set(answer["left_out"]), set(lab.HEAVY))
        named = self.snapshot("?tables=uma")
        self.assertEqual([table["resource"] for table in named["tables"]], ["uma"])
        self.assertNotIn("uma", named["left_out"])

    def test_a_row_holds_its_stored_values_in_the_trails_format(self):
        table = self.table(self.snapshot(), "bannertimeline")
        row = next(row for row in table["rows"] if row["id"] == self.second.pk)
        self.assertEqual(row["label"], str(self.second))
        self.assertEqual(row["name"], "Second")
        # A foreign key is its id, under the field's own name.
        self.assertEqual(row["offset_relative_to"], self.first.pk)
        self.assertEqual(row["schedule_offset_days"], 0)
        self.assertIsNone(row["global_start_date"])
        fields = {field["name"]: field for field in table["fields"]}
        self.assertEqual(fields["offset_relative_to"]["type"], "one")
        self.assertEqual(fields["offset_relative_to"]["resource"], "bannertimeline")
        self.assertEqual(fields["jp_start_date"]["type"], "datetime")
        self.assertNotIn("id", fields)
        self.assertEqual(table["count"], 3)

    def test_the_worked_out_dates_are_the_sites_own(self):
        answer = self.snapshot()
        maps = build_effective_date_maps()
        for resource, model in (("bannertimeline", BannerTimeline), ("championsmeeting", type(self.meeting))):
            table = self.table(answer, resource)
            self.assertTrue(table["computed"])
            for row in table["rows"]:
                entry = maps[model][row["id"]]
                self.assertEqual(row["computed"]["predicted"], entry["is_predicted"])
                # A calendar with no confirmed row has no anchor, so no date.
                starts = row["computed"]["starts"]
                self.assertEqual(
                    starts and datetime.datetime.fromisoformat(starts), entry["start_date"])
        rows = {row["id"]: row["computed"] for row in self.table(answer, "bannertimeline")["rows"]}
        self.assertFalse(rows[self.anchor.pk]["predicted"])
        # The rule's worked-out number and whether the dates obey it come from
        # the offset pass, never from a second sum here.
        entry = maps[BannerTimeline][self.second.pk]
        self.assertIsNotNone(entry["rule_offset_days"])
        self.assertEqual(float(rows[self.second.pk]["rule_offset_days"]), float(entry["rule_offset_days"]))
        self.assertIs(rows[self.second.pk]["rule_met"], True)
        self.assertIsNone(rows[self.first.pk]["rule_offset_days"])
        # A table with no dates has no computed columns.
        self.assertEqual(self.table(answer, "clubrank")["computed"], [])

    def test_no_column_is_called_what_a_row_already_holds(self):
        for model in lab.models_for(self._request()):
            names = {field.name for field in lab._columns(model)}  # pylint: disable=protected-access
            self.assertFalse(names & lab.ROW_KEYS, (model.__name__, names & lab.ROW_KEYS))

    def test_a_row_names_its_picture(self):
        row = self.table(self.snapshot(), "bannertimeline")["rows"][0]
        self.assertIn("picture", row)

    def test_translated_columns_are_marked(self):
        # The brief a script hands to an AI tool leaves these out (UmaTL's
        # terms); this pins the mark to the models, so a new translated
        # column is marked the day it is added.
        for model in (Skill, Uma, SupportCard, SkillEvolutionCondition):
            for field in model._meta.concrete_fields:  # pylint: disable=protected-access
                if "translat" in field.name:
                    self.assertTrue(field.name.startswith(lab.TRANSLATED_PREFIX), field.name)
        skills = self.table(self.snapshot("?tables=skill"), "skill")
        marked = {field["name"] for field in skills["fields"] if field.get("translated")}
        self.assertIn("translated_name", marked)
        self.assertIn("translated_description", marked)

    # ── Staleness ────────────────────────────────────────────────────────────

    def test_as_of_moves_on_a_save_and_a_read_writes_nothing(self):
        before = self.snapshot()["as_of"]
        # No change recorded yet, so there is no past day to show either.
        self.assertEqual(self.api.get("/site-admin/lab/as-of").json(), {"as_of": before, "earliest_day": None})
        self.assertFalse(AdminChange.objects.exists())
        version = self.api.get(f"/site-admin/bannertimeline/{self.first.pk}").json()["version"]
        response = self.api.patch(
            f"/site-admin/bannertimeline/{self.first.pk}",
            {"version": version, "fields": {"schedule_offset_days": 2}}, format="json")
        self.assertEqual(response.status_code, 200, response.content[:400])
        after = self.api.get("/site-admin/lab/as-of").json()["as_of"]
        self.assertGreater(after, before)
        self.assertEqual(self.snapshot()["as_of"], after)

    def test_the_read_is_a_fixed_number_of_queries_whatever_the_rows(self):
        self.snapshot()  # warm the content types and the permissions
        with self.assertNumQueries(self._count_queries()):
            self.snapshot()
        for index in range(5):
            make_timeline(name=f"More {index}")
        with self.assertNumQueries(self._count_queries()):
            self.snapshot()

    def _count_queries(self):
        from django.db import connection  # pylint: disable=import-outside-toplevel
        from django.test.utils import CaptureQueriesContext  # pylint: disable=import-outside-toplevel
        with CaptureQueriesContext(connection) as captured:
            self.snapshot()
        return len(captured)

    def test_the_constants_are_read_for_the_factor_but_never_sent(self):
        CalculationConstants.load()
        text = self.api.get(SNAPSHOT).content.decode()
        self.assertNotIn("prediction_factor", text)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class LabDatesTests(CalculatorTestCase):
    """GET /site-admin/lab/dates: every dated row and the working behind it."""

    def setUp(self):
        self.api, _ = auth_client(_superuser())
        day = datetime.timedelta(days=1)
        utc = datetime.timezone.utc
        jp = datetime.datetime(2023, 1, 20, 3, tzinfo=utc)
        self.anchor = make_timeline(
            name="Anchor", jp_start_date=jp, jp_end_date=jp + 10 * day,
            global_start_date=datetime.datetime(2026, 11, 4, 22, tzinfo=utc),
            global_end_date=datetime.datetime(2026, 11, 14, 21, 59, 59, tzinfo=utc),
        )
        self.slipped = make_timeline(
            name="Slipped", jp_start_date=jp + 30 * day, jp_end_date=jp + 40 * day, schedule_offset_days=3)
        self.reference = make_timeline(name="Reference", jp_start_date=jp + 60 * day, jp_end_date=jp + 75 * day)
        self.ruled = make_timeline(name="Ruled", jp_start_date=jp + 65 * day, jp_end_date=jp + 72 * day)
        BannerTimeline.objects.filter(pk=self.ruled.pk).update(
            offset_relative_to=self.reference, offset_reference_point="end", offset_own_point="end",
            offset_relative_days=0,
        )

    def rows(self):
        response = self.api.get("/site-admin/lab/dates")
        self.assertEqual(response.status_code, 200, response.content[:400])
        answer = response.json()
        return answer, {row["id"]: row for row in answer["rows"] if row["resource"] == "bannertimeline"}

    def test_only_a_site_admin_with_the_lab_page_gets_it(self):
        for user in (make_user("player"), make_user("bare", is_staff=True)):
            client, _ = auth_client(user)
            self.assertEqual(client.get("/site-admin/lab/dates").status_code, 404)

    def test_every_row_carries_the_sites_own_dates_in_calendar_order(self):
        answer, rows = self.rows()
        maps = build_effective_date_maps()
        self.assertEqual(answer["factor"], float(CalculationConstants.load().prediction_factor))
        for row_id, row in rows.items():
            entry = maps[BannerTimeline][row_id]
            self.assertEqual(datetime.datetime.fromisoformat(row["starts"]), entry["start_date"])
            self.assertEqual(row["predicted"], entry["is_predicted"])
            self.assertEqual(row["applied_offset_days"], entry["applied_offset_days"])
        starts = [row["starts"] for row in answer["rows"]]
        self.assertEqual(starts, sorted(starts))

    def test_a_confirmed_row_has_no_working(self):
        _, rows = self.rows()
        self.assertIsNone(rows[self.anchor.pk]["steps"])
        self.assertFalse(rows[self.anchor.pk]["predicted"])

    def test_a_predicted_rows_working_ends_on_its_date(self):
        _, rows = self.rows()
        row = rows[self.slipped.pk]
        steps = row["steps"]
        self.assertEqual(steps["anchor"], {
            "resource": "bannertimeline", "id": self.anchor.pk, "label": "Anchor",
            "jp_start": "2023-01-20T03:00:00Z", "global_start": "2026-11-04T22:00:00Z",
        })
        self.assertEqual(steps["jp_days"], 30)
        self.assertEqual(steps["factor_days"], round(30 * steps["factor"], 2))
        self.assertEqual(steps["offsets"], [
            {"resource": "bannertimeline", "id": self.slipped.pk, "label": "Slipped", "days": 3, "rule": False},
        ])
        self.assertEqual(steps["offset_days"], 3)
        # The raw instant plus the offsets is the same day as the date, which
        # is that day's 22:00 reset.
        shifted = datetime.datetime.fromisoformat(steps["shifted_start"])
        starts = datetime.datetime.fromisoformat(row["starts"])
        self.assertEqual(shifted.date(), starts.date())
        self.assertEqual((starts.hour, starts.minute), (22, 0))
        self.assertEqual(
            datetime.datetime.fromisoformat(steps["raw_start"]) + datetime.timedelta(days=3), shifted)

    def test_a_rule_row_shows_the_two_instants_and_the_number(self):
        _, rows = self.rows()
        row = rows[self.ruled.pk]
        self.assertEqual(row["rule"], {
            "resource": "bannertimeline", "id": self.reference.pk, "label": "Reference",
            "reference_point": "end", "own_point": "end", "days": 0,
        })
        rule = row["steps"]["rule"]
        gap = datetime.datetime.fromisoformat(rule["target"]) - datetime.datetime.fromisoformat(rule["own"])
        self.assertEqual(round(gap / datetime.timedelta(days=1), 2), rule["days"])
        self.assertEqual(rule["days"], row["rule_offset_days"])
        self.assertIs(row["rule_met"], True)
        # It ends on the day its reference ends.
        self.assertEqual(row["ends"][:10], rows[self.reference.pk]["ends"][:10])
        self.assertEqual([point["rule"] for point in row["steps"]["offsets"]], [False, True])

    def test_the_read_writes_nothing(self):
        self.rows()
        self.assertFalse(AdminChange.objects.exists())
