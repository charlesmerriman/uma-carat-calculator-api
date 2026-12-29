"""PUT /pvp-runs/<kind>/<event_id>/slots: many tickets in one request, all or nothing.

What "Use Team 1 for all of them" and its Undo send, in place of one request
per ticket (views/pvp_run.py, "THE BULK ROUTE"). The rules of ONE ticket are
test_pvp_runs.py's and test_runs_follow_team.py's: the bulk route runs the same
code, so these tests are about what a list adds. It leaves what the same
requests sent one by one would leave, a refusal anywhere saves nothing, it has
a cap, and it costs fewer queries than the requests it replaces.
"""

from unittest import mock

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from calculatorapi import public_payload_cache, pvp_runs, pvp_teams
from calculatorapi.models import PVP_RUN_DAYS, PVP_RUN_TICKETS, PvpRun, PvpTeam, PvpTeamMember, TrainedUma
from calculatorapi.tests.base import PLAIN_TEST_STORAGES
from calculatorapi.tests.factories import auth_client, make_user
from calculatorapi.tests.test_pvp_runs import PvpRunFixture
from calculatorapi.tests.test_trained_umas import STATS


class BulkFixture(PvpRunFixture):
    """The run fixture, plus a My team team ("Team 1": Oguri Cap, Maruzensky,
    Gold Ship) and the helpers that build a bulk body."""

    def setUp(self):
        super().setUp()
        self.team = self.make_team(self.oguri, self.maruzensky, self.gold_ship)

    def make_team(self, *umas, client=None, kind="cm"):
        event = self.cm.id if kind == "cm" else self.loh.id
        response = (client or self.client).post("/pvp-teams", {
            "kind": kind, "event": event, "name": "Team 1",
            "members": [{"position": i, "uma": uma.id, "style": "front", "cards": []} for i, uma in enumerate(umas)],
        }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return PvpTeam.objects.get(id=response.json()["id"])

    def team_runners(self, veteran=None):
        """Team 1's lineup as a ticket's runners; `veteran` rides on Oguri Cap."""
        runners = self.runners(self.oguri, self.maruzensky, self.gold_ship)
        if veteran is not None:
            runners[0]["trained_uma"] = veteran.id
        return runners

    def entry(self, day=1, ticket=1, **run):
        """One day ticket of a bulk body. The run is the single PUT's body."""
        run.setdefault("runners", self.team_runners())
        return {"stage": "day", "day": day, "ticket": ticket, "run": run}

    def final(self, **run):
        run.setdefault("runners", self.team_runners())
        return {"stage": "final", "run": run}

    def clear(self, day=1, ticket=1):
        return {"stage": "day", "day": day, "ticket": ticket, "run": None}

    def slots_url(self, kind="cm", event=None):
        event = event or (self.cm.id if kind == "cm" else self.loh.id)
        return f"/pvp-runs/{kind}/{event}/slots"

    def bulk(self, entries, client=None, **where):
        return (client or self.client).put(self.slots_url(**where), {"slots": entries}, format="json")

    def one_by_one(self, entries):
        """The same entries through the single routes, in the same order."""
        for entry in entries:
            url = self.final_url() if entry["stage"] == "final" else self.ticket_url(entry["day"], entry["ticket"])
            if entry["run"] is None:
                response = self.client.delete(url)
            else:
                response = self.client.put(url, entry["run"], format="json")
            self.assertIn(response.status_code, (200, 204), response.content)

    def listed(self, kind="cm"):
        event = self.cm.id if kind == "cm" else self.loh.id
        return self.client.get(f"/pvp-runs/{kind}/{event}").json()

    def state(self, with_times=False):
        """Everything a run save can change: the event's runs as a GET returns
        them, and Team 1's members (a veteran picked on a ticket goes back to
        its team). `updated_at` is left out unless asked: two passes of the
        same writes never share a clock."""
        runs = self.listed()
        members = list(
            PvpTeamMember.objects.filter(team=self.team).order_by("position")
            .values_list("position", "uma_id", "style", "is_debuffer", "trained_uma_id")
        )
        if with_times:
            return {"runs": runs, "members": members, "team_saved": PvpTeam.objects.get(id=self.team.id).updated_at}
        for run in runs:
            del run["updated_at"]
        return {"runs": runs, "members": members}


class BulkEquivalenceTests(BulkFixture):
    """The bulk route leaves exactly what the single routes leave."""

    def seed(self):
        """Two tickets logged earlier: one the list clears, one it rewrites."""
        self.one_by_one([
            self.entry(3, 1, note="warm-up"),
            self.entry(3, 2, races=self.races(0, None)),
        ])

    def reset(self):
        """Back to before the seed: no runs, and no veteran on the team."""
        PvpRun.objects.filter(user=self.user).delete()
        PvpTeamMember.objects.filter(team=self.team).update(trained_uma=None)

    def test_it_leaves_what_the_same_requests_one_by_one_leave(self):
        veteran = TrainedUma.objects.create(user=self.user, uma=self.oguri, source="manual", **STATS)
        entries = [
            # Two tickets that follow Team 1.
            self.entry(1, 1, team=self.team.id),
            self.entry(1, 2, team=self.team.id),
            # A veteran picked on a third: she goes to the team, and from
            # there to the two tickets above (test_runs_follow_team.py).
            self.entry(1, 3, team=self.team.id, runners=self.team_runners(veteran)),
            # A raced ticket without her: no longer the team's lineup, so its
            # link is dropped. Places and a Won by ride along.
            self.entry(2, 1, team=self.team.id, races=[
                {"race": 1, "winner": 0, "places": [{"position": 0, "place": 1}, {"position": 1, "place": 4}]},
                {"race": 2, "winner": None, "places": [{"position": 2, "place": 3}], "lost_to": self.oguri_xmas.id},
            ]),
            # Skipped whole, the Finals, a rewrite of a logged ticket, a clear.
            self.entry(2, 2, runners=[], skipped=True),
            self.final(races=self.races(1), finals_group="A", placement=1, note="won it"),
            self.entry(3, 2, races=self.races(2, 2, 0), note="again"),
            self.clear(3, 1),
            # Clearing a ticket nothing was logged on is fine, as a DELETE is.
            self.clear(4, 4),
        ]

        self.seed()
        self.one_by_one(entries)
        expected = self.state()
        # The scenario did what the comments above say, so the comparison
        # below is not two empty lists agreeing.
        self.assertEqual(len(expected["runs"]), 7)
        self.assertEqual(expected["members"][0][-1], veteran.id)
        by_slot = {(run["day"], run["ticket"]): run for run in expected["runs"]}
        self.assertEqual(by_slot[(1, 1)]["runners"][0]["trained_uma"], veteran.id)
        self.assertEqual((by_slot[(1, 1)]["team"], by_slot[(2, 1)]["team"]), (self.team.id, None))

        self.reset()
        self.seed()
        response = self.bulk(entries)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.state(), expected)

    def test_the_answer_is_the_events_runs_as_a_get_returns_them(self):
        self.one_by_one([self.entry(4, 1, races=self.races(0))])  # not in the list below
        response = self.bulk([self.entry(1, 1, team=self.team.id), self.final(placement=2, finals_group="B")])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), self.listed())
        self.assertEqual(
            [(run["stage"], run["day"], run["ticket"]) for run in response.json()],
            [("day", 1, 1), ("day", 4, 1), ("final", None, None)],
        )

    def test_a_whole_league_of_heroes_fits_in_one_request(self):
        """Every slot a League of Heroes has, its 30 tickets and the Top 96.
        The site sends the 30 tickets at most (the Top 96 is never filled in
        bulk), so this is one past the largest real list."""
        entries = [
            self.entry(day, ticket)
            for day in range(1, PVP_RUN_DAYS["loh"] + 1)
            for ticket in range(1, PVP_RUN_TICKETS["loh"] + 1)
        ]
        entries.append(self.final(placement=42))
        response = self.bulk(entries, kind="loh")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(response.json()), 31)
        # And its Undo: every one of them cleared, in one request again.
        response = self.bulk([{**entry, "run": None} for entry in entries], kind="loh")
        self.assertEqual((response.status_code, response.json()), (200, []))

    def test_an_empty_list_changes_nothing(self):
        self.one_by_one([self.entry(1, 1)])
        response = self.bulk([])
        self.assertEqual((response.status_code, len(response.json())), (200, 1))

    # Picture URLs go through default_storage; see test_pvp_teams.LifecycleTests.
    @override_settings(STORAGES=PLAIN_TEST_STORAGES)
    def test_it_keeps_the_public_payload_like_a_single_save(self):
        APIClient().get("/calculator-data")
        self.bulk([self.entry(1, 1), self.entry(1, 2)])
        self.bulk([self.clear(1, 1)])
        self.assertIsNotNone(public_payload_cache.read(), "a bulk run save dropped /calculator-data")


