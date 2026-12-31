"""The changelog: the public endpoint, the committed YAML file, and the command that syncs it."""

import datetime
import json
import os
import shutil
import tempfile
from io import StringIO
from unittest import mock

import requests

from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from calculatorapi.management.commands.sync_changelog import (
    load_entries as load_changelog_entries,
)
from calculatorapi import changelog_discord, changelog_notes, changelog_pictures, visits
from calculatorapi.models import ChangelogEntry, ChangelogChange, DiscordMessage
from calculatorapi.tests.base import PLAIN_TEST_STORAGES, CalculatorTestCase
from calculatorapi.tests.factories import make_user, auth_client

# One of everything a `notes` block may hold.
NOTES = (
    'Introducing the Pulls tab in your [Collection](/app/collection).\n'
    '\n'
    '## Calculator\n'
    '- Set the date your balances are from.\n'
    '  - **Banners** that ended in between can be planned.\n'
    '- See [the game](https://umamusume.com).\n'
    '\n'
    '## Everything Else\n'
    '- Long names fit on phones.'
)


def notes_entry(key, day, title, notes, version=''):
    """One entry of the file in the form with `notes`."""
    block = ''.join(f'    {line}\n' if line else '\n' for line in notes.split('\n'))
    return (
        f'- key: {key}\n  date: {day}\n  title: "{title}"\n  version: "{version}"\n'
        f'  notes: |\n{block}'
    )


# A picture everywhere one may stand.
PICTURE_NOTES = (
    'An opening line.\n'
    '![The new page](opening.webp)\n'
    '\n'
    '## Calculator\n'
    '![The planner](planner.webp)\n'
    '- A line.\n'
    '  ![Its picture](line.webp)\n'
    '  - A line under it.\n'
    '    ![Its own picture](subline.webp)\n'
    '- Another line.'
)


class PictureFolderTestCase(CalculatorTestCase):
    """Swaps the folder of changelog pictures for an empty one of the test's own."""

    def setUp(self):
        super().setUp()
        self.pictures = self.scratch_folder()
        self.enterContext(mock.patch.object(changelog_pictures, 'DIRECTORY', self.pictures))

    def draw(self, name, size=(120, 60), kind='WEBP'):
        path = self.pictures / name
        Image.new('RGB', size, 'pink').save(path, kind)
        return path.read_bytes()


