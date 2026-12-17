"""Team Trials' "the same uma, stronger" flag, TeamTrialsSlot.retrain
(notes/team-trials-plan-2.md, PR 5.1): 0180's fill, the flag on the wire,
where the save keeps it, and how an old tab's save (no `retrain` key) carries
it over. team_trials_lineups._retrain has the rules."""

from importlib import import_module

from django.apps import apps
from django.db import connection, migrations

from calculatorapi.models import TeamTrialsLineup, TeamTrialsSlot, TrainedUma

from .base import CalculatorTestCase
from .factories import auth_client, make_user
from .test_pvp_teams import make_uma
from .test_team_trials import STATS

FILL = import_module("calculatorapi.migrations.0180_team_trials_slot_retrain_fill")


class RetrainFixture(CalculatorTestCase):
    """An early-access account, three umas and a veteran of each of two."""

    def setUp(self):
        self.user = make_user("trainer")
        self.user.early_access = True
        self.user.save(update_fields=["early_access"])
        self.client, _ = auth_client(self.user)
        self.oguri = make_uma("Oguri Cap", 100601)
        self.maruzensky = make_uma("Maruzensky", 100401)
        self.gold_ship = make_uma("Gold Ship", 100701)
        self.vet_oguri = TrainedUma.objects.create(user=self.user, uma=self.oguri, source="manual", **STATS)
        self.vet_maru = TrainedUma.objects.create(user=self.user, uma=self.maruzensky, source="manual", **STATS)

    @staticmethod
    def slot(uma, veteran=None, **extra):
        """A slot on the wire. No `retrain` key unless `extra` has one: an old tab's slot."""
        return {"uma": uma.id, "style": "late", "trained_uma": veteran.id if veteran else None, **extra}

    def put(self, races, kind="goal"):
        res = self.client.put(f"/team-trials/lineups/{kind}", {"races": races}, format="json")
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def retrain(self, uma, kind="goal"):
        return TeamTrialsSlot.objects.get(lineup__kind=kind, uma=uma).retrain


# ── 0180: the fill ───────────────────────────────────────────────────────────

class RetrainFillTests(RetrainFixture):

    def make(self, kind, uma, veteran=None, target=None, **extra):
        lineup, _ = TeamTrialsLineup.objects.get_or_create(user=self.user, kind=kind)
        position = lineup.slots.filter(race="mile").count() + 1
        return TeamTrialsSlot.objects.create(
            lineup=lineup, race="mile", position=position, uma=uma, trained_uma=veteran, style="late",
            target_score=target, **extra,
        )

    def test_the_fill_sets_what_draws_as_stronger_today_and_nothing_else(self):
        stronger = self.make("goal", self.oguri, self.vet_oguri, target=21000)
        veteran = self.make("goal", self.maruzensky, self.vet_maru)            # no target: as she is
        plan = self.make("goal", self.gold_ship, target=18000)                 # no veteran: a plan
        # The save clears a target on a current-lineup veteran; a row from
        # before that rule, or written by hand, still stays false.
        current = self.make("current", self.oguri, self.vet_oguri, target=21000)
        with self.assertNumQueries(1):   # one UPDATE, never a loop over rows
            FILL.fill(apps, None)
        for row, expected in ((stronger, True), (veteran, False), (plan, False), (current, False)):
            row.refresh_from_db()
            self.assertEqual(row.retrain, expected, row)
        self.assertEqual(TeamTrialsSlot.objects.count(), 4)   # creates and deletes nothing
        self.assertEqual(stronger.target_score, 21000)        # touches only `retrain`

    def test_the_fill_is_a_no_op_on_an_empty_database_and_when_run_again(self):
        FILL.fill(apps, None)
        self.assertFalse(TeamTrialsSlot.objects.exists())
        self.make("goal", self.oguri, self.vet_oguri, target=21000)
        FILL.fill(apps, None)
        FILL.fill(apps, None)
        self.assertEqual(list(TeamTrialsSlot.objects.values_list("retrain", flat=True)), [True])

    def test_going_back_undoes_nothing(self):
        operation = FILL.Migration.operations[0]
        self.assertTrue(operation.reversible)
        self.assertIs(operation.reverse_code, migrations.RunPython.noop)

    def test_a_new_row_is_false_from_the_database_itself(self):
        # db_default: what an insert that never names the column gets, like the
        # old app's while `migrate` runs. Raw SQL, since the ORM always names it.
        lineup = TeamTrialsLineup.objects.create(user=self.user, kind="goal")
        with connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO {TeamTrialsSlot._meta.db_table} (lineup_id, race, position, uma_id, style)"
                " VALUES (%s, 'long', 1, %s, 'end')",
                [lineup.id, self.gold_ship.id],
            )
        self.assertFalse(self.retrain(self.gold_ship))


# ── The flag on the wire ─────────────────────────────────────────────────────

