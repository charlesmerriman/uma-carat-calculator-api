"""The Django admin: pages render, content editors stay out of user data, and the image picker."""

import shutil
import tempfile
from io import StringIO
from unittest.mock import patch

from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Group, Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import NoReverseMatch, reverse

from calculatorapi import image_library
from calculatorapi.image_library import (
    image_prefixes,
    invalidate,
    is_valid_key,
    list_images,
    listing_is_cached,
    normalize_prefix,
)
from calculatorapi.management.commands.create_content_editor_group import CONTENT_MODELS
from calculatorapi.models import (
    CustomUser, Skill, Uma, UmaSkill, SocialAccount, Plan, UserPlannedBanner,
)
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import make_uma_banner, make_user


# Smallest valid PNG (1x1, transparent). ImageField runs Pillow over uploads,
# so the upload-vs-library test needs real image bytes, not arbitrary content.
PNG_1PX = (
    b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01'
    b'\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01'
    b'\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82'
)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class AdminSmokeTests(CalculatorTestCase):
    """Changelist and add pages render for a superuser.

    Catches admin config mistakes (bad list_display refs, broken fieldsets,
    autocomplete targets without search_fields) that only surface on render.
    """

    CONTENT_URL_NAMES = [
        'admin:calculatorapi_bannertimeline',
        'admin:calculatorapi_banneruma',
        'admin:calculatorapi_bannersupport',
        'admin:calculatorapi_bannerstepup',
        'admin:calculatorapi_uma',
        'admin:calculatorapi_supportcard',
        'admin:calculatorapi_skill',
        'admin:calculatorapi_championsmeeting',
        'admin:calculatorapi_leagueofheroes',
        'admin:calculatorapi_pvpguide',
        'admin:calculatorapi_clubrank',
        'admin:calculatorapi_anniversaryevent',
        'admin:calculatorapi_scenario',
        'admin:calculatorapi_dailylegendracerelease',
    ]

    @classmethod
    def setUpTestData(cls):
        cls.superuser = CustomUser.objects.create_superuser(
            username='boss', password='x')

    def setUp(self):
        self.client.force_login(self.superuser)

    def test_changelists_render(self):
        for base in self.CONTENT_URL_NAMES:
            with self.subTest(url=f'{base}_changelist'):
                res = self.client.get(reverse(f'{base}_changelist'))
                self.assertEqual(res.status_code, 200)

    def test_add_forms_render(self):
        for base in self.CONTENT_URL_NAMES:
            with self.subTest(url=f'{base}_add'):
                res = self.client.get(reverse(f'{base}_add'))
                self.assertEqual(res.status_code, 200)

    def test_plan_pages_render(self):
        """The user-data pages the plan work added or touched. Not in
        CONTENT_URL_NAMES: they are account data, not content an editor adds."""
        user = make_user(username='planner')
        plan = Plan.objects.create(user=user, name='Main plan', is_active=True)
        UserPlannedBanner.objects.create(
            user=user, plan=plan, banner_uma=make_uma_banner(), number_of_pulls=10)
        for name in ('plan', 'userplannedbanner'):
            with self.subTest(model=name):
                res = self.client.get(reverse(f'admin:calculatorapi_{name}_changelist'))
                self.assertEqual(res.status_code, 200)

    def test_a_planned_banner_belongs_to_its_plans_owner(self):
        """The rows' page asks for the plan only, and finds and sorts by its owner."""
        user = make_user(username='planner')
        plan = Plan.objects.create(user=user, name='Main plan', is_active=True)
        banner = make_uma_banner()
        res = self.client.post(reverse('admin:calculatorapi_userplannedbanner_add'), {
            'plan': plan.pk, 'banner_uma': banner.pk, 'number_of_pulls': 10,
            'reserved_copies': 0, 'pulls_already_made': 0,
        })
        self.assertEqual(res.status_code, 302, res.content.decode()[:2000])
        self.assertEqual(plan.banners.get().user_id, user.pk)

        page = reverse('admin:calculatorapi_userplannedbanner_changelist')
        for query, found in (('planner', 1), ('somebody', 0)):
            with self.subTest(query=query):
                res = self.client.get(page, {'q': query, 'o': '1'})
                self.assertEqual(res.context['cl'].result_count, found)

    def test_planned_by_counts_people_not_rows(self):
        """One person with the same banner in two plans is one planner."""
        banner = make_uma_banner(name='Twice Planned')
        user = make_user(username='planner')
        for plan_name, active in (('Main plan', True), ('What if', False)):
            plan = Plan.objects.create(user=user, name=plan_name, is_active=active)
            UserPlannedBanner.objects.create(
                user=user, plan=plan, banner_uma=banner, number_of_pulls=10)

        res = self.client.get(reverse('admin:calculatorapi_banneruma_changelist'))

        self.assertContains(res, '1 user')
        self.assertNotContains(res, '2 users')

    def test_planned_by_reads_the_active_plan_only(self):
        """A banner held only in a spare what-if plan has no planner, the same
        rule as the analytics dashboard, so the two figures agree."""
        banner = make_uma_banner(name='Only In A What If')
        user = make_user(username='planner')
        Plan.objects.create(user=user, name='Main plan', is_active=True)
        spare = Plan.objects.create(user=user, name='What if', is_active=False)
        UserPlannedBanner.objects.create(
            user=user, plan=spare, banner_uma=banner, number_of_pulls=10)

        res = self.client.get(reverse('admin:calculatorapi_banneruma_changelist'))

        self.assertContains(res, '0 users')
        self.assertNotContains(res, '1 user')

    def test_index_shows_friendly_names(self):
        res = self.client.get(reverse('admin:index'))
        self.assertContains(res, 'Uma Musume Data')      # app section heading
        self.assertContains(res, 'Uma banners')          # was "Banner umas"
        self.assertContains(res, 'League of Heroes events')
        self.assertNotContains(res, 'League of heroess')  # the old plural bug

    def test_join_models_not_registered_top_level(self):
        # Edited via inlines only — their changelists should not exist.
        for name in ['umasonumabanner', 'supportsonsupportbanner', 'umaskill',
                     'supportcardskill', 'dailylegendraceuma',
                     # The PvP guide's children, all inlines on the guide page;
                     # a deck's cards are nested under the deck there.
                     'pvpstatconfig', 'pvpumarecommendation', 'pvpskillrecommendation',
                     'pvpstylenote', 'pvpdeck', 'pvpdeckslot',
                     'pvpteamcomp']:
            with self.subTest(model=name):
                with self.assertRaises(NoReverseMatch):
                    reverse(f'admin:calculatorapi_{name}_changelist')


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class ContentEditorPermissionTests(CalculatorTestCase):
    """The "Content editors" group can manage content but never user data."""

    @classmethod
    def setUpTestData(cls):
        call_command('create_content_editor_group', stdout=StringIO())
        cls.editor = CustomUser.objects.create_user(
            username='editor', password='x', is_staff=True)
        cls.editor.groups.add(Group.objects.get(name='Content editors'))

    def setUp(self):
        self.client.force_login(self.editor)

    def test_editor_can_open_banner_changelist(self):
        res = self.client.get(reverse('admin:calculatorapi_banneruma_changelist'))
        self.assertEqual(res.status_code, 200)

    def test_editor_can_open_rank_changelist(self):
        res = self.client.get(reverse('admin:calculatorapi_clubrank_changelist'))
        self.assertEqual(res.status_code, 200)

    def test_editor_cannot_open_user_changelist(self):
        res = self.client.get(reverse('admin:calculatorapi_customuser_changelist'))
        self.assertEqual(res.status_code, 403)

    def test_editor_cannot_open_planned_banner_changelist(self):
        res = self.client.get(
            reverse('admin:calculatorapi_userplannedbanner_changelist'))
        self.assertEqual(res.status_code, 403)

    def test_editor_index_hides_user_models(self):
        res = self.client.get(reverse('admin:index'))
        self.assertNotContains(
            res, reverse('admin:calculatorapi_customuser_changelist'))
        self.assertNotContains(res, 'User planned banners')


