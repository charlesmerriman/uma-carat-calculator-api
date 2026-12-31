"""The gallery layer: posts, the ranking, the public
identity block, votes, views, copies and the text filters.

The routes are tested in test_pvp_gallery.py; this module tests the rules the
routes call (gallery.py, gallery_ranking.py, public_identity.py,
gallery_moderation.py), so a rule is pinned once however many routes use it.
"""

import datetime
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import override_settings, RequestFactory
from django.utils import timezone
from rest_framework.test import APIClient

from calculatorapi import benefits, gallery, gallery_moderation, gallery_ranking, public_identity
from calculatorapi.models import (
    BlockedTerm,
    CustomUser,
    GalleryComment,
    GalleryHiddenReason,
    GalleryPost,
    GalleryPostKind,
    GalleryReport,
    GalleryReportReason,
    GalleryVote,
    PatreonSupporter,
    PatreonTier,
    PvpTeam,
    PvpTeamCard,
    PvpTeamMember,
    SupportCard,
    Uma,
    UserOshi,
    VoteValue,
)
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import make_champions_meeting, make_league_of_heroes, make_user

# The prod tiers' orders (benefits.py): Senior Class 1, Classic Class 2,
# Junior Class 3.
SENIOR, CLASSIC, JUNIOR = "Senior Class", "Classic Class", "Junior Class"


class GalleryFixture(CalculatorTestCase):  # pylint: disable=too-many-instance-attributes
    """An event, three tiers, umas of three characters plus a second outfit,
    and a full deck of cards plus one spare."""

    def setUp(self):
        self.cm = make_champions_meeting()
        self.tiers = {
            SENIOR: PatreonTier.objects.create(name=SENIOR, order=1),
            CLASSIC: PatreonTier.objects.create(name=CLASSIC, order=2),
            JUNIOR: PatreonTier.objects.create(name=JUNIOR, order=3),
        }
        self.umas = [
            Uma.objects.create(name=name, game_id=game_id, image=f"umas/{game_id}.png")
            for name, game_id in (
                ("Maruzensky", 100401),
                ("Oguri Cap", 100601),
                ("Gold Ship", 100701),
                ("Oguri Cap (Christmas)", 100602),
            )
        ]
        self.cards = [
            SupportCard.objects.create(
                name=f"Card {n}", game_id=30000 + n, image=f"support_cards/{30000 + n}.png"
            )
            for n in range(1, 8)
        ]
        self._user_count = 0

    def person(self, tier=None, *, display_name=None, active=True):
        """An account with a display name, and a pledge on `tier` if given."""
        self._user_count += 1
        user = make_user(f"person{self._user_count}")
        user.display_name = display_name or f"Trainer{self._user_count}"
        user.save()
        if tier:
            PatreonSupporter.objects.create(
                display_name=f"patron{self._user_count}",
                patreon_user_id=f"p{self._user_count}",
                linked_user=user,
                tier=self.tiers[tier],
                is_active=active,
            )
        return user

    def team(self, user, umas=None, *, cards=6, event=None):
        """A team on `event` (the CM by default), every slot filled."""
        event = event or {"champions_meeting": self.cm}
        team = PvpTeam.objects.create(user=user, **event)
        for position, uma in enumerate(umas or self.umas[:3]):
            member = PvpTeamMember.objects.create(
                team=team, position=position, uma=uma, style="front"
            )
            for slot, card in enumerate(self.cards[:cards], start=1):
                PvpTeamCard.objects.create(member=member, slot=slot, support_card=card)
        return team

    def post(self, user, **kwargs):
        """A published post by `user`, made through the real publish path."""
        post, _ = gallery.publish_team(
            user, self.team(user, **kwargs), confirm_public_identity=True
        )
        return post


