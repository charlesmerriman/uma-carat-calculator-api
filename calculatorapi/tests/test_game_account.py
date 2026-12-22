"""Two game accounts, one Collection: whose veteran is whose when their numbers
clash, the kept one that comes back, and the refusal (game_account.py)."""

from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext

from calculatorapi.models import (
    OwnedSupportCard,
    OwnedUma,
    PvpRunRunner,
    SupportCard,
    TeamTrialsMatchRunner,
    TrainedUma,
)
from calculatorapi.tests.test_roster import RosterFixture
from calculatorapi.tests.test_team_trials_matches import THIS_TUESDAY, MatchFixture
from calculatorapi.tests.test_trained_umas import STATS, VeteranFixture

# Made up, like every id in the tests: nobody's accounts.
FIRST = 800000000001
SECOND = 800000000002

NOT_SAVED = "This import is from a different game account than your Collection, so it wasn't saved."


class TwoAccountsFixture(VeteranFixture):

    def of(self, account, key, uma=None, trained="2026-05-04 03:02:01", **extra):
        """One import item of `account`'s, with the game object behind it."""
        game = {"viewer_id": account, "trained_chara_id": key, "create_time": trained}
        return self.item(key, uma=uma, game_data=game, **extra)

    def replace(self, *items):
        return self.client.post(
            "/trained-umas/import", {"items": list(items), "replace_account": True}, format="json",
        )

    def log_run(self, veteran, ticket=1):
        response = self.client.put(
            f"/pvp-runs/cm/{self.cm.id}/day/1/ticket/{ticket}",
            {"runners": [{"position": 0, "uma": veteran.uma_id, "style": "pace", "trained_uma": veteran.id}]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)

    def counts(self, response):
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        return tuple(body[key] for key in ("created", "updated", "removed", "kept"))


class SameVeteranTests(TwoAccountsFixture):
    """The same number is not enough: the outfit and `trained_at` agree too."""

    def held(self, **item):
        """Number 12, imported with a label and a note, and linked by a logged run."""
        self.run_import(self.of(FIRST, 12, **item))
        veteran = TrainedUma.objects.get()
        self.client.patch(f"/trained-umas/{veteran.id}", {"label": "Main Oguri", "note": "Mile"}, format="json")
        self.log_run(veteran)
        return veteran

    def test_another_accounts_veteran_never_takes_over_a_held_one(self):
        """The bug: the held row became the new uma, under its old label and in its old run."""
        first = self.held()
        response = self.replace(self.of(SECOND, 12, uma=self.maruzensky, speed=700))
        self.assertEqual(self.counts(response), (1, 0, 0, 1))
        first.refresh_from_db()
        self.assertEqual(
            (first.uma_id, first.speed, first.label, first.note, first.missing_from_import),
            (self.oguri.id, STATS["speed"], "Main Oguri", "Mile", True),
        )
        self.assertEqual(PvpRunRunner.objects.get().trained_uma_id, first.id)
        second = TrainedUma.objects.get(missing_from_import=False)
        self.assertEqual((second.import_key, second.uma_id, second.label), (12, self.maruzensky.id, ""))
        self.assertEqual([row.skill_id for row in first.skills.all()], [self.skill.id])

    def test_the_same_outfit_trained_at_another_time_is_another_veteran(self):
        first = self.held()
        self.replace(self.of(SECOND, 12, trained="2026-06-01 00:00:00"))
        first.refresh_from_db()
        self.assertTrue(first.missing_from_import)
        self.assertEqual(TrainedUma.objects.filter(import_key=12).count(), 2)

    def test_one_no_run_links_is_deleted_and_her_number_is_free(self):
        self.run_import(self.of(FIRST, 12))
        old = TrainedUma.objects.get()
        self.assertEqual(self.counts(self.replace(self.of(SECOND, 12, uma=self.maruzensky))), (1, 0, 1, 0))
        self.assertNotEqual(TrainedUma.objects.get().id, old.id)

    def test_an_unknown_time_on_either_side_agrees(self):
        self.run_import(self.item(12))                       # held without a time
        veteran = TrainedUma.objects.get()
        self.assertEqual(self.counts(self.run_import(self.of(FIRST, 12))), (0, 1, 0, 0))
        self.assertEqual(self.counts(self.run_import(self.item(12, speed=900))), (0, 1, 0, 0))   # sent without one
        self.assertEqual(TrainedUma.objects.get().id, veteran.id)

    def test_the_first_account_coming_back_finds_its_kept_veteran(self):
        first = self.held()
        self.replace(self.of(SECOND, 12, uma=self.maruzensky))
        second = TrainedUma.objects.get(missing_from_import=False)
        self.log_run(second, ticket=2)
        # Both are linked now, so each switch flags one and brings the other back.
        for account, uma, back, away in (
            (FIRST, self.oguri, first, second),
            (SECOND, self.maruzensky, second, first),
            (FIRST, self.oguri, first, second),
        ):
            self.assertEqual(self.counts(self.replace(self.of(account, 12, uma=uma, speed=1111))), (0, 1, 0, 1))
            back.refresh_from_db()
            away.refresh_from_db()
            self.assertEqual((back.missing_from_import, away.missing_from_import), (False, True))
            self.assertEqual(back.speed, 1111)
        self.assertEqual(TrainedUma.objects.count(), 2)
        self.assertEqual((first.label, first.note), ("Main Oguri", "Mile"))

    def test_a_time_that_matches_beats_a_current_row_without_one(self):
        kept = self.held()
        self.replace(self.of(SECOND, 13))
        current = TrainedUma.objects.create(user=self.user, uma=self.oguri, source="import", import_key=12, **STATS)
        self.replace(self.of(FIRST, 12))
        kept.refresh_from_db()
        self.assertFalse(kept.missing_from_import)
        self.assertFalse(TrainedUma.objects.filter(id=current.id).exists())

    def test_the_database_allows_one_current_row_per_number(self):
        for _ in range(2):   # any number of kept ones
            TrainedUma.objects.create(
                user=self.user, uma=self.oguri, source="import", import_key=5, missing_from_import=True, **STATS)
        TrainedUma.objects.create(user=self.user, uma=self.oguri, source="import", import_key=5, **STATS)
        with self.assertRaises(IntegrityError), transaction.atomic():
            TrainedUma.objects.create(user=self.user, uma=self.oguri, source="import", import_key=5, **STATS)


class MatchLinkTests(MatchFixture):

    def test_a_stored_match_links_the_current_veteran_of_a_shared_number(self):
        """Whichever of the two is the older row."""
        for current_first in (True, False):
            with self.subTest(current_first=current_first):
                TrainedUma.objects.all().delete()
                flags = (False, True) if current_first else (True, False)
                rows = [self.imported(self.oguri, 7001, missing_from_import=flag) for flag in flags]
                self.posted(self.match(THIS_TUESDAY))
                [current] = [row for row in rows if not row.missing_from_import]
                self.assertEqual(TeamTrialsMatchRunner.objects.get().trained_uma_id, current.id)

    def test_a_kept_veteran_is_still_linked_when_she_is_the_only_one(self):
        TrainedUma.objects.filter(import_key=7001).update(missing_from_import=True)
        self.posted(self.match(THIS_TUESDAY))
        self.assertEqual(TeamTrialsMatchRunner.objects.get().trained_uma_id, self.vet_oguri.id)

    def imported(self, uma, key, user=None, **extra):
        return TrainedUma.objects.create(
            user=user or self.user, uma=uma, source="import", import_key=key, **STATS, **extra,
        )


class RefusalTests(TwoAccountsFixture):
    """409 `different_account` on POST /trained-umas/import."""

    def assert_refused(self, response, code="different_account", status=409):
        self.assertEqual(response.status_code, status, response.content)
        body = response.json()
        self.assertEqual((set(body), body["code"]), ({"error", "code"}, code))
        for account in (FIRST, SECOND):
            self.assertNotIn(str(account), response.content.decode())
        self.assertNotIn("—", body["error"])

    def test_another_account_is_refused_and_nothing_is_written(self):
        self.run_import(self.of(FIRST, 12), self.of(FIRST, 13))
        before = list(TrainedUma.objects.values())
        with self.assertNoLogs("calculatorapi"):
            response = self.run_import(self.of(SECOND, 12, uma=self.maruzensky))
        self.assert_refused(response)
        self.assertEqual(response.json()["error"], NOT_SAVED)
        self.assertEqual(list(TrainedUma.objects.values()), before)

    def test_replace_account_lets_it_through_and_makes_it_the_known_one(self):
        self.run_import(self.of(FIRST, 12))
        self.assertEqual(self.replace(self.of(SECOND, 12)).status_code, 200)
        self.assertEqual(self.run_import(self.of(SECOND, 12)).status_code, 200)
        self.assert_refused(self.run_import(self.of(FIRST, 12)))

    def test_false_and_a_missing_flag_are_the_same(self):
        self.run_import(self.of(FIRST, 12))
        response = self.client.post(
            "/trained-umas/import", {"items": [self.of(SECOND, 12)], "replace_account": False}, format="json")
        self.assert_refused(response)

    def test_no_id_on_either_side_is_no_refusal(self):
        self.assertEqual(self.run_import(self.item(12)).status_code, 200)              # nothing held
        self.assertEqual(self.run_import(self.of(FIRST, 12)).status_code, 200)         # held, without an id
        self.assertEqual(self.run_import(self.item(12)).status_code, 200)              # known, none sent
        for nobody in (0, None, True, "800000000002"):
            with self.subTest(nobody=nobody):
                self.assertEqual(self.run_import(self.of(nobody, 12)).status_code, 200)

    def test_a_kept_veteran_is_not_the_known_account(self):
        self.run_import(self.of(FIRST, 12))
        self.log_run(TrainedUma.objects.get())
        self.run_import()                                                              # she is kept, flagged
        self.assertEqual(self.run_import(self.of(SECOND, 12)).status_code, 200)

    def test_with_no_veterans_the_cards_held_name_the_account(self):
        """Else the second account's veterans would land beside the first's cards."""
        OwnedSupportCard.objects.create(
            user=self.user, support_card=SupportCard.objects.create(name="Kitasan Black"),
            limit_break=0, source="import", game_data={"viewer_id": FIRST})
        self.assert_refused(self.run_import(self.of(SECOND, 12)))
        self.assertEqual(self.run_import(self.of(FIRST, 12)).status_code, 200)

    def test_somebody_elses_veterans_are_not_the_known_account(self):
        rival_only = TrainedUma.objects.create(
            user=type(self.user).objects.create(username="rival"), uma=self.oguri, source="import", import_key=1,
            game_data={"viewer_id": SECOND}, **STATS)
        self.assertEqual(self.run_import(self.of(FIRST, 12)).status_code, 200)
        self.assertTrue(TrainedUma.objects.filter(id=rival_only.id).exists())

    def test_two_accounts_in_one_file_are_refused_whatever_it_says(self):
        for send in (self.run_import, self.replace):
            self.assert_refused(send(self.of(FIRST, 12), self.of(SECOND, 13)), code="mixed_accounts", status=400)
        self.assertFalse(TrainedUma.objects.exists())

    def test_a_borrowed_veteran_does_not_make_a_file_two_accounts(self):
        borrowed = self.of(FIRST, 13)
        borrowed["game_data"].update(use_type=1, owner_viewer_id=SECOND)
        self.assertEqual(self.run_import(self.of(FIRST, 12), borrowed).status_code, 200)

    def queries(self, send):
        with CaptureQueriesContext(connection) as caught:
            response = send()
        return response, [query["sql"] for query in caught]

    def test_the_import_costs_the_same_queries_for_one_veteran_and_for_many(self):
        def numbered(count, **extra):
            return [self.of(FIRST, key, **extra) for key in range(1, count + 1)]

        self.run_import(*numbered(30))   # warms the test process's own caches
        _, many = self.queries(lambda: self.run_import(*numbered(30, speed=900)))
        self.run_import(*numbered(1))
        response, one = self.queries(lambda: self.run_import(*numbered(1, speed=901)))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(many), len(one))

    def test_a_refusal_reads_one_id_and_no_veterans(self):
        self.run_import(*[self.of(FIRST, key) for key in range(1, 31)])
        response, sent = self.queries(lambda: self.run_import(self.of(SECOND, 1)))
        self.assert_refused(response)
        reads = [sql for sql in sent if 'FROM "calculatorapi_traineduma"' in sql]
        self.assertEqual(len(reads), 1, reads)
        self.assertIn("LIMIT 1", reads[0])
        self.assertNotIn("ORDER BY", reads[0])
        # What it selects is the one key, never the column.
        selected = reads[0].split(" FROM ")[0]
        self.assertIn("viewer_id", selected)
        self.assertNotIn('"calculatorapi_traineduma"."speed"', selected)


