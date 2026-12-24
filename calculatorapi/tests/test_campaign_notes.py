"""Campaign notes: the text a player writes on a campaign (UserCampaignNote).

They follow the plan's stats block, as the planned purchases do, and they are
private: the last class pins every public way out of an account. The author's
own way out, a Library post, is in test_plan_post_purchases.py.
"""

from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from calculatorapi import plan_gallery, plans
from calculatorapi.models import (
    AnniversaryEventProduct,
    CustomUser,
    IncomeProfile,
    UserCampaignNote,
    UserPlannedBanner,
    UserPlannedPurchase,
)
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import (
    auth_client,
    make_anniversary_event,
    make_uma_banner,
    make_user,
)
from calculatorapi.views.user_planned_banner import NOTE_MAX_LENGTH

KEY = "user_campaign_note_data"


class CampaignNoteCase(CalculatorTestCase):
    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.plan = plans.get_active_plan(self.user)
        self.first = make_anniversary_event(name="Half Anniversary")
        self.second = make_anniversary_event(name="New Year")

    def _save(self, notes, plan=None):
        return self.client.patch(
            "/calculator-data", {"plan_id": (plan or self.plan).id, KEY: notes}, format="json"
        )

    @staticmethod
    def _row(event, note):
        return {"anniversary_event": event.id, "note": note}

    def _stored(self, profile=None):
        """{campaign id: note} of one stats block; the account's by default."""
        return dict(
            UserCampaignNote.objects.filter(user=self.user, income_profile=profile)
            .values_list("anniversary_event_id", "note")
        )


class SaveTests(CampaignNoteCase):

    def test_a_note_is_saved_and_read_back_in_one_shape(self):
        self.assertEqual(self._save([
            self._row(self.second, "  skip the packs  "), self._row(self.first, "uma selector"),
        ]).status_code, 200)

        # In campaign order, trimmed, and nothing else on the row.
        self.assertEqual(self.client.get("/calculator-data").json()[KEY], [
            self._row(self.first, "uma selector"), self._row(self.second, "skip the packs"),
        ])

    def test_a_guest_gets_an_empty_list(self):
        self._save([self._row(self.first, "mine")])
        self.assertEqual(APIClient().get("/calculator-data").json()[KEY], [])

    def test_a_save_without_the_key_leaves_the_notes_alone(self):
        """A tab from before notes existed sends everything but this key."""
        self._save([self._row(self.first, "keep me")])

        res = self.client.patch("/calculator-data", {
            "plan_id": self.plan.id,
            "user_stats_data": {"current_carat": 5},
            "user_planned_banner_data": [],
            "user_planned_purchase_data": [],
            "user_step_up_selection_data": [],
        }, format="json")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(self._stored(), {self.first.id: "keep me"})

    def test_an_edit_keeps_the_row_and_an_empty_note_deletes_it(self):
        self._save([self._row(self.first, "one"), self._row(self.second, "two")])
        kept = UserCampaignNote.objects.get(anniversary_event=self.first)

        self._save([self._row(self.first, "changed"), self._row(self.second, "   ")])

        self.assertEqual(self._stored(), {self.first.id: "changed"})
        self.assertEqual(UserCampaignNote.objects.get().pk, kept.pk)

    def test_a_campaign_left_out_loses_its_note_and_an_empty_list_clears_all(self):
        self._save([self._row(self.first, "one"), self._row(self.second, "two")])
        self._save([self._row(self.second, "two")])
        self.assertEqual(self._stored(), {self.second.id: "two"})
        self._save([])
        self.assertEqual(self._stored(), {})

    def test_the_length_limit(self):
        self.assertEqual(self._save([self._row(self.first, "x" * NOTE_MAX_LENGTH)]).status_code, 200)
        res = self._save([
            self._row(self.second, "fine"), self._row(self.first, "x" * (NOTE_MAX_LENGTH + 1)),
        ])
        self.assertEqual(res.status_code, 400)
        self.assertEqual(set(res.data), {"note"})
        self.assertEqual(self._stored(), {self.first.id: "x" * NOTE_MAX_LENGTH})

    def test_a_bad_body_is_refused_and_nothing_in_the_save_is_kept(self):
        self._save([self._row(self.first, "keep me")])
        unknown = {"anniversary_event": 999999, "note": "where"}
        for notes in (
            [unknown],
            [self._row(self.second, "a"), self._row(self.second, "b")],
            [{"anniversary_event": "soon", "note": "a"}],
            [{"anniversary_event": 10 ** 30, "note": "a"}],
            [{"anniversary_event": self.second.id}],
            [{"anniversary_event": self.second.id, "note": None}],
            ["a note"],
            "a note",
        ):
            with self.subTest(notes):
                res = self.client.patch("/calculator-data", {
                    "plan_id": self.plan.id, "user_stats_data": {"current_carat": 777}, KEY: notes,
                }, format="json")
                self.assertEqual(res.status_code, 400)
                self.user.refresh_from_db()
                self.assertNotEqual(self.user.current_carat, 777)
                self.assertEqual(self._stored(), {self.first.id: "keep me"})

    def test_an_unchanged_save_costs_one_read(self):
        """Auto-save sends every note after every edit anywhere on the site."""
        notes = [self._row(self.first, "one"), self._row(self.second, "two")]
        self._save(notes)
        with CaptureQueriesContext(connection) as without:
            self.client.patch("/calculator-data", {"plan_id": self.plan.id}, format="json")
        with CaptureQueriesContext(connection) as same:
            self._save(notes)
        self.assertEqual(len(same), len(without) + 1)

    def test_saving_somebody_elses_plan_is_a_404(self):
        theirs = plans.get_active_plan(make_user(username="bob"))
        self.assertEqual(self._save([self._row(self.first, "hi")], plan=theirs).status_code, 404)
        self.assertFalse(UserCampaignNote.objects.exists())