class ModelConstraintTests(GalleryFixture):

    def test_a_pvp_post_needs_exactly_one_event(self):
        user = self.person()
        loh = make_league_of_heroes()
        for fields in ({}, {"champions_meeting": self.cm, "league_of_heroes": loh}):
            with self.subTest(fields=list(fields)):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    GalleryPost.objects.create(
                        author=user, kind=GalleryPostKind.PVP_TEAM, **fields
                    )

    def test_one_post_per_person_per_event_in_the_database(self):
        user = self.person()
        GalleryPost.objects.create(author=user, kind=GalleryPostKind.PVP_TEAM, champions_meeting=self.cm)
        with self.assertRaises(IntegrityError), transaction.atomic():
            GalleryPost.objects.create(
                author=user, kind=GalleryPostKind.PVP_TEAM, champions_meeting=self.cm,
                public_id="abcdefgh",
            )

    def test_a_hidden_post_says_why(self):
        user = self.person()
        with self.assertRaises(IntegrityError), transaction.atomic():
            GalleryPost.objects.create(
                author=user, kind=GalleryPostKind.PVP_TEAM, champions_meeting=self.cm,
                is_hidden=True,
            )

    def test_a_report_has_exactly_one_target(self):
        user = self.person()
        with self.assertRaises(IntegrityError), transaction.atomic():
            GalleryReport.objects.create(reporter=user, reason=GalleryReportReason.SPAM)

    def test_one_vote_per_person_per_post(self):
        post = self.post(self.person())
        voter = self.person()
        GalleryVote.objects.create(post=post, user=voter)
        with self.assertRaises(IntegrityError), transaction.atomic():
            GalleryVote.objects.create(post=post, user=voter)


class LadderTests(GalleryFixture):

    def supporter(self, tier, active=True):
        return PatreonSupporter(tier=self.tiers[tier], is_active=active)

    def test_gallery_looks_by_tier(self):
        self.assertIsNone(benefits.gallery_style_for(None))
        self.assertEqual(benefits.gallery_style_for(self.supporter(JUNIOR)), "rose")
        self.assertEqual(benefits.gallery_style_for(self.supporter(CLASSIC)), "sr")
        self.assertEqual(benefits.gallery_style_for(self.supporter(SENIOR)), "ssr")


class RankingTests(GalleryFixture):
    """The worked example from gallery_ranking.py's docstring, exactly."""

    def setUp(self):
        super().setUp()
        self.now = timezone.now()
        # Supporters among the voters: every vote counts the same now.
        up_voters = [self.person() for _ in range(10)] + [self.person(CLASSIC), self.person(SENIOR)]
        down_voters = [self.person() for _ in range(9)]
        loh = make_league_of_heroes()
        # One event per post so each author can post once; the ranking does
        # not care which event a post is on.
        events = [{"champions_meeting": self.cm}] + [
            {"league_of_heroes": event} for event in (loh, make_league_of_heroes("L2"),
                                                       make_league_of_heroes("L3"),
                                                       make_league_of_heroes("L4"))
        ]
        spec = {
            # name: (author tier, posted on day, ups, downs)
            "A": (None, 1, 12, 0),
            "B": (SENIOR, 5, 4, 0),
            "C": (None, 6.5, 4, 1),
            "D": (JUNIOR, 7, 0, 0),
            "E": (None, 2, 6, 9),
        }
        self.posts = {}
        for (name, (tier, day, ups, downs)), event in zip(spec.items(), events):
            post = self.post(self.person(tier), event=event)
            when = self.now - datetime.timedelta(days=7 - day)
            # Edited today: the ranking still ages a post from when it went up.
            GalleryPost.objects.filter(pk=post.pk).update(published_at=when, content_updated_at=self.now)
            for voter in up_voters[:ups]:
                GalleryVote.objects.create(post=post, user=voter)
            for voter in down_voters[:downs]:
                GalleryVote.objects.create(post=post, user=voter, value=VoteValue.DOWN)
            self.posts[post.pk] = name

    def order(self, sort):
        ranked = gallery_ranking.ranked(GalleryPost.objects.all(), sort, now=self.now)
        return "".join(self.posts[post.pk] for post in ranked), ranked

    def test_hot(self):
        order, ranked = self.order("hot")
        self.assertEqual(order, "ACBDE")
        hot = {self.posts[post.pk]: round(post.hot, 2) for post in ranked}
        self.assertEqual(hot, {"A": 3.0, "B": 2.52, "C": 2.67, "D": 0.0, "E": -0.94})

    def test_top_sinks_a_negative_post_below_zero(self):
        order, ranked = self.order("top")
        self.assertEqual(order, "ABCDE")
        self.assertEqual([post.points for post in ranked], [12, 4, 3, 0, -3])

    def test_new_is_by_first_posted(self):
        self.assertEqual(self.order("new")[0], "DCBEA")

    def test_a_supporter_author_gets_no_head_start(self):
        _, ranked = self.order("top")
        self.assertEqual(next(post.points for post in ranked if self.posts[post.pk] == "D"), 0)

    def test_a_blocked_voter_does_not_count(self):
        a = next(pk for pk, n in self.posts.items() if n == "A")
        voter = GalleryVote.objects.filter(post_id=a).first().user
        voter.publishing_blocked = True
        voter.save()
        _, ranked = self.order("top")
        row = next(post for post in ranked if post.pk == a)
        self.assertEqual((row.points, row.ups), (11, 11))