class RetrainWireTests(RetrainFixture):

    def test_retrain_round_trips_on_a_goal_veteran(self):
        body = self.put({"mile": [self.slot(self.oguri, self.vet_oguri, retrain=True, target_score=21000)]})
        self.assertIs(body["races"]["mile"][0]["retrain"], True)
        read = self.client.get("/team-trials/lineups").json()["goal"]
        self.assertIs(read["races"]["mile"][0]["retrain"], True)

    def test_the_flag_is_not_tied_to_a_target(self):
        # PR 5.2 moves a stronger runner's target onto her plan, so a sent
        # value stands whatever the slot's own target is.
        self.put({"mile": [
            self.slot(self.oguri, self.vet_oguri, retrain=True),
            self.slot(self.maruzensky, self.vet_maru, retrain=False, target_score=21000),
        ]})
        self.assertTrue(self.retrain(self.oguri))
        self.assertFalse(self.retrain(self.maruzensky))
        self.assertEqual(TeamTrialsSlot.objects.get(uma=self.maruzensky).target_score, 21000)

    def test_the_target_letters_are_still_written(self):
        # The live page sends them until the later release drops the columns.
        self.put({"mile": [self.slot(
            self.oguri, self.vet_oguri, retrain=True, target_score=21000,
            target_distance=8, target_surface=7, target_style=6,
        )]})
        slot = TeamTrialsSlot.objects.get()
        self.assertEqual((slot.target_distance, slot.target_surface, slot.target_style), (8, 7, 6))

    def test_retrain_is_dropped_off_the_goal_and_without_a_veteran(self):
        # Saved false, not refused: the house pattern for what a lineup never
        # reads (a current-lineup veteran's target is dropped the same way).
        body = self.put({"mile": [self.slot(self.oguri, self.vet_oguri, retrain=True)]}, kind="current")
        self.assertIs(body["races"]["mile"][0]["retrain"], False)
        body = self.put({"mile": [self.slot(self.gold_ship, retrain=True, target_score=18000)]})
        self.assertIs(body["races"]["mile"][0]["retrain"], False)
        self.assertFalse(TeamTrialsSlot.objects.filter(retrain=True).exists())

    def test_null_is_refused_and_never_read_as_left_out(self):
        res = self.client.put(
            "/team-trials/lineups/goal",
            {"races": {"mile": [self.slot(self.oguri, self.vet_oguri, retrain=None)]}},
            format="json",
        )
        self.assertEqual(res.status_code, 400, res.content)
        self.assertFalse(TeamTrialsSlot.objects.exists())


# ── An old tab: no `retrain` key ─────────────────────────────────────────────

class RetrainOldTabTests(RetrainFixture):

    def test_a_stored_flag_is_carried_over_per_veteran_wherever_she_stands(self):
        # A new tab made her stronger with no target of her own (a plan will
        # hold it, PR 5.2), which an old tab cannot see.
        self.put({"mile": [self.slot(self.oguri, self.vet_oguri, retrain=True)]})
        # The old tab moves her to the Dirt and saves without the key.
        self.put({"dirt": [self.slot(self.oguri, self.vet_oguri)]})
        slot = TeamTrialsSlot.objects.get(uma=self.oguri)
        self.assertEqual((slot.race, slot.retrain), ("dirt", True))

    def test_a_stored_false_is_carried_over_even_with_a_target(self):
        # The plan's rule as written: a veteran the lineup already held keeps
        # her stored value, so an old tab that gives her a target now does not
        # make her stronger. (The inference below is only for a newcomer.)
        self.put({"mile": [self.slot(self.oguri, self.vet_oguri, retrain=False)]})
        self.put({"mile": [self.slot(self.oguri, self.vet_oguri, target_score=21000)]})
        self.assertFalse(self.retrain(self.oguri))

    def test_a_veteran_new_to_the_lineup_is_read_the_old_way(self):
        self.put({"mile": [self.slot(self.oguri, self.vet_oguri, target_score=21000)]})
        self.assertTrue(self.retrain(self.oguri))
        # She was stored true, so she stays true though the target goes; a
        # second veteran with no target is as she is.
        self.put({"mile": [self.slot(self.oguri, self.vet_oguri), self.slot(self.maruzensky, self.vet_maru)]})
        self.assertTrue(self.retrain(self.oguri))
        self.assertFalse(self.retrain(self.maruzensky))

    def test_the_carry_over_reads_this_lineup_only(self):
        # The Current never holds the flag, so a veteran stronger on the Goal
        # is still false on the Current after an old tab saves it.
        self.put({"mile": [self.slot(self.oguri, self.vet_oguri, retrain=True)]})
        self.put({"mile": [self.slot(self.oguri, self.vet_oguri, target_score=21000)]}, kind="current")
        self.assertFalse(self.retrain(self.oguri, kind="current"))
        self.assertTrue(self.retrain(self.oguri, kind="goal"))

    def test_a_plan_from_an_old_tab_stays_false(self):
        self.put({"mile": [self.slot(self.gold_ship, target_score=18000)]})
        self.assertFalse(self.retrain(self.gold_ship))