class StatsBlockTests(CampaignNoteCase):
    """The notes follow plans.purchase_scope(), exactly as purchases do."""

    def setUp(self):
        super().setUp()
        self._save([self._row(self.first, "main account")])
        plans.attach_income_profile(self.plan)
        self.profile = self.plan.income_profile
        # On the account's own block, beside the plan with its own.
        self.other = plans.create_plan(self.user, "Other")

    def test_turning_separate_resources_on_copies_the_notes(self):
        self.assertEqual(self._stored(self.profile), {self.first.id: "main account"})
        self.assertEqual(self._stored(), {self.first.id: "main account"})

    def test_each_block_saves_and_serves_its_own(self):
        self._save([self._row(self.first, "alt account")])
        self._save([self._row(self.second, "main only")], plan=self.other)

        self.assertEqual(self._stored(self.profile), {self.first.id: "alt account"})
        self.assertEqual(self._stored(), {self.second.id: "main only"})
        alt, main = [self._row(self.first, "alt account")], [self._row(self.second, "main only")]
        self.assertEqual(self.client.get("/calculator-data").json()[KEY], alt)
        # A plan switch brings the notes with the stats.
        self.assertEqual(self.client.get(f"/plans/{self.plan.id}").data[KEY], alt)
        self.assertEqual(self.client.get(f"/plans/{self.other.id}").data[KEY], main)

    def test_a_duplicate_shares_the_blocks_notes(self):
        copy = plans.create_plan(self.user, "Copy", copy_from=self.plan)
        self._save([self._row(self.first, "both")], plan=copy)
        self.assertEqual(self.client.get(f"/plans/{self.plan.id}").data[KEY], [self._row(self.first, "both")])
        self.assertEqual(self._stored(), {self.first.id: "main account"})

    def test_turning_separate_resources_off_drops_only_the_profiles(self):
        plans.detach_income_profile(self.plan)
        self.assertEqual(UserCampaignNote.objects.count(), 1)
        self.assertEqual(self._stored(), {self.first.id: "main account"})

    def test_the_database_holds_one_note_per_campaign_in_each_block(self):
        """Each block has its own constraint: SQL never counts two NULLs as
        equal, so one across all three columns would miss the account's own."""
        for profile in (None, self.profile):
            with self.subTest(profile=profile), self.assertRaises(IntegrityError), transaction.atomic():
                UserCampaignNote.objects.create(
                    user=self.user, income_profile=profile, anniversary_event=self.first, note="again",
                )
        # Another account's note on the same campaign is no conflict.
        UserCampaignNote.objects.create(
            user=make_user(username="bob"), anniversary_event=self.first, note="mine",
        )

    def test_a_profile_of_another_user_is_rejected_by_clean(self):
        theirs = IncomeProfile.objects.create(user=make_user(username="bob"))
        with self.assertRaises(ValidationError):
            UserCampaignNote(
                user=self.user, income_profile=theirs, anniversary_event=self.first, note="a",
            ).clean()