class BulkAllOrNothingTests(BulkFixture):
    """One refused ticket anywhere in the list, and nothing is saved."""

    def assert_refused(self, response, message, slot=None, status=400):
        self.assertEqual(response.status_code, status, response.content)
        body = response.json()
        self.assertEqual(body["error"], message)
        # Which ticket, in a run's own three keys. Absent when the refusal is
        # about the request as a whole.
        self.assertEqual(body.get("slot"), slot)

    def test_a_refusal_late_in_the_list_undoes_the_tickets_before_it(self):
        """The hard case: the first entry has ALREADY written a veteran to the
        team and resynced the team's other ticket by the time the third is
        refused. All of it has to come back out."""
        veteran = TrainedUma.objects.create(user=self.user, uma=self.oguri, source="manual", **STATS)
        self.one_by_one([
            self.entry(1, 1, team=self.team.id),
            self.entry(1, 2, team=self.team.id),
            self.entry(1, 3, races=self.races(0, 1)),
        ])
        before = self.state(with_times=True)

        response = self.bulk([
            self.entry(1, 1, team=self.team.id, runners=self.team_runners(veteran)),
            self.entry(2, 1),                             # a new row
            self.clear(1, 2),                             # a delete
            # Refused by a rule in pvp_runs, so inside the transaction, after
            # the three above were written (a body the serializer refuses is
            # turned away before anything is: the next test).
            self.entry(1, 3, races=self.races(0, 0, 0, 0, 0), skipped=True),
            self.entry(2, 2),
        ])

        self.assert_refused(
            response, "All 5 races are logged, so none were skipped.", {"stage": "day", "day": 1, "ticket": 3}
        )
        self.assertEqual(self.state(with_times=True), before)

    def test_the_refusal_is_the_single_routes_sentence(self):
        """Each rule lives in one place, so the list answers what a single PUT
        answers (compare test_pvp_runs.RefusalTests), plus the slot."""
        first = {"stage": "day", "day": 1, "ticket": 1}
        cases = [
            # Refused by the body's serializer, before anything is looked up.
            (self.entry(note="x" * 121), "Ensure this field has no more than 120 characters.", first),
            (self.entry(runners=[{**runner, "position": 0} for runner in self.team_runners()[:2]]),
             "Two umas are in the same spot.", first),
            # Refused by pvp_runs' rules.
            (self.entry(runners=self.runners(self.oguri, self.oguri_xmas)),
             "A team can't have two outfits of the same uma.", first),
            (self.entry(placement=1), "Only the final has a league, a group and a placement.", first),
            (self.final(skipped=True), "Only a day's ticket can be skipped.",
             {"stage": "final", "day": None, "ticket": None}),
        ]
        for entry, message, slot in cases:
            # A good ticket first, so "nothing saved" means something.
            response = self.bulk([self.entry(4, 4), entry])
            self.assert_refused(response, message, slot)
            # The single route says the same sentence for the same body.
            url = self.final_url() if entry["stage"] == "final" else self.ticket_url()
            self.assertEqual(self.client.put(url, entry["run"], format="json").json()["error"], message)
            self.assertFalse(PvpRun.objects.exists())

    def test_someone_elses_team_or_veteran_is_refused(self):
        """Another account's ids read as "not yours", and the whole list goes."""
        rival = make_user("rival")
        rival_client, _ = auth_client(rival)
        rival_team = self.make_team(self.oguri, self.maruzensky, self.gold_ship, client=rival_client)
        rival_veteran = TrainedUma.objects.create(user=rival, uma=self.oguri, source="manual", **STATS)
        second = {"stage": "day", "day": 1, "ticket": 2}

        response = self.bulk([self.entry(1, 1), self.entry(1, 2, team=rival_team.id)])
        self.assert_refused(response, "That team isn't one of yours for this event.", second)
        response = self.bulk([self.entry(1, 1), self.entry(1, 2, runners=self.team_runners(rival_veteran))])
        self.assert_refused(response, "That veteran isn't in your collection any more.", second)
        self.assertFalse(PvpRun.objects.exists())

    def test_it_only_ever_reaches_the_callers_own_runs(self):
        """Slots are scoped to the caller, as on the single routes: the same
        slot in another account is a different row."""
        self.one_by_one([self.entry(1, 1, note="mine"), self.entry(1, 2, note="mine too")])
        rival_client, _ = auth_client(make_user("rival"))
        response = self.bulk([self.entry(1, 1, note="theirs"), self.clear(1, 2)], client=rival_client)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([run["note"] for run in response.json()], ["theirs"])
        self.assertEqual([run["note"] for run in self.listed()], ["mine", "mine too"])

    def test_an_unknown_event_or_kind_is_404_and_guests_are_refused(self):
        self.assert_refused(self.bulk([self.entry()], event=9999), "That event isn't on the site any more.", status=404)
        response = self.client.put("/pvp-runs/tt/1/slots", {"slots": [self.entry()]}, format="json")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.bulk([self.entry()], client=APIClient()).status_code, 401)
        self.assertFalse(PvpRun.objects.exists())

    def test_a_slot_the_event_does_not_have(self):
        """A 404 on the single route, where the slot is the URL. Here the slot
        is in the body, so it is a 400 that names it, like any refused ticket."""
        response = self.bulk([self.entry(1, 1), self.entry(5, 1)])
        self.assert_refused(response, "That ticket isn't in this event.", {"stage": "day", "day": 5, "ticket": 1})
        self.assertFalse(PvpRun.objects.exists())

    def test_the_same_slot_twice(self):
        response = self.bulk([self.entry(1, 1), self.entry(1, 2), self.entry(1, 1, note="again")])
        self.assert_refused(response, "The same ticket is in there twice.", {"stage": "day", "day": 1, "ticket": 1})
        response = self.bulk([self.final(), self.final()])
        self.assert_refused(
            response, "The same ticket is in there twice.", {"stage": "final", "day": None, "ticket": None}
        )
        self.assertFalse(PvpRun.objects.exists())

    def test_a_body_that_is_not_a_list_of_slots(self):
        shape = "A day's ticket names its day and its ticket, and the final names neither."
        bodies = [
            ({}, "This field is required."),
            ({"slots": "all of them"}, 'Expected a list of items but got type "str".'),
            ({"slots": [7]}, 'Expected a dictionary of items but got type "int".'),
            # A day with no ticket, a final with a day, no stage at all.
            ({"slots": [{"stage": "day", "day": 1, "run": None}]}, shape),
            ({"slots": [{"stage": "final", "day": 1, "ticket": 1, "run": None}]}, shape),
            ({"slots": [{"day": 1, "ticket": 1, "run": None}]}, "This field is required."),
            # `run` left out is never read as "clear it".
            ({"slots": [{"stage": "day", "day": 1, "ticket": 1}]}, "This field is required."),
        ]
        self.one_by_one([self.entry(1, 1)])
        for body, message in bodies:
            response = self.client.put(self.slots_url(), body, format="json")
            self.assert_refused(response, message)
        self.assertEqual(PvpRun.objects.count(), 1)


