"""A Champions Meeting Finals win on a gallery post (gallery_wins.py).

CM Runs are private, so most of this is about when a win must NOT be there: a
post shows one only when its player asks, and a later save of the Finals may
keep, move or remove it, never add it. Everything goes through the routes, the
way the page does it: the log through /pvp-runs, the win through the post.
"""
# pylint: disable=too-many-ancestors

import datetime

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from calculatorapi import gallery, gallery_wins
from calculatorapi.models import (
    ChampionsMeeting,
    GalleryHiddenReason,
    GalleryPost,
    GalleryPostKind,
    PvpRun,
    PvpRunRunner,
    PvpTeamCard,
    PvpTeamMember,
)
from calculatorapi.tests.factories import make_champions_meeting, make_league_of_heroes
from calculatorapi.tests.test_pvp_gallery import FORBIDDEN, RouteFixture, all_keys

NOT_CM = "Only a Champions Meeting team can show a Finals win."
NOT_BEGUN = "The Finals haven't started yet."
NO_WIN = "Log your Finals win in CM Runs first."
OTHER_TEAM = "You won the Finals with different umas or styles."


class WinFixture(RouteFixture):
    """A meeting whose Finals have begun, and one player with a posted team of
    three (Maruzensky, Oguri Cap, Gold Ship, all Front)."""

    def setUp(self):
        super().setUp()
        self.start_meeting(datetime.timedelta(days=6))
        self.player = self.person()
        self.api = self.client_for(self.player)
        self.my_team = self.team(self.player)
        self.post_row, _ = gallery.publish_team(self.player, self.my_team, confirm_public_identity=True)
        self.url = f"/gallery/posts/{self.post_row.public_id}"
        self.final = f"/pvp-runs/cm/{self.cm.id}/final"

    def start_meeting(self, ago):
        start = timezone.now() - ago
        ChampionsMeeting.objects.filter(pk=self.cm.pk).update(
            global_start_date=start, global_end_date=start + datetime.timedelta(days=7)
        )

    def runners(self, *umas, styles=("front", "front", "front")):
        return [
            {"position": position, "uma": uma.id, "style": style}
            for position, (uma, style) in enumerate(zip(umas or self.umas[:3], styles))
        ]

    def body(self, winner=0, **fields):
        """A Finals as the page sends it. `winner` is a spot, None for a loss,
        or "unraced"."""
        races = [] if winner == "unraced" else [{"race": 1, "winner": winner}]
        return {"runners": self.runners(), "races": races, **fields}

    def log(self, winner=0, **fields):
        response = self.api.put(self.final, self.body(winner, **fields), format="json")
        self.assertEqual(response.status_code, 200, response.data)

    def log_bulk(self, run):
        response = self.api.put(
            f"/pvp-runs/cm/{self.cm.id}/slots", {"slots": [{"stage": "final", "run": run}]}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)

    def show(self, value=True, client=None):
        return (client or self.api).patch(self.url, {"show_win": value}, format="json")

    def shown(self):
        """What the post holds: (winning uma's name, group), or None."""
        self.post_row.refresh_from_db()
        post = self.post_row
        if post.winning_uma is None:
            self.assertEqual(post.winning_group, "")
            return None
        return post.winning_uma.name, post.winning_group

    def show_group_a(self):
        """The usual starting point: Maruzensky won Group A, and it's on show."""
        self.log(0, finals_group="A", placement=1)
        self.assertEqual(self.show().status_code, 200)
        self.assertEqual(self.shown(), ("Maruzensky", "A"))

    def repost(self, **body):
        return self.api.post(
            f"/pvp-teams/{self.my_team.id}/publish", {"confirm_public_identity": True, **body}, format="json"
        )


