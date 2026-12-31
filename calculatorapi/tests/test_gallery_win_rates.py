"""Win rates on a gallery post (gallery_wins.py), the second thing a player may
show from their private CM Runs.

What is counted, and when the numbers must NOT be there: only the player adds
them, and any later save of their runs may correct or remove them. Everything
goes through the routes, as in test_gallery_wins.py, whose fixture this uses.
"""
# pylint: disable=too-many-ancestors

from django.db.models import F
from rest_framework.test import APIClient

from calculatorapi import gallery, gallery_wins
from calculatorapi.models import (
    ChampionsMeeting,
    GalleryHiddenReason,
    GalleryPost,
    GalleryPostKind,
    PvpRun,
    PvpTeamCard,
    PvpTeamMember,
)
from calculatorapi.tests.factories import UNNAMED_WINS_DAY, make_champions_meeting, make_league_of_heroes
from calculatorapi.tests.test_gallery_wins import NO_WIN, WinFixture
from calculatorapi.tests.test_pvp_gallery import FORBIDDEN, all_keys

NOT_CM = "Only a Champions Meeting team can show win rates."
NO_RACE = "Log a race with these umas and styles in CM Runs first."
LOSS = None


class RatesFixture(WinFixture):
    """The posted team is Maruzensky, Oguri Cap, Gold Ship, all Front."""

    def ticket_url(self, ticket=1, day=1):
        return f"/pvp-runs/cm/{self.cm.id}/day/{day}/ticket/{ticket}"

    def ticket_body(self, *winners, runners=None, **fields):
        """A ticket with one race per winner: a spot, or LOSS."""
        races = [{"race": number, "winner": winner} for number, winner in enumerate(winners, start=1)]
        return {"runners": runners or self.runners(), "races": races, **fields}

    def log_ticket(self, *winners, ticket=1, day=1, client=None, **fields):
        response = (client or self.api).put(
            self.ticket_url(ticket, day), self.ticket_body(*winners, **fields), format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)

    def show_rates(self, value=True, client=None, **more):
        return (client or self.api).patch(self.url, {"show_win_rates": value, **more}, format="json")

    def rates(self, races, *wins):
        """The post's `win_rates` for these three umas."""
        return {"races": races, "umas": [{"uma": uma.id, "wins": won} for uma, won in zip(self.umas, wins)]}

    def stored(self):
        self.post_row.refresh_from_db()
        return self.post_row.run_record

    def show_two_of_three(self):
        """The usual starting point: won, lost, won by another; on show."""
        self.log_ticket(0, LOSS, 1)
        response = self.show_rates()
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.stored(), self.rates(3, 1, 1, 0))

    def bulk(self, *slots):
        return self.api.put(f"/pvp-runs/cm/{self.cm.id}/slots", {"slots": list(slots)}, format="json")