# Picture URLs go through default_storage, which is Spaces unless told
# otherwise; CI has no bucket, so it would fail there and pass locally.
@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class PosterBlockTests(GalleryFixture):

    def test_exactly_the_public_keys(self):
        block = public_identity.poster_block(self.person(SENIOR, display_name="Mooncake"))
        self.assertEqual(set(block), {
            "display_name", "portrait", "portrait_layers", "portrait_layers_small", "tier_name", "gallery_style",
            "creator"})
        self.assertEqual(block["display_name"], "Mooncake")
        self.assertEqual((block["tier_name"], block["gallery_style"]), (SENIOR, "ssr"))

    def test_creator_is_the_accounts_own_switch(self):
        """With or without a pledge, and whatever the tier's own switch says."""
        self.assertIs(public_identity.poster_block(self.person(SENIOR))["creator"], False)
        creator, paying = self.person(), self.person(CLASSIC)
        CustomUser.objects.filter(pk__in=[creator.pk, paying.pk]).update(
            content_creator=True, show_supporter_badge=False)
        for user in CustomUser.objects.filter(pk__in=[creator.pk, paying.pk]):
            block = public_identity.poster_block(user)
            self.assertIs(block["creator"], True)
            self.assertEqual((block["tier_name"], block["gallery_style"]), (None, None))

    def test_badge_off_hides_tier_and_look(self):
        user = self.person(CLASSIC)
        user.show_supporter_badge = False
        user.save()
        block = public_identity.poster_block(user)
        self.assertEqual((block["tier_name"], block["gallery_style"]), (None, None))

    def test_no_pledge_or_a_lapse_shows_no_tier(self):
        for user in (self.person(), self.person(JUNIOR, active=False)):
            block = public_identity.poster_block(user)
            self.assertEqual((block["tier_name"], block["gallery_style"]), (None, None))

    def test_portrait_is_the_first_favourite_with_art(self):
        user = self.person()
        UserOshi.objects.create(user=user, uma=self.umas[1], position=0)
        self.assertTrue(public_identity.poster_block(user)["portrait"].endswith("umas/100601.png"))
        self.assertIsNone(public_identity.poster_block(self.person())["portrait"])

    def test_many_at_once_matches_one_at_a_time(self):
        users = [self.person(SENIOR), self.person(), self.person(JUNIOR)]
        blocks = public_identity.poster_blocks(users + [None, users[0]])
        for user in users:
            self.assertEqual(blocks[user.pk], public_identity.poster_block(user))


