"""How much is written in a gallery post: the counting (post_text.py), what is
counted when a post is saved (gallery.count_written_words), and the migration
that counted the posts already up. notes/long-posts-boost-plan.md."""

# Every class here sits on RouteFixture's chain plus this module's own fixture.
# pylint: disable=too-many-ancestors

import datetime
from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import SimpleTestCase
from django.utils import timezone

from calculatorapi import gallery, plan_gallery, post_text
from calculatorapi.models import GalleryPost
from calculatorapi.tests.factories import make_league_of_heroes
from calculatorapi.tests.test_plan_gallery import PlanGalleryFixture


def essay(size, start=0):
    """`size` different made-up words, all letters."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    return " ".join(
        "w" + letters[n // 676] + letters[n // 26 % 26] + letters[n % 26] for n in range(start, start + size)
    )


def count(*texts):
    return post_text.count_words(texts)


class WordCountTests(SimpleTestCase):

    def test_filler_counts_for_almost_nothing(self):
        for text, words in (
            (" ".join(["Skip this one, save for later."] * 40), 6),
            ("pull " * 2000, 1),
            ("." * 10_000, 0),
            ("100 200 300 4 5 6", 0),
            ("a b c d e f", 0),
            ("🎉 🎉 ★★★ ~~~", 0),
            (essay(63) + "\n" + essay(63), 63),
            (essay(500), 500),
        ):
            with self.subTest(text=text[:30]):
                self.assertEqual(count(text), words)

    def test_words_count_once_whatever_their_capitals_and_across_notes(self):
        self.assertEqual(count("Pull PULL pull", "pull", "Ｐｕｌｌ"), 1)
        self.assertEqual(count("take one copy", "take two"), 4)

    def test_japanese_counts_characters(self):
        # 引 く サ ポ ー ト: six characters, and the punctuation is nothing.
        self.assertEqual(count("引く引く、サポート。引く"), 6)
        self.assertEqual(count("SSR引く"), 3)

    def test_marks_are_no_words_and_the_words_inside_them_are(self):
        self.assertEqual(count("** == [[]] (()) *** ===="), 0)
        self.assertEqual(count("**Take** ==one== ((Oguri Cap)) [[Concentration]]"), 5)
        # Naming a skill on every banner is naming it once.
        self.assertEqual(count(*["[[Corner Recovery ○]]"] * 40), 2)
        self.assertEqual(count("[[Concentration]]", "Concentration", "**concentration**"), 1)

    def test_cutting_a_word_up_with_marks_earns_nothing(self):
        word = "concentration"
        for mark, end in (("[[", "]]"), ("((", "))"), ("**", "**"), ("*", "*"), ("==", "=="), ("***", "***")):
            pieces = [
                f"{word[:a]}{mark}{word[a:b]}{end}{word[b:]}"
                for a in range(1, len(word)) for b in range(a + 1, len(word))
            ]
            with self.subTest(mark=mark):
                self.assertEqual(count(" ".join(pieces)), 1)
        # Nor does a mark nobody closed, or a character nobody sees.
        self.assertEqual(count("con**centration con[[centration con\u200bcentration"), 1)

    def test_a_note_is_the_same_note_however_it_is_dressed(self):
        key = post_text.piece_key("Stop at one copy, she is only here for the CM.")
        for text in (
            "stop at ONE copy she is only here for the cm", " Stop at one copy,\nshe is only here for the CM. ",
            "**Stop** at ==one== copy, she is only here for the CM!!",
        ):
            with self.subTest(text=text):
                self.assertEqual(post_text.piece_key(text), key)
        self.assertNotEqual(post_text.piece_key("Stop at two copies, she is only here for the CM."), key)

    def test_a_known_note_is_left_out_whole(self):
        known = {post_text.piece_key("save for later")}
        self.assertEqual(post_text.count_words(["Save for later!", "take one"], known), 2)


class WrittenWordsTests(PlanGalleryFixture):
    """The number a post stores."""

    def noted(self, user, notes, **kwargs):
        """A plan by `user` posted with a note per banner."""
        plan = self.plan(user, notes=dict(enumerate(notes)), name=f"Plan {kwargs.get('caption', 'x')}")
        return self.publish(user, plan, include_notes=True, **kwargs)

    def words(self, post):
        post.refresh_from_db()
        return post.written_words

    def test_a_plan_counts_its_words_and_only_the_notes_it_shows(self):
        user = self.member()
        plan = self.plan(user, notes={0: "take one copy", 1: "take two"})
        self.assertEqual(self.words(self.publish(user, plan, strategy="Free carats", caption="Long title here")), 2)
        self.assertEqual(self.words(self.publish(user, plan, strategy="Free carats", include_notes=True)), 6)
        # Changed on an update, and no words at all is 0, never "not counted".
        self.assertEqual(self.words(self.publish(user, plan)), 0)

    def test_campaign_notes_count(self):
        snapshot = {"rows": [{"note": "one two"}, {}], "campaign_notes": [{"anniversary_event": 1, "note": "three"}]}
        self.assertEqual(post_text.pieces_of("", snapshot), ["one two", "three"])

    def test_a_copied_note_counts_only_for_whoever_posted_it_first(self):
        first = self.noted(self.member(), [essay(100), essay(20, 300)])
        copy = self.noted(self.member(), ["**" + essay(100).upper() + "**", essay(90, 500)])
        self.assertEqual((self.words(first), self.words(copy)), (120, 90))

    def test_your_own_plan_posted_twice_pays_once(self):
        user = self.member()
        plan = self.plan(user, notes={0: essay(100)})
        first = self.publish(user, plan, include_notes=True)
        second = self.publish(user, plan, include_notes=True, as_new=True)
        self.assertEqual((self.words(first), self.words(second)), (100, 0))

    def test_an_update_keeps_its_own_count(self):
        user = self.member()
        plan = self.plan(user, notes={0: essay(100)})
        self.publish(user, plan, include_notes=True)
        self.noted(self.member(), [essay(100)])
        # Neither its own earlier self nor the later copy takes anything away.
        self.assertEqual(self.words(self.publish(user, plan, include_notes=True)), 100)

    def test_a_draft_or_a_link_never_cancels_the_post_you_list(self):
        user = self.member()
        plan = self.plan(user, notes={0: essay(100)})
        self.publish(user, plan, include_notes=True, visibility="private")
        self.publish(user, plan, include_notes=True, visibility="link", as_new=True)
        listed = self.publish(user, plan, include_notes=True, as_new=True)
        self.assertEqual(self.words(listed), 100)

    def test_joining_the_library_counts_again(self):
        user = self.member()
        draft = self.noted(user, [essay(100)], visibility="private")
        self.assertEqual(self.words(draft), 100)
        self.noted(self.member(), [essay(100)])
        plan_gallery.set_visibility(user, draft, "public", confirm_public_identity=True)
        self.assertEqual(self.words(draft), 0)

    def test_a_hidden_post_is_no_rival(self):
        first = self.noted(self.member(), [essay(100)])
        GalleryPost.objects.filter(pk=first.pk).update(is_hidden=True, hidden_reason="moderator")
        self.assertEqual(self.words(self.noted(self.member(), [essay(100)])), 100)

    def test_a_team_counts_its_strategy_within_its_event(self):
        author = self.person()

        def post(user, **event):
            made, _ = gallery.publish_team(
                user, self.team(user, event=event or None), caption="caption words are free",
                strategy=essay(80), confirm_public_identity=True,
            )
            return self.words(made)

        self.assertEqual(post(author), 80)
        self.assertEqual(post(self.person()), 0)
        # The same write-up at another event shares no list with the first.
        self.assertEqual(post(author, league_of_heroes=make_league_of_heroes()), 80)
        # Posting again is not copying yourself.
        self.assertEqual(post(author), 80)

    def test_the_api_never_sends_it(self):
        post = self.noted(self.member(), [essay(100)])
        client = self.client_for(self.member())
        for response in (self.feed(), client.get(f"/gallery/posts/{post.public_id}")):
            self.assertNotIn("written_words", response.content.decode())


class FillTests(PlanGalleryFixture):
    """Migration 0217."""

    def fill(self):
        # Only the editor's connection is read; SQLite won't open one mid-test.
        import_module("calculatorapi.migrations.0217_fill_written_words").fill(
            apps, SimpleNamespace(connection=connection)
        )

    def test_it_counts_as_posting_would_have_and_only_empty_values(self):
        users = [self.member() for _ in range(5)]
        posts = [
            self.publish(users[0], self.plan(users[0], notes={0: essay(100), 1: "引く **take** one"}),
                         include_notes=True, strategy="Free carats [[Concentration]]"),
            # A copy of the first with a note of its own.
            self.publish(users[1], self.plan(users[1], notes={0: essay(100).upper(), 1: essay(80, 400)}),
                         include_notes=True),
            # A draft of the second: it takes nothing from the last one.
            self.publish(users[2], self.plan(users[2], notes={0: essay(90, 700)}),
                         include_notes=True, visibility="private"),
            self.publish(users[3], self.plan(users[3], notes={0: essay(90, 700)}), include_notes=True),
            self.post(users[4]),
        ]
        for index, post in enumerate(posts):
            GalleryPost.objects.filter(pk=post.pk).update(
                published_at=timezone.now() - datetime.timedelta(days=10 - index)
            )
        expected = [GalleryPost.objects.get(pk=post.pk).written_words for post in posts]
        self.assertEqual(expected, [107, 80, 90, 90, 0])

        GalleryPost.objects.update(written_words=None)
        self.fill()
        self.assertEqual([GalleryPost.objects.get(pk=post.pk).written_words for post in posts], expected)
        # A number that is there is left alone, and a second run does nothing.
        GalleryPost.objects.filter(pk=posts[0].pk).update(written_words=7)
        with self.assertNumQueries(1):
            self.fill()
        self.assertEqual(GalleryPost.objects.get(pk=posts[0].pk).written_words, 7)

    def test_a_database_with_no_posts_is_left_alone(self):
        with self.assertNumQueries(1):
            self.fill()