class ContentEditorGroupCommandTests(CalculatorTestCase):
    """create_content_editor_group is idempotent and scoped to content only."""

    def test_command_is_idempotent(self):
        call_command('create_content_editor_group', stdout=StringIO())
        call_command('create_content_editor_group', stdout=StringIO())
        self.assertEqual(Group.objects.filter(name='Content editors').count(), 1)
        group = Group.objects.get(name='Content editors')
        # Derived from CONTENT_MODELS rather than hardcoded: the point of this
        # test is idempotency (running twice doesn't double up), not the size of
        # the list, and a literal here has to be hand-bumped for every new
        # content model.
        expected = len(CONTENT_MODELS) * 4  # add / change / delete / view
        self.assertEqual(group.permissions.count(), expected)

    def test_command_grants_no_user_data_permissions(self):
        call_command('create_content_editor_group', stdout=StringIO())
        codenames = set(
            Group.objects.get(name='Content editors')
            .permissions.values_list('codename', flat=True)
        )
        for forbidden in ['change_customuser', 'delete_customuser',
                          'change_userplannedbanner', 'view_userplannedbanner',
                          'change_token']:
            self.assertNotIn(forbidden, codenames)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class SocialAccountAdminTests(CalculatorTestCase):
    """Linked accounts are visible but not editable, and the one identifying
    value we hold is never rendered."""

    def setUp(self):
        self.superuser = CustomUser.objects.create_superuser(
            username='root', password='x')
        self.client.force_login(self.superuser)
        self.link = SocialAccount.objects.create(
            user=make_user('user_abc123'), provider='google', subject_id='SECRET-SUB-999')

    def test_changelist_renders(self):
        res = self.client.get(reverse('admin:calculatorapi_socialaccount_changelist'))
        self.assertEqual(res.status_code, 200)

    def test_subject_id_is_not_exposed_in_changelist(self):
        res = self.client.get(reverse('admin:calculatorapi_socialaccount_changelist'))
        self.assertNotContains(res, 'SECRET-SUB-999')

    def test_subject_id_is_not_exposed_on_change_page(self):
        res = self.client.get(
            reverse('admin:calculatorapi_socialaccount_change', args=[self.link.pk]))
        self.assertNotContains(res, 'SECRET-SUB-999')

    def test_add_page_is_forbidden(self):
        res = self.client.get(reverse('admin:calculatorapi_socialaccount_add'))
        self.assertEqual(res.status_code, 403)

    def test_link_cannot_be_edited_via_post(self):
        other = make_user('user_victim')
        self.client.post(
            reverse('admin:calculatorapi_socialaccount_change', args=[self.link.pk]),
            {'user': other.pk, 'provider': 'discord', 'subject_id': 'HIJACK'})
        self.link.refresh_from_db()
        self.assertEqual(self.link.subject_id, 'SECRET-SUB-999')
        self.assertEqual(self.link.provider, 'google')

    def test_user_admin_no_longer_offers_email_or_name_fields(self):
        res = self.client.get(
            reverse('admin:calculatorapi_customuser_change', args=[self.superuser.pk]))
        self.assertEqual(res.status_code, 200)
        self.assertNotContains(res, 'name="email"')
        self.assertNotContains(res, 'name="first_name"')


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class EarlyAccessAdminTests(CalculatorTestCase):
    """The owner's early-access grant: on the user form, and as two bulk
    actions that leave a history row each, so a tester never needs is_staff."""

    def setUp(self):
        self.superuser = CustomUser.objects.create_superuser(username='root', password='x')
        self.client.force_login(self.superuser)
        self.testers = [make_user('user_tester1'), make_user('user_tester2')]
        self.changelist = reverse('admin:calculatorapi_customuser_changelist')

    def _run(self, action, users):
        return self.client.post(
            self.changelist,
            {'action': action, '_selected_action': [u.pk for u in users]},
            follow=True,
        )

    def test_change_form_offers_the_switch(self):
        res = self.client.get(
            reverse('admin:calculatorapi_customuser_change', args=[self.testers[0].pk]))
        self.assertContains(res, 'name="early_access"')

    def test_changelist_filters_by_it(self):
        self.testers[0].early_access = True
        self.testers[0].save(update_fields=['early_access'])
        res = self.client.get(self.changelist, {'early_access__exact': '1'})
        self.assertContains(res, 'user_tester1')
        self.assertNotContains(res, 'user_tester2')

    def test_grant_action_sets_the_switch_and_writes_history(self):
        res = self._run('grant_early_access', self.testers)
        self.assertEqual(res.status_code, 200)
        for tester in self.testers:
            tester.refresh_from_db()
            self.assertTrue(tester.early_access)
        # One history row per account, naming the change, so the History
        # page answers "who granted this and when".
        rows = LogEntry.objects.filter(object_id__in=[str(t.pk) for t in self.testers])
        self.assertEqual(rows.count(), 2)
        self.assertTrue(all('Granted early access' in r.get_change_message() for r in rows))
        self.assertContains(res, 'Granted early access for 2 account(s).')

    def test_grant_skips_accounts_that_already_have_it(self):
        self.testers[0].early_access = True
        self.testers[0].save(update_fields=['early_access'])
        res = self._run('grant_early_access', self.testers)
        self.assertContains(res, 'Granted early access for 1 account(s).')
        self.assertEqual(LogEntry.objects.count(), 1)

    def test_revoke_action_clears_it(self):
        for tester in self.testers:
            tester.early_access = True
            tester.save(update_fields=['early_access'])
        res = self._run('revoke_early_access', self.testers[:1])
        self.assertContains(res, 'Revoked early access for 1 account(s).')
        self.testers[0].refresh_from_db()
        self.testers[1].refresh_from_db()
        self.assertFalse(self.testers[0].early_access)
        self.assertTrue(self.testers[1].early_access)

    def test_an_account_that_may_only_view_users_cannot_run_the_actions(self):
        """A list action needs the change permission, like the form does.
        Django draws the list for anyone who may view it, and runs an action
        that names no permission for them too."""
        viewer = make_user('viewer', is_staff=True)
        viewer.user_permissions.add(Permission.objects.get(codename='view_customuser'))
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(self.changelist).status_code, 200)

        self._run('grant_early_access', self.testers[:1])
        self.testers[0].refresh_from_db()
        self.assertFalse(self.testers[0].early_access)

        self.testers[1].early_access = True
        self.testers[1].save(update_fields=['early_access'])
        self._run('revoke_early_access', self.testers[1:])
        self.testers[1].refresh_from_db()
        self.assertTrue(self.testers[1].early_access)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class ContentCreatorAdminTests(CalculatorTestCase):
    """The content creator switch: on the user form, as a filter, and as two
    list actions that leave a history row each."""

    def setUp(self):
        self.superuser = CustomUser.objects.create_superuser(username='root', password='x')
        self.client.force_login(self.superuser)
        self.people = [make_user('user_creator1'), make_user('user_creator2')]
        self.changelist = reverse('admin:calculatorapi_customuser_changelist')

    def _run(self, action, users):
        return self.client.post(
            self.changelist, {'action': action, '_selected_action': [u.pk for u in users]}, follow=True)

    def _marked(self):
        return set(CustomUser.objects.filter(content_creator=True).values_list('username', flat=True))

    def test_the_form_and_the_filter(self):
        res = self.client.get(reverse('admin:calculatorapi_customuser_change', args=[self.people[0].pk]))
        self.assertContains(res, 'name="content_creator"')
        CustomUser.objects.filter(pk=self.people[0].pk).update(content_creator=True)
        res = self.client.get(self.changelist, {'content_creator__exact': '1'})
        self.assertContains(res, 'user_creator1')
        self.assertNotContains(res, 'user_creator2')

    def test_the_actions_flip_the_switch_and_write_history(self):
        res = self._run('mark_content_creator', self.people)
        self.assertContains(res, 'Turned on content creator for 2 account(s).')
        self.assertEqual(self._marked(), {'user_creator1', 'user_creator2'})
        res = self._run('remove_content_creator', self.people[:1])
        self.assertContains(res, 'Turned off content creator for 1 account(s).')
        self.assertEqual(self._marked(), {'user_creator2'})
        notes = [row.get_change_message() for row in LogEntry.objects.order_by('pk')]
        self.assertEqual(notes, ['Turned on content creator.'] * 2 + ['Turned off content creator.'])

    def test_marking_someone_makes_them_nothing_else(self):
        """No admin login, no permission, no early-access grant left behind."""
        self._run('mark_content_creator', self.people[:1])
        person = CustomUser.objects.get(pk=self.people[0].pk)
        self.assertFalse(person.is_staff or person.is_superuser or person.early_access)
        self.assertFalse(person.groups.exists() or person.user_permissions.exists())

    def test_an_account_that_may_only_view_users_cannot_run_them(self):
        viewer = make_user('viewer', is_staff=True)
        viewer.user_permissions.add(Permission.objects.get(codename='view_customuser'))
        self.client.force_login(viewer)
        self._run('mark_content_creator', self.people[:1])
        self.assertEqual(self._marked(), set())
        CustomUser.objects.filter(pk=self.people[1].pk).update(content_creator=True)
        self._run('remove_content_creator', self.people[1:])
        self.assertEqual(self._marked(), {'user_creator2'})


