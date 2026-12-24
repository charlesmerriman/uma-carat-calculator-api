"""GET /calculator-data for a signed-in user: the stitched gzip response."""

import datetime
import gzip
import json
import zlib
from unittest import mock

from django.db.models import Prefetch
from django.utils import timezone
from rest_framework.renderers import JSONRenderer
from rest_framework.test import APIClient

from calculatorapi import plans, public_payload_cache
from calculatorapi.models import (
    BannerStepUp,
    BannerSupport,
    BannerUma,
    IncomeProfile,
    SupportCard,
    SupportsOnSupportBanner,
    Uma,
    UmasOnUmaBanner,
    UserPlannedBanner,
)
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.factories import (
    auth_client,
    make_step_up_banner,
    make_support_banner,
    make_timeline,
    make_uma_banner,
    make_user,
)
from calculatorapi.tests.test_calculator_get import _EXPECTED_GET_KEYS
from calculatorapi.views import calculator as calculator_view
from calculatorapi.views.banner_step_up import BannerStepUpSerializer
from calculatorapi.views.banner_support import BannerSupportSerializer
from calculatorapi.views.banner_uma import BannerUmaSerializer
from calculatorapi.views.calculator import (
    SUPPORT_LINKS,
    USER_PAYLOAD_KEYS,
    _build_user_payload,
    build_user_context,
    serialize_planned_banners,
)
from calculatorapi.views.support_card import SupportCardSerializer
from calculatorapi.views.uma import UmaSerializer


class SignedInStitchTests(CalculatorTestCase):
    """A signed-in response is the cached head with the user's keys stitched on.

    -> public_payload_cache.signed_in_gzip, "STITCHING" in that module
    """

    def setUp(self):
        self.user = make_user()
        self.client, self.token = auth_client(self.user)
        self.timeline = make_timeline(name='Stitched Banner')
        self.uma_banner = make_uma_banner(timeline=self.timeline)
        UserPlannedBanner.objects.create(
            user=self.user, banner_uma=self.uma_banner, number_of_pulls=7)

    @staticmethod
    def _strict_gunzip(data):
        """Decode exactly ONE gzip member, and fail on anything after it.

        gzip.decompress() quietly reads several concatenated members, which
        some browsers do not; a stitched response must be one member.
        """
        decoder = zlib.decompressobj(wbits=31)  # 31 = gzip framing
        text = decoder.decompress(data) + decoder.flush()
        assert decoder.eof, 'the gzip member never ended'
        assert decoder.unused_data == b'', 'bytes after the first gzip member'
        return text

    @staticmethod
    def _keys_once(pairs):
        keys = [key for key, _ in pairs]
        assert len(keys) == len(set(keys)), f'a key sent twice: {keys}'
        return dict(pairs)

    def _old_merge(self):
        """What the signed-in response was before stitching: the guest
        payload with the user's keys merged over it, as JSON."""
        guest = json.loads(gzip.decompress(public_payload_cache.read()))
        emap, anniversary_emap, card_context = build_user_context()
        user = json.loads(JSONRenderer().render(_build_user_payload(
            self.user, emap=emap, anniversary_emap=anniversary_emap,
            card_context=card_context)))
        return {**guest, **user}

    def _assert_stitched_matches_the_old_merge(self, res):
        self.assertEqual(res['Content-Encoding'], 'gzip')
        body = json.loads(self._strict_gunzip(res.content), object_pairs_hook=self._keys_once)
        self.assertEqual(body, self._old_merge())
        self.assertEqual(set(body), _EXPECTED_GET_KEYS)
        self.assertEqual(body['user_planned_banner_data'][0]['number_of_pulls'], 7)

    def test_a_cache_hit_stitches_to_exactly_the_old_merge(self):
        APIClient().get('/calculator-data')  # a guest warms the cache
        self._assert_stitched_matches_the_old_merge(
            self.client.get('/calculator-data', HTTP_ACCEPT_ENCODING='gzip'))

    def test_the_request_that_rebuilt_stitches_too(self):
        # The miss path answers from what store() returned.
        self.assertIsNone(public_payload_cache.read())
        self._assert_stitched_matches_the_old_merge(
            self.client.get('/calculator-data', HTTP_ACCEPT_ENCODING='gzip'))

    def test_user_payload_keys_names_every_key_the_user_half_returns(self):
        emap, anniversary_emap, card_context = build_user_context()
        user_half = _build_user_payload(
            self.user, emap=emap, anniversary_emap=anniversary_emap,
            card_context=card_context)
        self.assertEqual(set(user_half), USER_PAYLOAD_KEYS)
        # And the head leaves exactly those to the user half.
        self.assertTrue(USER_PAYLOAD_KEYS <= _EXPECTED_GET_KEYS)

    def test_a_client_not_asking_for_gzip_gets_the_stitched_json_plain(self):
        res = self.client.get('/calculator-data')
        self.assertFalse(res.has_header('Content-Encoding'))
        self.assertEqual(res.json()['user_planned_banner_data'][0]['number_of_pulls'], 7)


