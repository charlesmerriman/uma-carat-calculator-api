"""The PvP Gallery's filters (gallery_filters.py), through the feed's route:
each one, several together, the choices each has left to offer, and what must
never be matched, counted or offered (a hidden post, a tier its poster hides).

The uma filter's older tests are in test_pvp_gallery.py (FeedTests).
"""

from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from calculatorapi import gallery, public_identity
from calculatorapi.models import GalleryHiddenReason, GalleryPost, PatreonSupporter, SupportCard
from calculatorapi.tests.factories import auth_client, make_league_of_heroes
from calculatorapi.tests.test_gallery import CLASSIC, JUNIOR, SENIOR, GalleryFixture
from calculatorapi.tests.test_pvp_gallery import FORBIDDEN, all_keys


class FilterFixture(GalleryFixture):

    def feed(self, client=None, **params):
        return (client or APIClient()).get(f"/pvp-gallery/cm/{self.cm.id}", params)

    def publish(self, user, *, umas=None, styles=("front", "front", "front"), cards=None):
        """A post whose umas run `styles`, each with the deck `cards` (the
        first six by default)."""
        team = self.team(user, umas)
        for member, style in zip(team.members.order_by("position"), styles):
            member.style = style
            member.save()
            for slot, card in zip(member.cards.order_by("slot"), cards or self.cards[:6]):
                slot.support_card = card
                slot.save()
        post, _ = gallery.publish_team(user, team, confirm_public_identity=True)
        return post

    def found(self, **params):
        """The posts a filter finds, as a set of public ids."""
        data = self.feed(**params).data
        self.assertEqual(data["count"], len(data["results"]))
        return {row["public_id"] for row in data["results"]}

    def card_counts(self, **params):
        return {row["support_card"]: row["count"] for row in self.feed(**params).data["cards"]}

    def uma_counts(self, **params):
        return {row["uma"]: row["count"] for row in self.feed(**params).data["umas"]}

    def publish_win(self, winner, user=None, **kwargs):
        """A post that shows `winner` won the Finals. Written straight to the
        post: how a win gets there is test_gallery_wins.py's."""
        post = self.publish(user or self.person(), **kwargs)
        GalleryPost.objects.filter(pk=post.pk).update(winning_uma=winner, winning_group="A")
        return post

    def style_counts(self, **params):
        return {(row["style"], row["at_least"]): row["count"] for row in self.feed(**params).data["styles"]}


class CardFilterTests(FilterFixture):

    def test_finds_the_teams_that_use_the_card(self):
        plain = self.publish(self.person())
        # The seventh card, in the borrowed slot of every deck.
        borrowing = self.publish(self.person(), cards=[*self.cards[:5], self.cards[6]])
        self.assertEqual(self.found(card=self.cards[5].id), {plain.public_id})
        self.assertEqual(self.found(card=self.cards[6].id), {borrowing.public_id})
        self.assertEqual(self.found(card=self.cards[0].id), {plain.public_id, borrowing.public_id})

    def test_offers_only_cards_in_use_once_a_team_the_most_used_first(self):
        unused = SupportCard.objects.create(name="Unused", game_id=39999)
        self.publish(self.person())
        self.publish(self.person(), cards=[*self.cards[:5], self.cards[6]])
        rows = self.feed().data["cards"]
        self.assertEqual(rows, [
            *({"support_card": card.id, "count": 2} for card in self.cards[:5]),
            {"support_card": self.cards[5].id, "count": 1},
            {"support_card": self.cards[6].id, "count": 1},
        ])
        self.assertNotIn(unused.id, [row["support_card"] for row in rows])

    def test_a_card_gone_from_the_catalogue_is_not_offered(self):
        self.publish(self.person())
        gone = self.cards[0].id
        self.cards[0].delete()
        self.assertNotIn(gone, self.card_counts())
        self.assertEqual(self.found(card=gone), set())

    def test_unreadable_is_no_filter_and_unknown_finds_nothing(self):
        post = self.publish(self.person())
        self.assertEqual(self.found(card="kitasan"), {post.public_id})
        self.assertEqual(self.found(card=999_999), set())


