"""Logged CM / LoH results: the model's constraints and the /pvp-runs routes."""

from django.db import IntegrityError, transaction
from django.test import override_settings
from rest_framework.test import APIClient

from calculatorapi import public_payload_cache
from calculatorapi.models import PVP_TEAM_SIZE, PVP_WINNER_NOT_SAID, PvpRun, PvpRunRace, PvpRunRunner, PvpTeam
from calculatorapi.pvp_teams import unraced_runs
from calculatorapi.tests.base import CalculatorTestCase, PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import (
    auth_client,
    make_champions_meeting,
    make_league_of_heroes,
    make_user,
)
from calculatorapi.tests.test_pvp_teams import make_uma


class PvpRunFixture(CalculatorTestCase):  # pylint: disable=too-many-instance-attributes
    """Two events and four umas, two of them outfits of one character."""

    def setUp(self):
        self.user = make_user("trainer")
        self.client, _ = auth_client(self.user)
        self.cm = make_champions_meeting()
        self.loh = make_league_of_heroes()
        self.maruzensky = make_uma("Maruzensky", 100401)
        self.oguri = make_uma("Oguri Cap", 100601)
        self.oguri_xmas = make_uma("Oguri Cap (Christmas)", 100602)
        self.gold_ship = make_uma("Gold Ship", 100701)

    def runners(self, *umas):
        return [
            {"position": position, "uma": uma.id, "style": "front"}
            for position, uma in enumerate(umas)
        ]

    def ticket_url(self, day=1, ticket=1, kind="cm", event=None):
        event = event or (self.cm.id if kind == "cm" else self.loh.id)
        return f"/pvp-runs/{kind}/{event}/day/{day}/ticket/{ticket}"

    def final_url(self, kind="cm", event=None):
        return f"/pvp-runs/{kind}/{event or self.cm.id}/final"

    def put(self, url, client=None, **body):
        body.setdefault("runners", self.runners(self.maruzensky, self.oguri, self.gold_ship))
        return (client or self.client).put(url, body, format="json")

    def races(self, *winners):
        return [{"race": number, "winner": winner} for number, winner in enumerate(winners, start=1)]


