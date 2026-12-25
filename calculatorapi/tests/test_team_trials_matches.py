"""Team Trials stored matches: POST/GET/DELETE /team-trials/matches and how a
stored match counts into its week (notes/team-trials-plan-2.md, PR 7;
calculatorapi/team_trials_matches.py has the rules)."""

from unittest import mock

from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext

from calculatorapi import public_payload_cache, team_trials_matches, team_trials_weeks
from calculatorapi.models import TeamTrialsMatch, TeamTrialsMatchRunner, TeamTrialsWeek, TrainedUma
from calculatorapi.views import team_trials as team_trials_view

from .base import CalculatorTestCase
from .factories import auth_client, make_user
from .test_pvp_teams import make_uma
from .test_team_trials import STATS, utc

# Moments in the fixture's two weeks (WeekFixture: now is Wednesday 2026-12-16).
LAST_TUESDAY = "2026-12-08T10:00:00Z"
LAST_FRIDAY = "2026-12-11T20:30:00Z"
THIS_TUESDAY = "2026-12-15T09:15:00Z"


class MatchFixture(CalculatorTestCase):
    """An early-access account on Wednesday 2026-12-16, three umas, and
    veterans of two read from the game, so they carry the game's id for her."""

    NOW = utc(2026, 12, 16, 12)
    THIS_WEEK = "2026-12-14"
    LAST_WEEK = "2026-12-07"

    def setUp(self):
        clock = mock.patch.object(team_trials_weeks.timezone, "now", return_value=self.NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.user = make_user("trainer")
        self.user.early_access = True
        self.user.save(update_fields=["early_access"])
        self.client, _ = auth_client(self.user)
        self.oguri = make_uma("Oguri Cap", 100601)
        self.maruzensky = make_uma("Maruzensky", 100401)
        self.gold_ship = make_uma("Gold Ship", 100701)
        self.vet_oguri = self.imported(self.oguri, 7001)
        self.vet_maru = self.imported(self.maruzensky, 7002)

    def imported(self, uma, key, user=None):
        return TrainedUma.objects.create(
            user=user or self.user, uma=uma, source="import", import_key=key, **STATS,
        )

    @staticmethod
    def runner(uma, key=None, **extra):
        """A runner on the wire: first in the Sprint on Front Runner unless `extra` says otherwise."""
        return {
            "race": "sprint", "position": 1, "card": uma.game_id, "import_key": key, "style": "front",
            "place": 1, "score": 40000, "base": 30000, **extra,
        }

    def put_week(self, week, **fields):
        return self.client.put(f"/team-trials/weeks/{week}", {"best_score": 500000, **fields}, format="json")

    def match(self, played_at, score=500000, runners=None, **extra):
        return {
            "played_at": played_at, "score": score, "races_won": 3, "class_name": "Class 6",
            "runners": runners or [self.runner(self.oguri, key=7001)], **extra,
        }

    def post(self, *matches, client=None):
        return (client or self.client).post("/team-trials/matches", {"matches": list(matches)}, format="json")

    def posted(self, *matches):
        res = self.post(*matches)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def week(self, week_start):
        return TeamTrialsWeek.objects.get(user=self.user, week_start=week_start)


class MatchStoreTests(MatchFixture):

    def test_a_match_stores_and_reads_back(self):
        runners = [
            self.runner(self.maruzensky, race="mile", position=2, score=31000, base=25000, place=4, key=7002),
            self.runner(self.oguri, race="sprint", score=45000, base=36000, place=1, key=7001,
                        skills=[[200012, 1], [100601, 4]], fired=[200012]),
        ]
        body = self.posted(self.match(THIS_TUESDAY, score=905945, victory=26829, races_won=4,
                                      won_races=["sprint", "mile", "long", "dirt"], support=1229, runners=runners))
        self.assertEqual([(entry["played_at"], entry["new"]) for entry in body["matches"]], [(THIS_TUESDAY, True)])
        [stored] = self.client.get("/team-trials/matches").json()["matches"]
        wanted = {
            "week_start": self.THIS_WEEK, "score": 905945, "victory": 26829, "races_won": 4,
            "won_races": ["sprint", "mile", "long", "dirt"], "support": 1229, "class_name": "Class 6",
        }
        self.assertEqual({key: stored[key] for key in wanted}, wanted)
        # In the game's race order, whatever order they came in, and linked by
        # the game's ids.
        sprint, mile = stored["runners"]
        self.assertEqual(sprint, {
            "race": "sprint", "position": 1, "card": 100601, "uma": self.oguri.id, "trained_uma": self.vet_oguri.id,
            "import_key": 7001, "style": "front", "place": 1, "score": 45000, "base": 36000,
        })
        self.assertEqual((mile["race"], mile["trained_uma"]), ("mile", self.vet_maru.id))
        # The skill lists are kept, not sent.
        kept = TeamTrialsMatchRunner.objects.get(race="sprint")
        self.assertEqual((kept.skills, kept.fired), ([[200012, 1], [100601, 4]], [200012]))

    def test_the_list_is_newest_first(self):
        self.posted(self.match(LAST_TUESDAY), self.match(THIS_TUESDAY), self.match(LAST_FRIDAY))
        listed = self.client.get("/team-trials/matches").json()["matches"]
        self.assertEqual([entry["played_at"] for entry in listed], [THIS_TUESDAY, LAST_FRIDAY, LAST_TUESDAY])

    def test_reading_a_file_again_updates_the_match(self):
        self.posted(self.match(THIS_TUESDAY, score=881171))
        body = self.posted(self.match(THIS_TUESDAY, score=905945, runners=[self.runner(self.maruzensky, key=7002)]))
        self.assertFalse(body["matches"][0]["new"])
        match = TeamTrialsMatch.objects.get()
        self.assertEqual(match.score, 905945)
        self.assertEqual([runner.card for runner in match.runners.all()], [100401])

    def test_a_veteran_is_only_ever_the_callers_own(self):
        rival = make_user("rival")
        self.imported(self.gold_ship, 7003, user=rival)
        self.posted(self.match(THIS_TUESDAY, runners=[self.runner(self.gold_ship, key=7003)]))
        runner = TeamTrialsMatchRunner.objects.get()
        self.assertEqual((runner.import_key, runner.trained_uma), (7003, None))

    def test_an_outfit_the_site_lacks_is_stored_without_an_uma(self):
        stranger = {**self.runner(self.oguri), "card": 109901}
        self.posted(self.match(THIS_TUESDAY, runners=[stranger]))
        runner = TeamTrialsMatchRunner.objects.get()
        self.assertEqual((runner.card, runner.uma), (109901, None))
        # Her week has no top runner to name, as on the page.
        self.assertEqual((self.week(self.THIS_WEEK).top_uma, self.week(self.THIS_WEEK).top_score), (None, None))

    def test_a_strategy_the_file_did_not_say_is_blank(self):
        self.posted(self.match(THIS_TUESDAY, runners=[self.runner(self.oguri, style=None)]))
        self.assertEqual(TeamTrialsMatchRunner.objects.get().style, "")

    def test_a_match_is_removed_and_its_week_stays(self):
        self.posted(self.match(THIS_TUESDAY))
        match = TeamTrialsMatch.objects.get()
        self.assertEqual(self.client.delete(f"/team-trials/matches/{match.id}").status_code, 204)
        self.assertFalse(TeamTrialsMatch.objects.exists())
        self.assertFalse(TeamTrialsMatchRunner.objects.exists())
        self.assertEqual(self.week(self.THIS_WEEK).matches, 1)
        # Read again after that, it counts again, as a first read would
        # (team_trials_matches.py says why).
        self.posted(self.match(THIS_TUESDAY))
        self.assertEqual(self.week(self.THIS_WEEK).matches, 2)

    def test_removing_an_uma_or_a_veteran_leaves_the_runner(self):
        self.posted(self.match(THIS_TUESDAY))
        self.vet_oguri.delete()
        self.oguri.delete()
        runner = TeamTrialsMatchRunner.objects.get()
        self.assertEqual((runner.card, runner.import_key, runner.uma, runner.trained_uma), (100601, 7001, None, None))

    def test_deleting_the_account_takes_its_matches(self):
        self.posted(self.match(THIS_TUESDAY))
        self.assertEqual(self.client.delete("/account").status_code, 204)
        self.assertFalse(TeamTrialsMatch.objects.exists())
        self.assertFalse(TeamTrialsMatchRunner.objects.exists())

    def test_one_match_per_moment_in_the_database(self):
        moment = utc(2026, 12, 15, 9, 15)
        TeamTrialsMatch.objects.create(user=self.user, played_at=moment, score=1, races_won=0)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TeamTrialsMatch.objects.create(user=self.user, played_at=moment, score=2, races_won=0)

    def test_storing_matches_never_drops_the_public_payload(self):
        for name in ("teamtrialsmatch", "teamtrialsmatchrunner"):
            self.assertIn(name, public_payload_cache._IRRELEVANT_MODELS)  # pylint: disable=protected-access


class MatchWeekTests(MatchFixture):
    """A stored match counts into its week once, the page's addMatch on the server."""

    def test_a_new_match_starts_its_week(self):
        runners = [
            self.runner(self.oguri, score=41000, key=7001),
            self.runner(self.maruzensky, race="mile", score=43110, key=7002),
        ]
        body = self.posted(self.match(LAST_FRIDAY, score=512640, races_won=5, runners=runners))
        row = self.week(self.LAST_WEEK)
        self.assertEqual(
            (row.best_score, row.races_won, row.matches, row.top_uma, row.top_score, row.class_name, row.ended),
            (512640, 5, 1, self.maruzensky, 43110, "Class 6", ""),
        )
        self.assertEqual([week["week_start"] for week in body["weeks"]], [self.LAST_WEEK])

    def test_a_better_match_raises_the_best_and_a_worse_one_only_counts(self):
        self.posted(self.match(LAST_TUESDAY, score=500000))
        self.posted(self.match(LAST_FRIDAY, score=600000, races_won=5))
        self.posted(self.match("2026-12-12T08:00:00Z", score=450000, races_won=1))
        row = self.week(self.LAST_WEEK)
        self.assertEqual((row.best_score, row.races_won, row.matches), (600000, 5, 3))

    def test_a_tie_keeps_the_row(self):
        self.posted(self.match(LAST_TUESDAY, score=500000, races_won=2))
        self.posted(self.match(LAST_FRIDAY, score=500000, races_won=5))
        self.assertEqual((self.week(self.LAST_WEEK).races_won, self.week(self.LAST_WEEK).matches), (2, 2))

    def test_a_typed_week_is_added_to_never_replaced(self):
        self.put_week(self.LAST_WEEK, class_name="Class 5", best_score=700000, matches=4, ended="stayed")
        self.posted(self.match(LAST_FRIDAY, score=600000))
        row = self.week(self.LAST_WEEK)
        self.assertEqual((row.best_score, row.matches, row.class_name, row.ended), (700000, 5, "Class 5", "stayed"))

    def test_a_counted_match_keeps_the_weeks_note(self):
        self.put_week(self.LAST_WEEK, best_score=500000, note="Class 6 push")
        body = self.posted(self.match(LAST_FRIDAY, score=600000))
        row = self.week(self.LAST_WEEK)
        self.assertEqual((row.best_score, row.note), (600000, "Class 6 push"))
        self.assertEqual(body["weeks"][0]["note"], "Class 6 push")

    def test_two_matches_of_one_week_in_one_request_count_as_two(self):
        body = self.posted(self.match(LAST_FRIDAY, score=600000), self.match(LAST_TUESDAY, score=500000),
                           self.match(THIS_TUESDAY, score=400000))
        self.assertEqual((self.week(self.LAST_WEEK).matches, self.week(self.LAST_WEEK).best_score), (2, 600000))
        self.assertEqual([week["week_start"] for week in body["weeks"]], [self.THIS_WEEK, self.LAST_WEEK])
        # Answered in the order sent.
        self.assertEqual([entry["played_at"] for entry in body["matches"]], [LAST_FRIDAY, LAST_TUESDAY, THIS_TUESDAY])

    def test_a_match_read_again_is_not_counted_again(self):
        self.posted(self.match(THIS_TUESDAY, score=881171))
        body = self.posted(self.match(THIS_TUESDAY, score=881171))
        self.assertEqual(self.week(self.THIS_WEEK).matches, 1)
        self.assertEqual(body["weeks"], [])

    def test_a_match_read_again_higher_raises_the_best(self):
        # A file read before the Victory fix scored its won match short.
        self.posted(self.match(THIS_TUESDAY, score=881171))
        self.posted(self.match(THIS_TUESDAY, score=905945))
        self.assertEqual((self.week(self.THIS_WEEK).best_score, self.week(self.THIS_WEEK).matches), (905945, 1))

    def test_a_match_the_page_already_counted_is_stored_not_counted(self):
        self.put_week(self.THIS_WEEK, best_score=881171, matches=2)
        body = self.posted(self.match(THIS_TUESDAY, score=881171, counted=True))
        self.assertTrue(body["matches"][0]["new"])
        self.assertTrue(TeamTrialsMatch.objects.exists())
        self.assertEqual(self.week(self.THIS_WEEK).matches, 2)

    def test_a_removed_week_is_never_started_again_by_an_old_match(self):
        self.posted(self.match(LAST_FRIDAY))
        self.client.delete(f"/team-trials/weeks/{self.LAST_WEEK}")
        self.posted(self.match(LAST_FRIDAY, score=999999))
        self.posted(self.match(LAST_TUESDAY, counted=True))
        self.assertFalse(TeamTrialsWeek.objects.exists())

    def test_the_week_count_stops_at_its_ceiling(self):
        self.put_week(self.LAST_WEEK, matches=999)
        self.posted(self.match(LAST_FRIDAY))
        self.assertEqual(self.week(self.LAST_WEEK).matches, 999)


@mock.patch.object(team_trials_matches, "MATCHES_KEPT", 3)
class MatchCapTests(MatchFixture):
    """An account keeps its newest MATCHES_KEPT; three here, so the docstring's
    worked example is the first test."""

    def day(self, day, **extra):
        return self.match(f"2026-12-{day:02}T12:00:00Z", **extra)

    def kept(self, user=None):
        return [
            row.played_at.day for row in TeamTrialsMatch.objects.filter(user=user or self.user).order_by("played_at")
        ]

    def test_the_worked_example(self):
        self.posted(self.day(10), self.day(11), self.day(12))
        self.assertTrue(self.posted(self.day(13))["matches"][0]["new"])
        self.assertEqual(self.kept(), [11, 12, 13])
        self.assertEqual(TeamTrialsMatchRunner.objects.count(), 3)
        # Its week still counts the one that went.
        self.assertEqual(self.week(self.LAST_WEEK).matches, 4)

        again = self.posted(self.day(10, score=900000))
        self.assertEqual([(each["id"], each["new"]) for each in again["matches"]], [(None, False)])
        self.assertEqual(again["weeks"], [])
        self.assertEqual(self.kept(), [11, 12, 13])
        self.assertEqual(self.week(self.LAST_WEEK).matches, 4)

    def test_one_save_past_the_cap_counts_every_match_and_keeps_the_newest(self):
        answer = self.posted(*(self.day(day) for day in (12, 9, 8, 11, 10)))
        self.assertTrue(all(each["new"] for each in answer["matches"]))
        self.assertEqual(self.kept(), [10, 11, 12])
        self.assertEqual(self.week(self.LAST_WEEK).matches, 5)

    def test_a_full_account_still_updates_what_it_keeps(self):
        self.posted(self.day(10), self.day(11), self.day(12))
        self.posted(self.day(10, score=600000))
        self.assertEqual(self.kept(), [10, 11, 12])
        self.assertEqual(TeamTrialsMatch.objects.get(played_at__day=10).score, 600000)

    def test_the_answer_keeps_the_order_sent(self):
        self.posted(self.day(10), self.day(11), self.day(12))
        answer = self.posted(self.day(13), self.day(8), self.day(12))
        self.assertEqual([each["played_at"][8:10] for each in answer["matches"]], ["13", "08", "12"])
        self.assertEqual([each["new"] for each in answer["matches"]], [True, False, False])

    def test_an_older_match_is_stored_while_there_is_room(self):
        self.posted(self.day(11), self.day(12))
        self.posted(self.day(8))
        self.assertEqual(self.kept(), [8, 11, 12])

    def test_no_other_accounts_matches_are_touched(self):
        other = make_user("other")
        theirs, _ = auth_client(other)
        self.assertEqual(self.post(self.day(7), self.day(8), client=theirs).status_code, 200)
        self.posted(*(self.day(day) for day in (9, 10, 11, 12)))
        self.assertEqual(self.kept(other), [7, 8])


class MatchSaveLimitTests(MatchFixture):
    """Saves are limited an hour; reading the list is not."""

    def test_a_save_past_the_limit_is_refused_with_the_wait(self):
        with mock.patch.object(team_trials_view.MatchSaveThrottle, "rate", "2/hour", create=True):
            for _ in range(4):
                self.assertEqual(self.client.get("/team-trials/matches").status_code, 200)
            self.posted(self.match(LAST_TUESDAY))
            self.posted(self.match(LAST_FRIDAY))
            refused = self.post(self.match(THIS_TUESDAY))
            self.assertEqual(refused.status_code, 429)
            self.assertRegex(
                refused.json()["error"], r"^That's a lot of matches at once\. Try again in about \d+ minutes?\.$"
            )
            self.assertGreater(int(refused["Retry-After"]), 0)
            self.assertEqual(TeamTrialsMatch.objects.count(), 2)

            # Another account has a budget of its own.
            other, _ = auth_client(make_user("other"))
            self.assertEqual(self.post(self.match(THIS_TUESDAY), client=other).status_code, 200)


class MatchRefusalTests(MatchFixture):

    def refused(self, message, *matches):  # pylint: disable=arguments-differ
        res = self.post(*matches)
        self.assertEqual(res.status_code, 400, res.content)
        if message:
            self.assertEqual(res.json(), {"error": message})
        # A refused save leaves nothing behind.
        self.assertFalse(TeamTrialsMatch.objects.exists())
        self.assertFalse(TeamTrialsWeek.objects.exists())

    def test_refused_a_match_from_a_week_not_started(self):
        self.refused("A match of 2026-12-22: That week has not started yet.",
                     self.match(THIS_TUESDAY), self.match("2026-12-22T16:00:00Z"))

    def test_refused_a_match_before_the_game(self):
        self.refused(
            "A match of 2020-01-07: That week is before the game came out.", self.match("2020-01-07T16:00:00Z"),
        )

    def test_refused_the_same_match_twice(self):
        self.refused("The same match is in this list twice.", self.match(THIS_TUESDAY), self.match(THIS_TUESDAY))

    def test_refused_two_runners_in_one_place(self):
        self.refused("Two runners in one place.",
                     self.match(THIS_TUESDAY, runners=[self.runner(self.oguri), self.runner(self.maruzensky)]))

    def test_refused_more_than_a_request_holds(self):
        moments = [f"2026-12-{day:02d}T{hour:02d}:00:00Z" for day in (8, 9) for hour in range(0, 24)]
        moments += ["2026-12-10T00:00:00Z", "2026-12-10T01:00:00Z", "2026-12-10T02:00:00Z"]
        self.refused(None, *[self.match(moment) for moment in moments])

    def test_refused_a_place_past_the_twelfth(self):
        self.refused(None, self.match(THIS_TUESDAY, runners=[self.runner(self.oguri, place=13)]))

    def test_refused_a_skill_that_is_not_an_id_and_level(self):
        self.refused(None, self.match(THIS_TUESDAY, runners=[self.runner(self.oguri, skills=[[200012]])]))

    def test_refused_an_id_past_its_column(self):
        self.refused(None, self.match(THIS_TUESDAY, runners=[{**self.runner(self.oguri), "card": 2**31}]))
        self.refused(None, self.match(THIS_TUESDAY, runners=[self.runner(self.oguri, key=2**63)]))

    def test_refused_an_empty_list(self):
        self.refused(None)


class MatchAccessTests(MatchFixture):

    def test_a_guest_is_turned_away(self):
        guest = self.client_class()
        self.assertEqual(guest.get("/team-trials/matches").status_code, 401)
        self.assertEqual(self.post(self.match(THIS_TUESDAY), client=guest).status_code, 401)

    def test_open_to_every_account_and_locked_by_the_switch(self):
        client, _ = auth_client(make_user("latecomer"))
        self.assertEqual(client.get("/team-trials/matches").status_code, 200)
        with mock.patch.object(team_trials_view, "EARLY_ACCESS_ONLY", True):
            self.assertEqual(client.get("/team-trials/matches").status_code, 403)
            self.assertEqual(self.post(self.match(THIS_TUESDAY), client=client).status_code, 403)
            self.assertEqual(client.delete("/team-trials/matches/1").status_code, 403)

    def test_matches_are_their_owners_alone(self):
        self.posted(self.match(THIS_TUESDAY))
        client, _ = auth_client(make_user("rival", is_staff=True))
        self.assertEqual(client.get("/team-trials/matches").json()["matches"], [])
        client.delete(f"/team-trials/matches/{TeamTrialsMatch.objects.get().id}")
        self.assertTrue(TeamTrialsMatch.objects.exists())


class MatchQueryCountTests(MatchFixture):
    """Neither route's query count grows with the matches it handles."""

    def matches(self, count):
        cast = ((self.oguri, "sprint", 7001), (self.maruzensky, "mile", 7002), (self.gold_ship, "long", None))
        runners = [self.runner(uma, race=race, key=key) for uma, race, key in cast]
        return [self.match(f"2026-12-{8 + day}T12:00:00Z", runners=runners) for day in range(count)]

    def queries(self, call):
        with CaptureQueriesContext(connection) as captured:
            res = call()
        self.assertEqual(res.status_code, 200, res.content)
        return len(captured)

    def test_the_list_reads_in_a_fixed_number_of_queries(self):
        self.posted(*self.matches(1))
        one = self.queries(lambda: self.client.get("/team-trials/matches"))
        self.posted(*self.matches(5))
        self.assertEqual(self.queries(lambda: self.client.get("/team-trials/matches")), one)
        # Token, account, the matches and their runners.
        self.assertLessEqual(one, 4)

    def test_a_save_writes_in_a_fixed_number_of_queries(self):
        self.posted(self.match("2026-12-07T16:00:00Z"))  # warm-up
        one = self.queries(lambda: self.post(*self.matches(1)))
        TeamTrialsMatch.objects.all().delete()
        TeamTrialsWeek.objects.all().delete()
        self.assertEqual(self.queries(lambda: self.post(*self.matches(5))), one)


class MatchSkillTallyTests(MatchFixture):
    """GET /team-trials/matches/skills: how often each veteran's skills fired,
    by veteran and race (team_trials_matches.skill_tally)."""

    def ran(self, uma, key, skills, fired, **extra):
        """A runner carrying `skills` (ids, level 1 each) of whom `fired` fired."""
        return self.runner(uma, key=key, skills=[[skill, 1] for skill in skills], fired=fired, **extra)

    def tally(self, client=None, **params):
        res = (client or self.client).get("/team-trials/matches/skills", params)
        self.assertEqual(res.status_code, 200, res.content)
        return {(row["import_key"], row["race"]): row["skills"] for row in res.json()["runners"]}

    def test_the_worked_example(self):
        """Skills 10 and 20 over three Mile matches: 10 fired twice, 20 once,
        and the third match had no replay (no runner fired anything)."""
        carried = [10, 20]
        self.posted(
            self.match(LAST_TUESDAY, runners=[self.ran(self.oguri, 7001, carried, [10, 20], race="mile")]),
            self.match(LAST_FRIDAY, runners=[self.ran(self.oguri, 7001, carried, [10], race="mile")]),
            self.match(THIS_TUESDAY, runners=[self.ran(self.oguri, 7001, carried, [], race="mile")]),
        )
        self.assertEqual(self.tally(), {(7001, "mile"): [[10, 2, 2], [20, 1, 2]]})

    def test_a_team_mate_firing_makes_it_a_replay(self):
        """Her nothing-fired match counts when anyone else in it fired: it had a replay."""
        self.posted(self.match(THIS_TUESDAY, runners=[
            self.ran(self.oguri, 7001, [10], []),
            self.ran(self.maruzensky, 7002, [30], [30], position=2),
        ]))
        self.assertEqual(self.tally(), {(7001, "sprint"): [[10, 0, 1]], (7002, "sprint"): [[30, 1, 1]]})

    def test_by_race_and_by_veteran_never_by_slot(self):
        self.posted(
            self.match(LAST_TUESDAY, runners=[self.ran(self.oguri, 7001, [10], [10], race="mile")]),
            self.match(THIS_TUESDAY, runners=[
                self.ran(self.oguri, 7001, [10], [], race="long", position=3),
                self.ran(self.maruzensky, 7002, [10], [10]),
            ]),
        )
        self.assertEqual(self.tally(), {
            (7001, "mile"): [[10, 1, 1]], (7001, "long"): [[10, 0, 1]], (7002, "sprint"): [[10, 1, 1]],
        })

    def test_one_number_two_outfits(self):
        """Two game accounts' veterans can share a number: each keeps her own count."""
        self.posted(
            self.match(LAST_TUESDAY, runners=[self.ran(self.maruzensky, 7001, [10], [10])]),
            self.match(THIS_TUESDAY, runners=[
                self.ran(self.oguri, 7001, [10], []), self.ran(self.gold_ship, 7003, [30], [30], position=2),
            ]),
        )
        rows = self.client.get("/team-trials/matches/skills").json()["runners"]
        self.assertCountEqual([(row["import_key"], row["card"], row["skills"]) for row in rows], [
            (7001, self.maruzensky.game_id, [[10, 1, 1]]),
            (7001, self.oguri.game_id, [[10, 0, 1]]),
            (7003, self.gold_ship.game_id, [[30, 1, 1]]),
        ])

    def test_what_is_left_out(self):
        """A runner with no veteran, a fired skill she does not carry, a skill fired twice."""
        self.posted(self.match(THIS_TUESDAY, runners=[
            self.ran(self.oguri, 7001, [10], [10, 10, 99]),
            self.runner(self.gold_ship, position=2, skills=[[40, 1]], fired=[40]),
        ]))
        self.assertEqual(self.tally(), {(7001, "sprint"): [[10, 1, 1]]})

    def test_her_newest_match_sets_the_order(self):
        self.posted(
            self.match(LAST_TUESDAY, runners=[self.ran(self.oguri, 7001, [20, 10], [10])]),
            self.match(THIS_TUESDAY, runners=[self.ran(self.oguri, 7001, [10, 20], [10])]),
        )
        self.assertEqual(self.tally(), {(7001, "sprint"): [[10, 2, 2], [20, 0, 2]]})

    def test_the_same_window_as_the_list(self):
        """Only the newest MATCHES_LISTED count, like the list's figures."""
        with mock.patch.object(team_trials_matches, "MATCHES_LISTED", 1):
            self.posted(
                self.match(LAST_TUESDAY, runners=[self.ran(self.oguri, 7001, [10], [10])]),
                self.match(THIS_TUESDAY, runners=[
                    self.ran(self.oguri, 7001, [10], []),
                    self.runner(self.maruzensky, key=7002, position=2, fired=[50]),
                ]),
            )
            self.assertEqual(self.tally()[(7001, "sprint")], [[10, 0, 1]])

    def three_weeks(self):
        """One match in each of three weeks, the skill fired in the newest two;
        the middle one is the last minute of its week."""
        self.posted(
            self.match("2026-12-07T14:59:00Z", runners=[
                self.ran(self.oguri, 7001, [10], []), self.ran(self.maruzensky, 7002, [30], [30], position=2),
            ]),
            self.match("2026-12-14T14:59:00Z", runners=[self.ran(self.oguri, 7001, [10], [10])]),
            self.match("2026-12-14T15:00:00Z", runners=[self.ran(self.oguri, 7001, [10], [10])]),
        )

    def test_since_keeps_that_week_and_later(self):
        """By the match's week, which turns on Monday at 15:00 UTC, not by its day."""
        self.three_weeks()
        mine = (7001, "sprint")
        self.assertEqual(self.tally()[mine], [[10, 2, 3]])
        self.assertEqual(self.tally(since="2026-11-30")[mine], [[10, 2, 3]])
        self.assertEqual(self.tally(since=self.LAST_WEEK), {mine: [[10, 2, 2]]})
        self.assertEqual(self.tally(since=self.THIS_WEEK), {mine: [[10, 1, 1]]})
        # Not a Monday: the weeks named after it, so last week's are out.
        self.assertEqual(self.tally(since="2026-12-08"), {mine: [[10, 1, 1]]})

    def test_since_agrees_with_the_lists_week_start(self):
        """The page narrows the list by `week_start`: the tally counts the same matches."""
        self.three_weeks()
        listed = self.client.get("/team-trials/matches").json()["matches"]
        for since in ("2026-11-30", "2026-12-01", self.LAST_WEEK, self.THIS_WEEK):
            kept = sum(match["week_start"] >= since for match in listed)
            self.assertEqual(self.tally(since=since)[(7001, "sprint")][0][2], kept, since)

    def test_since_that_keeps_nothing(self):
        self.posted(self.match(LAST_TUESDAY, runners=[self.ran(self.oguri, 7001, [10], [10])]))
        for since in (self.THIS_WEEK, "2026-12-15", "2026-12-21", "9999-12-31"):
            self.assertEqual(self.tally(since=since), {}, since)

    def test_since_never_reaches_past_the_newest_matches(self):
        """The newest MATCHES_LISTED are taken first, then narrowed."""
        self.three_weeks()
        with mock.patch.object(team_trials_matches, "MATCHES_LISTED", 2):
            self.assertEqual(self.tally(since="2026-11-30"), {(7001, "sprint"): [[10, 2, 2]]})

    def test_a_since_that_is_not_a_date_is_refused(self):
        for since in ("", "soon", "2026-13-01", "2026-12-14T15:00:00Z"):
            res = self.client.get("/team-trials/matches/skills", {"since": since})
            self.assertEqual((res.status_code, res.json()), (400, {"error": "That is not a date."}), since)

    def test_since_counts_no_other_accounts_matches(self):
        rival, _ = auth_client(make_user("rival", is_staff=True))
        self.post(self.match(THIS_TUESDAY, runners=[self.ran(self.oguri, 7001, [10], [10])]), client=rival)
        self.assertEqual(self.tally(since=self.THIS_WEEK), {})
        self.assertEqual(self.tally(client=rival, since=self.THIS_WEEK), {(7001, "sprint"): [[10, 1, 1]]})

    def test_locked_and_private(self):
        self.posted(self.match(THIS_TUESDAY, runners=[self.ran(self.oguri, 7001, [10], [10])]))
        self.assertEqual(self.client_class().get("/team-trials/matches/skills").status_code, 401)
        latecomer, _ = auth_client(make_user("latecomer"))
        with mock.patch.object(team_trials_view, "EARLY_ACCESS_ONLY", True):
            self.assertEqual(latecomer.get("/team-trials/matches/skills").status_code, 403)
        rival, _ = auth_client(make_user("rival", is_staff=True))
        self.assertEqual(self.tally(client=rival), {})

    def test_reads_in_a_fixed_number_of_queries(self):
        def queries(**params):
            with CaptureQueriesContext(connection) as captured:
                self.tally(**params)
            return len(captured)

        self.posted(self.match(LAST_TUESDAY, runners=[self.ran(self.oguri, 7001, [10], [10])]))
        one = queries()
        self.posted(*[
            self.match(f"2026-12-{9 + day}T12:00:00Z", runners=[
                self.ran(self.oguri, 7001, [10], [10]),
                self.ran(self.maruzensky, 7002, [20], [], race="mile"),
            ])
            for day in range(5)
        ])
        self.assertEqual(queries(), one)
        self.assertEqual(queries(since=self.LAST_WEEK), one)
        # Token, account, the runners.
        self.assertLessEqual(one, 3)