class WhatCountsTests(RatesFixture):

    def test_every_logged_race_of_the_event(self):
        # The worked example: 5 + 2 + 1 races, 3 of them lost.
        self.log_ticket(0, LOSS, 0, 1, LOSS, ticket=1)
        # Two races logged and the rest not (yet), then skipped: still two.
        for skipped in (False, True):
            self.log_ticket(0, LOSS, ticket=2, skipped=skipped)
            self.log(2, finals_group="A", placement=1)
            self.assertEqual(self.show_rates().data["win_rates"], self.rates(8, 3, 1, 1))
        # A ticket with a lineup and no race adds nothing.
        self.log_ticket(ticket=3)
        self.assertEqual(self.stored(), self.rates(8, 3, 1, 1))

    def test_a_loss_counts_with_or_without_who_won_it(self):
        races = [
            {"race": 1, "winner": None, "lost_to": self.umas[3].id},
            {"race": 2, "winner": None, "places": [{"position": 0, "place": 2}]},
        ]
        self.api.put(self.ticket_url(), {"runners": self.runners(), "races": races}, format="json")
        self.assertEqual(self.show_rates().data["win_rates"], self.rates(2, 0, 0, 0))

    def test_a_ticket_with_a_win_nobody_was_named_for_is_left_out(self):
        # The worked example: tickets 1 and 4 count, 8 races of its 18.
        for ticket, winners in enumerate(UNNAMED_WINS_DAY, start=1):
            self.log_ticket(*winners, ticket=ticket, skipped=len(winners) < 5)
        self.assertEqual(self.show_rates().data["win_rates"], self.rates(8, 2, 2, 0))

    def test_only_the_same_umas_in_the_same_styles(self):
        self.log_ticket(0, 0, ticket=1)
        self.log_ticket(0, ticket=2, runners=self.runners(styles=("front", "pace", "front")))
        self.log_ticket(0, ticket=3, runners=self.runners(self.umas[0], self.umas[2], self.umas[3]))
        self.log_ticket(0, ticket=4, runners=self.runners()[:2])
        self.assertEqual(self.show_rates().data["win_rates"], self.rates(2, 2, 0, 0))

    def test_her_spot_differs_between_tickets(self):
        self.log_ticket(0, ticket=1)
        turned = self.runners(self.umas[2], self.umas[0], self.umas[1])
        turned[1]["is_debuffer"] = True
        self.log_ticket(1, 0, ticket=2, runners=turned)
        self.assertEqual(self.show_rates().data["win_rates"], self.rates(3, 2, 0, 1))

    def test_the_finals_placement_is_not_read(self):
        # The page's own rates read `winner` alone too. A win refuses this one.
        self.log(0, placement=2)
        self.assertEqual(self.show_rates().data["win_rates"], self.rates(1, 1, 0, 0))
        self.assertEqual(self.show().data, {"error": NO_WIN})

    def test_another_player_and_another_event_do_not_count(self):
        self.log_ticket(0)
        self.log_ticket(1, client=self.client_for(self.person()))
        elsewhere = make_champions_meeting(name="Another CM", cm_number=9)
        self.api.put(f"/pvp-runs/cm/{elsewhere.id}/day/1/ticket/1", self.ticket_body(1, 1), format="json")
        self.assertEqual(self.show_rates().data["win_rates"], self.rates(1, 1, 0, 0))

    def test_it_does_not_wait_for_the_finals(self):
        ChampionsMeeting.objects.filter(pk=self.cm.pk).update(global_start_date=F("global_end_date"))
        self.log_ticket(0)
        self.assertEqual(self.show_rates().status_code, 200)

    def test_no_race_to_show(self):
        def refused():
            response = self.show_rates()
            self.assertEqual((response.status_code, response.data), (400, {"error": NO_RACE}))
            self.assertIsNone(self.stored())

        refused()
        self.log_ticket(skipped=True)
        refused()
        self.log_ticket(0, runners=self.runners(styles=("late", "front", "front")))
        refused()

    def test_a_league_of_heroes_team(self):
        loh = make_league_of_heroes()
        post, _ = gallery.publish_team(
            self.player, self.team(self.player, event={"league_of_heroes": loh}), confirm_public_identity=True
        )
        url = f"/pvp-runs/loh/{loh.id}/day/1/ticket/1"
        self.assertEqual(self.api.put(url, self.ticket_body(0), format="json").status_code, 200)
        response = self.api.patch(f"/gallery/posts/{post.public_id}", {"show_win_rates": True}, format="json")
        self.assertEqual((response.status_code, response.data), (400, {"error": NOT_CM}))
        post.refresh_from_db()
        self.assertIsNone(post.run_record)


