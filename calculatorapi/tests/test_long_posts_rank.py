"""The extra votes a long write-up sorts by (gallery_ranking.py, "EXTRA VOTES";
notes/long-posts-boost-plan.md). The worked examples in gallery_ranking.py's and
plan_gallery.py's opening notes, number for number."""

# Every class here sits on RouteFixture's chain plus this module's own fixture.
# pylint: disable=too-many-ancestors

import datetime

from django.test import SimpleTestCase
from django.utils import timezone

from calculatorapi import gallery_ranking, plan_gallery
from calculatorapi.models import GalleryPost, GalleryVote, VoteValue
from calculatorapi.tests.factories import make_league_of_heroes
from calculatorapi.tests.test_gallery import GalleryFixture
from calculatorapi.tests.test_gallery_plan_posts import make_plan_post
from calculatorapi.tests.test_plan_gallery import PlanGalleryFixture


class ExtraVoteTests(SimpleTestCase):

    def test_the_steps(self):
        for words, votes in ((None, 0), (0, 0), (74, 0), (75, 1), (174, 1), (175, 2), (399, 2), (400, 3), (9000, 3)):
            with self.subTest(words=words):
                self.assertEqual(gallery_ranking.extra_votes(words), votes)

    def test_each_downvote_takes_one_away_as_well_as_its_own_point(self):
        self.assertEqual([gallery_ranking.rank_points(0, downs, 450) for downs in range(5)], [3, 1, -1, -3, -4])
        # Four real votes beat any amount of text.
        self.assertGreater(gallery_ranking.rank_points(4, 0, 0), gallery_ranking.rank_points(0, 0, 9000))


class TeamGalleryTests(GalleryFixture):
    """Day 7 of an event."""

    SPEC = {
        # name: (posted on day, ups, downs, words)
        "A": (1, 12, 0, 0),
        "B": (5, 4, 0, 0),
        "C": (6.5, 4, 1, 120),
        "D": (7, 0, 0, 180),
        "E": (2, 6, 9, 190),
        "G": (3, 2, 0, 180),
    }

    def setUp(self):
        super().setUp()
        self.now = timezone.now()
        voters = [self.person() for _ in range(21)]
        self.names = {}
        for index, (name, (day, ups, downs, words)) in enumerate(self.SPEC.items()):
            # One event each only because the ranking doesn't care which.
            post = self.post(self.person(), event={"league_of_heroes": make_league_of_heroes(f"L{index}")})
            GalleryPost.objects.filter(pk=post.pk).update(
                published_at=self.now - datetime.timedelta(days=7 - day), written_words=words
            )
            for position, voter in enumerate(voters[: ups + downs]):
                value = VoteValue.UP if position < ups else VoteValue.DOWN
                GalleryVote.objects.create(post=post, user=voter, value=value)
            self.names[post.pk] = name

    def order(self, sort):
        ranked = gallery_ranking.ranked(GalleryPost.objects.all(), sort, now=self.now)
        return "".join(self.names[post.pk] for post in ranked), ranked

    def test_hot_with_and_without_the_words(self):
        order, ranked = self.order("hot")
        self.assertEqual(order, "ACBDGE")
        self.assertEqual(
            {self.names[post.pk]: round(post.hot, 2) for post in ranked},
            {"A": 3.0, "B": 2.52, "C": 2.67, "D": 2.0, "E": -0.94, "G": 1.59},
        )
        # What the page shows is still the real votes.
        self.assertEqual({self.names[post.pk]: post.points for post in ranked}["D"], 0)
        GalleryPost.objects.update(written_words=None)
        self.assertEqual(self.order("hot")[0], "ACBGDE")

    def test_new_is_untouched(self):
        self.assertEqual(self.order("new")[0], "DCBGEA")


class LibraryTests(PlanGalleryFixture):
    """Eight plans in the Library, by window."""

    SPEC = {
        # name: (days since it went up, words, this week's ups, downs, older ups)
        "A": (30, 600, 2, 0, 38),
        "B": (3, 450, 0, 0, 0),
        "C": (4, 20, 2, 0, 0),
        "D": (20, 600, 0, 0, 0),
        "E": (2, 0, 4, 0, 0),
        "F": (0.1, 200, 1, 0, 0),
        "G": (2.1, 450, 0, 2, 0),
        "H": (6, 6, 0, 0, 0),
    }

    def setUp(self):
        super().setUp()
        now = timezone.now()
        voters = [self.person() for _ in range(40)]
        for name, (age, words, ups, downs, older) in self.SPEC.items():
            went_up = now - datetime.timedelta(days=age)
            post = make_plan_post(self.member(), caption=name, published_at=went_up, written_words=words)
            votes = [(VoteValue.UP, 0)] * ups + [(VoteValue.DOWN, 0)] * downs + [(VoteValue.UP, 20)] * older
            GalleryVote.objects.bulk_create([
                GalleryVote(post=post, user=voter, value=value, created_at=now - datetime.timedelta(days=days))
                for voter, (value, days) in zip(voters, votes)
            ])

    def order(self, **params):
        plan_gallery.forget_ranking()
        return "".join(row["caption"] for row in self.feed(**params).data["results"])

    def test_this_week_and_all_time_with_and_without_the_words(self):
        self.assertEqual(self.order(window="week"), "EFBCAHDG")
        self.assertEqual(self.order(window="all"), "AEFBDCHG")
        new = self.order(sort="new")
        GalleryPost.objects.update(written_words=None)
        self.assertEqual(self.order(window="week"), "ECAFBHDG")
        self.assertEqual(self.order(window="all"), "AECFBHDG")
        self.assertEqual(self.order(sort="new"), new)

    def test_the_score_on_the_page_is_the_real_votes(self):
        scores = {row["caption"]: row["stats"]["score"] for row in self.feed(window="all").data["results"]}
        self.assertEqual(scores, {"A": 40, "B": 0, "C": 2, "D": 0, "E": 4, "F": 1, "G": 0, "H": 0})