class PublishTests(GalleryFixture):

    def publish(self, user, team, **kwargs):
        kwargs.setdefault("confirm_public_identity", True)
        return gallery.publish_team(user, team, **kwargs)

    def assertRefused(self, status, call, *args, **kwargs):  # pylint: disable=invalid-name
        with self.assertRaises(gallery.GalleryRefused) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.status, status)
        return caught.exception.message

    def test_the_consent_flag_must_be_literally_true(self):
        user = self.person()
        for flag in (False, "true", 1, None):
            with self.subTest(flag=flag):
                self.assertRefused(400, self.publish, user, self.team(user), confirm_public_identity=flag)

    def test_needs_a_display_name(self):
        user = self.person()
        user.display_name = ""
        user.save()
        message = self.assertRefused(400, self.publish, user, self.team(user))
        self.assertEqual(message, "Set a display name first.")

    def test_a_blocked_account_cannot_post(self):
        user = self.person()
        user.publishing_blocked = True
        user.save()
        self.assertRefused(403, self.publish, user, self.team(user))

    def test_only_your_own_team(self):
        self.assertRefused(403, self.publish, self.person(), self.team(self.person()))

    def test_the_team_must_be_complete(self):
        user = self.person()
        self.assertRefused(400, self.publish, user, self.team(user, umas=self.umas[:2]))
        PvpTeam.objects.all().delete()
        self.assertRefused(400, self.publish, user, self.team(user, cards=5))

    def _mark_debuffer(self, team, position, *, cards=0):
        """`team`'s member at `position` as the debuffer, holding `cards` cards."""
        member = team.members.get(position=position)
        member.is_debuffer = True
        member.save()
        member.cards.filter(slot__gt=cards).delete()

    def test_a_debuffer_posts_without_a_full_deck(self):
        user = self.person()
        team = self.team(user)
        self._mark_debuffer(team, 2, cards=2)
        post, created = self.publish(user, team)
        self.assertTrue(created)
        last = post.team_snapshot[2]
        self.assertTrue(last["is_debuffer"])
        self.assertEqual([card["slot"] for card in last["cards"]], [1, 2])
        # The key is there only when true (snapshot_from_team says why).
        self.assertNotIn("is_debuffer", post.team_snapshot[0])
        PvpTeam.objects.all().delete()
        team = self.team(user)
        self._mark_debuffer(team, 0)
        _post, _ = self.publish(user, team)

    def test_an_uma_that_isnt_the_debuffer_still_needs_six_cards(self):
        user = self.person()
        team = self.team(user)
        self._mark_debuffer(team, 0)
        PvpTeamCard.objects.filter(member__team=team, member__position=1, slot=6).delete()
        message = self.assertRefused(400, self.publish, user, team)
        self.assertEqual(message, "Fill all six card slots for every uma that isn't a debuffer before posting.")

    def test_a_post_from_before_the_flag_reposts_unchanged(self):
        """A snapshot stored before the flag has no key; posting the same team
        again is not an edit. Marking a debuffer is one, and keeps the picture."""
        user = self.person()
        team = self.team(user)
        post, _ = self.publish(user, team)
        old = [{key: value for key, value in member.items() if key != "is_debuffer"} for member in post.team_snapshot]
        GalleryPost.objects.filter(pk=post.pk).update(team_snapshot=old)
        before = post.content_updated_at
        again, _ = self.publish(user, team)
        self.assertEqual(again.content_updated_at, before)
        team.members.filter(position=1).update(is_debuffer=True)
        marked, _ = self.publish(user, team)
        self.assertGreater(marked.content_updated_at, before)
        self.assertEqual(marked.preview_version, post.preview_version)

    def test_a_copy_keeps_the_debuffer(self):
        user = self.person()
        team = self.team(user)
        self._mark_debuffer(team, 1)
        post, _ = self.publish(user, team)
        request = RequestFactory().post("/")
        request.user = self.person()
        copied = gallery.copy_snapshot(request, post)
        self.assertEqual([member.get("is_debuffer", False) for member in copied], [False, True, False])
        self.assertEqual(copied[1]["cards"], [])

    def test_two_outfits_of_one_character_are_refused(self):
        user = self.person()
        team = self.team(user, umas=[self.umas[0], self.umas[1], self.umas[3]])
        self.assertRefused(400, self.publish, user, team)

    def test_caption_filters(self):
        user = self.person()
        BlockedTerm.objects.create(term="Rude")
        for caption in ("x" * 141, "join https://spam.example", "so RUDE", "discord.gg/abc"):
            with self.subTest(caption=caption):
                self.assertRefused(400, self.publish, user, self.team(user), caption=caption)
                PvpTeam.objects.all().delete()

    def test_strategy_filters_name_the_strategy(self):
        user = self.person()
        BlockedTerm.objects.create(term="Rude")
        for strategy in ("x" * 2001, "see https://spam.example", "so RUDE"):
            with self.subTest(strategy=strategy):
                with self.assertRaises(gallery.GalleryRefused) as caught:
                    self.publish(user, self.team(user), strategy=strategy)
                self.assertEqual(caught.exception.status, 400)
                self.assertEqual(caught.exception.field, "strategy")
                PvpTeam.objects.all().delete()

    def test_the_strategy_is_trimmed_and_keeps_its_line_breaks(self):
        user = self.person()
        post, _ = self.publish(user, self.team(user), strategy="  Line one\n\nLine two  ")
        self.assertEqual(post.strategy, "Line one\n\nLine two")
        post, _ = self.publish(user, self.team(user), strategy="x" * 2000)
        self.assertEqual(len(post.strategy), 2000)

    def test_changing_only_the_words_keeps_the_votes_and_the_place(self):
        user = self.person()
        team = self.team(user)
        post, _ = self.publish(user, team, caption="Old", strategy="Old plan")
        GalleryVote.objects.create(post=post, user=self.person())
        before = post.content_updated_at
        again, created = self.publish(user, team, caption="New", strategy="New plan")
        self.assertFalse(created)
        self.assertEqual((again.caption, again.strategy), ("New", "New plan"))
        self.assertEqual(again.votes.count(), 1)
        self.assertEqual(again.content_updated_at, before)
        # One card is a different team: the votes stay (the team, 2026-10-26),
        # and the post is marked edited.
        PvpTeamCard.objects.filter(member__team=team, slot=6).update(support_card=self.cards[6])
        changed, _ = self.publish(user, team, caption="New", strategy="New plan")
        self.assertEqual(changed.votes.count(), 1)
        self.assertGreater(changed.content_updated_at, before)
        self.assertGreater(changed.content_updated_at, changed.published_at)

    def test_the_snapshot_is_frozen(self):
        user = self.person()
        team = self.team(user)
        post, created = self.publish(user, team, caption="  Runaway blocker  ")
        self.assertTrue(created)
        self.assertEqual(post.caption, "Runaway blocker")
        self.assertEqual([m["uma"] for m in post.team_snapshot], [u.id for u in self.umas[:3]])
        self.assertEqual(len(post.team_snapshot[0]["cards"]), 6)
        team.members.filter(position=2).update(style="late")
        post.refresh_from_db()
        self.assertEqual(post.team_snapshot[2]["style"], "front")

    def test_posting_again_replaces_the_copy_and_keeps_the_votes(self):
        user = self.person()
        post, _ = self.publish(user, self.team(user))
        GalleryVote.objects.create(post=post, user=self.person())
        before = post.content_updated_at
        version = post.preview_version
        other = self.team(user, umas=[self.umas[2], self.umas[1], self.umas[0]])
        again, created = self.publish(user, other)
        self.assertFalse(created)
        self.assertEqual(again.public_id, post.public_id)
        self.assertEqual(GalleryPost.objects.count(), 1)
        self.assertEqual(again.votes.count(), 1)
        self.assertGreater(again.content_updated_at, before)
        self.assertNotEqual(again.preview_version, version)
        self.assertEqual(again.source_team, other)

    def test_a_card_only_change_keeps_the_preview_version(self):
        user = self.person()
        team = self.team(user)
        post, _ = self.publish(user, team)
        PvpTeamCard.objects.filter(member__team=team, slot=6).update(support_card=self.cards[6])
        again, _ = self.publish(user, team)
        self.assertEqual(again.preview_version, post.preview_version)

    def test_reposting_does_not_unhide(self):
        user = self.person()
        post, _ = self.publish(user, self.team(user))
        GalleryPost.objects.filter(pk=post.pk).update(
            is_hidden=True, hidden_reason=GalleryHiddenReason.MODERATOR
        )
        again, _ = self.publish(user, self.team(user))
        self.assertTrue(again.is_hidden)


