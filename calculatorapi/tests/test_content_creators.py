"""
Content creators: every paid feature with no pledge, and nothing that says they pay.

The channel link has its own module, test_channel_links.
"""

import datetime

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from calculatorapi import benefits, public_identity
from calculatorapi.models import CustomUser, PatreonSupporter, PatreonTier
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import auth_client, make_user
from calculatorapi.views.account import AccountPreferencesSerializer
from calculatorapi.views.user import UserStatsSerializer

SENIOR, CLASSIC, JUNIOR, CHAMPION = "Senior Class", "Classic Class", "Junior Class", "Champion Class"


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class CreatorFixture(CalculatorTestCase):

    def setUp(self):
        self.tiers = {
            name: PatreonTier.objects.create(name=name, order=order)
            for order, name in enumerate((CHAMPION, SENIOR, CLASSIC, JUNIOR))
        }
        self.count = 0

    def person(self, tier=None, *, creator=False, active=True):
        self.count += 1
        user = make_user(f"user_{self.count}")
        user.display_name = f"Person {self.count}"
        user.content_creator = creator
        user.save()
        if tier:
            PatreonSupporter.objects.create(
                display_name=f"Patron {self.count}", patreon_user_id=str(self.count), email="p@example.com",
                tier=self.tiers[tier], is_active=active, linked_user=user,
                patron_since=datetime.date(2026, 1, 1),
            )
        return user

    def account(self, user):
        client, _ = auth_client(user)
        return client.get("/account").data

    @staticmethod
    def remove(user):
        user.content_creator = False
        user.save(update_fields=["content_creator"])


class EntitlementTableTests(CreatorFixture):
    """The table in notes/content-creators-plan.md, a row at a time."""

    def check(self, user, *, ad_free, early, slots, variants, tier, look, creator):  # pylint: disable=too-many-arguments
        """The same answers from GET /account, from the functions the server's
        own gates ask, and from the public block."""
        data = self.account(user)
        self.assertEqual(
            (data["ad_free"], data["early_access"], data["oshi_slots"], data["oshi_variants"], data["content_creator"]),
            (ad_free, early, slots, variants, creator),
        )
        self.assertEqual(data["supporter"].get("tier"), tier)
        self.assertEqual(data["supporter"]["is_supporter"], tier is not None)
        self.assertEqual(
            (benefits.early_access(user), benefits.oshi_slots(user), benefits.oshi_variants(user)),
            (early, slots, variants),
        )
        block = public_identity.poster_block(user)
        self.assertEqual((block["tier_name"], block["gallery_style"], block["creator"]), (tier, look, creator))

    def test_free(self):
        self.check(
            self.person(),
            ad_free=False, early=False, slots=1, variants=False, tier=None, look=None, creator=False)

    def test_tester(self):
        user = self.person()
        user.early_access = True
        user.save()
        self.check(user, ad_free=False, early=True, slots=1, variants=False, tier=None, look=None, creator=False)

    def test_creator_with_no_pledge(self):
        self.check(
            self.person(creator=True),
            ad_free=True, early=True, slots=7, variants=True, tier=None, look=None, creator=True)

    def test_creator_on_junior(self):
        self.check(
            self.person(JUNIOR, creator=True),
            ad_free=True, early=True, slots=7, variants=True, tier=JUNIOR, look="rose", creator=True)

    def test_creator_on_champion(self):
        self.check(
            self.person(CHAMPION, creator=True),
            ad_free=True, early=True, slots=7, variants=True, tier=CHAMPION, look="ssr", creator=True)

    def test_creator_whose_pledge_ended(self):
        self.check(
            self.person(JUNIOR, creator=True, active=False),
            ad_free=True, early=True, slots=7, variants=True, tier=None, look=None, creator=True)

    def test_removed_and_still_on_junior(self):
        user = self.person(JUNIOR, creator=True)
        self.remove(user)
        self.check(user, ad_free=True, early=True, slots=3, variants=True, tier=JUNIOR, look="rose", creator=False)

    def test_removed_with_no_pledge(self):
        user = self.person(creator=True)
        self.remove(user)
        self.check(user, ad_free=False, early=False, slots=1, variants=False, tier=None, look=None, creator=False)

    def test_a_guest_holds_nothing(self):
        self.assertFalse(benefits.early_access(None))
        self.assertEqual(APIClient().get("/account").status_code, 401)