class ImageLibraryTests(CalculatorTestCase):
    """The bucket-listing layer behind the admin's 'choose existing image' picker."""

    def test_prefixes_are_derived_from_every_image_field(self):
        self.assertEqual(
            image_prefixes(),
            frozenset({
                'umas/', 'support_cards/', 'banner_timelines/',
                'champions_meetings/', 'league_of_heroes/',
                'anniversary_events/', 'step_up_banners/', 'scenarios/',
                'skills/', 'umas_borderless/', 'umas_layered/base/', 'umas_layered/foreground/', 'umas_trained/',
                'daily_legend_races/',
                'support_cards_borderless/', 'story_events/',
                'event_kinds/', 'legend_races/',
            }),
        )

    def test_lists_only_image_files_sorted_by_name(self):
        listing = ([], ['b.png', 'notes.txt', 'A.jpg', 'c.webp'])
        with patch.object(image_library, 'default_storage') as storage:
            storage.listdir.return_value = listing
            storage.url.side_effect = lambda key: f'https://cdn.test/{key}'
            images = list_images('umas/')

        self.assertEqual([i['name'] for i in images], ['A.jpg', 'b.png', 'c.webp'])
        self.assertEqual(images[0]['key'], 'umas/A.jpg')
        self.assertEqual(images[0]['url'], 'https://cdn.test/umas/A.jpg')

    def test_second_call_is_served_from_cache(self):
        with patch.object(image_library, 'default_storage') as storage:
            storage.listdir.return_value = ([], ['a.png'])
            storage.url.return_value = 'https://cdn.test/umas/a.png'
            list_images('umas/')
            list_images('umas/')
            self.assertEqual(storage.listdir.call_count, 1)

    def test_bucket_failure_degrades_to_empty_and_is_not_cached(self):
        """A dead bucket must not 500 the admin, and must not poison the cache."""
        with patch.object(image_library, 'default_storage') as storage:
            storage.listdir.side_effect = OSError('no credentials')
            # assertLogs both asserts the failure is reported and keeps the
            # expected traceback out of the test runner's output.
            with self.assertLogs('calculatorapi.image_library', 'WARNING'):
                self.assertEqual(list_images('umas/'), [])
            self.assertFalse(listing_is_cached('umas/'))
            # A later call retries rather than serving the failure.
            self.assertEqual(storage.listdir.call_count, 1)
            with self.assertLogs('calculatorapi.image_library', 'WARNING'):
                list_images('umas/')
            self.assertEqual(storage.listdir.call_count, 2)

    def test_empty_folder_is_distinguishable_from_a_failed_listing(self):
        with patch.object(image_library, 'default_storage') as storage:
            storage.listdir.return_value = ([], [])
            self.assertEqual(list_images('umas/'), [])
            self.assertTrue(listing_is_cached('umas/'))

    def test_invalidate_forces_a_refetch(self):
        with patch.object(image_library, 'default_storage') as storage:
            storage.listdir.return_value = ([], ['a.png'])
            storage.url.return_value = 'https://cdn.test/umas/a.png'
            list_images('umas/')
            invalidate('umas/')
            list_images('umas/')
            self.assertEqual(storage.listdir.call_count, 2)

    def test_prefix_normalization_collapses_equivalent_spellings(self):
        self.assertEqual(normalize_prefix('umas'), 'umas/')
        self.assertEqual(normalize_prefix('/umas/'), 'umas/')
        self.assertEqual(normalize_prefix(''), '')
        self.assertEqual(normalize_prefix(None), '')

    def test_key_validation_rejects_anything_outside_the_image_folders(self):
        self.assertTrue(is_valid_key('umas/Special Week.png'))
        self.assertTrue(is_valid_key('support_cards/x.WEBP'))
        for bad in [
            '',                                # nothing picked
            '/umas/x.png',                     # absolute
            'umas/../../secrets/x.png',        # traversal
            'private/x.png',                   # folder not backing an ImageField
            'umas/notes.txt',                  # not an image
            'db.sqlite3',                      # bare path
        ]:
            with self.subTest(key=bad):
                self.assertFalse(is_valid_key(bad))


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class ImageLibraryEndpointTests(CalculatorTestCase):
    """/admin/image-library/ — staff-only, allow-listed folders."""

    @classmethod
    def setUpTestData(cls):
        cls.superuser = CustomUser.objects.create_superuser(username='boss', password='x')

    def setUp(self):
        self.url = reverse('admin-image-library')

    def test_anonymous_is_redirected_to_admin_login(self):
        res = self.client.get(self.url, {'prefix': 'umas/'})
        self.assertEqual(res.status_code, 302)
        self.assertIn('/admin/login/', res.url)

    def test_non_staff_user_is_redirected_not_served(self):
        self.client.force_login(make_user('regular'))
        res = self.client.get(self.url, {'prefix': 'umas/'})
        self.assertEqual(res.status_code, 302)
        self.assertIn('/admin/login/', res.url)

    def test_unknown_folder_is_rejected(self):
        self.client.force_login(self.superuser)
        for prefix in ['', 'private/', '../', 'staticfiles/']:
            with self.subTest(prefix=prefix):
                res = self.client.get(self.url, {'prefix': prefix})
                self.assertEqual(res.status_code, 400)
                self.assertEqual(res.json()['images'], [])

    def test_staff_gets_the_folder_listing(self):
        self.client.force_login(self.superuser)
        with patch.object(image_library, 'default_storage') as storage:
            storage.listdir.return_value = ([], ['a.png'])
            storage.url.return_value = 'https://cdn.test/umas/a.png'
            res = self.client.get(self.url, {'prefix': 'umas/'})

        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body['prefix'], 'umas/')
        self.assertTrue(body['available'])
        self.assertEqual([i['key'] for i in body['images']], ['umas/a.png'])
        self.assertIn('support_cards/', body['folders'])

    def test_unreachable_bucket_reports_unavailable_rather_than_erroring(self):
        self.client.force_login(self.superuser)
        with patch.object(image_library, 'default_storage') as storage:
            storage.listdir.side_effect = OSError('boom')
            with self.assertLogs('calculatorapi.image_library', 'WARNING'):
                res = self.client.get(self.url, {'prefix': 'umas/'})

        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json()['available'])

    def test_refresh_bypasses_the_cache(self):
        self.client.force_login(self.superuser)
        with patch.object(image_library, 'default_storage') as storage:
            storage.listdir.return_value = ([], ['a.png'])
            storage.url.return_value = 'https://cdn.test/umas/a.png'
            self.client.get(self.url, {'prefix': 'umas/'})
            self.client.get(self.url, {'prefix': 'umas/'})
            self.assertEqual(storage.listdir.call_count, 1)
            self.client.get(self.url, {'prefix': 'umas/', 'refresh': '1'})
            self.assertEqual(storage.listdir.call_count, 2)