class ChangelogNotesTests(CalculatorTestCase):
    """What an entry's `notes` may hold (changelog_notes.py)."""

    def problems(self, text):
        return changelog_notes.parse(text)[1]

    def test_everything_it_may_hold(self):
        blocks, problems = changelog_notes.parse(NOTES)
        self.assertEqual(problems, [])
        self.assertEqual(
            [kind for kind, _ in blocks],
            ['paragraph', 'heading', 'line', 'subline', 'line', 'heading', 'line'],
        )

    def test_plain_punctuation_is_plain(self):
        for line in (
            '- Quotes "like these", a colon: and a # sign.',
            '- Symboli Kris S [Onyx Soldier] is here.',
            '- Notes find evolved skills when you type [[.',
            '- The random user_ handle, 9★ Dirt and Tom & Jerry.',
            'Two lines of\none paragraph.',
        ):
            with self.subTest(line):
                self.assertEqual(self.problems(line), [])

    def test_everything_else_is_refused_by_line(self):
        for text, says in (
            ('  - Alone', 'needs a line above it'),
            ('## Head\n  - Under a heading', 'needs a line above it'),
            ('- One\n    - Three deep', 'start it with'),
            ('- One\n - One space', 'start it with'),
            ('- One\n\t- Tab', 'a tab'),
            ('- One\nrun on', 'needs an empty line'),
            ('# Big', 'start it with'),
            ('### Small', 'start it with'),
            ('* Star', 'start it with'),
            ('1. First', 'start it with'),
            ('> Quote', 'start it with'),
            ('Words\n===', 'start it with'),
            ('[a]: /b', 'start it with'),
            ('-', 'start it with'),
            ('## Empty', 'nothing under it'),
            ('## One\n## Two\n- Line', 'nothing under it'),
            ('- <b>Bold</b>', 'HTML'),
            ('- <script>alert(1)</script>', 'HTML'),
            ('- &nbsp;', 'HTML'),
            ('- *Slanted*', 'only **bold**'),
            ('- _Slanted_', 'only **bold**'),
            ('- __Bold__', 'only **bold**'),
            ('- `Code`', 'only **bold**'),
            ('- ~~Gone~~', 'only **bold**'),
            ('- **Open', 'without its partner'),
            ('- See ![a picture](a.png)', 'a line of its own'),
            ('![a](a.png) and words', 'a line of its own'),
            ('- One\n![a](a.png)', '2 spaces in'),
            ('- One\n    ![a](a.png)', '2 spaces in'),
            ('- One\n  - Two\n  ![a](a.png)', '4 spaces in'),
            ('- One\n\n  ![a](a.png)', 'no spaces before'),
            ('## Head\n  ![a](a.png)\n- One', 'no spaces before'),
            ('- One\n\n![a](a.png)\n  - Two', 'needs a line above it'),
            ('Words\n![a](a.png)\nrun on', 'needs an empty line'),
            ('- One\n  ![](a.png)', 'needs words'),
            ('- One\n  ![<b>a</b>](a.png)', 'HTML'),
            ('- One\n  ![a](https://evil.example/a.png)', 'must be the name'),
            ('- One\n  ![a](/static/a.png)', 'must be the name'),
            ('- One\n  ![a](../a.png)', 'must be the name'),
            ('- One\n  ![a](A.png)', 'must be the name'),
            ('- One\n  ![a](a.gif)', 'must be the name'),
            ('- One\n  ![a](a.svg)', 'must be the name'),
            ('- One' + '\n  ![a](a.png)' * 5, 'more than 4'),
            ('![a](a.png)', 'need words'),
            ('## Head\n![a](a.png)', 'nothing under it'),
            ('- [Words](app/timeline)', 'must start with'),
            ('- [Words](//evil.example)', 'must start with'),
            ('- [Words](http://plain.example)', 'must start with'),
            ('- [Words](javascript:alert)', 'must start with'),
            ('- [Words](/app/timeline', 'not closed'),
            ('- ' + 'x' * 299, 'over 300'),
        ):
            with self.subTest(text[:40]):
                problems = self.problems(text)
                self.assertTrue(any(says in problem for problem in problems), problems)

    def test_where_a_picture_may_stand(self):
        self.assertEqual(self.problems(PICTURE_NOTES), [])
        self.assertEqual(self.problems('- One.\n  - Two.\n\n![For both](a.png)\n- Three.'), [])
        self.assertEqual(
            [(picture.line, picture.words, picture.name) for picture in changelog_notes.pictures(PICTURE_NOTES)],
            [(2, 'The new page', 'opening.webp'), (5, 'The planner', 'planner.webp'),
             (7, 'Its picture', 'line.webp'), (9, 'Its own picture', 'subline.webp')],
        )

    def test_the_flat_lines_leave_pictures_out(self):
        self.assertEqual(
            [change['text'] for change in changelog_notes.flat_changes(PICTURE_NOTES)],
            ['An opening line.', 'A line.', 'A line under it.', 'Another line.'],
        )

    def test_a_problem_names_its_line(self):
        self.assertTrue(self.problems('- Fine.\n\n- Fine.\n* Not.')[0].startswith('notes line 4:'))

    def test_three_hundred_characters_fit(self):
        self.assertEqual(self.problems('- ' + 'x' * 298), [])

    def test_the_flat_lines_keep_every_line(self):
        changes = changelog_notes.flat_changes(NOTES)
        self.assertEqual([change['text'] for change in changes], [
            'Introducing the Pulls tab in your Collection.',
            'Set the date your balances are from.',
            'Banners that ended in between can be planned.',
            'See the game.',
            'Long names fit on phones.',
        ])
        # A page from before `notes` looks the category up, so it must be one it knows.
        self.assertEqual({change['category'] for change in changes}, {'changed'})
        self.assertEqual(len({change['id'] for change in changes}), 5)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class ChangelogPictureTests(PictureFolderTestCase):
    """The files an entry's pictures name (changelog_pictures.py)."""

    def test_what_a_file_may_be(self):
        self.draw('good.webp')
        self.draw('good.png', kind='PNG')
        self.draw('good.jpg', kind='JPEG')
        self.draw('large.webp', size=(changelog_pictures.MAX_SIDE, 10))
        for name in ('good.webp', 'good.png', 'good.jpg', 'large.webp'):
            self.assertIsNone(changelog_pictures.file_problem(name))

        self.draw('wide.webp', size=(changelog_pictures.MAX_SIDE + 1, 10))
        self.draw('really.png', kind='WEBP')
        (self.pictures / 'words.webp').write_text('not a picture')
        (self.pictures / 'heavy.webp').write_bytes(
            self.draw('heavy.webp') + b'0' * changelog_pictures.MAX_BYTES)
        for name, says in (
            ('gone.webp', 'there is no picture'), ('wide.webp', '2000 px'), ('really.png', 'really a WEBP'),
            ('words.webp', "can't be read"), ('heavy.webp', 'over 300 KB'),
        ):
            with self.subTest(name):
                self.assertIn(says, changelog_pictures.file_problem(name))

    def test_a_problem_names_the_line_of_the_picture(self):
        problems = changelog_pictures.notes_problems('- One.\n  ![Gone](gone.webp)')
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith('notes line 2: there is no picture "gone.webp"'))

    def test_the_page_gets_each_address_and_size(self):
        self.draw('line.webp', size=(300, 200))
        entry = ChangelogEntry.objects.create(title='T', date=datetime.date(2026, 12, 31), notes=PICTURE_NOTES)
        ChangelogEntry.objects.create(title='Without', date=datetime.date(2026, 12, 30), notes=NOTES)
        with_pictures, without = APIClient().get('/changelog').json()
        # The three with no file are left out: a release that hasn't got them yet.
        self.assertEqual(with_pictures['pictures'], {
            'line.webp': {'src': '/static/changelog/line.webp', 'width': 300, 'height': 200},
        })
        self.assertNotIn('pictures', without)
        self.assertEqual(APIClient().get(f'/changelog/{entry.id}').json()['pictures'], with_pictures['pictures'])

    def test_a_file_the_build_never_collected_is_left_out(self):
        # Production's storage raises for a name it doesn't know. The list is
        # read on every page of the app, so that must not reach it.
        self.draw('line.webp')
        ChangelogEntry.objects.create(title='T', date=datetime.date(2026, 12, 31), notes=PICTURE_NOTES)
        with mock.patch.object(changelog_pictures, 'static', side_effect=ValueError):
            answer = APIClient().get('/changelog')
        self.assertEqual(answer.status_code, 200)
        self.assertNotIn('pictures', answer.json()[0])