class LaterTests(RatesFixture):
    """What win rates on show do when something changes afterwards."""

    def setUp(self):
        super().setUp()
        self.show_two_of_three()

    def test_every_save_of_a_run_counts_again(self):
        self.log_ticket(0, 0, 1)
        self.assertEqual(self.stored(), self.rates(3, 2, 1, 0))
        self.log_ticket(2, ticket=2)
        self.assertEqual(self.stored(), self.rates(4, 2, 1, 1))
        self.log(LOSS)
        self.assertEqual(self.stored(), self.rates(5, 2, 1, 1))
        self.api.delete(self.final)
        self.api.delete(self.ticket_url(2))
        self.assertEqual(self.stored(), self.rates(3, 2, 1, 0))

    def test_the_last_race_going_takes_them_off_for_good(self):
        for name, clear in (
            ("cleared", lambda: self.api.delete(self.ticket_url())),
            ("no race left", self.log_ticket),
            ("raced by another team", lambda: self.log_ticket(0, runners=self.runners(styles=("late",) * 3))),
        ):
            with self.subTest(name):
                clear()
                self.assertIsNone(self.stored())
                # SQL NULL, not a JSON null: "none shown" is one thing.
                self.assertTrue(GalleryPost.objects.filter(pk=self.post_row.pk, run_record__isnull=True).exists())
                self.log_ticket(0)
                self.assertIsNone(self.stored())
                self.show_two_of_three()

    def test_a_bulk_save(self):
        ticket = {"stage": "day", "day": 1}
        # Cleared and raced again in one list: the post never sees the middle.
        response = self.bulk(
            {**ticket, "ticket": 1, "run": None},
            {**ticket, "ticket": 2, "run": self.ticket_body(0, 0)},
            {"stage": "final", "run": self.body(1, placement=1)},
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.stored(), self.rates(3, 2, 1, 0))
        # Refused: nothing saved, nothing moved.
        response = self.bulk(
            {**ticket, "ticket": 2, "run": None},
            {**ticket, "ticket": 3, "run": {"runners": [], "races": [{"race": 1, "winner": 0}]}},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.stored(), self.rates(3, 2, 1, 0))
        self.bulk({**ticket, "ticket": 2, "run": None}, {"stage": "final", "run": None})
        self.assertIsNone(self.stored())

    def test_posting_again(self):
        PvpTeamCard.objects.filter(member__team=self.my_team, slot=6).update(support_card=self.cards[6])
        self.assertEqual(self.repost().data["win_rates"], self.rates(3, 1, 1, 0))
        # Another team, with races of its own: they weren't asked for.
        PvpTeamMember.objects.filter(team=self.my_team, position=2).update(style="late")
        self.log_ticket(2, ticket=2, runners=self.runners(styles=("front", "front", "late")))
        self.assertIsNone(self.repost().data["win_rates"])
        self.assertEqual(self.repost(show_win_rates=True).data["win_rates"], self.rates(1, 0, 0, 1))

    def test_editing_or_deleting_the_team_changes_nothing(self):
        members = [{"position": 0, "uma": self.umas[1].id, "style": "late", "cards": []}]
        self.assertEqual(
            self.api.put(f"/pvp-teams/{self.my_team.id}", {"members": members}, format="json").status_code, 200
        )
        self.assertEqual(self.api.delete(f"/pvp-teams/{self.my_team.id}").status_code, 204)
        self.assertEqual(self.stored(), self.rates(3, 1, 1, 0))

    def test_a_hidden_post_follows_too(self):
        GalleryPost.objects.filter(pk=self.post_row.pk).update(
            is_hidden=True, hidden_reason=GalleryHiddenReason.REPORTS
        )
        self.api.delete(self.ticket_url())
        self.assertIsNone(self.stored())

    def test_another_player_touches_nothing(self):
        other = self.client_for(self.person())
        self.log_ticket(LOSS, LOSS, client=other)
        other.delete(self.ticket_url())
        self.assertEqual(self.stored(), self.rates(3, 1, 1, 0))

    def test_they_go_with_the_post_and_with_the_account(self):
        self.api.delete(self.url)
        self.assertIsNone(self.repost().data["win_rates"])
        self.assertTrue(PvpRun.objects.exists())
        gallery.erase_users([self.player])
        self.assertFalse(GalleryPost.objects.exists())

    def test_hiding_them_lasts(self):
        for _ in range(2):
            response = self.show_rates(False)
            self.assertEqual(response.status_code, 200)
            self.assertIsNone(response.data["win_rates"])
        self.log_ticket(0, ticket=2)
        self.assertIsNone(self.stored())
        self.assertIsNone(self.repost().data["win_rates"])

    def test_no_date_moves(self):
        before = (self.post_row.published_at, self.post_row.content_updated_at)
        self.log_ticket(0, ticket=2)
        self.show_rates(False)
        self.repost(show_win_rates=True)
        self.post_row.refresh_from_db()
        self.assertEqual((self.post_row.published_at, self.post_row.content_updated_at), before)