class SpacesImagePickerFormTests(CalculatorTestCase):
    """Saving a library choice writes the bucket key straight onto the field."""

    @classmethod
    def setUpClass(cls):
        # The upload test writes a real file through FileSystemStorage, and
        # MEDIA_ROOT is unset in settings (media lives in Spaces), which would
        # dump an "umas/" directory into backend/. Point it at a temp dir for
        # the duration and delete it afterwards.
        cls._media = tempfile.mkdtemp()
        cls._overrides = override_settings(
            STORAGES=PLAIN_TEST_STORAGES, MEDIA_ROOT=cls._media)
        cls._overrides.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._overrides.disable()
        shutil.rmtree(cls._media, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        cls.superuser = CustomUser.objects.create_superuser(username='boss', password='x')

    # The uma page carries the UmaSkill inline, whose formset must be present
    # (empty) in every POST or the whole form is invalid and re-rendered.
    INLINE_FORMS = {
        'skills-TOTAL_FORMS': '0', 'skills-INITIAL_FORMS': '0',
        'skills-MIN_NUM_FORMS': '0', 'skills-MAX_NUM_FORMS': '1000',
    }

    def setUp(self):
        self.client.force_login(self.superuser)
        self.add_url = reverse('admin:calculatorapi_uma_add')

    def test_picked_key_is_saved_without_uploading_anything(self):
        res = self.client.post(self.add_url, {
            **self.INLINE_FORMS,
            'name': 'Special Week',
            'image': '',                                   # no upload
            'image-library-key': 'umas/Special Week.png',   # picked in the modal
        })
        self.assertEqual(res.status_code, 302)  # 302 == saved; 200 == redisplayed with errors
        self.assertEqual(Uma.objects.get(name='Special Week').image.name,
                         'umas/Special Week.png')

    def test_key_outside_the_library_is_rejected_with_a_form_error(self):
        res = self.client.post(self.add_url, {
            'name': 'Sneaky',
            'image': '',
            'image-library-key': '../../etc/passwd.png',
        })
        self.assertEqual(res.status_code, 200)
        self.assertFalse(Uma.objects.filter(name='Sneaky').exists())
        self.assertContains(res, 'not in the media library')

    def test_an_upload_wins_over_a_simultaneous_library_pick(self):
        """Both submitted at once must keep the file the editor actually chose."""
        upload = SimpleUploadedFile('new.png', PNG_1PX, content_type='image/png')
        res = self.client.post(self.add_url, {
            **self.INLINE_FORMS,
            'name': 'Uploader',
            'image': upload,
            'image-library-key': 'umas/Some Other.png',
        })
        self.assertEqual(res.status_code, 302)
        saved = Uma.objects.get(name='Uploader').image.name
        self.assertNotEqual(saved, 'umas/Some Other.png')
        self.assertIn('new', saved)

    def test_no_pick_leaves_an_existing_image_untouched(self):
        uma = Uma.objects.create(name='Keeper', image='umas/Keeper.png')
        res = self.client.post(
            reverse('admin:calculatorapi_uma_change', args=[uma.pk]),
            {**self.INLINE_FORMS, 'name': 'Keeper renamed', 'image': '', 'image-library-key': ''})
        self.assertEqual(res.status_code, 302)
        uma.refresh_from_db()
        self.assertEqual(uma.name, 'Keeper renamed')
        self.assertEqual(uma.image.name, 'umas/Keeper.png')

    def test_change_form_renders_the_picker_for_every_image_admin(self):
        for base in ['bannertimeline', 'uma', 'supportcard',
                     'championsmeeting', 'leagueofheroes']:
            with self.subTest(model=base):
                res = self.client.get(reverse(f'admin:calculatorapi_{base}_add'))
                self.assertEqual(res.status_code, 200)
                self.assertContains(res, 'spaces-picker')
                self.assertContains(res, 'name="image-library-key"')
                self.assertContains(res, 'spaces-image-picker.js')


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class AdminQueryCountTests(CalculatorTestCase):
    """The pages that used to ask a query per row ask the same however many
    rows they show. The PvP guide page has its own in test_pvp_guides."""

    def setUp(self):
        self.client.force_login(
            CustomUser.objects.create_superuser(username="boss", password="x"))

    @staticmethod
    def _skills(start, stop):
        # Pairs share a group: Skill 0 and Skill 1 are the white and gold of
        # one effect, which is what the "Versions" column names.
        return [
            Skill.objects.create(
                name=f"Skill {number}", game_id=100000 + number, group_id=10000 + number // 2,
                tier=1 + number % 2, rarity=1, icon_id=1,
            )
            for number in range(start, stop)
        ]

    def test_the_skill_list_asks_nothing_per_row(self):
        url = reverse("admin:calculatorapi_skill_changelist")
        self._skills(0, 4)
        self.client.get(url)  # warm the per-process caches (content types) first
        with CaptureQueriesContext(connection) as four:
            self.assertEqual(self.client.get(url).status_code, 200)
        self._skills(4, 40)
        with CaptureQueriesContext(connection) as forty:
            res = self.client.get(url)
        self.assertContains(res, "◎ white Skill 1 (100001)")
        self.assertEqual(len(four), len(forty))

    def test_an_inline_with_a_picker_asks_nothing_per_row(self):
        # The uma page's skills: each row's picker is handed its skill with
        # the row (PicturePickersMixin), and the row's title names the uma.
        uma = Uma.objects.create(name="Special Week")
        skills = self._skills(0, 8)
        UmaSkill.objects.create(uma=uma, skill=skills[0], source="innate")
        url = reverse("admin:calculatorapi_uma_change", args=(uma.pk,))
        self.client.get(url)  # warm the per-process caches (content types) first
        with CaptureQueriesContext(connection) as one:
            self.assertEqual(self.client.get(url).status_code, 200)
        for skill in skills[1:]:
            UmaSkill.objects.create(uma=uma, skill=skill, source="awakening", level=2)
        with CaptureQueriesContext(connection) as eight:
            res = self.client.get(url)
        self.assertContains(res, "Skill 7")
        self.assertEqual(len(one), len(eight))