class WhatCountsTests(WinFixture):
    """What the player logged, and what the post shows."""

    def test_the_wins(self):
        for logged, group in (
            ({"finals_group": "A", "placement": 1}, "A"),
            ({"finals_group": "B", "placement": 1}, "B"),
            ({"placement": 1}, None),
            # The place left blank: tapping the winner is enough.
            ({"finals_group": "A"}, "A"),
        ):
            with self.subTest(logged=logged):
                self.log(1, **logged)
                response = self.show()
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data["win"], {"group": group})
                self.assertEqual([uma.get("won", False) for uma in response.data["umas"]], [False, True, False])
                self.show(False)

    def test_what_is_not_a_win(self):
        for name, winner, fields in (
            ("1st, nobody tapped", "unraced", {"finals_group": "A", "placement": 1}),
            ("won, placed 2nd", 0, {"finals_group": "A", "placement": 2}),
            ("won, placed 3rd", 0, {"finals_group": "A", "placement": 3}),
            ("lost", None, {"finals_group": "A", "placement": 2}),
        ):
            with self.subTest(name):
                self.log(winner, **fields)
                response = self.show()
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data, {"error": NO_WIN})
                self.assertIsNone(self.shown())

    def test_nothing_logged(self):
        self.assertEqual(self.show().data, {"error": NO_WIN})

    def test_a_ticket_won_five_of_five(self):
        races = [{"race": number, "winner": 0} for number in range(1, 6)]
        response = self.api.put(
            f"/pvp-runs/cm/{self.cm.id}/day/4/ticket/4", {"runners": self.runners(), "races": races}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.show().data, {"error": NO_WIN})
        self.assertIsNone(self.shown())

    def test_a_league_of_heroes_placement(self):
        loh = make_league_of_heroes()
        team = self.team(self.player, event={"league_of_heroes": loh})
        post, _ = gallery.publish_team(self.player, team, confirm_public_identity=True)
        saved = self.api.put(
            f"/pvp-runs/loh/{loh.id}/final", {"runners": self.runners(), "placement": 1}, format="json"
        )
        self.assertEqual(saved.status_code, 200, saved.data)
        response = self.api.patch(f"/gallery/posts/{post.public_id}", {"show_win": True}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data, {"error": NOT_CM})
        self.assertIsNone(GalleryPost.objects.get(pk=post.pk).winning_uma_id)

    def test_a_different_team(self):
        styled = self.runners(styles=("front", "pace", "front"))
        for name, runners in (("uma", self.runners(self.umas[0], self.umas[2], self.umas[3])), ("style", styled)):
            with self.subTest(name):
                self.log(0, runners=runners, placement=1)
                response = self.show()
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data, {"error": OTHER_TEAM})

    def test_the_order_and_the_debuffer_mark_do_not_matter(self):
        runners = self.runners(self.umas[2], self.umas[0], self.umas[1])
        runners[2]["is_debuffer"] = True
        self.log(0, runners=runners, placement=1)
        response = self.show()
        # Gold Ship won from the first spot; on the post she stands third.
        self.assertEqual([uma.get("won", False) for uma in response.data["umas"]], [False, False, True])


class WhenTests(WinFixture):
    """Not before that meeting's Finals begin (its start plus cm_finals_hours, 120)."""

    def test_before_and_after(self):
        self.log(0, placement=1)
        self.start_meeting(datetime.timedelta(hours=119))
        response = self.show()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data, {"error": NOT_BEGUN})
        self.start_meeting(datetime.timedelta(hours=121))
        self.assertEqual(self.show().status_code, 200)

    def test_a_predicted_or_undated_meeting_has_not_been_run(self):
        # An anchor for the prediction: the setUp meeting, run in both regions.
        long_ago = timezone.now() - datetime.timedelta(days=400)
        ChampionsMeeting.objects.filter(pk=self.cm.pk).update(
            jp_start_date=long_ago, jp_end_date=long_ago + datetime.timedelta(days=7)
        )
        predicted = make_champions_meeting(
            name="Next CM", cm_number=2,
            jp_start_date=long_ago + datetime.timedelta(days=30), jp_end_date=long_ago + datetime.timedelta(days=37),
        )
        undated = ChampionsMeeting.objects.get(pk=predicted.pk)
        undated.pk, undated.name, undated.cm_number = None, "Undated CM", 3
        undated.jp_start_date = undated.jp_end_date = None
        undated.save()
        self.assertTrue(gallery_wins.finals_begun(self.cm.id))
        self.assertFalse(gallery_wins.finals_begun(predicted.id))
        self.assertFalse(gallery_wins.finals_begun(undated.id))