class ChangelogEndpointTests(CalculatorTestCase):
    """The public /changelog endpoint lists entries newest-first with nested,
    ordered changes; writes stay admin-only."""

    def setUp(self):
        # Two entries out of date order so we can assert sorting.
        older = ChangelogEntry.objects.create(
            title='Initial release', version='v1.0',
            date=datetime.date(2026, 7, 1),
        )
        newer = ChangelogEntry.objects.create(
            title='Changelog added', version='v1.1',
            date=datetime.date(2026, 7, 16),
        )
        # Create changes out of `order` so we can assert they come back sorted.
        ChangelogChange.objects.create(
            entry=newer, category=ChangelogChange.CHANGED,
            text='Faster banner sorting.', order=2,
        )
        ChangelogChange.objects.create(
            entry=newer, category=ChangelogChange.ADDED,
            text='Changelog page.', order=0,
        )
        self.newer, self.older = newer, older

    def test_list_is_public_and_newest_first(self):
        res = APIClient().get('/changelog')
        self.assertEqual(res.status_code, 200)
        titles = [e['title'] for e in res.json()]
        self.assertEqual(titles, ['Changelog added', 'Initial release'])

    def test_nested_changes_are_ordered(self):
        res = APIClient().get('/changelog')
        newest = res.json()[0]
        # Sorted by ChangelogChange.Meta.ordering ("order", "id").
        self.assertEqual(
            [c['order'] for c in newest['changes']], [0, 2]
        )
        self.assertEqual(
            [c['category'] for c in newest['changes']], ['added', 'changed']
        )

    def test_the_list_costs_the_same_queries_however_many_entries(self):
        def queries():
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(APIClient().get('/changelog').status_code, 200)
            return len(ctx.captured_queries)

        before = queries()
        for n in range(5):
            entry = ChangelogEntry.objects.create(title=f'Patch {n}', date=datetime.date(2026, 8, n + 1))
            ChangelogChange.objects.create(entry=entry, category=ChangelogChange.FIXED, text='A fix.')
        self.assertEqual(queries(), before)

    def test_an_entry_with_notes(self):
        self.newer.notes = NOTES
        self.newer.save()
        newest, older = APIClient().get('/changelog').json()
        self.assertEqual(newest['notes'], NOTES)
        # Its own rows are left out: `changes` is the notes, flat.
        self.assertEqual(len(newest['changes']), 5)
        self.assertEqual(older['notes'], '')

    def test_what_names_an_entry_in_a_link(self):
        keyed = ChangelogEntry.objects.create(title='K', key='a-key', date=datetime.date(2026, 6, 1))
        bare = ChangelogEntry.objects.create(title='B', date=datetime.date(2026, 5, 1))
        odd = ChangelogEntry.objects.create(title='O', version='v2 beta', date=datetime.date(2026, 4, 1))
        anchors = {entry['title']: entry['anchor'] for entry in APIClient().get('/changelog').json()}
        self.assertEqual(anchors['Changelog added'], 'v1.1')
        self.assertEqual(anchors['K'], 'a-key')
        self.assertEqual(anchors['B'], str(bare.id))
        self.assertEqual(keyed.path, '/changelog#a-key')
        self.assertEqual(odd.path, '/changelog#v2%20beta')

    def test_retrieve_is_public(self):
        res = APIClient().get(f'/changelog/{self.newer.id}')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['version'], 'v1.1')

    def test_the_route_is_read_only(self):
        # No write actions at all, not merely gated ones: a staff token used
        # to be able to create entries here, around the admin and its history.
        staff_client, _ = auth_client(make_user('staffer', is_staff=True))
        for client in (APIClient(), staff_client):
            res = client.post('/changelog', {'title': 'x', 'date': '2026-07-17'})
            self.assertEqual(res.status_code, 405)
        self.assertEqual(staff_client.delete(f'/changelog/{self.newer.id}').status_code, 405)