class ReadTests(GalleryFixture):

    def test_hidden_and_blocked_posts_are_not_visible(self):
        visible = self.post(self.person())
        hidden = self.post(self.person())
        GalleryPost.objects.filter(pk=hidden.pk).update(
            is_hidden=True, hidden_reason=GalleryHiddenReason.REPORTS
        )
        blocked_author = self.person()
        blocked = self.post(blocked_author)
        blocked_author.publishing_blocked = True
        blocked_author.save()
        self.assertEqual(list(gallery.visible_posts()), [visible])
        for post in (hidden, blocked):
            with self.assertRaises(GalleryPost.DoesNotExist):
                gallery.get_post(post.public_id)
            self.assertEqual(gallery.get_post(post.public_id, post.author), post)

    def test_a_snapshot_drops_what_left_the_catalogue(self):
        post = self.post(self.person())
        self.cards[5].delete()
        self.umas[2].delete()
        shown = gallery.snapshot_for_display(post.team_snapshot)
        self.assertEqual([m["uma"] for m in shown], [self.umas[0].id, self.umas[1].id])
        self.assertEqual(len(shown[0]["cards"]), 5)


class VoteTests(GalleryFixture):

    def test_votes_are_idempotent_and_reversible(self):
        post = self.post(self.person())
        voter = self.person()
        gallery.vote(voter, post)
        gallery.vote(voter, post)
        self.assertEqual(gallery.tally(post.votes), (1, 0))
        gallery.unvote(voter, post)
        gallery.unvote(voter, post)
        self.assertEqual(gallery.tally(post.votes), (0, 0))

    def test_switching_keeps_one_vote(self):
        post = self.post(self.person())
        voter = self.person()
        gallery.vote(voter, post, VoteValue.UP)
        gallery.vote(voter, post, VoteValue.DOWN)
        self.assertEqual(GalleryVote.objects.filter(post=post).count(), 1)
        self.assertEqual(gallery.tally(post.votes), (0, 1))

    def test_a_post_at_minus_ten_tells_the_moderators_once(self):
        post = self.post(self.person())
        voters = [self.person() for _ in range(11)]
        with mock.patch.object(gallery.discord_messages, "send") as send:
            for voter in voters[:9]:
                gallery.vote(voter, post, VoteValue.DOWN)
            send.assert_not_called()
            gallery.vote(voters[9], post, VoteValue.DOWN)
            send.assert_called_once()
            key, _ = send.call_args.args
            self.assertEqual(key, f"downvoted:post:{post.pk}")
            content = send.call_args.kwargs["content"]
            self.assertIn("down to -10 (0 up, 10 down)", content)
            self.assertIn(f"/post/{post.public_id}", content)
            self.assertNotIn(post.caption or "\0", content)
            # Lower still: send() is asked again, and its key makes it a no-op.
            gallery.vote(voters[10], post, VoteValue.DOWN)
            self.assertEqual({call.args[0] for call in send.call_args_list}, {key})

    def test_an_upvote_never_alerts(self):
        post = self.post(self.person())
        with mock.patch.object(gallery.discord_messages, "send") as send:
            gallery.vote(self.person(), post, VoteValue.UP)
        send.assert_not_called()

    def test_not_on_your_own_post_and_not_when_blocked(self):
        author = self.person()
        post = self.post(author)
        blocked = self.person()
        blocked.publishing_blocked = True
        blocked.save()
        for user in (author, blocked):
            with self.assertRaises(gallery.GalleryRefused) as caught:
                gallery.vote(user, post)
            self.assertEqual(caught.exception.status, 403)