class LaterTests(WinFixture):
    """What a shown win does when something changes afterwards."""

    def setUp(self):
        super().setUp()
        self.show_group_a()

    def change_a_card(self):
        PvpTeamCard.objects.filter(member__team=self.my_team, slot=6).update(support_card=self.cards[6])

    def test_editing_the_team_changes_nothing(self):
        members = [
            {"position": n, "uma": uma.id, "style": "late", "cards": []} for n, uma in enumerate(self.umas[1:3])
        ]
        response = self.api.put(f"/pvp-teams/{self.my_team.id}", {"members": members}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.shown(), ("Maruzensky", "A"))

    def test_posting_again_with_new_cards_keeps_it(self):
        self.change_a_card()
        response = self.repost()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["win"], {"group": "A"})
        self.assertGreater(response.data["content_updated_at"], response.data["published_at"])

    def test_posting_again_with_a_different_uma_or_style_drops_it(self):
        for change in ({"uma": self.umas[3]}, {"style": "late"}):
            with self.subTest(change=list(change)):
                # The new uma is Oguri Cap's other outfit, so she takes Oguri
                # Cap's own spot: a team can't hold both.
                spot = 1 if "uma" in change else 2
                PvpTeamMember.objects.filter(team=self.my_team, position=spot).update(**change)
                self.assertIsNone(self.repost().data["win"])
                self.assertIsNone(self.shown())
                PvpTeamMember.objects.filter(team=self.my_team, position=spot).update(
                    uma=self.umas[spot], style="front"
                )
                # Back to the team that won: the win was dropped, and only the
                # player puts it back.
                self.assertIsNone(self.repost().data["win"])
                self.show_group_a()

    def test_correcting_the_winner_moves_it(self):
        self.log(2, finals_group="A", placement=1)
        self.assertEqual(self.shown(), ("Gold Ship", "A"))

    def test_changing_the_group_changes_the_words(self):
        for group in ("B", ""):
            self.log(0, finals_group=group, placement=1)
            self.assertEqual(self.shown(), ("Maruzensky", group))

    def test_a_loss_or_a_contradiction_drops_it(self):
        for name, winner, placement in (("loss", None, 2), ("placed 2nd", 0, 2), ("winner cleared", "unraced", 1)):
            with self.subTest(name):
                self.log(winner, finals_group="A", placement=placement)
                self.assertIsNone(self.shown())
                self.show_group_a()

    def test_clearing_the_finals_drops_it(self):
        self.assertEqual(self.api.delete(self.final).status_code, 204)
        self.assertIsNone(self.shown())

    def test_a_lineup_that_no_longer_matches_drops_it(self):
        self.log(0, runners=self.runners(styles=("front", "front", "late")), finals_group="A", placement=1)
        self.assertIsNone(self.shown())

    def test_any_other_save_changes_nothing(self):
        for fields in ({}, {"note": "rain"}, {"finals_group": "A"}):
            self.log(0, **{"finals_group": "A", "placement": 1, **fields})
            self.assertEqual(self.shown(), ("Maruzensky", "A"))
        # A day's ticket, lost, is nothing to do with it.
        self.api.put(
            f"/pvp-runs/cm/{self.cm.id}/day/1/ticket/1",
            {"runners": self.runners(), "races": [{"race": 1, "winner": None}]}, format="json",
        )
        self.api.delete(f"/pvp-runs/cm/{self.cm.id}/day/1/ticket/1")
        self.assertEqual(self.shown(), ("Maruzensky", "A"))

    def test_clearing_the_winner_and_tapping_her_again_needs_the_button_again(self):
        self.log("unraced", finals_group="A", placement=1)
        self.assertIsNone(self.shown())
        self.log(0, finals_group="A", placement=1)
        self.assertIsNone(self.shown())
        self.assertEqual(self.show().data["win"], {"group": "A"})

    def test_deleting_the_team_changes_nothing(self):
        self.assertEqual(self.api.delete(f"/pvp-teams/{self.my_team.id}").status_code, 204)
        self.assertEqual(self.shown(), ("Maruzensky", "A"))

    def test_it_goes_with_the_post_and_with_the_account(self):
        self.api.delete(self.url)
        self.assertIsNone(self.repost().data["win"])
        self.assertEqual(PvpRun.objects.count(), 1)
        gallery.erase_users([self.player])
        self.assertFalse(GalleryPost.objects.exists())

    def test_the_whole_worked_example(self):
        self.change_a_card()
        self.assertEqual(self.repost(show_win=True).data["win"], {"group": "A"})
        self.log(1, finals_group="A", placement=1)
        self.assertEqual(self.shown(), ("Oguri Cap", "A"))
        PvpTeamMember.objects.filter(team=self.my_team, position=1).update(uma=self.umas[3])
        self.repost()
        self.assertIsNone(self.shown())

    # ── every way the Finals are saved ──

    def test_a_bulk_save_and_clear(self):
        self.log_bulk(self.body(0, finals_group="A", placement=1, note="again"))
        self.assertEqual(self.shown(), ("Maruzensky", "A"))
        self.log_bulk(self.body(1, finals_group="B", placement=1))
        self.assertEqual(self.shown(), ("Oguri Cap", "B"))
        self.log_bulk(self.body(None, placement=3))
        self.assertIsNone(self.shown())
        self.show_group_a()
        self.log_bulk(None)
        self.assertIsNone(self.shown())

    def test_a_refused_save_leaves_it(self):
        slots = [
            {"stage": "final", "run": None},
            {"stage": "day", "day": 1, "ticket": 1, "run": {"runners": [], "races": [{"race": 1, "winner": 0}]}},
        ]
        response = self.api.put(f"/pvp-runs/cm/{self.cm.id}/slots", {"slots": slots}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.shown(), ("Maruzensky", "A"))

    def test_a_hidden_post_follows_too(self):
        GalleryPost.objects.filter(pk=self.post_row.pk).update(
            is_hidden=True, hidden_reason=GalleryHiddenReason.REPORTS
        )
        self.api.delete(self.final)
        self.assertIsNone(self.shown())

    def test_somebody_elses_finals_and_another_event_touch_nothing(self):
        other = self.client_for(self.person())
        other.put(self.final, self.body(None), format="json")
        other.delete(self.final)
        elsewhere = make_champions_meeting(name="Another CM", cm_number=9)
        self.api.put(f"/pvp-runs/cm/{elsewhere.id}/final", self.body(None), format="json")
        self.assertEqual(self.shown(), ("Maruzensky", "A"))