class ShippedChangelogFileTests(CalculatorTestCase):
    """The committed changelog.yaml must always validate.

    This is the guard that keeps a broken file off production. `sync_changelog`
    runs on the path that starts the web service and deliberately exits 0 on a
    file it cannot read, so without this test a mistake would go unnoticed until
    someone spotted the changelog page missing an entry.
    """

    def test_shipped_file_validates(self):
        entries = load_changelog_entries()
        self.assertTrue(entries, 'changelog.yaml should hold at least one entry')

    def test_shipped_entries_are_complete(self):
        for entry in load_changelog_entries():
            self.assertTrue(entry['key'])
            self.assertTrue(entry['title'])
            self.assertIsInstance(entry['date'], datetime.date)

    def test_every_picture_file_is_small_enough(self):
        # They are public and in git for good, so the ones no entry names yet too.
        for path in changelog_pictures.DIRECTORY.glob('*'):
            if path.name.startswith('.'):
                continue
            with self.subTest(path.name):
                self.assertRegex(path.name, changelog_notes.PICTURE_NAME)
                self.assertIsNone(changelog_pictures.file_problem(path.name))

    def test_links_go_to_pages_that_exist(self):
        for entry in load_changelog_entries():
            for _, target in changelog_notes.LINK.findall(entry['notes']):
                if target.startswith('/'):
                    with self.subTest(entry['key'], link=target):
                        self.assertNotEqual(visits.landing_route(target), visits.OTHER)

    def test_the_shipped_file_changes_nothing_that_is_already_there(self):
        # An entry the sync calls updated is rewritten and its Discord post
        # edited, so a second run over the real file has to touch none.
        call_command('sync_changelog', stdout=StringIO())
        out = StringIO()
        call_command('sync_changelog', stdout=out)
        self.assertIn(f'0 created, 0 updated, {len(load_changelog_entries())} unchanged', out.getvalue())