class ViewAndCopyTests(GalleryFixture):

    def setUp(self):
        super().setUp()
        self.factory = RequestFactory()
        self.author = self.person()
        self.post_row = self.post(self.author)

    def request(self, user=None, ip="203.0.113.5", agent="Mozilla/5.0"):
        request = self.factory.post("/", REMOTE_ADDR=ip, HTTP_USER_AGENT=agent)
        request.user = user or _Anonymous()
        return request

    def views(self):
        self.post_row.refresh_from_db()
        return self.post_row.view_count

    def test_once_per_viewer_per_day(self):
        viewer = self.person()
        self.assertTrue(gallery.record_view(self.request(viewer), self.post_row))
        self.assertFalse(gallery.record_view(self.request(viewer), self.post_row))
        self.assertTrue(gallery.record_view(self.request(), self.post_row))
        self.assertFalse(gallery.record_view(self.request(), self.post_row))
        self.assertTrue(gallery.record_view(self.request(ip="198.51.100.9"), self.post_row))
        self.assertEqual(self.views(), 3)

    def test_not_the_author_and_not_a_crawler(self):
        self.assertFalse(gallery.record_view(self.request(self.author), self.post_row))
        bot = "Mozilla/5.0 (compatible; Discordbot/2.0; +https://discordapp.com)"
        self.assertFalse(gallery.record_view(self.request(agent=bot), self.post_row))
        self.assertEqual(self.views(), 0)

    def test_a_copy_counts_unless_it_is_the_authors(self):
        team = gallery.copy_snapshot(self.request(self.person()), self.post_row)
        gallery.copy_snapshot(self.request(self.author), self.post_row)
        self.post_row.refresh_from_db()
        self.assertEqual(self.post_row.copy_count, 1)
        self.assertEqual(len(team), 3)


class _Anonymous:  # pylint: disable=too-few-public-methods
    is_authenticated = False
    pk = None


class TextFilterTests(CalculatorTestCase):

    def refused(self, text):
        try:
            gallery_moderation.check_text(text)
        except gallery_moderation.TextRefused as refusal:
            return str(refusal)
        return None

    def test_links_are_refused(self):
        for text in ("see http://x.io", "HTTPS://X.IO", "www.example.com", "discord.gg/abc",
                     "discord.com/invite/abc", "dsc.gg/abc"):
            with self.subTest(text=text):
                self.assertEqual(self.refused(text), gallery_moderation.LINKS_REFUSED)
        for text in ("v1.12 is out", "Mr.C.B. on the turf", "Pace 2.0"):
            with self.subTest(text=text):
                self.assertIsNone(self.refused(text))

    def test_bare_shortener_links_are_refused(self):
        # Spam that drops the https:// (pull-plan-database-plan-2.md, Design D).
        for text in ("join t.me/freecarats", "BIT.LY/abc", "tinyurl.com/x", "linktr.ee/me",
                     "cutt.ly/a", "is.gd/a", "goo.gl/a"):
            with self.subTest(text=text):
                self.assertEqual(self.refused(text), gallery_moderation.LINKS_REFUSED)
        # Only the named hosts, and only with their slash.
        for text in ("bit.lyrics", "at.me/you", "t.media is fine", "bit.ly", "Mr.Taiki"):
            with self.subTest(text=text):
                self.assertIsNone(self.refused(text))

    def test_blocked_terms_whole_word_by_default(self):
        BlockedTerm.objects.create(term="Ass")
        self.assertEqual(self.refused("what an ASS"), gallery_moderation.TERMS_REFUSED)
        self.assertIsNone(self.refused("a class act, with good passing"))

    def test_blocked_terms_anywhere(self):
        BlockedTerm.objects.create(term="scam", match="anywhere")
        self.assertEqual(self.refused("SCAMMERS here"), gallery_moderation.TERMS_REFUSED)

    def test_look_alikes_and_invisible_characters_are_folded(self):
        BlockedTerm.objects.create(term="bad")
        for text in ("ＢＡＤ team", "b\u200bad team", "B\u00adAD"):
            with self.subTest(text=text):
                self.assertEqual(self.refused(text), gallery_moderation.TERMS_REFUSED)

    def test_terms_are_stored_normalised(self):
        self.assertEqual(BlockedTerm.objects.create(term="  ＢＡＤ ").term, "bad")