class BulkCapTests(BulkFixture):

    def test_the_cap_covers_every_kind_of_event(self):
        """Every ticket and the final, with room to spare: if the game adds
        days or tickets (models/pvp_run.py), this says to raise the cap too."""
        for kind, days in PVP_RUN_DAYS.items():
            self.assertLess(days * PVP_RUN_TICKETS[kind] + 1, pvp_runs.BULK_SLOT_CAP, kind)

    def test_a_list_past_the_cap_is_refused_whole(self):
        # The cap is checked on the list's length, before any entry is read,
        # so the entries need not be different slots.
        entries = [self.entry(1, 1)] * (pvp_runs.BULK_SLOT_CAP + 1)
        response = self.bulk(entries)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json(), {"error": f"One save takes up to {pvp_runs.BULK_SLOT_CAP} tickets."})
        self.assertFalse(PvpRun.objects.exists())


class BulkQueryCountTests(BulkFixture):
    """What the list costs, measured on the largest real case: a team put on
    a League of Heroes' 30 tickets.

    The cost is a fixed part (sign-in, the event, one read of the answer) plus
    a part per ticket, because each ticket runs the single route's save. That
    part is not batched across tickets on purpose: one ticket's save can
    rewrite the team and its other tickets (a veteran pick), so the next
    ticket has to read them again.

    Measured 2026-12-18 (SQLite, savepoints counted): 23 queries for one
    ticket, 487 for thirty (16 a ticket, 6 of them the three savepoints
    write_run opens and releases), against 690 for the same thirty as single
    PUTs. The test pins the two comparisons, not the exact counts, so a
    harmless extra query elsewhere doesn't fail it.
    """

    def setUp(self):
        super().setUp()
        self.loh_team = self.make_team(self.oguri, self.maruzensky, self.gold_ship, kind="loh")
        # One request first: the first of a test pays for lookups later ones
        # find cached (the sign-in token's content type, for one).
        self.listed(kind="loh")

    def loh_entries(self, count):
        slots = [
            (day, ticket)
            for day in range(1, PVP_RUN_DAYS["loh"] + 1)
            for ticket in range(1, PVP_RUN_TICKETS["loh"] + 1)
        ]
        return [self.entry(day, ticket, team=self.loh_team.id) for day, ticket in slots[:count]]

    def count_bulk(self, entries):
        with CaptureQueriesContext(connection) as queries:
            response = self.bulk(entries, kind="loh")
        self.assertEqual(response.status_code, 200, response.content)
        return len(queries)

    def count_one_by_one(self, entries):
        with CaptureQueriesContext(connection) as queries:
            for entry in entries:
                self.client.put(
                    self.ticket_url(entry["day"], entry["ticket"], kind="loh"), entry["run"], format="json"
                )
        return len(queries)

    def clear_all(self):
        PvpRun.objects.filter(user=self.user).delete()

    def test_the_cost_per_ticket_stays_flat_and_under_the_single_routes(self):
        one = self.count_bulk(self.loh_entries(1))
        self.clear_all()
        thirty = self.count_bulk(self.loh_entries(30))
        self.clear_all()
        singles = self.count_one_by_one(self.loh_entries(30))

        per_ticket = (thirty - one) / 29
        # Fewer than the 30 requests it replaces: the sign-in, the event and
        # the answer are read once, not 30 times.
        self.assertLess(thirty, singles)
        # And each ticket costs what one ticket costs, however long the list.
        self.assertLessEqual(per_ticket, one)


class LockTests(BulkFixture):
    """Every ticket write waits its turn on the account row, as a team's does
    (pvp_teams.lock_account): a ticket save can write the team, and a team save
    the tickets. SQLite can't race two requests, so this checks the lock is asked for."""

    def test_every_ticket_write_takes_the_account_lock(self):
        writes = {
            "a ticket saved": lambda: self.client.put(
                self.ticket_url(1, 1), {"runners": self.team_runners()}, format="json"
            ),
            "a ticket cleared": lambda: self.client.delete(self.ticket_url(1, 1)),
            "many at once": lambda: self.bulk([self.entry(1, 1), self.entry(1, 2)]),
        }
        for name, write in writes.items():
            with self.subTest(name):
                with mock.patch.object(pvp_teams, "lock_account", wraps=pvp_teams.lock_account) as lock:
                    self.assertLess(write().status_code, 300)
                lock.assert_called_once_with(self.user.pk)