class StyleMixTests(FilterFixture):

    def setUp(self):
        super().setUp()
        self.two_front = self.publish(self.person(), styles=("front", "front", "late")).public_id
        self.spread = self.publish(self.person(), styles=("front", "pace", "late")).public_id
        self.all_end = self.publish(self.person(), styles=("end", "end", "end")).public_id

    def test_a_team_has_at_least_that_many_of_each(self):
        self.assertEqual(self.found(styles="front"), {self.two_front, self.spread})
        self.assertEqual(self.found(styles="front,front"), {self.two_front})
        self.assertEqual(self.found(styles="front,front,late"), {self.two_front})
        self.assertEqual(self.found(styles="late,front"), {self.two_front, self.spread})
        self.assertEqual(self.found(styles="end,end,end"), {self.all_end})
        self.assertEqual(self.found(styles="front,end"), set())

    def test_words_that_are_no_style_are_ignored(self):
        self.assertEqual(self.found(styles="everyone,,sideways"), {self.two_front, self.spread, self.all_end})
        self.assertEqual(self.found(styles="front,sideways"), {self.two_front, self.spread})

    def test_offers_each_count_that_finds_something(self):
        self.assertEqual(self.style_counts(), {
            ("front", 1): 2, ("front", 2): 1, ("pace", 1): 1, ("late", 1): 2,
            ("end", 1): 1, ("end", 2): 1, ("end", 3): 1,
        })

    def test_the_offer_keeps_the_rest_of_the_mix(self):
        # With two Front asked for: Late still finds a team, Pace and End no
        # longer do, and Front can still be changed to any count that works.
        self.assertEqual(
            self.style_counts(styles="front,front"),
            {("front", 1): 2, ("front", 2): 1, ("late", 1): 1},
        )


class SupporterFilterTests(FilterFixture):

    def test_all_supporters_or_one_tier(self):
        senior = self.publish(self.person(SENIOR)).public_id
        junior = self.publish(self.person(JUNIOR)).public_id
        self.publish(self.person())
        self.assertEqual(self.found(supporters="all"), {senior, junior})
        self.assertEqual(self.found(supporters=SENIOR), {senior})
        self.assertEqual(self.found(supporters=CLASSIC), set())
        self.assertEqual(len(self.found(supporters="")), 3)

    def test_a_tier_that_does_not_show_is_never_matched_or_counted(self):
        shown = self.publish(self.person(CLASSIC))
        hides_it = self.person(SENIOR)
        hides_it.show_supporter_badge = False
        hides_it.save()
        self.publish(hides_it)
        self.publish(self.person(JUNIOR, active=False))
        no_tier = self.person(JUNIOR)
        PatreonSupporter.objects.filter(linked_user=no_tier).update(tier=None)
        self.publish(no_tier)
        data = self.feed(supporters="all").data
        self.assertEqual([row["public_id"] for row in data["results"]], [shown.public_id])
        self.assertEqual(data["supporters"], {
            "count": 1, "tiers": [{"tier_name": CLASSIC, "gallery_style": "sr", "count": 1}],
        })
        self.assertEqual(self.found(supporters=SENIOR), set())

    def test_the_filter_agrees_with_every_row_chip(self):
        for tier in (SENIOR, CLASSIC, JUNIOR, None):
            for badge in (True, False):
                for active in (True, False):
                    user = self.person(tier, active=active)
                    user.show_supporter_badge = badge
                    user.save()
                    block = public_identity.poster_block(user)
                    user.refresh_from_db()
                    with self.subTest(tier=tier, badge=badge, active=active):
                        self.assertEqual(
                            public_identity.shown_tier(user), (block["tier_name"], block["gallery_style"])
                        )

    def test_the_tiers_come_by_how_many_teams_have_them(self):
        # Junior is the lowest tier and leads: nothing here says which is higher.
        self.publish(self.person(SENIOR))
        for _ in range(2):
            self.publish(self.person(JUNIOR))
        tiers = self.feed().data["supporters"]["tiers"]
        self.assertEqual([(row["tier_name"], row["count"]) for row in tiers], [(JUNIOR, 2), (SENIOR, 1)])
        self.assertFalse(all_keys(self.feed().data) & FORBIDDEN)