class UserContextCacheTests(CalculatorTestCase):
    """The signed-in date lookups are built once and dropped with the payload.

    -> views/calculator.py user_context, public_payload_cache.USER_CONTEXT_KEY
    """

    def setUp(self):
        self.user = make_user()
        self.client, self.token = auth_client(self.user)
        now = timezone.now()
        self.early = make_timeline(
            name='Early', global_start_date=now,
            global_end_date=now + datetime.timedelta(days=5))
        self.late = make_timeline(
            name='Late', global_start_date=now + datetime.timedelta(days=10),
            global_end_date=now + datetime.timedelta(days=15))
        # number_of_pulls tells the two rows apart in the response.
        UserPlannedBanner.objects.create(
            user=self.user, banner_uma=make_uma_banner(timeline=self.early), number_of_pulls=1)
        UserPlannedBanner.objects.create(
            user=self.user, banner_uma=make_uma_banner(timeline=self.late), number_of_pulls=2)

    def _row_order(self):
        rows = self.client.get('/calculator-data').json()['user_planned_banner_data']
        return [row['number_of_pulls'] for row in rows]

    def _builds_during(self, fn):
        with mock.patch.object(
                calculator_view, 'build_user_context',
                wraps=calculator_view.build_user_context) as build:
            fn()
        return build.call_count

    def test_a_warm_signed_in_load_does_not_rebuild_the_lookups(self):
        self.assertEqual(self._builds_during(self._row_order), 1)
        self.assertIsNotNone(public_payload_cache.read_user_context())
        self.assertEqual(self._builds_during(self._row_order), 0)

    def test_a_plan_switch_reads_the_same_cache(self):
        self._row_order()
        plan_id = self.client.get('/calculator-data').json()['active_plan_id']
        self.assertEqual(
            self._builds_during(lambda: self.client.get(f'/plans/{plan_id}')), 0)

    def test_a_catalogue_save_drops_the_lookups_with_the_payload(self):
        self._row_order()
        self.early.save()
        self.assertIsNone(public_payload_cache.read_user_context())
        self.assertIsNone(public_payload_cache.read())

    def test_a_users_own_save_keeps_them(self):
        self._row_order()
        UserPlannedBanner.objects.filter(user=self.user).first().save()
        self.assertIsNotNone(public_payload_cache.read_user_context())

    def test_a_moved_banner_reorders_the_next_signed_in_load(self):
        # The point of dropping them together: a stale emap would keep
        # sorting the rows by the old dates.
        self.assertEqual(self._row_order(), [1, 2])
        now = timezone.now()
        self.early.global_start_date = now + datetime.timedelta(days=20)
        self.early.global_end_date = now + datetime.timedelta(days=25)
        self.early.save()
        self.assertEqual(self._row_order(), [2, 1])