class SyncChangelogCommandTests(CalculatorTestCase):
    """`sync_changelog` writes the file's entries and nothing else."""

    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory)
        self.path = os.path.join(self.directory, 'changelog.yaml')

    def _write(self, text):
        with open(self.path, 'w', encoding='utf-8') as handle:
            handle.write(text)

    def _run(self, **opts):
        out = StringIO()
        call_command('sync_changelog', file=self.path, stdout=out, **opts)
        return out.getvalue()

    ONE_ENTRY = (
        '- key: open-beta\n'
        '  date: 2026-09-01\n'
        '  title: "Open beta"\n'
        '  version: "v1.0"\n'
        '  changes:\n'
        '    - added: "First line."\n'
        '    - fixed: "Second line."\n'
    )

    def test_creates_entry_with_changes_in_file_order(self):
        self._write(self.ONE_ENTRY)
        self._run()
        entry = ChangelogEntry.objects.get(key='open-beta')
        self.assertEqual(entry.title, 'Open beta')
        self.assertEqual(entry.version, 'v1.0')
        self.assertEqual(entry.date, datetime.date(2026, 9, 1))
        # order is assigned from position, which is what the API sorts on.
        self.assertEqual(
            [(c.category, c.text, c.order) for c in entry.changes.all()],
            [('added', 'First line.', 0), ('fixed', 'Second line.', 1)],
        )

    def test_second_run_is_a_no_op(self):
        self._write(self.ONE_ENTRY)
        self._run()
        output = self._run()
        # Idempotence matters: this runs on every container start, not just on
        # a deploy that changed the file.
        self.assertIn('0 created, 0 updated, 1 unchanged', output)
        self.assertEqual(ChangelogEntry.objects.count(), 1)
        self.assertEqual(ChangelogChange.objects.count(), 2)

    def test_edited_entry_is_rewritten_and_stale_lines_removed(self):
        self._write(self.ONE_ENTRY)
        self._run()
        self._write(
            '- key: open-beta\n'
            '  date: 2026-09-02\n'
            '  title: "Open beta, renamed"\n'
            '  changes:\n'
            '    - changed: "Only line now."\n'
        )
        self._run()
        entry = ChangelogEntry.objects.get(key='open-beta')
        self.assertEqual(entry.title, 'Open beta, renamed')
        self.assertEqual(entry.date, datetime.date(2026, 9, 2))
        self.assertEqual(entry.version, '')
        # Change lines are replaced wholesale, so a deleted line really goes.
        self.assertEqual(
            [(c.category, c.text) for c in entry.changes.all()],
            [('changed', 'Only line now.')],
        )

    def test_notes_are_written_and_a_second_run_is_a_no_op(self):
        self._write(notes_entry('fresh', '2026-12-31', 'Fresh', NOTES))
        self._run()
        entry = ChangelogEntry.objects.get(key='fresh')
        self.assertEqual(entry.notes, NOTES)
        self.assertEqual(entry.changes.count(), 0)
        self.assertIn('0 created, 0 updated, 1 unchanged', self._run())

    def test_edited_notes_are_an_update(self):
        self._write(notes_entry('fresh', '2026-12-31', 'Fresh', '- One.'))
        self._run()
        self._write(notes_entry('fresh', '2026-12-31', 'Fresh', '- One.\n  - Two.'))
        self.assertIn('0 created, 1 updated', self._run())
        self.assertEqual(ChangelogEntry.objects.get(key='fresh').notes, '- One.\n  - Two.')

    def test_bad_notes_are_refused_by_entry_and_line(self):
        self._write(notes_entry('fresh', '2026-12-31', 'Fresh', '- One.\n* Two.'))
        self.assertIn('entry "fresh": notes line 2:', self._run())
        self.assertEqual(ChangelogEntry.objects.count(), 0)

    def test_a_picture_that_is_not_there_is_refused_and_the_api_still_starts(self):
        self._write(notes_entry('fresh', '2026-12-31', 'Fresh', '- One.\n  ![Gone](gone.webp)'))
        self.assertIn('entry "fresh": notes line 2: there is no picture "gone.webp"', self._run())
        self.assertEqual(ChangelogEntry.objects.count(), 0)

    def test_notes_and_changes_together_are_refused(self):
        self._write(notes_entry('fresh', '2026-12-31', 'Fresh', '- One.') + '  changes:\n    - added: "Two."\n')
        self.assertIn("'notes' or 'changes', never both", self._run())

    def test_a_version_is_used_once(self):
        self._write(
            notes_entry('two', '2026-12-31', 'Two', '- Two.', version='v3.6')
            + notes_entry('one', '2026-12-30', 'One', '- One.', version='v3.6')
        )
        self.assertIn('version v3.6 is taken', self._run())

    def test_two_entries_of_one_day_keep_the_file_s_order(self):
        # Newest first in the file; created together in one deploy.
        self._write(
            notes_entry('third', '2026-12-31', 'Third', '- C.')
            + notes_entry('second', '2026-12-31', 'Second', '- B.')
            + notes_entry('first', '2026-12-30', 'First', '- A.')
        )
        self._run()
        titles = [entry['title'] for entry in APIClient().get('/changelog').json()]
        self.assertEqual(titles, ['Third', 'Second', 'First'])

    def test_hand_written_entries_are_untouched(self):
        # An entry authored in the admin has no key and must survive a sync
        # unchanged — the file is not authoritative over the whole table.
        manual = ChangelogEntry.objects.create(
            title='Written in the admin', date=datetime.date(2026, 8, 1),
        )
        ChangelogChange.objects.create(
            entry=manual, category=ChangelogChange.ADDED, text='Kept.',
        )
        self._write(self.ONE_ENTRY)
        self._run()
        manual.refresh_from_db()
        self.assertEqual(manual.title, 'Written in the admin')
        self.assertEqual(manual.changes.count(), 1)
        self.assertEqual(ChangelogEntry.objects.count(), 2)

    def test_two_hand_written_entries_can_coexist(self):
        # `key` is unique, so an unkeyed entry must store NULL rather than "" —
        # otherwise the second one written in the admin is an IntegrityError.
        ChangelogEntry.objects.create(title='One', date=datetime.date(2026, 8, 1))
        ChangelogEntry.objects.create(title='Two', date=datetime.date(2026, 8, 2))
        self.assertEqual(ChangelogEntry.objects.filter(key__isnull=True).count(), 2)

    def test_dry_run_writes_nothing(self):
        self._write(self.ONE_ENTRY)
        output = self._run(dry_run=True)
        self.assertIn('would create open-beta', output)
        self.assertEqual(ChangelogEntry.objects.count(), 0)

    def test_invalid_file_writes_nothing_and_exits_zero(self):
        # The deploy path. A bad patch note must not stop the API booting, so
        # the command reports and returns rather than raising.
        self._write('- key: "not a slug!"\n  date: nonsense\n')
        output = self._run()
        self.assertIn('did not validate', output)
        self.assertEqual(ChangelogEntry.objects.count(), 0)

    def test_strict_exits_non_zero_on_an_invalid_file(self):
        # The local/CI path, where a silent pass is the failure mode.
        self._write('- key: dupe\n  title: A\n  date: 2026-01-01\n'
                    '- key: dupe\n  title: B\n  date: 2026-01-02\n')
        with self.assertRaises(SystemExit):
            self._run(strict=True)
        self.assertEqual(ChangelogEntry.objects.count(), 0)

    def test_unknown_category_is_rejected(self):
        self._write('- key: k\n  title: T\n  date: 2026-01-01\n'
                    '  changes:\n    - invented: "nope"\n')
        output = self._run()
        self.assertIn("unknown category 'invented'", output)
        self.assertEqual(ChangelogEntry.objects.count(), 0)