class CommentTests(GalleryFixture):

    def setUp(self):
        super().setUp()
        self.author = self.person()
        self.post_row = self.post(self.author)
        self.commenter = self.person()

    def test_needs_a_name_and_not_blocked(self):
        nameless = self.person()
        nameless.display_name = ""
        nameless.save()
        blocked = self.person()
        blocked.publishing_blocked = True
        blocked.save()
        for user, status in ((nameless, 400), (blocked, 403)):
            with self.assertRaises(gallery.GalleryRefused) as caught:
                gallery.add_comment(user, self.post_row, "Nice team")
            self.assertEqual(caught.exception.status, status)

    def test_text_rules(self):
        BlockedTerm.objects.create(term="rude")
        for body in ("", "   ", "x" * 501, "so rude", "see www.example.com"):
            with self.subTest(body=body):
                with self.assertRaises(gallery.GalleryRefused):
                    gallery.add_comment(self.commenter, self.post_row, body)

    def test_the_same_text_twice_in_a_day_is_refused(self):
        gallery.add_comment(self.commenter, self.post_row, "Great team")
        other = self.post(self.person())
        with self.assertRaises(gallery.GalleryRefused) as caught:
            gallery.add_comment(self.commenter, other, "Great team")
        self.assertEqual(caught.exception.message, "You've already posted that comment.")

    def test_one_level_of_replies(self):
        top = gallery.add_comment(self.commenter, self.post_row, "Top")
        reply = gallery.add_comment(self.author, self.post_row, "Reply", top.pk)
        deeper = gallery.add_comment(self.person(), self.post_row, "Reply to the reply", reply.pk)
        self.assertEqual(reply.parent, top)
        self.assertEqual(deeper.parent, top)

    def test_a_reply_to_a_comment_on_another_post_is_refused(self):
        elsewhere = gallery.add_comment(self.commenter, self.post(self.person()), "Elsewhere")
        with self.assertRaises(gallery.GalleryRefused):
            gallery.add_comment(self.author, self.post_row, "Reply", elsewhere.pk)

    def test_edit_marks_it_edited(self):
        comment = gallery.add_comment(self.commenter, self.post_row, "First")
        gallery.edit_comment(comment, "Second")
        comment.refresh_from_db()
        self.assertEqual((comment.body, comment.edited_at is not None), ("Second", True))

    def test_delete_with_and_without_replies(self):
        lonely = gallery.add_comment(self.commenter, self.post_row, "Lonely")
        gallery.delete_comment(lonely)
        self.assertFalse(GalleryComment.objects.filter(pk=lonely.pk).exists())
        answered = gallery.add_comment(self.commenter, self.post_row, "Answered")
        gallery.add_comment(self.author, self.post_row, "Answer", answered.pk)
        gallery.delete_comment(answered)
        answered.refresh_from_db()
        self.assertEqual((answered.is_deleted, answered.body, answered.author), (True, "", None))

    def test_the_thread_shows_states_to_the_right_people(self):
        visible = gallery.add_comment(self.commenter, self.post_row, "Visible")
        hidden = gallery.add_comment(self.person(), self.post_row, "Hidden, no replies")
        GalleryComment.objects.filter(pk=hidden.pk).update(
            is_hidden=True, hidden_reason=GalleryHiddenReason.REPORTS
        )
        removed = gallery.add_comment(self.person(), self.post_row, "Removed, with a reply")
        gallery.add_comment(self.author, self.post_row, "A reply", removed.pk)
        GalleryComment.objects.filter(pk=removed.pk).update(
            is_hidden=True, hidden_reason=GalleryHiddenReason.MODERATOR
        )
        states = {c.pk: state for c, state, _ in gallery.thread(self.post_row)}
        self.assertEqual(states, {visible.pk: "visible", removed.pk: "removed"})
        own = {c.pk: state for c, state, _ in gallery.thread(self.post_row, hidden.author)}
        self.assertEqual(own[hidden.pk], "under_review")


