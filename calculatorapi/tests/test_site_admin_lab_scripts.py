"""The Lab's shared scripts (site_admin/lab_scripts.py): the team's saved
scripts, stored and handed back, never run. What the file pins: who gets in,
that the saver is always the caller, that only the saver or a superuser can
change or remove one, the caps, and that a save touches nothing else (no
trail row, no dropped payload, no Lab refresh)."""

from io import StringIO

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import override_settings
from rest_framework.test import APIClient

from calculatorapi import gallery, public_payload_cache
from calculatorapi.content_snapshot import CONTENT_MODELS, PRIVATE_MODELS
from calculatorapi.models import AdminChange, LabScript
from calculatorapi.models.lab_script import NAME_MAX, SOURCE_MAX
from calculatorapi.site_admin import lab, lab_scripts, tiers
from .base import CalculatorTestCase
from .factories import auth_client, make_timeline, make_user

SCRIPTS = "/site-admin/lab/scripts"


def _editor(username):
    """A staff account whose only rights are the "Content editors" group's:
    what the team's accounts on production are."""
    user = make_user(username, is_staff=True)
    user.groups.add(Group.objects.get(name="Content editors"))
    return user


class LabScriptTests(CalculatorTestCase):
    def setUp(self):
        call_command("create_content_editor_group", stdout=StringIO())
        self.ann = _editor("ann")
        self.bo = _editor("bo")
        self.root = make_user("root", is_staff=True)
        self.root.is_superuser = True
        self.root.save(update_fields=["is_superuser"])
        self.ann_api, _ = auth_client(self.ann)
        self.bo_api, _ = auth_client(self.bo)
        self.root_api, _ = auth_client(self.root)

    def save(self, api=None, **body):
        body = {"name": "Shift after one", "source": "log(1)", **body}
        return (api or self.ann_api).post(SCRIPTS, body, format="json")

    # ── Who gets in ──────────────────────────────────────────────────────────

    def test_a_guest_a_player_and_bare_staff_get_the_same_refusals_as_the_rest_of_the_lab(self):
        script = self.save().json()
        one = f"{SCRIPTS}/{script['id']}"
        self.assertEqual(APIClient().get(SCRIPTS).status_code, 401)
        for user in (make_user("player"), make_user("bare", is_staff=True)):
            client, _ = auth_client(user)
            self.assertEqual(client.get(SCRIPTS).status_code, 404, user.username)
            self.assertEqual(client.post(SCRIPTS, {"name": "x", "source": "y"}, format="json").status_code, 404)
            self.assertEqual(client.patch(one, {"name": "x"}, format="json").status_code, 404)
            self.assertEqual(client.delete(one).status_code, 404)
        self.assertEqual(LabScript.objects.get().name, "Shift after one")

    @override_settings(SITE_ADMIN_ENABLED=False)
    def test_the_kill_switch_closes_it(self):
        self.assertEqual(self.ann_api.get(SCRIPTS).status_code, 404)

    def test_an_editor_with_only_the_groups_rights_saves_and_reads(self):
        response = self.save(kind="check")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(
            {key: response.json()[key] for key in ("name", "kind", "source", "by", "mine", "can_change")},
            {"name": "Shift after one", "kind": "check", "source": "log(1)", "by": "ann", "mine": True,
             "can_change": True},
        )
        # Everyone with the Lab reads everyone's.
        listed = self.bo_api.get(SCRIPTS).json()
        self.assertEqual(listed["cap"], lab_scripts.CAP)
        self.assertEqual([(row["name"], row["by"], row["mine"], row["can_change"]) for row in listed["scripts"]],
                         [("Shift after one", "ann", False, False)])

    # ── Whose it is ──────────────────────────────────────────────────────────

    def test_the_saver_is_the_caller_whatever_the_body_says(self):
        response = self.save(saved_by=self.bo.pk, by="bo", id=999, created_at="2020-01-01T00:00:00Z")
        script = LabScript.objects.get()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(script.saved_by, self.ann)
        self.assertNotEqual(script.pk, 999)
        self.assertEqual(script.created_at.year, script.updated_at.year)
        # Nor on a change.
        self.ann_api.patch(f"{SCRIPTS}/{script.pk}", {"source": "log(2)", "saved_by": self.bo.pk}, format="json")
        self.assertEqual(LabScript.objects.get().saved_by, self.ann)

    def test_only_the_saver_or_a_superuser_changes_or_removes_it(self):
        one = f"{SCRIPTS}/{self.save().json()['id']}"
        refused = self.bo_api.patch(one, {"source": "fetch('/x')"}, format="json")
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(refused.json()["error"], lab_scripts.NOT_YOURS)
        self.assertEqual(self.bo_api.delete(one).status_code, 403)
        self.assertEqual(LabScript.objects.get().source, "log(1)")

        self.assertEqual(self.ann_api.patch(one, {"source": "log(2)"}, format="json").json()["source"], "log(2)")
        # A superuser's change makes the superuser the saver: the name is whoever wrote the stored text.
        changed = self.root_api.patch(one, {"name": "Renamed"}, format="json").json()
        self.assertEqual((changed["name"], changed["source"], changed["by"]), ("Renamed", "log(2)", "root"))
        # So it is no longer ann's to change.
        self.assertEqual(self.ann_api.patch(one, {"name": "Mine again"}, format="json").status_code, 403)
        self.assertEqual(self.root_api.delete(one).status_code, 204)
        self.assertFalse(LabScript.objects.exists())

    def test_a_script_nobody_is_named_on_is_a_superusers(self):
        script = LabScript.objects.create(name="Orphan", source="log(1)", saved_by=None)
        one = f"{SCRIPTS}/{script.pk}"
        self.assertEqual(self.ann_api.patch(one, {"name": "x"}, format="json").status_code, 403)
        self.assertFalse(self.ann_api.get(SCRIPTS).json()["scripts"][0]["mine"])
        self.assertEqual(self.root_api.patch(one, {"name": "x"}, format="json").status_code, 200)

    def test_an_unknown_script_is_a_404(self):
        self.assertEqual(self.ann_api.patch(f"{SCRIPTS}/12345", {"name": "x"}, format="json").status_code, 404)
        self.assertEqual(self.ann_api.delete(f"{SCRIPTS}/12345").status_code, 404)

    # ── The bounds ───────────────────────────────────────────────────────────

    def test_the_models_limits_refuse_a_bad_script_and_save_nothing(self):
        for body, path in (
            ({"name": ""}, "name"),
            ({"name": "   "}, "name"),
            ({"name": "n" * (NAME_MAX + 1)}, "name"),
            ({"source": ""}, "source"),
            ({"source": "x" * (SOURCE_MAX + 1)}, "source"),
            ({"kind": "cron"}, "kind"),
            ({"source": {"a": 1}}, "source"),
            ({"name": 5}, "name"),
        ):
            response = self.save(**body)
            self.assertEqual(response.status_code, 400, body)
            self.assertEqual(response.json()["errors"][0]["path"], path, body)
        self.assertFalse(LabScript.objects.exists())
        self.assertEqual(self.ann_api.post(SCRIPTS, ["not", "an", "object"], format="json").status_code, 400)
        # At the limit is fine.
        self.assertEqual(self.save(name="n" * NAME_MAX, source="x" * SOURCE_MAX).status_code, 201)

    def test_a_bad_change_leaves_the_script_as_it_was(self):
        one = f"{SCRIPTS}/{self.save().json()['id']}"
        self.assertEqual(self.ann_api.patch(one, {"name": "", "source": "log(9)"}, format="json").status_code, 400)
        self.assertEqual(LabScript.objects.get().source, "log(1)")

    def test_the_team_keeps_so_many_and_no_more(self):
        LabScript.objects.bulk_create(
            LabScript(name=f"s{n}", source="log(1)", saved_by=self.ann) for n in range(lab_scripts.CAP)
        )
        response = self.save()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "cap")
        self.assertEqual(LabScript.objects.count(), lab_scripts.CAP)

    # ── What a save leaves alone ─────────────────────────────────────────────

    def test_a_save_leaves_no_trail_row_and_does_not_make_the_lab_read_again(self):
        before = lab.as_of()
        one = f"{SCRIPTS}/{self.save().json()['id']}"
        self.ann_api.patch(one, {"source": "log(2)"}, format="json")
        self.ann_api.delete(one)
        self.assertFalse(AdminChange.objects.exists())
        self.assertEqual(lab.as_of(), before)

    def test_a_save_does_not_drop_the_public_payload(self):
        calls = []
        original = public_payload_cache.invalidate
        public_payload_cache.invalidate = lambda *args, **kwargs: calls.append(args)
        try:
            one = f"{SCRIPTS}/{self.save().json()['id']}"
            self.ann_api.patch(one, {"source": "log(2)"}, format="json")
            self.ann_api.delete(one)
            self.assertEqual(calls, [])
            # The control: a content save does drop it, so the watch above can see one.
            make_timeline(name="A banner window")
            self.assertTrue(calls)
        finally:
            public_payload_cache.invalidate = original

    def test_it_is_private_tooling_and_never_a_lab_table(self):
        self.assertIn("LabScript", PRIVATE_MODELS)
        self.assertNotIn("LabScript", CONTENT_MODELS)
        # Not tier A: the owner's rule is that a private table never is (bar the trail).
        self.assertEqual(tiers.tier_for(LabScript), tiers.PEOPLE)
        self.save()
        answer = self.root_api.get("/site-admin/lab/snapshot").json()
        self.assertNotIn("labscript", [table["resource"] for table in answer["tables"]] + answer["left_out"])
        # Nor through the admin's generic record routes.
        self.assertEqual(self.root_api.get("/site-admin/labscript").status_code, 404)

    def test_erasing_an_account_takes_its_name_off_and_keeps_the_script(self):
        self.save()
        self.save(api=self.bo_api, name="Bo's")
        gallery.erase_users([self.ann])
        self.assertEqual(
            sorted(LabScript.objects.values_list("name", "saved_by__username")),
            [("Bo's", "bo"), ("Shift after one", None)],
        )
        # And deleting the account row does the same by itself.
        self.bo.delete()
        self.assertEqual(LabScript.objects.filter(saved_by__isnull=True).count(), 2)
