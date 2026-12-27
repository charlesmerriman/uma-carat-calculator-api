"""PATCH /calculator-data: saving planned banners, campaign purchases and reserved copies."""

# A setUp that builds a scenario keeps one attribute per object under test.
# pylint: disable=too-many-instance-attributes,too-many-lines

import datetime
from unittest import mock

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from calculatorapi.models import (
    Uma, SupportCard,
    UserPlannedBanner,
    AnniversaryEventProduct,
    UserPlannedPurchase,
    UmasOnUmaBanner,
)
from calculatorapi import plans
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.views.user_planned_banner import NOTE_MAX_LENGTH
from calculatorapi.views.calculator import user_context
from calculatorapi.tests.factories import (
    make_planned_row,
    make_user,
    make_timeline,
    make_uma_banner,
    make_support_banner,
    make_anniversary_event,
    auth_client,
)


class CalculatorPatchTests(CalculatorTestCase):  # pylint: disable=too-many-public-methods
    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)

    # stats ────────────────────────────────────────────────────────────────────

    def test_patch_stats_updates_user(self):
        res = self.client.patch(
            '/calculator-data',
            {'user_stats_data': {'current_carat': 9999}},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.current_carat, 9999)

    def test_invalid_banner_rolls_back_stats_saved_earlier_in_the_same_patch(self):
        """A partly-invalid PATCH must persist nothing.

        Regression: `return`ing a Response from inside `transaction.atomic()`
        exits the block normally, so Django committed. Stats are written before
        banners, so a rejected banner used to leave the stats change behind —
        the exact split state the transaction is there to prevent.
        """
        res = self.client.patch(
            '/calculator-data',
            {
                'user_stats_data': {'current_carat': 4242},
                # Neither banner_uma nor banner_support — fails validation.
                'user_planned_banner_data': [{'number_of_pulls': 10}],
            },
            format='json',
        )
        self.assertEqual(res.status_code, 400)
        self.user.refresh_from_db()
        self.assertNotEqual(self.user.current_carat, 4242)

    def test_patch_stats_updates_misc_earnings_toggle(self):
        # misc_earnings defaults to True; confirm the serializer accepts and
        # persists a toggle-off through the same PATCH path as the other stats.
        self.assertTrue(self.user.misc_earnings)
        res = self.client.patch(
            '/calculator-data',
            {'user_stats_data': {'misc_earnings': False}},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.misc_earnings)

    def test_patch_stats_updates_pull_strategy_toggles(self):
        # The three toggles added for the Settings menu round-trip through the
        # same partial-PATCH path. Confirm their defaults, then flip each and
        # verify it persists.
        self.assertTrue(self.user.monthly_shop_tickets)
        self.assertTrue(self.user.discounted_paid_pulls)
        self.assertTrue(self.user.full_price_paid_pulls)
        res = self.client.patch(
            '/calculator-data',
            {'user_stats_data': {
                'monthly_shop_tickets': False,
                'discounted_paid_pulls': False,
                'full_price_paid_pulls': False,
            }},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.monthly_shop_tickets)
        self.assertFalse(self.user.discounted_paid_pulls)
        self.assertFalse(self.user.full_price_paid_pulls)

    def test_patch_stats_keeps_the_hint_books_held(self):
        # What the Hint Books panel saves: four counts and a switch per
        # shop, of which only the Friend Point one starts ON. A block sent
        # without them (the web before they existed) changes none of them.
        books = {
            'hint_books': 40, 'hint_textbooks': 20, 'rare_hint_books': 35, 'rare_hint_textbooks': 10,
            'monthly_shop_books': False,
            'rainbow_cleat_books': True, 'gold_cleat_books': True, 'silver_cleat_books': True, 'club_point_books': True,
        }
        stats = self.client.get('/calculator-data').json()['user_stats_data']
        self.assertEqual({key: stats[key] for key in books}, {
            'hint_books': 0, 'hint_textbooks': 0, 'rare_hint_books': 0, 'rare_hint_textbooks': 0,
            'monthly_shop_books': True,
            'rainbow_cleat_books': False, 'gold_cleat_books': False, 'silver_cleat_books': False,
            'club_point_books': False,
        })
        for block in ({**stats, **books}, {'current_carat': 1}):
            res = self.client.patch('/calculator-data', {'user_stats_data': block}, format='json')
            self.assertEqual(res.status_code, 200)
        stats = self.client.get('/calculator-data').json()['user_stats_data']
        self.assertEqual({key: stats[key] for key in books}, books)

    def test_hint_books_of_a_plan_on_its_own_numbers_stay_its_own(self):
        # The whole save the client sends: the block and every collection, for
        # a plan with its own resources. The account's own block is untouched.
        timeline = make_timeline()
        make_planned_row(self.user, banner_uma=make_uma_banner(timeline), number_of_pulls=10)
        make_anniversary_event(parts=[timeline], products=[{
            'name': 'Pack', 'product_type': 'carat_pack', 'paid_carat_amount': 100,
        }])
        plan = plans.get_active_plan(self.user)
        plans.attach_income_profile(plan)
        loaded = self.client.get('/calculator-data').json()
        row = loaded['user_planned_banner_data'][0]
        res = self.client.patch('/calculator-data', {
            'plan_id': plan.id,
            'user_stats_data': {**loaded['user_stats_data'], 'hint_books': 7, 'monthly_shop_books': False},
            'user_planned_banner_data': [{
                'id': row['id'], 'number_of_pulls': 20, 'reserved_copies': 0,
                'banner_uma': row['banner_uma']['id'], 'banner_support': None,
            }],
            'user_planned_purchase_data': [{
                'product': AnniversaryEventProduct.objects.get().id, 'quantity': 1,
                'target_uma': None, 'target_support': None,
            }],
            'user_campaign_note_data': [],
            'user_step_up_selection_data': [],
        }, format='json')
        self.assertEqual(res.status_code, 200, res.content)
        saved = self.client.get('/calculator-data').json()
        self.assertEqual((saved['user_stats_data']['hint_books'], saved['user_stats_data']['monthly_shop_books']),
                         (7, False))
        self.assertEqual(len(saved['user_planned_purchase_data']), 1)
        self.user.refresh_from_db()
        self.assertEqual((self.user.hint_books, self.user.monthly_shop_books), (0, True))

    def test_patch_stats_updates_daily_pulls_on_other_banners(self):
        # Unlike the toggles above these start OFF, so turning one on is the
        # change worth proving. Each is read back by GET too, which is how
        # the client learns the setting.
        self.assertFalse(self.user.daily_pulls_other_uma_banners)
        self.assertFalse(self.user.daily_pulls_other_support_banners)
        res = self.client.patch(
            '/calculator-data',
            {'user_stats_data': {
                'daily_pulls_other_uma_banners': True,
                'daily_pulls_other_support_banners': True,
            }},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.daily_pulls_other_uma_banners)
        self.assertTrue(self.user.daily_pulls_other_support_banners)
        stats = self.client.get('/calculator-data').json()['user_stats_data']
        self.assertTrue(stats['daily_pulls_other_uma_banners'])
        self.assertTrue(stats['daily_pulls_other_support_banners'])

    def test_patch_stats_sets_careers(self):
        # Off and at 0 on a new account, so nobody's projection moves.
        careers = {'careers_enabled': True, 'careers_per_day': 8, 'races_per_career': 12, 'rerolls_per_day': 5,
                   'reroll_pack': True}
        before = self.client.get('/calculator-data').json()['user_stats_data']
        self.assertEqual({key: before[key] for key in careers},
                         {'careers_enabled': False, 'careers_per_day': 0, 'races_per_career': 0,
                          'rerolls_per_day': 0, 'reroll_pack': False})
        res = self.client.patch('/calculator-data', {'user_stats_data': careers}, format='json')
        self.assertEqual(res.status_code, 200)
        after = self.client.get('/calculator-data').json()['user_stats_data']
        self.assertEqual({key: after[key] for key in careers}, careers)

    def test_careers_outlive_the_early_access_that_shows_them(self):
        """Careers are early access on the website (hooks/useCareersAccess.ts),
        which reads this flag off /account. The saved settings are the
        account's: losing the access hides them there and wipes nothing here."""
        careers = {'careers_enabled': True, 'careers_per_day': 8, 'races_per_career': 12, 'rerolls_per_day': 5,
                   'reroll_pack': True}
        self.user.early_access = True  # the admin's grant; test_patreon_entitlement has the pledge
        self.user.save(update_fields=['early_access'])
        self.assertTrue(self.client.get('/account').json()['early_access'])
        self.client.patch('/calculator-data', {'user_stats_data': careers}, format='json')

        self.user.early_access = False
        self.user.save(update_fields=['early_access'])
        self.assertFalse(self.client.get('/account').json()['early_access'])
        self.client.patch('/calculator-data', {'user_stats_data': {'current_carat': 7}}, format='json')
        stats = self.client.get('/calculator-data').json()['user_stats_data']
        self.assertEqual({key: stats[key] for key in careers}, careers)

    def test_patch_rejects_out_of_range_careers(self):
        for field, value in (('careers_per_day', 101), ('races_per_career', 101),
                             ('rerolls_per_day', 101), ('careers_per_day', -1)):
            with self.subTest(field=field, value=value):
                res = self.client.patch(
                    '/calculator-data', {'user_stats_data': {field: value}}, format='json')
                self.assertEqual(res.status_code, 400)

    def test_patch_keeps_more_rerolls_than_careers(self):
        # One per career is the most that counts, applied where the number is
        # read: lowering the careers loses nothing and never fails a save.
        res = self.client.patch(
            '/calculator-data', {'user_stats_data': {'careers_per_day': 3, 'rerolls_per_day': 12}}, format='json')
        self.assertEqual(res.status_code, 200)
        stats = self.client.get('/calculator-data').json()['user_stats_data']
        self.assertEqual((stats['careers_per_day'], stats['rerolls_per_day']), (3, 12))

    def test_a_tab_from_before_rerolls_a_day_saves_and_changes_none(self):
        """It sends the whole stats block on every save, with the count per
        career it loaded and no count per day. Read as an answer, that old 1
        would replace the 5 typed in a newer tab with 12."""
        self.client.patch(
            '/calculator-data', {'user_stats_data': {'careers_per_day': 12, 'rerolls_per_day': 5}}, format='json')
        res = self.client.patch(
            '/calculator-data',
            {'user_stats_data': {'current_carat': 900, 'careers_per_day': 12, 'rerolls_per_career': 1}},
            format='json')
        self.assertEqual(res.status_code, 200)
        stats = self.client.get('/calculator-data').json()['user_stats_data']
        self.assertEqual((stats['current_carat'], stats['rerolls_per_day']), (900, 5))
        self.assertNotIn('rerolls_per_career', stats)

    def test_patch_stats_updates_ticket_settings(self):
        # Defaults first: tickets are spent, and NULL counts mean "the default
        # shop purchase" (see GameStats), so an untouched account changes nothing.
        self.assertTrue(self.user.spend_tickets_on_banners)
        self.assertIsNone(self.user.shop_uma_tickets_bought)
        self.assertIsNone(self.user.shop_support_tickets_bought)
        res = self.client.patch(
            '/calculator-data',
            {'user_stats_data': {
                'spend_tickets_on_banners': False,
                'shop_uma_tickets_bought': 2,
                'shop_support_tickets_bought': 0,
            }},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.user.refresh_from_db()
        self.assertFalse(self.user.spend_tickets_on_banners)
        self.assertEqual(self.user.shop_uma_tickets_bought, 2)
        # 0 is a real answer ("I buy none of these"), distinct from NULL.
        self.assertEqual(self.user.shop_support_tickets_bought, 0)

    def test_patch_stats_sets_and_clears_custom_misc_earnings(self):
        # NULL is "the site's number", so an untouched account follows the
        # admin constant (see GameStats).
        self.assertIsNone(self.user.custom_misc_earnings_monthly)
        res = self.client.patch(
            '/calculator-data',
            {'user_stats_data': {'custom_misc_earnings_monthly': 1500}},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.custom_misc_earnings_monthly, 1500)
        stats = self.client.get('/calculator-data').json()['user_stats_data']
        self.assertEqual(stats['custom_misc_earnings_monthly'], 1500)

        # Emptying the box goes back to following the constant.
        res = self.client.patch(
            '/calculator-data',
            {'user_stats_data': {'custom_misc_earnings_monthly': None}},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.user.refresh_from_db()
        self.assertIsNone(self.user.custom_misc_earnings_monthly)

    def test_patch_rejects_out_of_range_custom_misc_earnings(self):
        for value in (-1, 100_001):
            with self.subTest(value=value):
                res = self.client.patch(
                    '/calculator-data',
                    {'user_stats_data': {'custom_misc_earnings_monthly': value}},
                    format='json',
                )
                self.assertEqual(res.status_code, 400)

    def test_patch_stats_saves_skipped_race_events_normalised(self):
        # Default: taking part in everything.
        self.assertEqual(self.user.skipped_race_events, {})
        res = self.client.patch(
            '/calculator-data',
            {'user_stats_data': {'skipped_race_events': {
                'champions_meeting': [12, 3, 12],
                # An empty list means "skipping none" and is not stored.
                'league_of_heroes': [],
            }}},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.user.refresh_from_db()
        # De-duplicated and sorted, so one choice has one stored spelling.
        self.assertEqual(self.user.skipped_race_events, {'champions_meeting': [3, 12]})

        res = self.client.get('/calculator-data')
        self.assertEqual(
            res.json()['user_stats_data']['skipped_race_events'],
            {'champions_meeting': [3, 12]},
        )

    def test_patch_stats_saves_and_clears_the_balance_date(self):
        # Nobody has a date until they set one: the balances are from now.
        self.assertIsNone(self.client.get('/calculator-data').json()['user_stats_data']['balances_at'])

        # A date still ahead is stored too. The client reads it as "now", and
        # refusing it here would refuse the carats saved in the same body.
        for sent in ('2026-12-07T22:59:59Z', '2099-01-01T00:00:00Z'):
            res = self.client.patch(
                '/calculator-data',
                {'user_stats_data': {'current_carat': 6040, 'balances_at': sent}},
                format='json',
            )
            self.assertEqual(res.status_code, 200)
            stats = self.client.get('/calculator-data').json()['user_stats_data']
            self.assertEqual(stats['balances_at'], sent)
            self.assertEqual(stats['current_carat'], 6040)

        # A body without the key keeps it; null clears it.
        self.client.patch('/calculator-data', {'user_stats_data': {'current_carat': 1}}, format='json')
        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.balances_at)
        self.client.patch('/calculator-data', {'user_stats_data': {'balances_at': None}}, format='json')
        self.user.refresh_from_db()
        self.assertIsNone(self.user.balances_at)

    def test_patch_skipped_race_events_accepts_ids_of_no_event(self):
        # Ids are deliberately not checked against the event tables: an editor
        # deleting an event must not turn the owner's next save into a 400.
        res = self.client.patch(
            '/calculator-data',
            {'user_stats_data': {'skipped_race_events': {'league_of_heroes': [999999]}}},
            format='json',
        )
        self.assertEqual(res.status_code, 200)

    def test_patch_rejects_malformed_skipped_race_events(self):
        bad_values = [
            [1, 2],                                   # not an object
            {'team_trials': [1]},                     # not a race kind
            {'champions_meeting': 5},                 # not a list
            {'champions_meeting': ['5']},             # not ints
            {'champions_meeting': [0]},               # not a pk
            {'champions_meeting': [True]},            # bool is an int in Python
            {'champions_meeting': list(range(1, 502))},  # past the cap
        ]
        for value in bad_values:
            with self.subTest(value=value):
                res = self.client.patch(
                    '/calculator-data',
                    {'user_stats_data': {'skipped_race_events': value}},
                    format='json',
                )
                self.assertEqual(res.status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.skipped_race_events, {})

    def test_patch_rejects_negative_shop_ticket_count(self):
        res = self.client.patch(
            '/calculator-data',
            {'user_stats_data': {'shop_uma_tickets_bought': -1}},
            format='json',
        )
        self.assertEqual(res.status_code, 400)

    def test_patch_invalid_stats_returns_400(self):
        res = self.client.patch(
            '/calculator-data',
            {'user_stats_data': {'current_carat': 'not-a-number'}},
            format='json',
        )
        self.assertEqual(res.status_code, 400)

    # banner create ────────────────────────────────────────────────────────────

    def test_patch_creates_new_banner(self):
        uma_banner = make_uma_banner()
        res = self.client.patch(
            '/calculator-data',
            {'user_planned_banner_data': [
                {'banner_uma': uma_banner.id, 'banner_support': None, 'number_of_pulls': 5}
            ]},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(UserPlannedBanner.objects.filter(user=self.user).count(), 1)
        self.assertEqual(UserPlannedBanner.objects.get(user=self.user).number_of_pulls, 5)

    # banner update ────────────────────────────────────────────────────────────

    def test_patch_updates_existing_banner(self):
        uma_banner = make_uma_banner()
        planned = make_planned_row(
            self.user, banner_uma=uma_banner, number_of_pulls=5
        )
        res = self.client.patch(
            '/calculator-data',
            {'user_planned_banner_data': [
                {'id': planned.id, 'banner_uma': uma_banner.id, 'banner_support': None, 'number_of_pulls': 10}
            ]},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        planned.refresh_from_db()
        self.assertEqual(planned.number_of_pulls, 10)

    # banner delete ────────────────────────────────────────────────────────────

    def test_patch_deletes_banners_absent_from_request(self):
        uma_banner = make_uma_banner()
        keep = make_planned_row(self.user, banner_uma=uma_banner, number_of_pulls=5)
        drop = make_planned_row(self.user, banner_uma=uma_banner, number_of_pulls=3)

        res = self.client.patch(
            '/calculator-data',
            {'user_planned_banner_data': [
                {'id': keep.id, 'banner_uma': uma_banner.id, 'banner_support': None, 'number_of_pulls': 5}
            ]},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(UserPlannedBanner.objects.filter(id=keep.id).exists())
        self.assertFalse(UserPlannedBanner.objects.filter(id=drop.id).exists())

    # ownership ────────────────────────────────────────────────────────────────

    def test_patch_cannot_update_another_users_banner(self):
        """Sending an id that belongs to a different user returns 404."""
        uma_banner = make_uma_banner()
        other_user = make_user('otheruser')
        other_banner = make_planned_row(
            other_user, banner_uma=uma_banner, number_of_pulls=5
        )
        res = self.client.patch(
            '/calculator-data',
            {'user_planned_banner_data': [
                {'id': other_banner.id, 'banner_uma': uma_banner.id, 'banner_support': None, 'number_of_pulls': 99}
            ]},
            format='json',
        )
        self.assertEqual(res.status_code, 404)
        other_banner.refresh_from_db()
        self.assertEqual(other_banner.number_of_pulls, 5)  # unchanged

    # serializer validation ────────────────────────────────────────────────────

    def test_patch_both_banner_types_returns_400(self):
        """Providing both banner_uma and banner_support violates the XOR constraint."""
        uma_banner = make_uma_banner()
        support_banner = make_support_banner()
        res = self.client.patch(
            '/calculator-data',
            {'user_planned_banner_data': [
                {
                    'banner_uma': uma_banner.id,
                    'banner_support': support_banner.id,
                    'number_of_pulls': 5,
                }
            ]},
            format='json',
        )
        self.assertEqual(res.status_code, 400)

    def test_patch_neither_banner_type_returns_400(self):
        """Omitting both banner fields is invalid even though both are optional individually."""
        res = self.client.patch(
            '/calculator-data',
            {'user_planned_banner_data': [
                {'banner_uma': None, 'banner_support': None, 'number_of_pulls': 5}
            ]},
            format='json',
        )
        self.assertEqual(res.status_code, 400)

    # auth ─────────────────────────────────────────────────────────────────────

    def test_patch_unauthenticated_returns_401(self):
        res = APIClient().patch('/calculator-data', {}, format='json')
        self.assertEqual(res.status_code, 401)

    # NOTE: transaction.atomic() in update_calculator_data only rolls back on
    # an unhandled *exception*, not on an early `return Response(...)`. If stats
    # save succeeds but a banner update then returns a 4xx, the stats change is
    # already committed. This is a known limitation in the current implementation.


class UserPlannedPurchaseTests(CalculatorTestCase):  # pylint: disable=too-many-public-methods
    """The PATCH upsert and the selector-target validation behind it."""

    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.timeline = make_timeline(
            name='Anniv', jp_start_date=timezone.make_aware(datetime.datetime(2024, 2, 14)),
        )
        self.event = make_anniversary_event(
            name='3rd Anniversary',
            jp_cutoff_date=datetime.date(2024, 1, 31),
            parts=[self.timeline],
        )
        self.pack = AnniversaryEventProduct.objects.create(
            anniversary_event=self.event, product_type='carat_pack',
            name='7500 Carat Pack', usd_cost=70, paid_carat_amount=7500,
            max_quantity=3,
        )
        self.uma_selector = AnniversaryEventProduct.objects.create(
            anniversary_event=self.event, product_type='uma_selector',
            name='$21 Uma Selector', usd_cost=21, paid_carat_amount=1500,
        )
        # An uma old enough for the cutoff, and one too new for it.
        self.eligible_uma = self._uma_first_seen('Eligible', datetime.datetime(2023, 6, 1))
        self.late_uma = self._uma_first_seen('Too New', datetime.datetime(2024, 6, 1))

    def _uma_first_seen(self, name, when):
        timeline = make_timeline(
            name=f'{name} debut', jp_start_date=timezone.make_aware(when),
        )
        uma = Uma.objects.create(name=name)
        UmasOnUmaBanner.objects.create(
            uma=uma, banner_uma=make_uma_banner(timeline, name=f'{name} banner')
        )
        return uma

    def _patch(self, purchases):
        return self.client.patch(
            '/calculator-data',
            {'user_planned_purchase_data': purchases},
            format='json',
        )

    def test_creates_a_pack_purchase(self):
        res = self._patch([{'product': self.pack.id, 'quantity': 2}])
        self.assertEqual(res.status_code, 200)

        purchase = UserPlannedPurchase.objects.get(user=self.user)
        self.assertEqual(purchase.product_id, self.pack.id)
        self.assertEqual(purchase.quantity, 2)

    def test_updates_an_existing_purchase_by_id(self):
        self._patch([{'product': self.pack.id, 'quantity': 1}])
        existing = UserPlannedPurchase.objects.get(user=self.user)

        res = self._patch([{'id': existing.id, 'product': self.pack.id, 'quantity': 3}])
        self.assertEqual(res.status_code, 200)

        existing.refresh_from_db()
        self.assertEqual(existing.quantity, 3)
        self.assertEqual(UserPlannedPurchase.objects.filter(user=self.user).count(), 1)

    def test_empty_list_clears_the_plan(self):
        self._patch([{'product': self.pack.id, 'quantity': 1}])
        res = self._patch([])

        self.assertEqual(res.status_code, 200)
        self.assertEqual(UserPlannedPurchase.objects.filter(user=self.user).count(), 0)

    def test_absent_key_leaves_the_plan_alone(self):
        self._patch([{'product': self.pack.id, 'quantity': 1}])
        res = self.client.patch(
            '/calculator-data', {'user_stats_data': {'current_carat': 500}}, format='json'
        )

        self.assertEqual(res.status_code, 200)
        self.assertEqual(UserPlannedPurchase.objects.filter(user=self.user).count(), 1)

    def test_cannot_update_another_users_purchase(self):
        other = make_user(username='someone-else')
        theirs = UserPlannedPurchase.objects.create(
            user=other, product=self.pack, quantity=1
        )
        res = self._patch([{'id': theirs.id, 'product': self.pack.id, 'quantity': 9}])

        self.assertEqual(res.status_code, 404)
        theirs.refresh_from_db()
        self.assertEqual(theirs.quantity, 1)

    def test_accepts_an_eligible_selector_target(self):
        res = self._patch([
            {'product': self.uma_selector.id, 'quantity': 1,
             'target_uma': self.eligible_uma.id}
        ])
        self.assertEqual(res.status_code, 200)

    def test_rejects_a_target_released_after_the_cutoff(self):
        res = self._patch([
            {'product': self.uma_selector.id, 'quantity': 1,
             'target_uma': self.late_uma.id}
        ])
        self.assertEqual(res.status_code, 400)
        self.assertEqual(UserPlannedPurchase.objects.filter(user=self.user).count(), 0)

    def test_a_save_reads_the_cached_eligibility_maps(self):
        # The two first-JP aggregates topped the database's total time in
        # October (pg_stat_statements), because every save rebuilt them. With
        # the catalogue context cached, as any signed-in load leaves it, a save
        # carrying a selector pick and step-up picks rebuilds nothing.
        user_context()
        with mock.patch('calculatorapi.views.user_planned_purchase.build_first_jp_date_maps') as purchase, \
                mock.patch('calculatorapi.views.calculator.build_first_jp_date_maps') as selection:
            res = self.client.patch('/calculator-data', {
                'user_planned_purchase_data': [
                    {'product': self.uma_selector.id, 'quantity': 1, 'target_uma': self.eligible_uma.id}
                ],
                'user_step_up_selection_data': [],
            }, format='json')
        self.assertEqual(res.status_code, 200)
        purchase.assert_not_called()
        selection.assert_not_called()

    def test_the_cached_maps_still_refuse_a_pick_too_new(self):
        user_context()
        res = self._patch([
            {'product': self.uma_selector.id, 'quantity': 1, 'target_uma': self.late_uma.id}
        ])
        self.assertEqual(res.status_code, 400)
        self.assertEqual(UserPlannedPurchase.objects.filter(user=self.user).count(), 0)

    def _save_target(self, uma):
        """Save a selector pick and hand back the stored row."""
        res = self._patch([
            {'product': self.uma_selector.id, 'quantity': 1, 'target_uma': uma.id}
        ])
        self.assertEqual(res.status_code, 200)
        return UserPlannedPurchase.objects.get(user=self.user)

    def _tighten_cutoff_past(self, uma_first_seen):
        """Move the campaign cutoff back so an already-saved pick is now too new."""
        self.event.jp_cutoff_date = uma_first_seen
        self.event.save(update_fields=['jp_cutoff_date'])

    def test_grandfathers_a_saved_target_when_the_cutoff_moves(self):
        # The production regression: a pick legal when it was made (the campaign
        # had a later cutoff, or none at all) must not start rejecting the whole
        # PATCH once an editor or a backfill tightens that cutoff.
        saved = self._save_target(self.eligible_uma)
        self._tighten_cutoff_past(datetime.date(2023, 1, 1))

        res = self._patch([
            {'id': saved.id, 'product': self.uma_selector.id, 'quantity': 1,
             'target_uma': self.eligible_uma.id}
        ])

        self.assertEqual(res.status_code, 200)
        saved.refresh_from_db()
        self.assertEqual(saved.target_uma_id, self.eligible_uma.id)

    def test_a_grandfathered_row_does_not_block_the_rest_of_the_plan(self):
        # The reason the regression was severe: one stale pick took stats and
        # banners down with it, because the whole PATCH shares one transaction.
        saved = self._save_target(self.eligible_uma)
        self._tighten_cutoff_past(datetime.date(2023, 1, 1))

        res = self.client.patch(
            '/calculator-data',
            {
                'user_stats_data': {'current_carat': 4321},
                'user_planned_purchase_data': [
                    {'id': saved.id, 'product': self.uma_selector.id,
                     'quantity': 1, 'target_uma': self.eligible_uma.id}
                ],
            },
            format='json',
        )

        self.assertEqual(res.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.current_carat, 4321)

    def test_rejects_a_time_limited_target(self):
        self.eligible_uma.is_time_limited = True
        self.eligible_uma.save(update_fields=['is_time_limited'])
        res = self._patch([
            {'product': self.uma_selector.id, 'quantity': 1,
             'target_uma': self.eligible_uma.id}
        ])
        self.assertEqual(res.status_code, 400)

    def test_rejects_a_non_three_star_target(self):
        self.eligible_uma.rarity = 2
        self.eligible_uma.save(update_fields=['rarity'])
        res = self._patch([
            {'product': self.uma_selector.id, 'quantity': 1,
             'target_uma': self.eligible_uma.id}
        ])
        self.assertEqual(res.status_code, 400)

    def test_the_intrinsic_gate_survives_an_unrestricted_selector(self):
        # A null cutoff makes the DATE unrestricted; the unit is still refused.
        # The old `if cutoff is None: return` early-out admitted this.
        self.event.jp_cutoff_date = None
        self.event.save()
        self.late_uma.is_time_limited = True
        self.late_uma.save(update_fields=['is_time_limited'])
        res = self._patch([
            {'product': self.uma_selector.id, 'quantity': 1,
             'target_uma': self.late_uma.id}
        ])
        self.assertEqual(res.status_code, 400)

    def test_grandfathers_a_saved_target_that_is_flagged_time_limited_later(self):
        # An editor flagging a unit must not lock its plan's owner out of saving.
        saved = self._save_target(self.eligible_uma)
        self.eligible_uma.is_time_limited = True
        self.eligible_uma.save(update_fields=['is_time_limited'])

        res = self._patch([
            {'id': saved.id, 'product': self.uma_selector.id, 'quantity': 1,
             'target_uma': self.eligible_uma.id}
        ])
        self.assertEqual(res.status_code, 200)

    def test_still_rejects_a_changed_target_under_a_tightened_cutoff(self):
        # Grandfathering covers the stored pairing only — editing the row is the
        # user acting now, and gets checked against the cutoff as it stands.
        saved = self._save_target(self.eligible_uma)
        self._tighten_cutoff_past(datetime.date(2023, 1, 1))

        res = self._patch([
            {'id': saved.id, 'product': self.uma_selector.id, 'quantity': 1,
             'target_uma': self.late_uma.id}
        ])

        self.assertEqual(res.status_code, 400)
        saved.refresh_from_db()
        self.assertEqual(saved.target_uma_id, self.eligible_uma.id)

    def test_grandfathering_does_not_survive_moving_to_another_campaign(self):
        # Same target, different campaign — a new pairing, so the destination
        # campaign's cutoff applies rather than the one it was saved under.
        saved = self._save_target(self.eligible_uma)
        stricter = make_anniversary_event(
            name='1st Anniversary',
            jp_cutoff_date=datetime.date(2022, 1, 31),
            parts=[make_timeline(
                name='1st Anniv',
                jp_start_date=timezone.make_aware(datetime.datetime(2022, 2, 14)),
            )],
        )
        other_selector = AnniversaryEventProduct.objects.create(
            anniversary_event=stricter, product_type='uma_selector',
            name='$21 Uma Selector', usd_cost=21, paid_carat_amount=1500,
        )

        res = self._patch([
            {'id': saved.id, 'product': other_selector.id, 'quantity': 1,
             'target_uma': self.eligible_uma.id}
        ])

        self.assertEqual(res.status_code, 400)

    def test_rejects_a_target_on_a_carat_pack(self):
        res = self._patch([
            {'product': self.pack.id, 'quantity': 1, 'target_uma': self.eligible_uma.id}
        ])
        self.assertEqual(res.status_code, 400)

    def test_rejects_a_support_target_on_an_uma_selector(self):
        card = SupportCard.objects.create(name='An SSR', game_id=30001)
        res = self._patch([
            {'product': self.uma_selector.id, 'quantity': 1, 'target_support': card.id}
        ])
        self.assertEqual(res.status_code, 400)

    def test_a_failed_row_rolls_back_the_whole_patch(self):
        # Stats are written before purchases; an invalid purchase must undo them.
        res = self.client.patch(
            '/calculator-data',
            {
                'user_stats_data': {'current_carat': 12345},
                'user_planned_purchase_data': [
                    {'product': self.uma_selector.id, 'target_uma': self.late_uma.id}
                ],
            },
            format='json',
        )
        self.assertEqual(res.status_code, 400)
        self.user.refresh_from_db()
        self.assertNotEqual(self.user.current_carat, 12345)

    def test_purchases_are_scoped_to_the_requesting_user(self):
        other = make_user(username='not-me')
        UserPlannedPurchase.objects.create(user=other, product=self.pack, quantity=5)
        self._patch([{'product': self.pack.id, 'quantity': 1}])

        res = self.client.get('/calculator-data')
        self.assertEqual(len(res.json()['user_planned_purchase_data']), 1)
        self.assertEqual(res.json()['user_planned_purchase_data'][0]['quantity'], 1)


class ReservedCopiesTests(CalculatorTestCase):
    """reserved_copies rides along on the existing planned-banner payload."""

    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.banner = make_uma_banner()

    def test_defaults_to_zero_and_round_trips(self):
        res = self.client.patch(
            '/calculator-data',
            {'user_planned_banner_data': [
                {'banner_uma': self.banner.id, 'number_of_pulls': 100}
            ]},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(UserPlannedBanner.objects.get(user=self.user).reserved_copies, 0)

        planned = UserPlannedBanner.objects.get(user=self.user)
        res = self.client.patch(
            '/calculator-data',
            {'user_planned_banner_data': [
                {'id': planned.id, 'banner_uma': self.banner.id,
                 'number_of_pulls': 100, 'reserved_copies': 2}
            ]},
            format='json',
        )
        self.assertEqual(res.status_code, 200)
        planned.refresh_from_db()
        self.assertEqual(planned.reserved_copies, 2)

        res = self.client.get('/calculator-data')
        self.assertEqual(res.json()['user_planned_banner_data'][0]['reserved_copies'], 2)


class PlannedBannerNoteTests(CalculatorTestCase):
    """A row's note rides along on the planned-banner payload, like reserved_copies."""

    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.banner = make_uma_banner()

    def _patch(self, row):
        return self.client.patch(
            '/calculator-data',
            {'user_planned_banner_data': [row]},
            format='json',
        )

    def test_defaults_to_blank_and_round_trips(self):
        res = self._patch({'banner_uma': self.banner.id, 'number_of_pulls': 100})
        self.assertEqual(res.status_code, 200)
        planned = UserPlannedBanner.objects.get(user=self.user)
        self.assertEqual(planned.note, '')

        res = self._patch({
            'id': planned.id, 'banner_uma': self.banner.id,
            'number_of_pulls': 100, 'note': '  skip if the selector covers her  ',
        })
        self.assertEqual(res.status_code, 200)
        planned.refresh_from_db()
        # trim_whitespace: stored without the padding.
        self.assertEqual(planned.note, 'skip if the selector covers her')

        res = self.client.get('/calculator-data')
        self.assertEqual(
            res.json()['user_planned_banner_data'][0]['note'],
            'skip if the selector covers her',
        )

    def test_a_body_without_note_keeps_the_stored_one(self):
        """A cached pre-notes bundle must not wipe notes when it saves."""
        planned = UserPlannedBanner.objects.create(
            user=self.user, plan=plans.get_active_plan(self.user),
            banner_uma=self.banner, number_of_pulls=100, note='keep me',
        )
        res = self._patch({
            'id': planned.id, 'banner_uma': self.banner.id, 'number_of_pulls': 120,
        })
        self.assertEqual(res.status_code, 200)
        planned.refresh_from_db()
        self.assertEqual(planned.number_of_pulls, 120)
        self.assertEqual(planned.note, 'keep me')

    def test_a_note_can_be_cleared(self):
        planned = UserPlannedBanner.objects.create(
            user=self.user, plan=plans.get_active_plan(self.user),
            banner_uma=self.banner, number_of_pulls=100, note='old',
        )
        res = self._patch({
            'id': planned.id, 'banner_uma': self.banner.id,
            'number_of_pulls': 100, 'note': '',
        })
        self.assertEqual(res.status_code, 200)
        planned.refresh_from_db()
        self.assertEqual(planned.note, '')

    def test_a_note_over_the_cap_is_a_400_and_saves_nothing(self):
        res = self._patch({
            'banner_uma': self.banner.id, 'number_of_pulls': 100,
            'note': 'x' * (NOTE_MAX_LENGTH + 1),
        })
        self.assertEqual(res.status_code, 400)
        self.assertFalse(UserPlannedBanner.objects.filter(user=self.user).exists())

        res = self._patch({
            'banner_uma': self.banner.id, 'number_of_pulls': 100,
            'note': 'x' * NOTE_MAX_LENGTH,
        })
        self.assertEqual(res.status_code, 200)


class PlannedBannerOddsCardTests(CalculatorTestCase):
    """The two odds-card ids ride along on the planned-banner payload, like the note."""

    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.banner = make_uma_banner()

    def _patch(self, row):
        return self.client.patch(
            '/calculator-data',
            {'user_planned_banner_data': [row]},
            format='json',
        )

    def test_default_to_null_and_round_trip(self):
        res = self._patch({'banner_uma': self.banner.id, 'number_of_pulls': 400})
        self.assertEqual(res.status_code, 200)
        planned = UserPlannedBanner.objects.get(user=self.user)
        self.assertIsNone(planned.primary_card)
        self.assertIsNone(planned.second_card)

        res = self._patch({
            'id': planned.id, 'banner_uma': self.banner.id, 'number_of_pulls': 400,
            'primary_card': 7, 'second_card': 9,
        })
        self.assertEqual(res.status_code, 200)

        row = self.client.get('/calculator-data').json()['user_planned_banner_data'][0]
        self.assertEqual((row['primary_card'], row['second_card']), (7, 9))

    def test_a_body_without_them_keeps_the_stored_ones(self):
        """A cached bundle from before two-card odds must not switch them off."""
        planned = UserPlannedBanner.objects.create(
            user=self.user, plan=plans.get_active_plan(self.user),
            banner_uma=self.banner, number_of_pulls=100, primary_card=7, second_card=9,
        )
        res = self._patch({
            'id': planned.id, 'banner_uma': self.banner.id, 'number_of_pulls': 120,
        })
        self.assertEqual(res.status_code, 200)
        planned.refresh_from_db()
        self.assertEqual((planned.primary_card, planned.second_card), (7, 9))

    def test_turning_the_second_card_off_is_a_null(self):
        planned = UserPlannedBanner.objects.create(
            user=self.user, plan=plans.get_active_plan(self.user),
            banner_uma=self.banner, number_of_pulls=100, second_card=9,
        )
        res = self._patch({
            'id': planned.id, 'banner_uma': self.banner.id,
            'number_of_pulls': 100, 'second_card': None,
        })
        self.assertEqual(res.status_code, 200)
        planned.refresh_from_db()
        self.assertIsNone(planned.second_card)

    def test_an_id_not_on_the_banner_is_accepted(self):
        """No membership check: an editor removing a card must not 400 old plans.

        The client ignores an id the banner no longer features (see the model),
        so the server storing one is harmless and rejecting it is not.
        """
        res = self._patch({
            'banner_uma': self.banner.id, 'number_of_pulls': 100, 'primary_card': 999999,
        })
        self.assertEqual(res.status_code, 200)

    def test_primary_target_defaults_to_null_and_round_trips(self):
        res = self._patch({'banner_uma': self.banner.id, 'number_of_pulls': 400})
        self.assertEqual(res.status_code, 200)
        planned = UserPlannedBanner.objects.get(user=self.user)
        self.assertIsNone(planned.primary_target)

        res = self._patch({
            'id': planned.id, 'banner_uma': self.banner.id, 'number_of_pulls': 400,
            'primary_target': 5,
        })
        self.assertEqual(res.status_code, 200)
        row = self.client.get('/calculator-data').json()['user_planned_banner_data'][0]
        self.assertEqual(row['primary_target'], 5)

    def test_primary_target_null_restores_the_default(self):
        planned = UserPlannedBanner.objects.create(
            user=self.user, plan=plans.get_active_plan(self.user),
            banner_uma=self.banner, number_of_pulls=100, primary_target=5,
        )
        res = self._patch({
            'id': planned.id, 'banner_uma': self.banner.id,
            'number_of_pulls': 100, 'primary_target': None,
        })
        self.assertEqual(res.status_code, 200)
        planned.refresh_from_db()
        self.assertIsNone(planned.primary_target)

    def test_primary_target_outside_one_to_five_is_a_400(self):
        """A range check, unlike the card ids: no content edit can invalidate it."""
        for bad in (0, 6):
            res = self._patch({
                'banner_uma': self.banner.id, 'number_of_pulls': 100, 'primary_target': bad,
            })
            self.assertEqual(res.status_code, 400, bad)
        self.assertFalse(UserPlannedBanner.objects.filter(user=self.user).exists())


class PlannedBannerRowOptionsTests(CalculatorTestCase):
    """The row options panel's four fields ride the planned-banner payload."""

    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.banner = make_uma_banner()

    def _patch(self, row):
        return self.client.patch(
            '/calculator-data',
            {'user_planned_banner_data': [row]},
            format='json',
        )

    def test_defaults_are_the_behaviour_from_before_the_options(self):
        res = self._patch({'banner_uma': self.banner.id, 'number_of_pulls': 50})
        self.assertEqual(res.status_code, 200)
        row = self.client.get('/calculator-data').json()['user_planned_banner_data'][0]
        self.assertIsNone(row['tickets_to_use'])
        self.assertIsNone(row['paid_carat_use'])
        self.assertEqual(row['pulls_already_made'], 0)
        self.assertIsNone(row['free_pulls_left'])
        self.assertIsNone(row['daily_pulls_to_use'])
        self.assertIsNone(row['count_to'])
        self.assertFalse(row['excluded_from_projection'])

    def test_round_trip(self):
        res = self._patch({
            'banner_uma': self.banner.id, 'number_of_pulls': 50,
            'tickets_to_use': 0, 'paid_carat_use': 'none',
            'pulls_already_made': 140, 'excluded_from_projection': True,
            'free_pulls_left': 0, 'daily_pulls_to_use': 0, 'count_to': 'free_pulls',
        })
        self.assertEqual(res.status_code, 200)
        planned = UserPlannedBanner.objects.get(user=self.user)
        # 0 is a real answer ("no tickets here"), distinct from NULL (automatic).
        self.assertEqual(planned.tickets_to_use, 0)
        self.assertEqual(planned.paid_carat_use, 'none')
        self.assertEqual(planned.pulls_already_made, 140)
        self.assertTrue(planned.excluded_from_projection)
        # The same for these two: 0 is none, NULL is the banner's full number.
        self.assertEqual((planned.free_pulls_left, planned.daily_pulls_to_use), (0, 0))
        self.assertEqual(planned.count_to, 'free_pulls')

        res = self._patch({
            'id': planned.id, 'banner_uma': self.banner.id,
            'free_pulls_left': None, 'daily_pulls_to_use': None,
        })
        self.assertEqual(res.status_code, 200)
        planned.refresh_from_db()
        self.assertEqual((planned.free_pulls_left, planned.daily_pulls_to_use), (None, None))

    def test_count_to_alone_is_a_change_and_null_clears_it(self):
        """The skip for unchanged rows must see this field too."""
        self._patch({'banner_uma': self.banner.id, 'number_of_pulls': 50})
        planned = UserPlannedBanner.objects.get(user=self.user)
        for value in ('start', 'free_pulls', None):
            with self.subTest(value=value):
                res = self._patch({
                    'id': planned.id, 'banner_uma': self.banner.id,
                    'number_of_pulls': 50, 'count_to': value,
                })
                self.assertEqual(res.status_code, 200)
                planned.refresh_from_db()
                self.assertEqual(planned.count_to, value)

    def test_a_body_without_them_keeps_what_is_stored(self):
        """A cached bundle from before the options must not wipe them."""
        planned = UserPlannedBanner.objects.create(
            user=self.user, plan=plans.get_active_plan(self.user),
            banner_uma=self.banner, number_of_pulls=50,
            tickets_to_use=4, paid_carat_use='all', pulls_already_made=10,
            excluded_from_projection=True, free_pulls_left=50, daily_pulls_to_use=18,
            count_to='start',
        )
        res = self._patch({
            'id': planned.id, 'banner_uma': self.banner.id, 'number_of_pulls': 60,
        })
        self.assertEqual(res.status_code, 200)
        planned.refresh_from_db()
        self.assertEqual(planned.number_of_pulls, 60)
        self.assertEqual(
            (planned.tickets_to_use, planned.paid_carat_use,
             planned.pulls_already_made, planned.excluded_from_projection,
             planned.free_pulls_left, planned.daily_pulls_to_use, planned.count_to),
            (4, 'all', 10, True, 50, 18, 'start'),
        )

    def test_out_of_range_values_are_a_400(self):
        bad_rows = [
            {'tickets_to_use': -1},
            {'tickets_to_use': 10000},
            {'pulls_already_made': -5},
            {'free_pulls_left': -1},
            {'free_pulls_left': 10000},
            {'daily_pulls_to_use': -1},
            {'daily_pulls_to_use': 10000},
            {'paid_carat_use': 'some'},
            {'count_to': 'end'},
        ]
        for extra in bad_rows:
            with self.subTest(extra=extra):
                res = self._patch(
                    {'banner_uma': self.banner.id, 'number_of_pulls': 50, **extra})
                self.assertEqual(res.status_code, 400)
        self.assertFalse(UserPlannedBanner.objects.filter(user=self.user).exists())


class UnchangedRowsTests(CalculatorTestCase):
    """Rows that arrive exactly as stored are skipped, not re-saved.

    Auto-save sends the whole plan after every edit, so most rows of a typical
    save are unchanged. Validating and rewriting each cost four queries per
    row; see replace_user_rows and _row_is_unchanged in views/user_rows.py.
    """

    def setUp(self):
        self.user = make_user()
        self.client, _ = auth_client(self.user)
        self.plan = plans.get_active_plan(self.user)
        self.banner = make_uma_banner()

    def _add_rows(self, count, plan=None):
        return [
            UserPlannedBanner.objects.create(
                user=self.user, plan=plan or self.plan,
                banner_uma=self.banner, number_of_pulls=10 + i,
            )
            for i in range(count)
        ]

    @staticmethod
    def _as_sent(row, **changes):
        """A row the way the client's toBannerPayload sends it: the GET's
        fields (read-only ones included), with ids for the three targets."""
        return {
            'id': row.id, 'user': row.user_id, 'plan': row.plan_id,
            'banner_uma': row.banner_uma_id, 'banner_support': None,
            'banner_step_up': None, 'number_of_pulls': row.number_of_pulls,
            'reserved_copies': row.reserved_copies, 'note': row.note,
            'primary_card': row.primary_card, 'second_card': row.second_card,
            'primary_target': row.primary_target,
            'tickets_to_use': row.tickets_to_use,
            'paid_carat_use': row.paid_carat_use,
            'pulls_already_made': row.pulls_already_made,
            'free_pulls_left': row.free_pulls_left,
            'daily_pulls_to_use': row.daily_pulls_to_use,
            'count_to': row.count_to,
            'excluded_from_projection': row.excluded_from_projection,
            **changes,
        }

    def _save(self, body_rows, plan=None):
        """PATCH the rows; return (response, query count, row UPDATEs)."""
        table = UserPlannedBanner._meta.db_table
        with CaptureQueriesContext(connection) as queries:
            res = self.client.patch(
                '/calculator-data',
                {'plan_id': (plan or self.plan).id,
                 'user_planned_banner_data': body_rows},
                format='json',
            )
        row_updates = [
            q['sql'] for q in queries
            if q['sql'].startswith('UPDATE') and table in q['sql']
        ]
        return res, len(queries), row_updates

    def test_an_unchanged_plan_writes_no_row(self):
        rows = self._add_rows(5)
        res, _, row_updates = self._save([self._as_sent(row) for row in rows])
        self.assertEqual(res.status_code, 200)
        self.assertEqual(row_updates, [])
        self.assertEqual(UserPlannedBanner.objects.filter(plan=self.plan).count(), 5)

    def test_the_query_count_does_not_grow_with_the_plan(self):
        """The regression this guards: a query per row, per save."""
        rows = self._add_rows(3)
        self._save([self._as_sent(row) for row in rows])  # warm the per-request lookups
        _, small, _ = self._save([self._as_sent(row) for row in rows])
        rows += self._add_rows(12)
        _, large, _ = self._save([self._as_sent(row) for row in rows])
        self.assertEqual(small, large)

    def test_only_the_edited_row_is_written(self):
        rows = self._add_rows(5)
        body = [self._as_sent(row) for row in rows]
        body[2] = self._as_sent(rows[2], number_of_pulls=99)
        res, _, row_updates = self._save(body)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(row_updates), 1)
        rows[2].refresh_from_db()
        self.assertEqual(rows[2].number_of_pulls, 99)

    def test_a_changed_target_is_written(self):
        """A relation is compared by id, so moving a row to another banner
        still takes the save path."""
        row = self._add_rows(1)[0]
        other = make_uma_banner(name='Another Uma Banner')
        res, _, row_updates = self._save([self._as_sent(row, banner_uma=other.id)])
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(row_updates), 1)
        row.refresh_from_db()
        self.assertEqual(row.banner_uma_id, other.id)

    def test_a_malformed_value_on_an_untouched_row_is_still_a_400(self):
        """Values are parsed the way the serializer parses them, so one it
        would refuse can't slip through as "unchanged"."""
        row = self._add_rows(1)[0]
        for changes in (
            {'number_of_pulls': 10.5},       # an int field refuses a fraction
            {'banner_uma': True},            # DRF refuses a boolean pk
            {'tickets_to_use': -1},          # the field's min_value
            {'paid_carat_use': 'some'},      # not a choice
        ):
            with self.subTest(changes=changes):
                res, _, _ = self._save([self._as_sent(row, **changes)])
                self.assertEqual(res.status_code, 400)

    def test_a_row_the_body_leaves_out_is_still_deleted(self):
        keep, drop = self._add_rows(2)
        res, _, _ = self._save([self._as_sent(keep)])
        self.assertEqual(res.status_code, 200)
        self.assertTrue(UserPlannedBanner.objects.filter(id=keep.id).exists())
        self.assertFalse(UserPlannedBanner.objects.filter(id=drop.id).exists())

    def test_an_unchanged_row_from_another_plan_is_not_found(self):
        """The one-query read keeps the scope: a row of plan B named in plan
        A's body is a 404, and the rollback keeps plan A's rows."""
        mine = self._add_rows(1)[0]
        other_plan = plans.create_plan(self.user, 'Plan B')
        theirs = self._add_rows(1, plan=other_plan)[0]
        res, _, _ = self._save([self._as_sent(mine), self._as_sent(theirs)])
        self.assertEqual(res.status_code, 404)
        self.assertTrue(UserPlannedBanner.objects.filter(id=mine.id).exists())
        self.assertTrue(UserPlannedBanner.objects.filter(id=theirs.id).exists())

    def test_an_id_sent_as_a_string_still_finds_its_row(self):
        row = self._add_rows(1)[0]
        res, _, _ = self._save([self._as_sent(row, id=str(row.id))])
        self.assertEqual(res.status_code, 200)
        self.assertTrue(UserPlannedBanner.objects.filter(id=row.id).exists())

    def test_an_unchanged_purchase_is_not_rewritten(self):
        event = make_anniversary_event(name='Anniv', parts=[make_timeline()])
        pack = AnniversaryEventProduct.objects.create(
            anniversary_event=event, product_type='carat_pack',
            name='Pack', usd_cost=70, paid_carat_amount=7500, max_quantity=3,
        )
        purchase = UserPlannedPurchase.objects.create(
            user=self.user, product=pack, quantity=2,
        )
        table = UserPlannedPurchase._meta.db_table
        with CaptureQueriesContext(connection) as queries:
            res = self.client.patch(
                '/calculator-data',
                {'plan_id': self.plan.id, 'user_planned_purchase_data': [{
                    'id': purchase.id, 'product': pack.id, 'quantity': 2,
                    'target_uma': None, 'target_support': None,
                }]},
                format='json',
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            [q['sql'] for q in queries if q['sql'].startswith('UPDATE') and table in q['sql']],
            [],
        )