@override_settings(DISCORD_BOT_TOKEN="test-token", DISCORD_CHANGELOG_CHANNEL_ID="2000")
class ChangelogDiscordTestCase(PictureFolderTestCase):
    """The sync over a file of the test's own, with Discord faked."""

    def setUp(self):
        super().setUp()
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory)
        self.path = os.path.join(self.directory, 'changelog.yaml')
        self.today = timezone.now().date()

    def _write_notes(self, notes):
        with open(self.path, 'w', encoding='utf-8') as handle:
            handle.write(notes_entry('fresh', self.today.isoformat(), 'Fresh', notes))

    def _run(self):
        """Run the sync with Discord faked. Returns (output, the fake)."""
        answer = mock.Mock(status_code=200, ok=True)
        answer.json.return_value = {"id": "777"}
        out = StringIO()
        with mock.patch("requests.request", return_value=answer) as call:
            with self.captureOnCommitCallbacks(execute=True):
                call_command('sync_changelog', file=self.path, stdout=out)
        return out.getvalue(), call


class ChangelogDiscordTests(ChangelogDiscordTestCase):
    """`sync_changelog` posts the week's new entries to #changelog, once each,
    and edits a post when the file rewrites its entry."""

    def _write(self, title='Fresh release', day=None, version='v3.0'):
        day = day or self.today
        with open(self.path, 'w', encoding='utf-8') as handle:
            handle.write(
                '- key: fresh\n'
                f'  date: {day.isoformat()}\n'
                f'  title: "{title}"\n'
                f'  version: "{version}"\n'
                '  changes:\n'
                '    - added: "A new thing."\n'
                '    - fixed: "An old bug."\n'
            )

    def test_a_new_entry_posts_once(self):
        self._write()
        output, call = self._run()
        self.assertIn('Discord #changelog: 1 to post, 0 to edit.', output)
        call.assert_called_once()
        self.assertEqual(call.call_args.args[0], "POST")
        entry = ChangelogEntry.objects.get(key='fresh')
        self.assertEqual(
            DiscordMessage.objects.get(key=f'changelog:{entry.id}').message_id, '777',
        )
        # Every later deploy runs the sync again; none of them posts again.
        _, call = self._run()
        call.assert_not_called()

    def test_pings_nobody_by_default(self):
        self._write()
        _, call = self._run()
        body = call.call_args.kwargs['json']
        self.assertNotIn('content', body)
        self.assertEqual(body['allowed_mentions'], {'parse': [], 'roles': []})

    def test_pings_the_role_on_the_first_post_only(self):
        self._write()
        with self.settings(DISCORD_CHANGELOG_PING_ROLE_ID='3000'):
            _, call = self._run()
            body = call.call_args.kwargs['json']
            self.assertEqual(body['content'], '<@&3000>')
            # That role and nothing else may notify.
            self.assertEqual(body['allowed_mentions'], {'parse': [], 'roles': ['3000']})
            self._write(title='Fresh release, fixed')
            _, call = self._run()
        # An edit leaves the ping line alone rather than pinging again.
        self.assertNotIn('content', call.call_args.kwargs['json'])

    def test_silent_without_the_settings(self):
        self._write()
        for token, channel in (("", "2000"), ("test-token", "")):
            with self.settings(DISCORD_BOT_TOKEN=token, DISCORD_CHANGELOG_CHANNEL_ID=channel):
                output, call = self._run()
            call.assert_not_called()
            self.assertNotIn('Discord', output)

    def test_a_rewritten_entry_edits_its_post(self):
        self._write()
        self._run()
        self._write(title='Fresh release, fixed')
        output, call = self._run()
        self.assertIn('0 to post, 1 to edit', output)
        method, url = call.call_args.args
        self.assertEqual(method, "PATCH")
        self.assertTrue(url.endswith('/channels/2000/messages/777'))
        self.assertEqual(call.call_args.kwargs['json']['embeds'][0]['title'], 'v3.0: Fresh release, fixed')

    def test_history_never_posts(self):
        # The first deploy with a token must not flood the channel.
        self._write(day=self.today - datetime.timedelta(days=changelog_discord.POST_WINDOW_DAYS + 1))
        ChangelogEntry.objects.create(title='Old, by hand', date=datetime.date(2026, 1, 1))
        _, call = self._run()
        call.assert_not_called()

    def test_nothing_before_the_start_date(self):
        # Released last week and announced by hand before the bot went live.
        self._write(day=self.today - datetime.timedelta(days=2))
        with self.settings(DISCORD_CHANGELOG_START_DATE=self.today.isoformat()):
            _, call = self._run()
            call.assert_not_called()
            ChangelogEntry.objects.create(title='Released today', date=self.today)
            _, call = self._run()
        call.assert_called_once()
        self.assertEqual(call.call_args.kwargs['json']['embeds'][0]['title'], 'Released today')

    def test_an_unreadable_start_date_posts_nothing(self):
        self._write()
        with self.settings(DISCORD_CHANGELOG_START_DATE='20 October'), \
                self.assertLogs('calculatorapi.changelog_discord', 'WARNING'):
            _, call = self._run()
        call.assert_not_called()

    def test_a_recent_hand_written_entry_posts(self):
        ChangelogEntry.objects.create(title='Written in the admin', date=self.today)
        self._write(day=self.today - datetime.timedelta(days=30))
        _, call = self._run()
        call.assert_called_once()
        self.assertEqual(call.call_args.kwargs['json']['embeds'][0]['title'], 'Written in the admin')

    def test_a_failed_post_is_retried_by_the_next_deploy(self):
        self._write()
        with mock.patch("requests.request", side_effect=requests.ConnectionError), \
                self.assertLogs("calculatorapi.discord_messages", "WARNING"):
            with self.captureOnCommitCallbacks(execute=True):
                call_command('sync_changelog', file=self.path, stdout=StringIO())
        self.assertFalse(DiscordMessage.objects.exists())
        _, call = self._run()
        call.assert_called_once()

    def test_dry_run_never_posts(self):
        self._write()
        with mock.patch("requests.request") as call:
            with self.captureOnCommitCallbacks(execute=True):
                call_command('sync_changelog', file=self.path, dry_run=True, stdout=StringIO())
        call.assert_not_called()

    def test_the_embed(self):
        self._write()
        self._run()
        embed = changelog_discord.build_embed(ChangelogEntry.objects.get(key='fresh'))
        self.assertEqual(embed['title'], 'v3.0: Fresh release')
        self.assertEqual(embed['description'], '**Added:** A new thing.\n**Fixed:** An old bug.')
        self.assertTrue(embed['url'].endswith('/changelog#v3.0'))
        day = self.today
        self.assertEqual(
            embed['footer']['text'], f'{day.year}/{day.month}/{day.day} · {changelog_discord.VOICE_THANKS}',
        )

    def test_no_version_no_prefix(self):
        self._write(version='')
        self._run()
        embed = changelog_discord.build_embed(ChangelogEntry.objects.get(key='fresh'))
        self.assertEqual(embed['title'], 'Fresh release')

    def test_a_long_entry_is_cut_at_a_line(self):
        entry = ChangelogEntry.objects.create(title='Huge', date=self.today)
        ChangelogChange.objects.bulk_create([
            ChangelogChange(entry=entry, category='added', text='x' * 490, order=i)
            for i in range(12)
        ])
        description = changelog_discord.build_embed(entry)['description']
        self.assertLessEqual(len(description), 4096)
        self.assertTrue(description.endswith('more on the changelog'))
        # Every kept line is whole.
        self.assertTrue(all(line.endswith('x') for line in description.split('\n')[:-1]))

    def test_notes_in_the_embed(self):
        entry = ChangelogEntry.objects.create(title='By hand', date=self.today, notes=NOTES)
        with self.settings(FRONTEND_URL='https://site.example'):
            embed = changelog_discord.build_embed(entry)
        # No version and no key: the link is the entry's id.
        self.assertEqual(embed['url'], f'https://site.example/changelog#{entry.id}')
        self.assertEqual(embed['description'], (
            'Introducing the Pulls tab in your [Collection](https://site.example/app/collection).\n'
            '### Calculator\n'
            '- Set the date your balances are from.\n'
            '  - **Banners** that ended in between can be planned.\n'
            '- See [the game](https://umamusume.com).\n'
            '### Everything Else\n'
            '- Long names fit on phones.'
        ))

    def test_long_notes_are_cut_between_whole_lines(self):
        part = '## Part\n' + '\n'.join(f'- {"x" * 200}\n  - {"y" * 200}' for _ in range(4))
        entry = ChangelogEntry.objects.create(title='Huge', date=self.today, notes='\n'.join([part] * 4))
        lines = changelog_discord.build_embed(entry)['description'].split('\n')
        self.assertLessEqual(len('\n'.join(lines)), 4096)
        kept = sum(line.startswith(('- ', '  - ')) for line in lines)
        self.assertEqual(lines[-1], f'…and {32 - kept} more on the changelog')
        # The last thing kept is a line with everything under it, never a
        # heading and never a line whose own lines were left behind.
        self.assertTrue(lines[-2].startswith('  - y'))

    def test_notes_post_once_and_edit_their_own_post(self):
        with open(self.path, 'w', encoding='utf-8') as handle:
            handle.write(notes_entry('fresh', self.today.isoformat(), 'Fresh', '- One.'))
        output, call = self._run()
        self.assertIn('1 to post, 0 to edit', output)
        call.assert_called_once()
        _, call = self._run()
        call.assert_not_called()
        with open(self.path, 'w', encoding='utf-8') as handle:
            handle.write(notes_entry('fresh', self.today.isoformat(), 'Fresh', '- One.\n- Two.'))
        output, call = self._run()
        self.assertIn('0 to post, 1 to edit', output)
        self.assertEqual(call.call_args.args[0], 'PATCH')
        self.assertEqual(DiscordMessage.objects.count(), 1)