class ModelConstraintTests(PvpRunFixture):

    def test_a_run_needs_exactly_one_event(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            PvpRun.objects.create(user=self.user, stage="day", day=1, ticket=1)

    def test_a_day_needs_a_day_and_a_ticket(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            PvpRun.objects.create(user=self.user, champions_meeting=self.cm, stage="day", day=1)

    def test_only_a_final_has_a_placement(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            PvpRun.objects.create(
                user=self.user, champions_meeting=self.cm, stage="day", day=1, ticket=1, placement=1
            )

    def test_only_a_final_has_a_league(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            PvpRun.objects.create(
                user=self.user, champions_meeting=self.cm, stage="day", day=1, ticket=1, finals_league="open"
            )
        PvpRun.objects.create(user=self.user, champions_meeting=self.cm, stage="final", finals_league="open")

    def test_a_final_cannot_be_skipped(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            PvpRun.objects.create(user=self.user, champions_meeting=self.cm, stage="final", skipped=True)

    def test_one_row_per_ticket_and_one_final(self):
        PvpRun.objects.create(user=self.user, champions_meeting=self.cm, stage="day", day=1, ticket=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PvpRun.objects.create(
                user=self.user, champions_meeting=self.cm, stage="day", day=1, ticket=1
            )
        PvpRun.objects.create(user=self.user, champions_meeting=self.cm, stage="final")
        with self.assertRaises(IntegrityError), transaction.atomic():
            PvpRun.objects.create(user=self.user, champions_meeting=self.cm, stage="final")

    def test_the_same_slot_in_another_event_is_fine(self):
        PvpRun.objects.create(user=self.user, champions_meeting=self.cm, stage="day", day=1, ticket=1)
        PvpRun.objects.create(user=self.user, league_of_heroes=self.loh, stage="day", day=1, ticket=1)
        self.assertEqual(PvpRun.objects.count(), 2)


class WriteTests(PvpRunFixture):

    def test_put_creates_the_ticket_and_returns_it(self):
        response = self.put(self.ticket_url(day=2, ticket=3), races=self.races(0, None, 1))
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(
            {key: body[key] for key in ("kind", "event", "stage", "day", "ticket")},
            {"kind": "cm", "event": self.cm.id, "stage": "day", "day": 2, "ticket": 3},
        )
        self.assertEqual([runner["uma"] for runner in body["runners"]],
                         [self.maruzensky.id, self.oguri.id, self.gold_ship.id])
        # A race sent without places or a Won by has none (PlacesTests).
        self.assertEqual(
            body["races"],
            [{**race, "places": [], "lost_to": None, "lost_to_style": ""} for race in self.races(0, None, 1)],
        )

    def test_a_runner_carries_the_debuffer_flag(self):
        runners = self.runners(self.maruzensky, self.oguri, self.gold_ship)
        runners[2]["is_debuffer"] = True
        response = self.put(self.ticket_url(), runners=runners)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([r["is_debuffer"] for r in response.json()["runners"]], [False, False, True])
        # Left out = no.
        response = self.put(self.ticket_url())
        self.assertEqual([r["is_debuffer"] for r in response.json()["runners"]], [False, False, False])

    def test_a_second_put_replaces_the_same_row(self):
        self.put(self.ticket_url(), races=self.races(0))
        self.put(self.ticket_url(), races=self.races(2, 2), note="rain")
        run = PvpRun.objects.get()
        self.assertEqual([race.winner for race in run.races.all()], [2, 2])
        self.assertEqual(run.note, "rain")

    def test_a_lost_race_is_kept_apart_from_an_unraced_one(self):
        self.put(self.ticket_url(), races=self.races(None))
        self.assertEqual(PvpRunRace.objects.count(), 1)
        self.assertIsNone(PvpRunRace.objects.get().winner)

    def test_the_final_takes_a_group_and_a_placement(self):
        response = self.put(
            self.final_url(), races=self.races(1), finals_group="A", placement=1
        )
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual((body["stage"], body["day"], body["ticket"]), ("final", None, None))
        self.assertEqual((body["finals_group"], body["placement"]), ("A", 1))

    def test_loh_tickets_reach_day_six_ticket_five(self):
        self.assertEqual(self.put(self.ticket_url(day=6, ticket=5, kind="loh")).status_code, 200)

    def test_the_loh_top_96_keeps_a_team_a_placement_and_a_note(self):
        url = self.final_url(kind="loh", event=self.loh.id)
        response = self.client.put(url, {"placement": 42, "note": "Best one yet"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((response.json()["stage"], response.json()["placement"]), ("final", 42))
        response = self.put(url, placement=42)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(response.json()["runners"]), 3)
        # Every LoH player is ranked, Top 96 or not (a tester, 2026-11-25).
        response = self.client.put(url, {"placement": 1_000_000}, format="json")
        self.assertEqual((response.status_code, response.json()["placement"]), (200, 1_000_000))
        response = self.client.put(url, {"placement": 1_000_001}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "A League of Heroes placement is 1st to 1,000,000th.")
        self.assertEqual(
            self.client.put(url, {"placement": 1, "finals_group": "A"}, format="json").status_code, 400
        )
        self.assertEqual(
            self.client.put(url, {"races": [{"race": 1, "winner": None}]}, format="json").status_code, 400
        )

    def test_guests_cannot_save(self):
        self.assertEqual(self.put(self.ticket_url(), client=APIClient()).status_code, 401)


class LeagueTests(PvpRunFixture):
    """The league a Champions Meeting final was run in."""

    def league(self):
        return PvpRun.objects.get(stage="final").finals_league

    def test_it_is_saved_and_read_back(self):
        for league in ("graded", "open"):
            response = self.put(self.final_url(), finals_league=league)
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.json()["finals_league"], league)
            listed = self.client.get(f"/pvp-runs/cm/{self.cm.id}").json()
            self.assertEqual([run["finals_league"] for run in listed], [league])

    def test_a_final_that_never_said_reads_blank(self):
        self.assertEqual(self.put(self.final_url(), placement=1).json()["finals_league"], "")

    def test_a_put_without_the_key_keeps_it(self):
        # A tab opened before the league existed saves the rest of the final.
        self.put(self.final_url(), finals_league="open")
        response = self.put(self.final_url(), finals_group="A", placement=2)
        self.assertEqual(response.json()["finals_league"], "open")
        bulk = self.client.put(
            f"/pvp-runs/cm/{self.cm.id}/slots",
            {"slots": [{"stage": "final", "run": {"placement": 3}}]},
            format="json",
        )
        self.assertEqual(bulk.status_code, 200, bulk.content)
        self.assertEqual((bulk.json()[0]["placement"], bulk.json()[0]["finals_league"]), (3, "open"))

    def test_an_explicit_blank_clears_it(self):
        self.put(self.final_url(), finals_league="open")
        self.assertEqual(self.put(self.final_url(), finals_league="").json()["finals_league"], "")
        self.assertEqual(self.league(), "")

    def test_a_days_ticket_and_a_loh_refuse_it(self):
        loh = self.final_url(kind="loh", event=self.loh.id)
        for url in (self.ticket_url(), loh):
            response = self.put(url, finals_league="open")
            self.assertEqual(response.status_code, 400, response.content)
            self.assertIn("error", response.json())
        self.assertFalse(PvpRun.objects.exists())
        # The site sends every key, so a blank one is fine on both.
        for url in (self.ticket_url(), loh):
            self.assertEqual(self.put(url, finals_league="").status_code, 200)

    def test_anything_else_is_refused(self):
        for junk in ("Open League", "OPEN", "x", 1, None, ["open"]):
            response = self.put(self.final_url(), finals_league=junk)
            self.assertEqual(response.status_code, 400, f"{junk!r} was taken")
        self.assertFalse(PvpRun.objects.exists())


class EventAnswerTests(PvpRunFixture):
    """The league, the Round 2 group and "did not qualify": what a player says
    once about a whole Champions Meeting, kept on its final's row."""

    ANSWERS = {"finals_league": "graded", "round_two_group": "B", "missed_finals": True}

    def slots(self, *entries):
        response = self.client.put(
            f"/pvp-runs/cm/{self.cm.id}/slots",
            {"slots": [{"stage": "final", "run": run} for run in entries]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def answers(self):
        final = PvpRun.objects.get(stage="final")
        return {key: getattr(final, key) for key in self.ANSWERS}

    def test_they_are_saved_and_read_back(self):
        self.assertEqual(self.put(self.final_url(), runners=[]).json()["round_two_group"], "")
        self.assertIs(self.put(self.final_url(), runners=[]).json()["missed_finals"], False)
        body = self.put(self.final_url(), runners=[], **self.ANSWERS).json()
        self.assertEqual({key: body[key] for key in self.ANSWERS}, self.ANSWERS)
        listed = self.client.get(f"/pvp-runs/cm/{self.cm.id}").json()[0]
        self.assertEqual({key: listed[key] for key in self.ANSWERS}, self.ANSWERS)

    def test_a_put_without_the_keys_keeps_them(self):
        """What a tab opened before the fields existed sends, on both routes."""
        self.put(self.final_url(), runners=[], **self.ANSWERS)
        self.assertEqual(self.put(self.final_url(), note="rain").status_code, 200)
        self.assertEqual(self.answers(), self.ANSWERS)
        # The live site's own body: every key it knows, the new ones left out.
        self.slots({"runners": [], "races": [], "finals_group": "", "placement": None, "note": "",
                    "skipped": False, "team": None})
        self.assertEqual(self.answers(), self.ANSWERS)

    def test_sent_blank_they_are_cleared(self):
        self.put(self.final_url(), **self.ANSWERS)
        self.put(self.final_url(), finals_league="", round_two_group="", missed_finals=False)
        self.assertEqual(self.answers(), {"finals_league": "", "round_two_group": "", "missed_finals": False})

    def test_clearing_the_final_keeps_them_and_nothing_else(self):
        logged = {"races": self.races(1), "placement": 1, "finals_group": "A", "note": "rain"}
        for answers in ({"finals_league": "open"}, {"round_two_group": "A"}):
            for clear in ("delete", "bulk"):
                with self.subTest(answers=answers, clear=clear):
                    PvpRun.objects.all().delete()
                    self.put(self.final_url(), **logged, **answers)
                    if clear == "delete":
                        self.assertEqual(self.client.delete(self.final_url()).status_code, 204)
                    else:
                        self.slots(None)
                    self.assertEqual(
                        self.answers(), {"finals_league": "", "round_two_group": "", "missed_finals": False, **answers}
                    )
                    final = PvpRun.objects.get(stage="final")
                    self.assertEqual(
                        (final.finals_group, final.placement, final.note, final.team_id), ("", None, "", None)
                    )
                    self.assertFalse(final.races.exists() or final.runners.exists())

    def test_clearing_a_missed_final_keeps_that_too(self):
        self.put(self.final_url(), missed_finals=True)
        self.client.delete(self.final_url())
        self.assertIs(self.answers()["missed_finals"], True)

    def test_a_final_with_no_answer_is_deleted_when_cleared(self):
        self.put(self.final_url(), placement=1)
        self.client.delete(self.final_url())
        self.assertFalse(PvpRun.objects.exists())

    def test_a_missed_final_has_no_result(self):
        for result, message in (
            ({"races": self.races(None)}, "You logged a Finals race, so you qualified."),
            ({"finals_group": "B"}, "You logged a Finals group or placement, so you qualified."),
            ({"placement": 3}, "You logged a Finals group or placement, so you qualified."),
        ):
            with self.subTest(result=result):
                response = self.put(self.final_url(), missed_finals=True, **result)
                self.assertEqual((response.status_code, response.json()), (400, {"error": message}))
                self.assertFalse(PvpRun.objects.exists())

    def test_an_older_tab_cannot_log_a_race_over_a_missed_final(self):
        self.put(self.final_url(), runners=[], missed_finals=True)
        response = self.put(self.final_url(), races=self.races(0), placement=1)
        self.assertEqual(response.status_code, 400)
        self.assertIn("Reload", response.json()["error"])
        self.assertIs(self.answers()["missed_finals"], True)
        self.assertFalse(PvpRunRace.objects.exists())
        # Taken back in the same save, as a replay import does, the race is fine.
        response = self.put(self.final_url(), races=self.races(0), placement=1, missed_finals=False)
        self.assertEqual(response.status_code, 200, response.content)

    def test_a_days_ticket_and_a_loh_refuse_them(self):
        loh = self.final_url(kind="loh", event=self.loh.id)
        for url in (self.ticket_url(), loh):
            for answer in ({"round_two_group": "A"}, {"missed_finals": True}):
                self.assertEqual(self.put(url, **answer).status_code, 400, (url, answer))
        self.assertFalse(PvpRun.objects.exists())
        # The site sends every key, so blank ones are fine on both.
        for url in (self.ticket_url(), loh):
            self.assertEqual(self.put(url, round_two_group="", missed_finals=False).status_code, 200)

    def test_anything_else_is_refused(self):
        for junk in ({"round_two_group": "C"}, {"round_two_group": None}, {"missed_finals": "maybe"},
                     {"missed_finals": None}):
            self.assertEqual(self.put(self.final_url(), **junk).status_code, 400, junk)
        self.assertFalse(PvpRun.objects.exists())

    def test_the_database_holds_the_shape(self):
        day = {"user": self.user, "champions_meeting": self.cm, "stage": "day", "day": 1, "ticket": 1}
        final = {"user": self.user, "champions_meeting": self.cm, "stage": "final", "missed_finals": True}
        for wrong in ({**day, "round_two_group": "A"}, {**day, "missed_finals": True},
                      {**final, "placement": 1}, {**final, "finals_group": "A"}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                PvpRun.objects.create(**wrong)

    def test_the_league_and_the_round_two_group_leave_the_final_on_its_team(self):
        """Both are said on Day 1, days before the Finals: the row still takes
        its team's new lineup. "Did not qualify" is a result, so it doesn't."""
        for answer, follows in (
            ({"finals_league": "open"}, True), ({"round_two_group": "A"}, True), ({"missed_finals": True}, False)
        ):
            with self.subTest(answer=answer):
                PvpRun.objects.all().delete()
                PvpTeam.objects.all().delete()
                member = {"position": 0, "uma": self.oguri.id, "style": "front", "cards": []}
                body = {"kind": "cm", "event": self.cm.id, "members": [member]}
                team = self.client.post("/pvp-teams", body, format="json").json()
                saved = self.put(self.final_url(), runners=self.runners(self.oguri), team=team["id"], **answer)
                self.assertEqual(saved.json()["team"], team["id"], saved.content)
                changed = {"members": [{**member, "uma": self.gold_ship.id}]}
                self.assertEqual(
                    self.client.put(f"/pvp-teams/{team['id']}", changed, format="json").status_code, 200
                )
                ran = PvpRunRunner.objects.get().uma_id
                self.assertEqual(ran, self.gold_ship.id if follows else self.oguri.id)

    def test_a_kept_missed_final_counts_as_logged_too(self):
        """An older tab's save, which has no such key, must not make the final
        look empty again to the team it came from."""
        self.put(self.final_url(), missed_finals=True)
        self.put(self.final_url(), note="rain")
        self.assertFalse(unraced_runs().exists())


class WinnerNotSaidTests(PvpRunFixture):
    """A race won without saying who won it (notes/runs-without-winners-plan.md)."""

    def test_it_is_saved_and_read_back(self):
        races = self.races(PVP_WINNER_NOT_SAID, 0, None)
        response = self.put(self.ticket_url(), races=races)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([race["winner"] for race in response.json()["races"]], [9, 0, None])
        # An older tab sends back what it was given, 9 included.
        self.assertEqual(self.put(self.ticket_url(), races=response.json()["races"]).status_code, 200)
        listed = self.client.get(f"/pvp-runs/cm/{self.cm.id}").json()
        self.assertEqual([race["winner"] for race in listed[0]["races"]], [9, 0, None])

    def test_the_bulk_route_takes_it_too(self):
        run = {"runners": self.runners(self.oguri), "races": self.races(PVP_WINNER_NOT_SAID)}
        response = self.client.put(
            f"/pvp-runs/cm/{self.cm.id}/slots",
            {"slots": [{"stage": "day", "day": 1, "ticket": 1, "run": run}]}, format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()[0]["races"][0]["winner"], 9)

    def test_only_on_a_champions_meeting_ticket_somebody_ran(self):
        won = self.races(PVP_WINNER_NOT_SAID)
        for message, response in (
            ("Pick your placement instead.", self.put(self.final_url(), races=won)),
            ("A League of Heroes race needs the uma that won.", self.put(self.ticket_url(kind="loh"), races=won)),
            ("Pick the umas that ran it first.", self.put(self.ticket_url(), runners=[], races=won)),
        ):
            self.assertEqual((response.status_code, response.json()), (400, {"error": message}))
        self.assertFalse(PvpRunRace.objects.exists())

    def test_no_other_number_is_a_winner(self):
        for number in (-1, 3, 8, 10):
            self.assertEqual(self.put(self.ticket_url(), races=self.races(number)).status_code, 400, number)
        run = PvpRun.objects.create(user=self.user, champions_meeting=self.cm, stage="day", day=1, ticket=1)
        PvpRunRace.objects.create(run=run, race=1, winner=PVP_WINNER_NOT_SAID)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PvpRunRace.objects.create(run=run, race=2, winner=PVP_TEAM_SIZE)


class SkipTests(PvpRunFixture):
    """A skip is the player's word that the races a ticket doesn't list never ran."""

    def test_a_whole_ticket_can_be_skipped(self):
        response = self.put(self.ticket_url(), runners=[], skipped=True)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((response.json()["skipped"], response.json()["races"]), (True, []))

    def test_a_ticket_can_stop_after_some_races(self):
        self.put(self.ticket_url(), races=self.races(0, None), skipped=True)
        run = PvpRun.objects.get()
        self.assertTrue(run.skipped)
        self.assertEqual(run.races.count(), 2)

    def test_a_put_without_the_flag_undoes_it(self):
        # Slow typing, not a skip: the player logs race 3 after all.
        self.put(self.ticket_url(), races=self.races(0, None), skipped=True)
        self.put(self.ticket_url(), races=self.races(0, None, 1))
        self.assertFalse(PvpRun.objects.get().skipped)

    def test_a_run_says_it_is_not_skipped(self):
        self.assertIs(self.put(self.ticket_url()).json()["skipped"], False)


class RefusalTests(PvpRunFixture):

    def assert_refused(self, response, status=400):
        self.assertEqual(response.status_code, status, response.content)
        self.assertIn("error", response.json())
        self.assertFalse(PvpRun.objects.exists())

    def test_slots_outside_the_event_are_404(self):
        self.assert_refused(self.put(self.ticket_url(day=5)), 404)
        self.assert_refused(self.put(self.ticket_url(ticket=5)), 404)
        self.assert_refused(self.put(self.ticket_url(day=0)), 404)

    def test_an_unknown_event_or_kind_is_404(self):
        self.assert_refused(self.put(self.ticket_url(event=9999)), 404)
        self.assert_refused(self.client.put("/pvp-runs/tt/1/day/1/ticket/1", {}, format="json"), 404)

    def test_six_races(self):
        self.assert_refused(self.put(self.ticket_url(), races=self.races(0, 0, 0, 0, 0, 0)))

    def test_two_races_in_the_final(self):
        self.assert_refused(self.put(self.final_url(), races=self.races(0, 1)))

    def test_the_same_race_twice(self):
        self.assert_refused(self.put(
            self.ticket_url(), races=[{"race": 1, "winner": 0}, {"race": 1, "winner": 1}]
        ))

    def test_a_win_by_an_empty_spot(self):
        self.assert_refused(self.put(
            self.ticket_url(), runners=self.runners(self.oguri), races=self.races(2)
        ))

    def test_the_lineup_follows_the_team_rules(self):
        self.assert_refused(self.put(
            self.ticket_url(), runners=self.runners(self.oguri, self.oguri_xmas)
        ))
        self.assert_refused(self.put(
            self.ticket_url(), runners=self.runners(self.oguri, self.maruzensky, self.gold_ship, self.oguri_xmas)
        ))

    def test_a_placement_on_a_day_or_out_of_range(self):
        self.assert_refused(self.put(self.ticket_url(), placement=1))
        self.assert_refused(self.put(self.ticket_url(), finals_group="A"))
        self.assert_refused(self.put(self.final_url(), placement=4))

    def test_a_skipped_final(self):
        self.assert_refused(self.put(self.final_url(), skipped=True))

    def test_skipping_a_ticket_with_every_race_logged(self):
        self.assert_refused(self.put(self.ticket_url(), races=self.races(0, 0, 0, 0, 0), skipped=True))

    def test_a_refused_put_changes_nothing(self):
        self.put(self.ticket_url(), races=self.races(0, 1))
        response = self.put(self.ticket_url(), races=self.races(0, 0, 0, 0, 0, 0))
        self.assertEqual(response.status_code, 400)
        self.assertEqual([race.winner for race in PvpRunRace.objects.all()], [0, 1])

    def test_a_long_note(self):
        self.assert_refused(self.put(self.ticket_url(), note="x" * 121))


class ReadAndClearTests(PvpRunFixture):

    def test_list_returns_only_this_event_and_this_player(self):
        self.put(self.ticket_url(day=1, ticket=1))
        self.put(self.ticket_url(day=1, ticket=1, kind="loh"))
        self.put(self.final_url())
        other, _ = auth_client(make_user("rival"))
        self.put(self.ticket_url(day=1, ticket=2), client=other)

        runs = self.client.get(f"/pvp-runs/cm/{self.cm.id}").json()
        self.assertEqual([(run["stage"], run["ticket"]) for run in runs], [("day", 1), ("final", None)])

    def test_delete_clears_one_slot_and_is_idempotent(self):
        self.put(self.ticket_url(ticket=1))
        self.put(self.ticket_url(ticket=2))
        self.assertEqual(self.client.delete(self.ticket_url(ticket=1)).status_code, 204)
        self.assertEqual(self.client.delete(self.ticket_url(ticket=1)).status_code, 204)
        self.assertEqual(list(PvpRun.objects.values_list("ticket", flat=True)), [2])
        self.assertFalse(PvpRunRunner.objects.filter(run__ticket=1).exists())

    def test_someone_else_cannot_clear_your_ticket(self):
        self.put(self.ticket_url())
        other, _ = auth_client(make_user("rival"))
        other.delete(self.ticket_url())
        self.assertEqual(PvpRun.objects.count(), 1)


class HistoryTests(PvpRunFixture):
    """GET /pvp-runs: every run the caller logged, across events."""

    def test_every_event_and_the_final(self):
        self.put(self.ticket_url(day=1, ticket=1), races=self.races(0))
        self.put(self.final_url(), races=self.races(1), finals_group="A", placement=2)
        self.put(self.ticket_url(day=6, ticket=5, kind="loh"), races=self.races(None))
        response = self.client.get("/pvp-runs")
        self.assertEqual(response.status_code, 200, response.content)
        slots = {(run["kind"], run["event"], run["stage"]) for run in response.json()}
        self.assertEqual(slots, {
            ("cm", self.cm.id, "day"), ("cm", self.cm.id, "final"), ("loh", self.loh.id, "day"),
        })
        final = next(run for run in response.json() if run["stage"] == "final")
        self.assertEqual((final["finals_group"], final["placement"]), ("A", 2))

    def test_only_the_callers_runs(self):
        other, _ = auth_client(make_user("rival"))
        self.put(self.ticket_url(), client=other, races=self.races(0))
        self.assertEqual(self.client.get("/pvp-runs").json(), [])

    def test_runs_stay_grouped_by_event(self):
        second = make_champions_meeting()
        self.put(self.ticket_url(day=1, ticket=1), races=self.races(0))
        self.put(self.ticket_url(day=1, ticket=1, event=second.id), races=self.races(0))
        self.put(self.ticket_url(day=2, ticket=1), races=self.races(0))
        events = [run["event"] for run in self.client.get("/pvp-runs").json()]
        self.assertEqual(events, sorted(events))

    def test_guests_are_refused(self):
        self.assertEqual(APIClient().get("/pvp-runs").status_code, 401)


# Picture URLs go through default_storage; see test_pvp_teams.LifecycleTests.
@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class LifecycleTests(PvpRunFixture):

    def test_a_run_save_keeps_the_public_payload(self):
        APIClient().get("/calculator-data")
        self.put(self.ticket_url(), races=self.races(0))
        self.client.delete(self.ticket_url())
        self.assertIsNotNone(public_payload_cache.read(), "a run save dropped /calculator-data")

    def test_editing_the_team_never_touches_a_run(self):
        team = self.client.post(
            "/pvp-teams",
            {"kind": "cm", "event": self.cm.id, "members": [
                {"position": 0, "uma": self.oguri.id, "style": "pace", "cards": []},
            ]},
            format="json",
        ).json()
        self.put(self.ticket_url(), runners=self.runners(self.oguri))
        self.client.delete(f"/pvp-teams/{team['id']}")
        self.assertEqual(PvpRunRunner.objects.get().uma, self.oguri)

    def test_deleting_the_account_deletes_its_runs(self):
        self.put(self.ticket_url(), races=self.races(0))
        self.assertEqual(self.client.delete("/account").status_code, 204)
        self.assertFalse(PvpRun.objects.exists())
        self.assertFalse(PvpRunRace.objects.exists())


class PlacesTests(PvpRunFixture):
    """Places and Won by on a race (notes/cm-runs-plan-2.md, PR 1)."""

    def placed(self, winner, *places, **extra):
        race = {"race": 1, "winner": winner, "places": [{"position": p, "place": n} for p, n in places]}
        race.update(extra)
        return [race]

    def test_places_and_won_by_round_trip(self):
        res = self.put(self.ticket_url(), races=[
            {"race": 1, "winner": 0, "places": [{"position": 0, "place": 1}, {"position": 1, "place": 4}]},
            {"race": 2, "winner": None, "places": [{"position": 0, "place": 2}], "lost_to": self.oguri_xmas.id},
        ])
        self.assertEqual(res.status_code, 200, res.content)
        races = res.json()["races"]
        self.assertEqual([(p["position"], p["place"]) for p in races[0]["places"]], [(0, 1), (1, 4)])
        self.assertEqual(races[1]["lost_to"], self.oguri_xmas.id)
        self.assertEqual(races[1]["lost_to_style"], "")
        listed = self.client.get(f"/pvp-runs/cm/{self.cm.id}").json()[0]["races"]
        self.assertEqual(listed, races)

    def test_the_place_rules(self):
        cases = [
            (self.placed(0, (0, 1), (1, 1)), "Two of your umas can't finish in the same place."),
            (self.placed(0, (0, 3)), "The uma that won finished 1st."),
            (self.placed(0, (1, 1)), "The uma that won finished 1st."),
            (self.placed(None, (2, 1)), "On a loss, none of yours finished 1st."),
            (self.placed(0, (0, 1), lost_to=self.oguri_xmas.id), "Only a loss has a winner from another team."),
            (self.placed(None, lost_to=999999), "That uma isn't in the catalogue."),
        ]
        for races, message in cases:
            res = self.put(self.ticket_url(), races=races)
            self.assertEqual((res.status_code, res.json()["error"]), (400, message), races)
        res = self.put(self.ticket_url(), races=self.placed(None, (0, 10)))
        self.assertEqual(
            (res.status_code, res.json()["error"]),
            (400, "A Champions Meeting race has 9 runners, so a place is 1st to 9th."),
        )

    def test_a_loh_race_takes_places_1st_to_12th(self):
        # Your three, the opponent's three and six NPCs (notes/loh-places-plan.md).
        # `winner` keeps its meaning, one of yours 1st, so the CM rules hold.
        url = self.ticket_url(kind="loh")
        res = self.put(url, races=self.placed(1, (0, 4), (1, 1), (2, 12)))
        self.assertEqual(res.status_code, 200, res.content)
        places = res.json()["races"][0]["places"]
        self.assertEqual([(p["position"], p["place"]) for p in places], [(0, 4), (1, 1), (2, 12)])
        res = self.put(url, races=self.placed(None, (0, 13)))
        self.assertEqual(res.status_code, 400)
        res = self.put(url, races=self.placed(None, (0, 11), (1, 11)))
        self.assertEqual(res.json()["error"], "Two of your umas can't finish in the same place.")
        res = self.put(url, races=self.placed(None, (2, 1)))
        self.assertEqual(res.json()["error"], "On a loss, none of yours finished 1st.")

    def test_a_put_without_places_keeps_them(self):
        # A tab on an older build sends races without places or a Won by:
        # what another device logged stays.
        self.put(self.ticket_url(), races=[
            {"race": 1, "winner": None, "places": [{"position": 0, "place": 2}], "lost_to": self.oguri_xmas.id},
            {"race": 2, "winner": 1, "places": [{"position": 1, "place": 1}]},
        ])
        res = self.put(self.ticket_url(), races=self.races(None, 1, 0))
        races = res.json()["races"]
        self.assertEqual([(p["position"], p["place"]) for p in races[0]["places"]], [(0, 2)])
        self.assertEqual(races[0]["lost_to"], self.oguri_xmas.id)
        self.assertEqual([(p["position"], p["place"]) for p in races[1]["places"]], [(1, 1)])
        # A changed winner drops places that no longer agree, and a win drops the Won by.
        res = self.put(self.ticket_url(), races=self.races(0, 1))
        races = res.json()["races"]
        self.assertEqual((races[0]["places"], races[0]["lost_to"]), ([], None))
        # Sent empty, they are cleared.
        res = self.put(self.ticket_url(), races=[{"race": 1, "winner": None, "places": [], "lost_to": None}])
        self.assertEqual((res.json()["races"][0]["places"], res.json()["races"][0]["lost_to"]), ([], None))

    def test_a_win_with_nobody_named_leaves_room_for_the_one_who_won(self):
        won, reload_first = PVP_WINNER_NOT_SAID, "Reload the page"
        for places, answer in (
            ([(0, 4)], 200), ([(0, 4), (2, 9)], 200),
            # All three placed and nobody 1st is a loss, and a 1st says who won.
            ([(0, 4), (1, 2), (2, 9)], 400), ([(1, 1)], 400),
        ):
            res = self.put(self.ticket_url(), races=self.placed(won, *places))
            self.assertEqual(res.status_code, answer, (places, res.content))
            if answer == 400:
                self.assertIn(reload_first, res.json()["error"])
        res = self.put(self.ticket_url(), races=self.placed(won, lost_to=self.oguri_xmas.id))
        self.assertEqual(res.json()["error"], "Only a loss has a winner from another team.")

    def test_a_put_without_places_keeps_them_beside_a_win_with_nobody_named(self):
        def after(*places):
            """The places left when a tab on an older build turns the race into such a win."""
            sent = self.put(self.ticket_url(), races=self.placed(0 if (0, 1) in places else None, *places))
            self.assertEqual(sent.status_code, 200, sent.content)
            race = self.put(self.ticket_url(), races=self.races(PVP_WINNER_NOT_SAID)).json()["races"][0]
            self.assertEqual(race["winner"], PVP_WINNER_NOT_SAID)
            return [(place["position"], place["place"]) for place in race["places"]]

        self.assertEqual(after((0, 2), (1, 5)), [(0, 2), (1, 5)])
        self.assertEqual(after((0, 1), (1, 5)), [])
        self.assertEqual(after((0, 2), (1, 5), (2, 6)), [])

    def test_win_rates_read_the_winner_alone(self):
        self.put(self.ticket_url(), races=[{"race": 1, "winner": None, "places": [{"position": 0, "place": 2}]}])
        race = PvpRunRace.objects.get()
        self.assertIsNone(race.winner)
        self.assertEqual(race.places.get().place, 2)