class PrivacyTests(CampaignNoteCase):
    """The notes are private text: gone with the account, and on no payload
    but the owner's own."""

    SECRET = "my secret campaign plan"

    def setUp(self):
        super().setUp()
        self._save([self._row(self.first, self.SECRET)])
        UserPlannedBanner.objects.create(
            user=self.user, plan=self.plan, banner_uma=make_uma_banner(), number_of_pulls=10,
            note="row note",
        )
        product = AnniversaryEventProduct.objects.create(
            anniversary_event=self.first, name="Pack", product_type="carat_pack",
            usd_cost=10, paid_carat_amount=1500,
        )
        UserPlannedPurchase.objects.create(user=self.user, product=product, quantity=2)

    def _share_everything(self):
        self.plan.is_shared = self.plan.share_stats = self.plan.share_notes = True
        self.plan.save()

    def _assert_no_secret(self, response, status=200):
        self.assertEqual(response.status_code, status)
        self.assertNotIn(self.SECRET, response.content.decode())

    def test_deleting_the_account_deletes_them(self):
        plans.attach_income_profile(self.plan)
        self.assertEqual(UserCampaignNote.objects.count(), 2)
        self.assertEqual(self.client.delete("/account").status_code, 204)
        self.assertFalse(UserCampaignNote.objects.exists())

    def test_the_purge_keeps_them_like_a_banners_note(self):
        """purge_user_pii removes who someone is, not what they saved."""
        call_command("purge_user_pii", "--no-input", stdout=StringIO())
        self.assertEqual(self._stored(), {self.first.id: self.SECRET})

    def test_a_share_link_never_carries_them_whatever_is_shared(self):
        self._share_everything()
        guest, url = APIClient(), f"/plans/public/{self.plan.public_id}"

        self._assert_no_secret(guest.get(url))
        self._assert_no_secret(guest.get(f"/plan/{self.plan.public_id}"))
        copied = guest.post(f"{url}/copy", {"include_stats": True}, format="json")
        self._assert_no_secret(copied)
        # The resources did travel, so the notes' absence is the rule at work.
        self.assertEqual(len(copied.data["user_planned_purchase_data"]), 1)
        self.assertNotIn(KEY, copied.data)

    def test_a_copy_in_another_account_gets_the_purchases_and_no_notes(self):
        self._share_everything()
        bob = make_user(username="bob")
        client, _ = auth_client(bob)

        res = client.post(f"/plans/public/{self.plan.public_id}/copy", {"name": "Taken"}, format="json")

        self._assert_no_secret(res, 201)
        self.assertEqual(res.data[KEY], [])
        self.assertEqual(len(res.data["user_planned_purchase_data"]), 1)
        self.assertFalse(UserCampaignNote.objects.filter(user=bob).exists())

    def test_a_post_never_carries_them_without_the_purchases_box(self):
        """Ticking notes alone posts the banner rows' notes. What ticking both
        posts is in test_plan_post_purchases.py."""
        self.user.display_name = "Poster"
        self.user.save()
        post, _ = plan_gallery.publish_plan(
            self.user, self.plan, caption="Mine", include_notes=True, include_income=True,
            confirm_public_identity=True,
        )
        self.assertNotIn(self.SECRET, str(post.plan_snapshot))
        self.assertIn("row note", str(post.plan_snapshot))
        guest = APIClient()
        self._assert_no_secret(guest.get("/plan-gallery"))
        self._assert_no_secret(guest.get(f"/gallery/posts/{post.public_id}"))
        self._assert_no_secret(guest.post(f"/plan-gallery/posts/{post.public_id}/copy"))

    @override_settings(STORAGES=PLAIN_TEST_STORAGES)
    def test_the_admin_says_whose_and_where_and_never_what(self):
        # A browser session, not the API client setUp left on self.client.
        admin = self.client_class()
        admin.force_login(CustomUser.objects.create_superuser(username="root", password="x"))
        note = UserCampaignNote.objects.get()
        base = "admin:calculatorapi_usercampaignnote"
        for url in (
            reverse(f"{base}_changelist"),
            reverse(f"{base}_change", args=[note.pk]),
            reverse(f"{base}_delete", args=[note.pk]),
        ):
            with self.subTest(url):
                res = admin.get(url)
                self._assert_no_secret(res)
                self.assertContains(res, self.first.name)
        self.assertEqual(admin.get(reverse(f"{base}_add")).status_code, 403)