class PledgeIsUntouchedTests(CreatorFixture):

    @staticmethod
    def pledge(user):
        return PatreonSupporter.objects.filter(patreon_user_id=str(user.username.removeprefix("user_"))).values().get()

    def test_marking_and_removing_leave_the_patreon_row_as_it_was(self):
        user = self.person(CLASSIC)
        before = self.pledge(user)
        user.content_creator = True
        user.save(update_fields=["content_creator"])
        self.account(user)
        self.assertEqual(self.pledge(user), before)
        self.remove(user)
        self.assertEqual(self.pledge(user), before)

    def test_a_creator_with_no_pledge_makes_no_patreon_row(self):
        self.account(self.person(creator=True))
        self.assertFalse(PatreonSupporter.objects.exists())

    def test_the_supporter_list_names_only_the_one_who_pays(self):
        self.person(creator=True)
        paying = self.person(CHAMPION, creator=True)
        response = APIClient().get("/supporters")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b"creator", response.content)
        self.assertNotIn(b"Person 1", response.content)
        self.assertIn(paying.display_name.encode(), response.content)


class OnlyStaffSetItTests(CreatorFixture):

    def test_patch_account_cannot_reach_it(self):
        user = self.person()
        client, _ = auth_client(user)
        response = client.patch("/account", {"content_creator": True}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["content_creator"])
        user.refresh_from_db()
        self.assertFalse(user.content_creator)

    def test_a_creator_cannot_take_the_label_off_through_it_either(self):
        user = self.person(creator=True)
        client, _ = auth_client(user)
        client.patch("/account", {"content_creator": False}, format="json")
        user.refresh_from_db()
        self.assertTrue(user.content_creator)

    def test_the_stats_save_cannot_reach_it(self):
        user = self.person()
        client, _ = auth_client(user)
        client.patch(
            "/calculator-data", {"user_stats_data": {"current_carat": 5, "content_creator": True}}, format="json")
        user.refresh_from_db()
        self.assertEqual((user.current_carat, user.content_creator), (5, False))

    def test_a_save_already_in_flight_does_not_put_it_back(self):
        """Both routes hold a copy of the row from when the request began. Staff
        remove the mark in between; the save must not write the old copy back."""
        for serializer_class, body in (
            (AccountPreferencesSerializer, {"show_supporter_badge": False}),
            (UserStatsSerializer, {"current_carat": 7}),
        ):
            with self.subTest(serializer_class.__name__):
                in_flight = self.person(creator=True)
                CustomUser.objects.filter(pk=in_flight.pk).update(content_creator=False)
                serializer = serializer_class(in_flight, data=body, partial=True)
                serializer.is_valid(raise_exception=True)
                serializer.save()
                stored = CustomUser.objects.get(pk=in_flight.pk)
                self.assertFalse(stored.content_creator)
                self.assertEqual({name: getattr(stored, name) for name in body}, body)

    def test_a_creator_is_not_staff_anywhere(self):
        data = self.account(self.person(creator=True))
        self.assertFalse(data["guide_editor"])
        self.assertFalse(data["site_admin"]["on"])


class SchemaTests(CreatorFixture):

    def test_code_from_before_the_columns_can_still_create_accounts(self):
        """While a deploy runs, the old code signs people up against the new
        table with an INSERT that names none of the new columns."""
        self.person()
        new = {"id", "username", "content_creator", "channel_url"}
        columns = [
            connection.ops.quote_name(field.column) for field in CustomUser._meta.concrete_fields
            if field.column not in new
        ]
        # The copied row must not collide on the unique display name.
        CustomUser.objects.update(display_name="")
        table = connection.ops.quote_name(CustomUser._meta.db_table)
        with connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO {table} (username, {', '.join(columns)}) "
                f"SELECT 'user_old', {', '.join(columns)} FROM {table}"
            )
        old = CustomUser.objects.get(username="user_old")
        self.assertEqual((old.content_creator, old.channel_url), (False, ""))


class QueryCountTests(CreatorFixture):

    def test_creators_cost_a_page_of_names_no_extra_query(self):
        """The switch is on the row every page already loads, whoever holds it."""
        def queries(users):
            people = list(CustomUser.objects.filter(pk__in=[user.pk for user in users]))
            with CaptureQueriesContext(connection) as captured:
                public_identity.poster_blocks(people)
            return len(captured)

        self.assertEqual(
            queries([self.person()]), queries([self.person(creator=True) for _ in range(6)] + [self.person(JUNIOR)]))