class WinnerNotSaidTests(RatesFixture):

    def test_the_rates_go_with_the_last_ticket_that_names_every_win(self):
        self.show_two_of_three()
        self.log_ticket(0, 9)
        self.assertIsNone(self.stored())
        # Nothing but the player puts them back.
        self.log_ticket(0, 1)
        self.assertIsNone(self.stored())

    def test_no_ticket_left_to_show(self):
        self.log_ticket(0, 9)
        response = self.show_rates()
        self.assertEqual((response.status_code, response.data), (400, {"error": NO_RACE}))


class AskingTests(RatesFixture):
    """`show_win_rates` on both routes, alone and beside `show_win`."""

    def test_on_a_post(self):
        self.log_ticket(0)
        shown = self.rates(1, 1, 0, 0)
        for body, expected in (({}, None), ({"show_win_rates": None}, None), ({"show_win_rates": False}, None),
                               ({"show_win_rates": True}, shown)):
            with self.subTest(body=body):
                GalleryPost.objects.all().delete()
                response = self.repost(**body)
                self.assertEqual(response.status_code, 201, response.data)
                self.assertEqual(response.data["win_rates"], expected)
        self.assertEqual(self.repost().data["win_rates"], shown)
        self.assertEqual(self.repost(show_win_rates=None).data["win_rates"], shown)
        self.assertIsNone(self.repost(show_win_rates=False).data["win_rates"])

    def test_a_refused_post_changes_nothing(self):
        response = self.repost(show_win_rates=True, caption="New words")
        self.assertEqual((response.status_code, response.data), (400, {"error": NO_RACE}))
        self.post_row.refresh_from_db()
        self.assertEqual(self.post_row.caption, "")
        GalleryPost.objects.all().delete()
        self.assertEqual(self.repost(show_win_rates=True).status_code, 400)
        self.assertFalse(GalleryPost.objects.exists())

    def test_one_without_the_other(self):
        self.log(LOSS, placement=3)
        # A team that lost its Finals has win rates and no win.
        data = self.show_rates().data
        self.assertIsNone(data["win"])
        self.assertEqual(data["win_rates"], self.rates(1, 0, 0, 0))
        self.log(0, placement=1)
        self.assertIsNone(self.show_rates(False).data["win_rates"])
        data = self.show().data
        self.assertEqual((data["win"], data["win_rates"]), ({"group": None}, None))

    def test_both_at_once_or_neither(self):
        self.log_ticket(0)
        # The rates could be shown, the win can't: neither is.
        response = self.show_rates(show_win=True)
        self.assertEqual((response.status_code, response.data), (400, {"error": NO_WIN}))
        self.assertIsNone(self.stored())
        self.log(1, finals_group="B", placement=1)
        data = self.show_rates(show_win=True).data
        self.assertEqual((data["win"], data["win_rates"]), ({"group": "B"}, self.rates(2, 1, 1, 0)))
        data = self.show_rates(show_win=False).data
        self.assertEqual((data["win"], data["win_rates"]), (None, self.rates(2, 1, 1, 0)))
        # The win goes first; when the rates are then refused it is put back.
        self.api.delete(self.ticket_url())
        self.api.delete(self.final)
        self.log(0, placement=1)
        self.show()
        self.log_ticket(0, runners=self.runners(styles=("late",) * 3))
        PvpRun.objects.filter(stage="final").delete()
        self.assertEqual(self.show_rates(show_win=False).data, {"error": NO_RACE})
        self.assertEqual(self.shown(), ("Maruzensky", ""))

    def test_true_or_false(self):
        self.log_ticket(0)
        for value in ("true", 1, 0, {}, []):
            with self.subTest(value=value):
                for response in (self.show_rates(value), self.repost(show_win_rates=value)):
                    self.assertEqual(
                        (response.status_code, response.data), (400, {"error": "Win rates can be shown or hidden."})
                    )
        self.assertEqual(self.show_rates(None).status_code, 400)
        self.assertIsNone(self.stored())

    def test_only_the_author_and_only_a_team(self):
        self.show_two_of_three()
        for client in (self.client_for(self.person()), APIClient()):
            for value in (True, False):
                self.assertEqual(self.show_rates(value, client).status_code, 404)
        for action in (gallery_wins.show_rates, gallery_wins.hide_rates):
            with self.assertRaises(gallery_wins.WinRefused):
                action(self.person(), self.post_row)
        self.assertEqual(self.stored(), self.rates(3, 1, 1, 0))
        plan = GalleryPost.objects.create(author=self.player, kind=GalleryPostKind.PLAN, public_id="planpost")
        with self.assertRaisesMessage(gallery_wins.WinRefused, NOT_CM):
            gallery_wins.show_rates(self.player, plan)
        # On the route the key means nothing to a plan, which has no such field.
        response = self.api.patch("/gallery/posts/planpost", {"show_win_rates": True}, format="json")
        self.assertNotIn("win_rates", response.data)
        plan.refresh_from_db()
        self.assertIsNone(plan.run_record)


