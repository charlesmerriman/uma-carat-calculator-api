"""seed_anniversary_campaigns: local only, and it never touches a row that exists."""

from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError

from calculatorapi.models import AnniversaryEvent, AnniversaryEventProduct, UserPlannedPurchase
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import make_user

COMMAND = "calculatorapi.management.commands.seed_anniversary_campaigns"


class SeedAnniversaryCampaignsTests(CalculatorTestCase):

    def seed(self):
        call_command("seed_anniversary_campaigns", stdout=StringIO())

    def test_refuses_a_database_that_is_not_sqlite(self):
        with mock.patch(f"{COMMAND}.connection") as connection:
            connection.vendor = "postgresql"
            with self.assertRaisesMessage(CommandError, "not SQLite"):
                self.seed()
        self.assertFalse(AnniversaryEvent.objects.exists())

    def test_a_second_run_keeps_edits_and_planned_purchases(self):
        self.seed()
        product = AnniversaryEventProduct.objects.filter(name="7500 Carat Pack").first()
        product.max_quantity = 3
        product.save()
        purchase = UserPlannedPurchase.objects.create(
            user=make_user("planner"), product=product, quantity=2,
        )
        before = AnniversaryEventProduct.objects.count()
        self.seed()
        self.assertEqual(AnniversaryEventProduct.objects.count(), before)
        product.refresh_from_db()
        self.assertEqual(product.max_quantity, 3)
        self.assertTrue(UserPlannedPurchase.objects.filter(pk=purchase.pk).exists())

    def test_a_second_run_adds_what_is_missing(self):
        self.seed()
        before = AnniversaryEventProduct.objects.count()
        AnniversaryEventProduct.objects.filter(name="$70 Uma Selector").first().delete()
        self.seed()
        self.assertEqual(AnniversaryEventProduct.objects.count(), before)
