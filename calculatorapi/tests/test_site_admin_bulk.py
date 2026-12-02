"""
Edit many at once and the command bar (site_admin/bulk.py, search.py,
undo.revert_batch; notes/admin-mode-plan.md PR 12): one field on many rows as
one batch of real saves, its preview, the fields it may set, the batch's one
Undo (all or nothing), and the record search.
"""

from django.contrib.auth.models import Permission
from django.test import override_settings

from calculatorapi.models import AdminChange, Uma
from .base import PLAIN_TEST_STORAGES, CalculatorTestCase
from .factories import auth_client, make_user

SET_FIELD = "/site-admin/uma/actions/set-field"


def _superuser():
    user = make_user("root", is_staff=True)
    user.is_superuser = True
    user.save(update_fields=["is_superuser"])
    return user


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class BulkTests(CalculatorTestCase):
    def setUp(self):
        self.api, _ = auth_client(_superuser())
        self.umas = [Uma.objects.create(name=f"Uma {index}", game_id=100000 + index) for index in range(4)]
        Uma.objects.filter(pk=self.umas[0].pk).update(is_time_limited=True)
        self.ids = [uma.pk for uma in self.umas]

    def post(self, body):
        return self.api.post(SET_FIELD, body, format="json")

    def test_the_preview_counts_and_writes_nothing(self):
        answer = self.post({"ids": self.ids, "field": "is_time_limited", "value": True, "preview": True})
        self.assertEqual(answer.json(), {"rows": 4, "changing": 3})
        self.assertEqual(Uma.objects.filter(is_time_limited=True).count(), 1)
        self.assertFalse(AdminChange.objects.exists())

    def test_one_batch_of_real_saves_skipping_rows_already_set(self):
        answer = self.post({"ids": self.ids, "field": "is_time_limited", "value": True}).json()
        self.assertEqual(answer["changed"], 3)
        self.assertEqual(Uma.objects.filter(is_time_limited=True).count(), 4)
        rows = AdminChange.objects.filter(batch=answer["batch"])
        self.assertEqual(rows.count(), 3)
        self.assertEqual({row.after["is_time_limited"] for row in rows}, {True})

    def test_only_the_listed_fields_and_sane_values(self):
        self.assertEqual(self.post({"ids": self.ids, "field": "name", "value": "x"}).status_code, 400)
        self.assertEqual(self.post({"ids": self.ids, "field": "is_time_limited", "value": "yes"}).status_code, 400)
        self.assertEqual(self.post({"ids": [], "field": "is_time_limited", "value": True}).status_code, 400)
        too_many = list(range(1, 202))
        self.assertEqual(self.post({"ids": too_many, "field": "is_time_limited", "value": True}).status_code, 400)
        schema = self.api.get("/site-admin/schema").json()["resources"]
        self.assertEqual(next(item for item in schema if item["name"] == "uma")["bulk"],
                         [{"name": "is_time_limited", "label": "Time-limited", "type": "boolean"}])
        self.assertEqual(next(item for item in schema if item["name"] == "bannertimeline")["bulk"][0]["type"], "choice")

    def test_the_batch_undoes_as_one_and_refuses_the_lot_if_anything_moved(self):
        batch = self.post({"ids": self.ids, "field": "is_time_limited", "value": True}).json()["batch"]
        # Someone changes one of the rows again: undoing the batch would overwrite it.
        Uma.objects.filter(pk=self.umas[1].pk).update(is_time_limited=False)
        refused = self.api.post(f"/site-admin/changes/batch/{batch}/revert")
        self.assertEqual(refused.status_code, 409)
        self.assertIn("Uma 1", refused.json()["error"])
        self.assertEqual(Uma.objects.filter(is_time_limited=True).count(), 3)
        Uma.objects.filter(pk=self.umas[1].pk).update(is_time_limited=True)
        undone = self.api.post(f"/site-admin/changes/batch/{batch}/revert").json()
        self.assertEqual(undone["undone"], 3)
        self.assertEqual(list(Uma.objects.filter(is_time_limited=True).values_list("pk", flat=True)), [self.umas[0].pk])
        self.assertEqual(AdminChange.objects.filter(batch=undone["batch"], action="revert").count(), 3)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class SearchTests(CalculatorTestCase):
    def test_each_table_by_its_own_admin_search_and_only_what_the_caller_may_view(self):
        Uma.objects.create(name="Kitasan Black", game_id=106801)
        root, _ = auth_client(_superuser())
        groups = root.get("/site-admin/search?q=kitasan").json()["groups"]
        uma = next(group for group in groups if group["resource"] == "uma")
        self.assertEqual([result["label"] for result in uma["results"]], ["Kitasan Black"])
        # The row's own picture, or null: this uma has none.
        self.assertIsNone(uma["results"][0]["image"])
        self.assertEqual(uma["section"], "content")
        self.assertEqual(root.get("/site-admin/search?q=k").json()["groups"], [])
        viewer = make_user("viewer", is_staff=True)
        viewer.user_permissions.add(Permission.objects.get(codename="view_bannertimeline"))
        client, _ = auth_client(viewer)
        self.assertEqual(client.get("/site-admin/search?q=kitasan").json()["groups"], [])