class SharedNestedSerializerTests(CalculatorTestCase):
    """A planned row's banner is drawn by ONE serializer per kind, shared by
    every row of the response, and it must draw exactly what a serializer made
    for that banner alone draws. Likewise the cards inside a support banner
    and the umas inside a Timeline banner.

    Sharing is the whole saving (a ModelSerializer rebuilds its fields each
    time one is constructed; see UserPlannedBannerSerializer._nested_serializers),
    so the guard is two rows of every kind with DIFFERENT banners and cards:
    anything a shared serializer remembered from the first would show up in
    the second.

    -> views/user_planned_banner.py, views/banner_timeline.py RateUpCardsMixin
    """

    def setUp(self):
        self.user = make_user()
        self.client, self.token = auth_client(self.user)
        self.plan = plans.get_active_plan(self.user)
        self.context = None
        for index in range(2):
            self._add_rows(index)

    def _add_rows(self, index):
        """One row of each kind, on banners (and cards) of its own."""
        timeline = make_timeline(name=f'Window {index}')
        uma_banner = make_uma_banner(timeline=timeline, name=f'Uma Banner {index}')
        for star in (3, 2):
            UmasOnUmaBanner.objects.create(
                banner_uma=uma_banner,
                uma=Uma.objects.create(name=f'Uma {index}-{star}', rarity=star),
                recommendation=f'pull {index}-{star}',
            )
        support_banner = make_support_banner(timeline=timeline, name=f'Support Banner {index}')
        # An SSR, an SR and an R: the SR and R are what `other_rate_ups` holds.
        for rarity in (3, 2, 1):
            SupportsOnSupportBanner.objects.create(
                banner_support=support_banner,
                support_card=SupportCard.objects.create(
                    name=f'Card {index}-{rarity}', rarity=rarity),
                recommendation=f'card {index}-{rarity}',
            )
        step_up = make_step_up_banner(name=f'Step-Up {index}', order=index)
        for target in (
            {'banner_uma': uma_banner},
            {'banner_support': support_banner},
            {'banner_step_up': step_up},
        ):
            UserPlannedBanner.objects.create(
                user=self.user, plan=self.plan, number_of_pulls=10 + index, **target)

    def _context(self):
        emap, _, card_context = build_user_context()
        return emap, card_context, {'effective_dates': emap, **card_context}

    @staticmethod
    def _json(data):
        # Compared as rendered JSON: that is what reaches the client, and it
        # makes key ORDER part of the comparison, which assertEqual on two
        # dicts would not.
        return JSONRenderer().render(data)

    def test_each_rows_banner_matches_a_serializer_made_for_it_alone(self):
        emap, card_context, context = self._context()

        rows = serialize_planned_banners(self.plan, emap=emap, card_context=card_context)

        self.assertEqual(len(rows), 6)
        seen = set()
        for row in rows:
            if row['banner_uma']:
                seen.add('uma')
                banner = BannerUma.objects.prefetch_related(
                    'umas', 'umasonumabanner_set').get(pk=row['banner_uma']['id'])
                alone = BannerUmaSerializer(banner, context=context).data
                self.assertEqual(len(row['banner_uma']['umas']), 2)
                self.assertEqual(self._json(row['banner_uma']), self._json(alone))
            elif row['banner_support']:
                seen.add('support')
                banner = BannerSupport.objects.prefetch_related(
                    Prefetch('supportsonsupportbanner_set', queryset=SUPPORT_LINKS),
                ).get(pk=row['banner_support']['id'])
                alone = BannerSupportSerializer(banner, context=context).data
                self.assertEqual(len(row['banner_support']['support_cards']), 1)
                self.assertEqual(len(row['banner_support']['other_rate_ups']), 2)
                self.assertEqual(self._json(row['banner_support']), self._json(alone))
            else:
                seen.add('step_up')
                banner = BannerStepUp.objects.get(pk=row['banner_step_up']['id'])
                alone = BannerStepUpSerializer(banner, context=context).data
                self.assertEqual(self._json(row['banner_step_up']), self._json(alone))
        self.assertEqual(seen, {'uma', 'support', 'step_up'})

    def test_a_shared_card_is_drawn_as_a_serializer_of_its_own_draws_it(self):
        # The Timeline's cards carry `recommendation`, added to the dict the
        # shared serializer returned: it must land on that banner's copy only.
        _, _, context = self._context()

        body = self.client.get('/calculator-data').json()

        checked = 0
        for timeline in body['banner_timeline_data']:
            for banner in timeline['banner_supports']:
                links = {
                    link.support_card_id: link
                    for link in SupportsOnSupportBanner.objects.filter(
                        banner_support_id=banner['id']).select_related('support_card')
                }
                for card in banner['support_cards'] + banner['other_rate_ups']:
                    link = links[card['id']]
                    alone = dict(SupportCardSerializer(link.support_card, context=context).data)
                    alone['recommendation'] = link.recommendation
                    if 'display' in card:
                        alone['display'] = card['display']
                    self.assertEqual(card, json.loads(self._json(alone)))
                    checked += 1
            for banner in timeline['banner_umas']:
                links = {
                    link.uma_id: link
                    for link in UmasOnUmaBanner.objects.filter(
                        banner_uma_id=banner['id']).select_related('uma')
                }
                for uma in banner['umas']:
                    link = links[uma['id']]
                    alone = dict(UmaSerializer(link.uma, context=context).data)
                    alone['recommendation'] = link.recommendation
                    self.assertEqual(uma, json.loads(self._json(alone)))
                    checked += 1
        # Two windows, each with three cards and two umas.
        self.assertEqual(checked, 10)

    def test_a_signed_in_load_costs_eleven_queries_however_many_rows(self):
        # On production a query is a ~4 ms round trip whatever it reads, so
        # the COUNT is a cost of its own, and a per-row query is the classic
        # way for it to grow. The eleven: the token (with its user); the plans
        # (with their income profiles) and their gallery posts; the
        # transitional planless-row UPDATE; the rows (with their banners), the
        # umas, the uma links and the support links (with their cards); the
        # purchases; the campaign notes; the step-up picks.
        APIClient().get('/calculator-data')    # the catalogue is cached
        self.client.get('/calculator-data')    # and so is user_context()

        with self.assertNumQueries(11):
            self.client.get('/calculator-data')

        for index in range(2, 5):
            self._add_rows(index)
        # Adding banners dropped the catalogue; warm both caches again.
        self.client.get('/calculator-data')
        with self.assertNumQueries(11):
            res = self.client.get('/calculator-data')
        self.assertEqual(len(res.json()['user_planned_banner_data']), 15)

    def test_a_plan_with_its_own_stats_costs_no_extra_query(self):
        # The profile rides on the plans query (plans.plans_with_active), and
        # the stats served are the profile's, not the account's.
        profile = IncomeProfile.objects.create(user=self.user, current_carat=4321)
        self.plan.income_profile = profile
        self.plan.save(update_fields=['income_profile'])
        self.client.get('/calculator-data')

        with self.assertNumQueries(11):
            res = self.client.get('/calculator-data')

        self.assertEqual(res.json()['user_stats_data']['current_carat'], 4321)

    def test_the_account_stats_are_the_signed_in_users_own(self):
        # The plan's owner is handed the request's user instead of being
        # fetched again (_build_user_payload); the stats must still be theirs.
        self.user.current_carat = 1234
        self.user.save(update_fields=['current_carat'])
        other = make_user(username='other')
        other.current_carat = 99
        other.save(update_fields=['current_carat'])

        body = self.client.get('/calculator-data').json()

        self.assertEqual(body['user_stats_data']['current_carat'], 1234)
        self.assertEqual(body['active_plan_id'], self.plan.id)