class WonFilterTests(FilterFixture):
    """Three teams of Maruzensky, Oguri Cap and Gold Ship: one Maruzensky won,
    one Oguri Cap won, one showing no win."""

    def setUp(self):
        super().setUp()
        self.maruzensky, self.oguri, self.gold_ship = self.umas[:3]
        self.by_maruzensky = self.publish_win(
            self.maruzensky, self.person(SENIOR), styles=("front", "pace", "late"),
        ).public_id
        self.by_oguri = self.publish_win(
            self.oguri, self.person(JUNIOR), styles=("front", "front", "end"),
            cards=[*self.cards[:5], self.cards[6]],
        ).public_id
        self.no_win = self.publish(self.person(CLASSIC), styles=("end", "end", "end")).public_id

    def test_alone_it_finds_every_winning_team(self):
        self.assertEqual(self.found(won="1"), {self.by_maruzensky, self.by_oguri})

    def test_with_an_uma_she_is_the_one_who_won(self):
        self.assertEqual(self.found(won="1", uma=self.maruzensky.id), {self.by_maruzensky})
        self.assertEqual(self.found(won="1", uma=self.oguri.id), {self.by_oguri})
        # On both winning teams, and won with neither.
        self.assertEqual(self.found(won="1", uma=self.gold_ship.id), set())

    def test_the_umas_offered_are_the_winners(self):
        wins = {self.maruzensky.id: 1, self.oguri.id: 1}
        self.assertEqual(self.uma_counts(won="1"), wins)
        # Whoever is picked, so she can be changed for another winner.
        for uma in (self.maruzensky, self.gold_ship):
            self.assertEqual(self.uma_counts(won="1", uma=uma.id), wins)
        # Off, everyone on a team is offered as before.
        self.assertEqual(self.uma_counts(), {uma.id: 3 for uma in self.umas[:3]})

    def test_the_other_choices_are_counted_over_the_winning_teams(self):
        data = self.feed(won="1").data
        self.assertEqual({row["support_card"]: row["count"] for row in data["cards"]}, {
            **{card.id: 2 for card in self.cards[:5]}, self.cards[5].id: 1, self.cards[6].id: 1,
        })
        self.assertEqual(self.style_counts(won="1"), {
            ("front", 1): 2, ("front", 2): 1, ("pace", 1): 1, ("late", 1): 1, ("end", 1): 1,
        })
        self.assertEqual({row["tier_name"] for row in data["supporters"]["tiers"]}, {SENIOR, JUNIOR})
        # With an uma, over the ones she won. The whole team still counts.
        self.assertEqual(
            self.style_counts(won="1", uma=self.maruzensky.id), {("front", 1): 1, ("pace", 1): 1, ("late", 1): 1},
        )

    def test_the_count_is_what_turning_it_on_finds(self):
        for params, count in (
            ({}, 2),
            ({"uma": self.maruzensky.id}, 1),
            ({"uma": self.gold_ship.id}, 0),
            ({"card": self.cards[6].id}, 1),
            ({"uma": self.maruzensky.id, "card": self.cards[6].id}, 0),
            ({"styles": "front,front"}, 1),
            ({"styles": "end,end"}, 0),
            ({"supporters": "all"}, 2),
            ({"supporters": SENIOR}, 1),
            ({"supporters": CLASSIC}, 0),
        ):
            with self.subTest(params=params):
                self.assertEqual(self.feed(**params).data["won"], count)
                on = self.feed(**params, won="1").data
                self.assertEqual((on["won"], on["count"]), (count, count))

    def test_every_choice_offered_finds_its_count(self):
        for base in ({}, {"uma": self.maruzensky.id}, {"styles": "front"}, {"supporters": "all"}):
            base = {**base, "won": "1"}
            data = self.feed(**base).data
            offered = [
                *(({"uma": row["uma"]}, row["count"]) for row in data["umas"]),
                *(({"card": row["support_card"]}, row["count"]) for row in data["cards"]),
                *(({"styles": ",".join([row["style"]] * row["at_least"])}, row["count"])
                  for row in data["styles"] if "styles" not in base),
                *(({"supporters": row["tier_name"]}, row["count"]) for row in data["supporters"]["tiers"]),
            ]
            self.assertTrue(offered)
            for choice, count in offered:
                with self.subTest(base=base, choice=choice):
                    self.assertEqual(len(self.found(**{**base, **choice})), count)

    def test_any_other_value_is_no_filter(self):
        everything = self.feed().data
        for value in ("0", "", "true", "2", "11", " 1", "yes"):
            with self.subTest(value=value):
                self.assertEqual(self.feed(won=value).data, everything)

    def test_a_winner_gone_from_the_catalogue_is_no_win(self):
        gone = self.maruzensky.id
        self.maruzensky.delete()
        self.assertEqual(self.found(won="1"), {self.by_oguri})
        self.assertEqual(self.found(won="1", uma=gone), set())
        self.assertEqual(self.uma_counts(won="1"), {self.oguri.id: 1})
        self.assertEqual(self.feed().data["won"], 1)

    def test_a_hidden_posts_win_is_not_counted(self):
        GalleryPost.objects.filter(public_id=self.by_oguri).update(
            is_hidden=True, hidden_reason=GalleryHiddenReason.REPORTS,
        )
        self.assertEqual(self.feed().data["won"], 1)
        self.assertEqual(self.uma_counts(won="1"), {self.maruzensky.id: 1})

    def test_a_league_of_heroes_answers_none(self):
        loh = make_league_of_heroes()
        user = self.person()
        gallery.publish_team(
            user, self.team(user, event={"league_of_heroes": loh}), confirm_public_identity=True,
        )
        for params, count in (({}, 1), ({"won": "1"}, 0)):
            data = APIClient().get(f"/pvp-gallery/loh/{loh.id}", params).data
            self.assertEqual((data["count"], data["won"]), (count, 0))

    def test_the_answer_has_the_same_keys_on_and_off(self):
        keys = {
            "count", "sort", "limit", "has_more", "results", "umas", "cards", "styles", "supporters", "won",
        }
        for params in ({}, {"won": "1"}, {"won": "1", "uma": self.gold_ship.id}):
            data = self.feed(**params).data
            self.assertEqual(set(data), keys)
            self.assertFalse(all_keys(data) & FORBIDDEN)