class RosterRefusalTests(RosterFixture):
    """The same on POST /roster/import. Only the support card file names its account."""

    def cards(self, account, card=None, **body):
        return self.run_import(support_cards=[{
            "support_card": (card or self.kitasan).id, "limit_break": 2, "game_data": {"viewer_id": account},
        }], **body)

    def veteran(self, account, **extra):
        return TrainedUma.objects.create(
            user=self.user, uma=self.oguri, source="import", import_key=1, game_data={"viewer_id": account},
            **STATS, **extra)

    def assert_refused(self, response):
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json(), {"error": NOT_SAVED, "code": "different_account"})

    def test_it_is_compared_with_the_veterans_first(self):
        self.cards(SECOND)
        self.veteran(FIRST)
        umas = [{"uma": self.oguri.id, "stars": 3, "talent_level": 5}]
        self.assert_refused(self.cards(SECOND, card=self.tachyon, umas=umas))
        self.assertEqual(OwnedSupportCard.objects.get().support_card_id, self.kitasan.id)
        self.assertFalse(OwnedUma.objects.exists())   # the whole request, not only the cards
        self.assertEqual(self.cards(FIRST).status_code, 200)

    def test_with_no_veterans_it_is_compared_with_the_cards_held(self):
        self.assertEqual(self.cards(FIRST).status_code, 200)
        # A hand edit keeps the card's game object, so the account is still known.
        self.patch(support_cards=[{"support_card": self.kitasan.id, "owned": True, "limit_break": 3}])
        self.assert_refused(self.cards(SECOND))
        self.assertEqual(self.cards(SECOND, replace_account=True).status_code, 200)
        self.assertEqual(self.cards(SECOND).status_code, 200)

    def test_a_kept_veteran_does_not_count(self):
        self.veteran(FIRST, missing_from_import=True)
        self.assertEqual(self.cards(SECOND).status_code, 200)

    def test_the_uma_file_has_no_id_and_is_never_refused(self):
        self.veteran(FIRST)
        uma = {"uma": self.oguri.id, "stars": 3, "talent_level": 5, "game_data": {"card_id": 100601}}
        self.assertEqual(self.run_import(umas=[uma]).status_code, 200)

    def test_two_accounts_in_one_request_are_refused_whatever_it_says(self):
        cards = [
            {"support_card": card.id, "limit_break": 0, "game_data": {"viewer_id": account}}
            for card, account in ((self.kitasan, FIRST), (self.tachyon, SECOND))
        ]
        for extra in ({}, {"replace_account": True}):
            response = self.run_import(support_cards=cards, **extra)
            self.assertEqual((response.status_code, response.json()["code"]), (400, "mixed_accounts"))
        self.assertFalse(OwnedSupportCard.objects.exists())