class ReportTests(GalleryFixture):

    def setUp(self):
        super().setUp()
        self.author = self.person()
        self.post_row = self.post(self.author)

    def report(self, user=None, **target):
        target = target or {"post": self.post_row}
        return gallery.report(user or self.person(), reason=GalleryReportReason.SPAM, **target)

    def test_not_your_own_and_not_twice(self):
        with self.assertRaises(gallery.GalleryRefused):
            self.report(self.author)
        reporter = self.person()
        self.report(reporter)
        with self.assertRaises(gallery.GalleryRefused) as caught:
            self.report(reporter)
        self.assertEqual(caught.exception.status, 409)

    def test_three_people_hide_it(self):
        self.report()
        self.report()
        self.post_row.refresh_from_db()
        self.assertFalse(self.post_row.is_hidden)
        self.report()
        self.post_row.refresh_from_db()
        self.assertEqual((self.post_row.is_hidden, self.post_row.hidden_reason), (True, "reports"))

    def test_comments_hide_too(self):
        comment = gallery.add_comment(self.person(), self.post_row, "Spam spam")
        for _ in range(3):
            self.report(comment=comment)
        comment.refresh_from_db()
        self.assertTrue(comment.is_hidden)

    def test_keep_restores_and_closes(self):
        for _ in range(3):
            self.report()
        moderator = make_user("mod", is_staff=True)
        gallery_moderation.keep(self.post_row, moderator)
        self.post_row.refresh_from_db()
        self.assertFalse(self.post_row.is_hidden)
        self.assertFalse(self.post_row.reports.filter(resolved_at__isnull=True).exists())
        self.assertEqual(set(self.post_row.reports.values_list("resolution", flat=True)), {"kept"})

    def test_remove_and_block(self):
        self.report()
        moderator = make_user("mod", is_staff=True)
        gallery_moderation.block_author(self.post_row, moderator)
        self.post_row.refresh_from_db()
        self.author.refresh_from_db()
        self.assertEqual(self.post_row.hidden_reason, "moderator")
        self.assertTrue(self.author.publishing_blocked)
        self.assertEqual(self.post_row.reports.get().resolved_by, moderator)


class EraseTests(GalleryFixture):

    def test_erase_users(self):
        leaving = self.person()
        staying = self.person()
        their_post = self.post(leaving)
        other_post = self.post(staying)
        GalleryVote.objects.create(post=other_post, user=leaving)
        lonely = gallery.add_comment(leaving, other_post, "Lonely")
        answered = gallery.add_comment(leaving, other_post, "Answered")
        reply_kept = gallery.add_comment(staying, other_post, "Kept reply", answered.pk)
        their_reply = gallery.add_comment(leaving, other_post, "Their reply", answered.pk)
        filed = gallery.report(leaving, reason=GalleryReportReason.OTHER, post=other_post)

        gallery.erase_users([leaving])

        self.assertFalse(GalleryPost.objects.filter(pk=their_post.pk).exists())
        self.assertFalse(GalleryVote.objects.filter(user=leaving).exists())
        self.assertFalse(GalleryComment.objects.filter(pk__in=[lonely.pk, their_reply.pk]).exists())
        answered.refresh_from_db()
        self.assertEqual((answered.is_deleted, answered.body, answered.author), (True, "", None))
        self.assertTrue(GalleryComment.objects.filter(pk=reply_kept.pk).exists())
        filed.refresh_from_db()
        self.assertIsNone(filed.reporter)

    def test_account_deletion_erases_first(self):
        leaving = self.person()
        other_post = self.post(self.person())
        answered = gallery.add_comment(leaving, other_post, "Answered")
        gallery.add_comment(self.person(), other_post, "Reply", answered.pk)
        client = APIClient()
        client.force_authenticate(leaving)
        self.assertEqual(client.delete("/account").status_code, 204)
        answered.refresh_from_db()
        self.assertEqual((answered.body, answered.is_deleted), ("", True))

    def test_purge_erases_the_gallery(self):
        leaving = self.person()
        self.post(leaving)
        call_command("purge_user_pii", "--no-input", stdout=StringIO())
        self.assertFalse(GalleryPost.objects.exists())