class CombinedFilterTests(FilterFixture):

    def test_every_filter_must_match(self):
        oguri = self.umas[1]
        without_oguri = [self.umas[0], self.umas[2], self.umas[3]]
        extra = [*self.cards[:5], self.cards[6]]
        both = self.publish(self.person(SENIOR), styles=("front", "late", "late"), cards=extra)
        self.publish(self.person(SENIOR), styles=("front", "late", "late"))
        self.publish(self.person(SENIOR), umas=without_oguri, styles=("front", "late", "late"), cards=extra)
        self.publish(self.person(), styles=("front", "late", "late"), cards=extra)
        self.publish(self.person(SENIOR), styles=("front", "front", "late"), cards=extra)
        self.assertEqual(
            self.found(uma=oguri.id, card=self.cards[6].id, styles="late,late", supporters=SENIOR),
            {both.public_id},
        )

    def test_a_filters_choices_are_counted_over_what_the_others_leave(self):
        christmas = self.umas[3]
        self.publish(self.person(JUNIOR))
        self.publish(
            self.person(), umas=[self.umas[0], self.umas[2], christmas],
            styles=("pace", "pace", "end"), cards=[*self.cards[:5], self.cards[6]],
        )
        data = self.feed(uma=christmas.id).data
        self.assertNotIn(self.cards[5].id, [row["support_card"] for row in data["cards"]])
        self.assertIn(self.cards[6].id, [row["support_card"] for row in data["cards"]])
        self.assertEqual({row["style"] for row in data["styles"]}, {"pace", "end"})
        self.assertEqual(data["supporters"], {"count": 0, "tiers": []})
        # Its own choices ignore itself, or it could never be changed.
        self.assertEqual(data["umas"], self.feed().data["umas"])
        # And with a card set, the uma filter offers only that card's umas.
        umas = {row["uma"] for row in self.feed(card=self.cards[5].id).data["umas"]}
        self.assertEqual(umas, {uma.id for uma in self.umas[:3]})

    def test_every_choice_offered_finds_its_count(self):
        self.publish(self.person(SENIOR), styles=("front", "front", "late"))
        self.publish(self.person(JUNIOR), styles=("front", "pace", "late"), cards=[*self.cards[:5], self.cards[6]])
        self.publish(self.person(), umas=[self.umas[0], self.umas[2], self.umas[3]], styles=("end", "pace", "late"))
        base = {"uma": self.umas[0].id, "styles": "late"}
        data = self.feed(**base).data
        for row in data["umas"]:
            self.assertEqual(len(self.found(**{**base, "uma": row["uma"]})), row["count"])
        for row in data["cards"]:
            self.assertEqual(len(self.found(**base, card=row["support_card"])), row["count"])
        for row in data["styles"]:
            mix = [row["style"]] * row["at_least"] + (["late"] if row["style"] != "late" else [])
            self.assertEqual(len(self.found(**{**base, "styles": ",".join(mix)})), row["count"])
        for row in data["supporters"]["tiers"]:
            self.assertEqual(len(self.found(**base, supporters=row["tier_name"])), row["count"])
        self.assertEqual(len(self.found(**base, supporters="all")), data["supporters"]["count"])