class NeverAddedTests(WinFixture):

    def test_no_save_of_the_finals_adds_a_win(self):
        self.log(0, finals_group="A", placement=1)
        self.log_bulk(self.body(1, finals_group="A", placement=1))
        self.assertIsNone(self.shown())
        # A re-post from a page that doesn't ask adds nothing either.
        self.assertIsNone(self.repost().data["win"])

    def test_hiding_it_lasts(self):
        self.show_group_a()
        response = self.show(False)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["win"])
        self.log(1, finals_group="A", placement=1)
        self.assertIsNone(self.shown())
        self.assertEqual(self.show(False).status_code, 200)


class PublishTests(WinFixture):
    """The box in the post dialog: `show_win` on the publish route."""

    def setUp(self):
        super().setUp()
        self.log(0, finals_group="A", placement=1)

    def test_a_first_post_with_and_without_it(self):
        for body, win in (({}, None), ({"show_win": None}, None), ({"show_win": False}, None),
                          ({"show_win": True}, {"group": "A"})):
            with self.subTest(body=body):
                GalleryPost.objects.all().delete()
                response = self.repost(**body)
                self.assertEqual(response.status_code, 201, response.data)
                self.assertEqual(response.data["win"], win)

    def test_an_update_ticks_and_unticks(self):
        self.assertEqual(self.repost(show_win=True).data["win"], {"group": "A"})
        self.assertIsNone(self.repost(show_win=False).data["win"])

    def test_a_refusal_changes_nothing_on_the_post(self):
        PvpTeamMember.objects.filter(team=self.my_team, position=2).update(style="late")
        response = self.repost(show_win=True, caption="New words")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data, {"error": OTHER_TEAM})
        self.post_row.refresh_from_db()
        self.assertEqual(self.post_row.caption, "")
        self.assertEqual(self.post_row.team_snapshot[2]["style"], "front")

    def test_refused_before_the_finals(self):
        self.start_meeting(datetime.timedelta(days=1))
        self.assertEqual(self.repost(show_win=True).data, {"error": NOT_BEGUN})

    def test_it_is_true_or_false(self):
        for value in ("true", 1, 0, {}, "Maruzensky"):
            with self.subTest(value=value):
                self.assertEqual(self.repost(show_win=value).status_code, 400)
                self.assertEqual(self.show(value).status_code, 400)
        self.assertEqual(self.show(None).status_code, 400)
        self.assertIsNone(self.shown())