class OnTheWireTests(RatesFixture):

    def setUp(self):
        super().setUp()
        self.show_two_of_three()

    def test_every_list_carries_them_and_nothing_private(self):
        reader = self.client_for(self.person())
        reader.put(f"{self.url}/save")
        for name, row in {
            "feed": self.feed().data["results"][0],
            "open post": APIClient().get(self.url).data,
            "my posts": self.api.get("/gallery/my-posts").data[0],
            "saved": reader.get("/gallery/saved").data["results"][0],
        }.items():
            with self.subTest(name):
                self.assertEqual(row["win_rates"], self.rates(3, 1, 1, 0))
                self.assertEqual([set(uma) for uma in row["umas"]], [{"uma", "style"}] * 3)
                self.assertFalse(all_keys(row) & (FORBIDDEN | {"placement", "winner", "runners", "run_record"}))

    def test_a_copy_the_link_preview_and_the_profile_card_carry_none(self):
        visitor = APIClient()
        copied = visitor.post(f"{self.url}/copy").data
        self.assertFalse(all_keys(copied) & {"win_rates", "wins", "races"})
        card = visitor.get(f"/profile-cards/post/{self.post_row.public_id}")
        self.assertEqual(card.status_code, 200)
        self.assertFalse(all_keys(card.data) & {"win_rates", "wins", "races"})
        shared = f"/post/{self.post_row.public_id}"
        with_rates = visitor.get(shared).content
        self.show_rates(False)
        self.assertEqual(visitor.get(shared).content, with_rates)

    def test_an_uma_who_left_the_catalogue_is_dropped(self):
        gone = self.umas[1].id
        self.umas[1].delete()
        row = self.feed().data["results"][0]
        self.assertEqual(row["win_rates"]["races"], 3)
        self.assertNotIn(gone, [entry["uma"] for entry in row["win_rates"]["umas"]])
        self.assertEqual([entry["uma"] for entry in row["win_rates"]["umas"]], [uma["uma"] for uma in row["umas"]])

    def test_a_save_costs_one_query_when_nothing_is_on_show(self):
        self.show_rates(False)
        for finals_saved in (True, False):
            with self.assertNumQueries(1):
                gallery_wins.sync(self.player, self.cm.id, finals_saved=finals_saved)