class NotOfferedTests(FilterFixture):

    def test_a_post_the_viewer_cannot_see_offers_nothing(self):
        shown = self.publish(self.person())
        rare = {
            "umas": [self.umas[0], self.umas[2], self.umas[3]],
            "styles": ("end", "end", "end"),
            "cards": [*self.cards[:5], self.cards[6]],
        }
        author = self.person(SENIOR)
        hidden = self.publish(author, **rare)
        GalleryPost.objects.filter(pk=hidden.pk).update(is_hidden=True, hidden_reason=GalleryHiddenReason.REPORTS)
        blocked = self.person(SENIOR)
        self.publish(blocked, **rare)
        blocked.publishing_blocked = True
        blocked.save()
        gallery.take_down(self.publish(self.person(SENIOR), **rare))
        # Another event's team, which is not this feed's to count.
        elsewhere = self.person(SENIOR)
        gallery.publish_team(
            elsewhere, self.team(elsewhere, event={"league_of_heroes": make_league_of_heroes()}),
            confirm_public_identity=True,
        )
        # The hidden post's own author gets the same feed as everyone else.
        for client in (APIClient(), auth_client(author)[0]):
            data = self.feed(client).data
            self.assertEqual(data["count"], 1)
            self.assertNotIn(self.umas[3].id, [row["uma"] for row in data["umas"]])
            self.assertNotIn(self.cards[6].id, [row["support_card"] for row in data["cards"]])
            self.assertEqual({row["count"] for row in data["cards"]}, {1})
            self.assertEqual({row["style"] for row in data["styles"]}, {"front"})
            self.assertEqual(data["supporters"], {"count": 0, "tiers": []})
        for params in ({"card": self.cards[6].id}, {"styles": "end"}, {"supporters": "all"}, {"uma": self.umas[3].id}):
            with self.subTest(params=params):
                self.assertEqual(self.found(**params), set())
        self.assertEqual(self.found(card=self.cards[0].id), {shown.public_id})


class QueryCountTests(FilterFixture):
    """What the feed cost before the filters: 9 queries for a guest and 12
    signed in, however many posts and whichever filters."""

    def queries(self, client, **params):
        with CaptureQueriesContext(connection) as seen:
            self.assertEqual(self.feed(client, **params).status_code, 200)
        return len(seen)

    def test_filters_and_posts_add_no_query(self):
        reader, _ = auth_client(self.person())
        every_filter = {
            "uma": self.umas[0].id, "card": self.cards[0].id, "styles": "front,front", "supporters": SENIOR,
            "won": "1",
        }
        for more in (2, 8):
            for _ in range(more):
                self.publish_win(self.umas[0], self.person(SENIOR))
                self.publish(self.person())
            for params in ({}, every_filter):
                with self.subTest(more=more, params=params):
                    self.assertEqual(self.queries(APIClient(), **params), 9)
                    self.assertEqual(self.queries(reader, **params), 12)