class RouteTests(WinFixture):

    def test_only_the_author(self):
        self.show_group_a()
        for client in (self.client_for(self.person()), APIClient()):
            for value in (True, False):
                self.assertEqual(self.show(value, client).status_code, 404)
        self.assertEqual(self.shown(), ("Maruzensky", "A"))

    def test_the_service_checks_the_author_too(self):
        for action in (gallery_wins.show, gallery_wins.hide):
            with self.assertRaises(gallery_wins.WinRefused):
                action(self.person(), self.post_row)

    def test_no_date_moves(self):
        before = (self.post_row.published_at, self.post_row.content_updated_at)

        def dates():
            self.post_row.refresh_from_db()
            return self.post_row.published_at, self.post_row.content_updated_at

        self.show_group_a()
        self.assertEqual(dates(), before)
        self.log(1, finals_group="B", placement=1)
        self.assertEqual(dates(), before)
        self.show(False)
        self.assertEqual(dates(), before)
        self.assertEqual(self.repost(show_win=True).data["win"], {"group": "B"})
        self.assertEqual(dates(), before)

    def test_every_list_carries_it_and_nothing_private(self):
        self.show_group_a()
        reader = self.client_for(self.person())
        reader.put(f"{self.url}/save")
        rows = {
            "feed": self.feed().data["results"][0],
            "open post": APIClient().get(self.url).data,
            "my posts": self.api.get("/gallery/my-posts").data[0],
            "saved": reader.get("/gallery/saved").data["results"][0],
        }
        for name, row in rows.items():
            with self.subTest(name):
                self.assertEqual(row["win"], {"group": "A"})
                self.assertEqual([set(uma) for uma in row["umas"]],
                                 [{"uma", "style", "won"}, {"uma", "style"}, {"uma", "style"}])
                self.assertIs(row["umas"][0]["won"], True)
                self.assertFalse(all_keys(row) & (FORBIDDEN | {"placement", "winner", "runners", "races"}))
        self.assertEqual([member.get("won") for member in rows["open post"]["team"]], [True, None, None])

    def test_a_copied_team_and_the_snapshot_carry_no_win(self):
        self.show_group_a()
        members = APIClient().post(f"{self.url}/copy").data["members"]
        self.assertFalse(any("won" in member for member in members))
        self.post_row.refresh_from_db()
        self.assertFalse(any("won" in member for member in self.post_row.team_snapshot))

    def test_a_team_still_has_no_level(self):
        self.assertEqual(self.api.patch(self.url, {"visibility": "link"}, format="json").status_code, 400)
        self.assertEqual(self.api.patch(self.url, {}, format="json").status_code, 400)


class ModelTests(WinFixture):

    def test_an_uma_with_a_win_can_leave_the_catalogue(self):
        self.show_group_a()
        self.umas[0].delete()
        self.post_row.refresh_from_db()
        self.assertIsNone(self.post_row.winning_uma_id)
        self.assertEqual(self.post_row.winning_group, "A")
        row = self.feed().data["results"][0]
        self.assertIsNone(row["win"])
        self.assertFalse(any("won" in uma for uma in row["umas"]))
        # The group left behind is no win for a later save to bring back.
        PvpRunRunner.objects.create(run=PvpRun.objects.get(), position=0, uma=self.umas[3], style="front")
        with transaction.atomic():
            gallery_wins.sync(self.player, self.cm.id, finals_saved=True)
        self.post_row.refresh_from_db()
        self.assertIsNone(self.post_row.winning_uma_id)

    def test_only_a_champions_meeting_team_holds_one(self):
        event = {"champions_meeting": self.cm}
        for name, fields in (
            ("loh", {"kind": GalleryPostKind.PVP_TEAM, "league_of_heroes": make_league_of_heroes()}),
            ("guide", {"kind": GalleryPostKind.PVP_GUIDE, **event}),
            ("plan", {"kind": GalleryPostKind.PLAN}),
        ):
            for win in ({"winning_uma": self.umas[0]}, {"winning_group": "A"}):
                with self.subTest(name, win=list(win)):
                    with self.assertRaises(IntegrityError), transaction.atomic():
                        GalleryPost.objects.create(author=self.person(), **fields, **win)