class ChangelogDiscordPictureTests(ChangelogDiscordTestCase):
    """An entry's first picture is sent as a file, never as an address."""

    def test_the_first_picture_goes_with_the_post(self):
        first = self.draw('opening.webp')
        for name in ('planner.webp', 'line.webp', 'subline.webp'):
            self.draw(name)
        self._write_notes(PICTURE_NOTES)
        _, call = self._run()
        sent = call.call_args.kwargs
        # One part holds the JSON, the other the file.
        self.assertNotIn('json', sent)
        self.assertEqual(sent['files'], {'files[0]': ('opening.webp', first, 'image/webp')})
        body = json.loads(sent['data']['payload_json'])
        self.assertEqual(body['embeds'][0]['image'], {'url': 'attachment://opening.webp'})
        self.assertEqual(
            body['attachments'], [{'id': 0, 'filename': 'opening.webp', 'description': 'The new page'}])
        self.assertEqual(
            body['embeds'][0]['description'],
            'An opening line.\n### Calculator\n- A line.\n  - A line under it.\n- Another line.',
        )

    def test_an_edit_replaces_the_picture_or_takes_it_off(self):
        self.draw('one.webp')
        self.draw('two.webp')
        self._write_notes('- One.\n  ![One](one.webp)')
        self._run()
        self._write_notes('- One.\n  ![Two](two.webp)')
        _, call = self._run()
        self.assertEqual(call.call_args.args[0], 'PATCH')
        self.assertEqual(call.call_args.kwargs['files']['files[0]'][0], 'two.webp')
        self._write_notes('- One.')
        _, call = self._run()
        self.assertEqual(call.call_args.kwargs['json']['attachments'], [])
        self.assertNotIn('image', call.call_args.kwargs['json']['embeds'][0])

    def test_a_post_without_a_picture_says_nothing_of_files(self):
        self._write_notes('- One.')
        _, call = self._run()
        self.assertNotIn('attachments', call.call_args.kwargs['json'])
        self.assertNotIn('files', call.call_args.kwargs)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class ChangelogAdminTests(CalculatorTestCase):
    """An entry written by hand goes through the same check, in the Django
    admin and in Admin mode."""

    def setUp(self):
        self.root = make_user('root', is_staff=True)
        self.root.is_superuser = True
        self.root.save(update_fields=['is_superuser'])
        self.client.force_login(self.root)
        self.entry = ChangelogEntry.objects.create(title='By hand', date=datetime.date(2026, 12, 31))
        self.url = f'/admin/calculatorapi/changelogentry/{self.entry.pk}/change/'

    def post(self, notes):
        return self.client.post(self.url, {
            'title': 'By hand', 'version': '', 'date': '2026-12-31', 'key': '', 'notes': notes,
            'changes-TOTAL_FORMS': '0', 'changes-INITIAL_FORMS': '0',
            'changes-MIN_NUM_FORMS': '0', 'changes-MAX_NUM_FORMS': '1000',
        })

    def test_the_box_is_on_the_page(self):
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'name="notes"')

    def test_saving_notes(self):
        # A browser sends a text box's line ends as CR LF.
        response = self.post(NOTES.replace('\n', '\r\n') + '\r\n')
        self.assertEqual(response.status_code, 302)
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.notes, NOTES)

    def test_bad_notes_are_refused(self):
        response = self.post('- One.\n* Two.')
        self.assertContains(response, 'notes line 2:')
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.notes, '')

    def test_a_picture_that_is_not_there_is_refused(self):
        self.assertContains(self.post('- One.\n  ![Gone](gone.webp)'), 'notes line 2: there is no picture')

    def test_admin_mode_uses_the_same_check(self):
        api, _ = auth_client(self.root)
        url = f'/site-admin/changelogentry/{self.entry.pk}'
        record = api.get(url).json()
        good = api.patch(url, {'version': record['version'], 'fields': {'notes': NOTES}}, format='json')
        self.assertEqual(good.status_code, 200, good.content[:500])
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.notes, NOTES)
        bad = api.patch(
            url, {'version': api.get(url).json()['version'], 'fields': {'notes': '* No'}}, format='json')
        self.assertEqual(bad.status_code, 400)
        self.assertIn('notes line 1:', bad.content.decode())
