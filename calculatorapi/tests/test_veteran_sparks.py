"""GET /trained-umas/sparks: trained_umas.sparks_held, what the pickers' spark filters read."""

from rest_framework.test import APIClient

from calculatorapi.models import Spark, TrainedUma
from calculatorapi.tests.factories import auth_client, make_user
from calculatorapi.tests.test_trained_umas import OTHER, STATS, VeteranFixture, game_object


def factors(*ids):
    """A `factor_info_array`, as the game writes one."""
    return [{"factor_id": spark_id, "level": 0} for spark_id in ids]


class SparksHeldTests(VeteranFixture):
    """GET /trained-umas/sparks: who holds which spark, for every veteran at once."""

    def setUp(self):
        super().setUp()
        Spark.objects.bulk_create([
            Spark(id=1101, kind="aptitude", stars=1, name="Dirt"),
            Spark(id=1103, kind="aptitude", stars=3, name="Dirt"),
            Spark(id=3301, kind="aptitude", stars=1, name="Medium"),
            Spark(id=3303, kind="aptitude", stars=3, name="Medium"),
            Spark(id=1000401, kind="race", stars=1, name="Oka Sho"),
        ])

    def game_item(self, key, hers=(), first=(), second=(), **extra):
        """An import item whose sparks are hers, her first parent's and her second's."""
        return self.item(key, game_data=game_object(**{
            "trained_chara_id": key,
            "factor_info_array": factors(*hers),
            "succession_chara_array": [
                {"position_id": 10, "card_id": 100901, "factor_info_array": factors(*first)},
                {"position_id": 20, "card_id": 100101, "factor_info_array": factors(*second)},
            ],
            **extra,
        }))

    def held(self, client=None):
        response = (client or self.client).get("/trained-umas/sparks")
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_hers_then_each_parents_with_every_spark_named_once(self):
        # The file's order is not promised, and grandparents (11, 22) are nobody's business here.
        lineage = [
            {"position_id": 20, "factor_info_array": factors(3301, 1103)},
            {"position_id": 11, "factor_info_array": factors(1000401)},
            {"position_id": 10, "factor_info_array": factors(1101)},
            {"position_id": 22, "factor_info_array": factors(1000401)},
        ]
        self.run_import(self.game_item(12, hers=(1103, 999), succession_chara_array=lineage))
        veteran = TrainedUma.objects.get(import_key=12)
        self.assertEqual(self.held(), {
            "sparks": {
                "1101": {"name": "Dirt", "kind": "aptitude", "stars": 1},
                "1103": {"name": "Dirt", "kind": "aptitude", "stars": 3},
                "3301": {"name": "Medium", "kind": "aptitude", "stars": 1},
            },
            # 999 is no spark the site knows: in neither part.
            "veterans": {str(veteran.id): [[1103], [1101], [3301, 1103]]},
        })

    def test_an_upgraded_spark_is_only_what_it_is_now_on_her_and_on_a_parent(self):
        def raised(place, base, spark):
            return {"position_id": place, "base_factor_id": base, "factor_id": spark,
                    "register_time": "2026-12-25 16:55:56"}

        self.run_import(self.game_item(
            12, hers=(1101, 3301), first=(1101,), second=(1101,),
            factor_extend_array=[raised(1, 3301, 3303), raised(20, 1101, 1103)],
        ))
        answer = self.held()
        self.assertEqual(list(answer["veterans"].values()), [[[1101, 3303], [1101], [1103]]])
        self.assertEqual(set(answer["sparks"]), {"1101", "1103", "3303"})

    def test_only_the_callers_veterans_and_their_sparks(self):
        rival, _ = auth_client(make_user("rival"))
        theirs = rival.post("/trained-umas/import", {"items": [self.game_item(7, hers=(1000401,))]}, format="json")
        self.assertEqual(theirs.status_code, 200, theirs.content)
        self.assertEqual(self.held(), {"sparks": {}, "veterans": {}})
        self.run_import(self.game_item(7, hers=(1101,)))
        mine = TrainedUma.objects.get(user=self.user)
        answer = self.held()
        self.assertEqual(answer["veterans"], {str(mine.id): [[1101], [], []]})
        self.assertEqual(set(answer["sparks"]), {"1101"})
        self.assertEqual(set(self.held(rival)["sparks"]), {"1000401"})

    def test_borrowed_and_looked_up_ones_are_in_it_and_unknown_ones_are_not(self):
        """No game data means her sparks aren't known, which is not the same as having none."""
        self.run_import(
            self.game_item(12, hers=(1101,), use_type=1, owner_viewer_id=OTHER),
            self.game_item(13),
            self.item(14),  # an import from before game_data was kept
        )
        self.assertTrue(TrainedUma.objects.get(import_key=12).is_borrowed)
        looked_up = TrainedUma.objects.create(
            user=self.user, uma=self.oguri, source="lookup", **STATS,
            game_data={"factor_info_array": factors(3303)},
        )
        self.add()
        ids = dict(TrainedUma.objects.filter(source="import").values_list("import_key", "id"))
        self.assertEqual(self.held()["veterans"], {
            str(ids[12]): [[1101], [], []],
            str(ids[13]): [[], [], []],
            str(looked_up.id): [[3303], [], []],
        })

    def test_a_strange_file_has_no_sparks_and_costs_the_others_nothing(self):
        strange = [
            {},
            {"factor_info_array": "1101", "succession_chara_array": "x", "factor_extend_array": 5},
            {"factor_info_array": {"factor_id": 1101}, "succession_chara_array": {"position_id": 10}},
            {"factor_info_array": [None, 1101, {"factor_id": True}, {"factor_id": "1101"}, {"factor_id": [1101]}]},
            {"succession_chara_array": [
                None, 10, {"position_id": [10], "factor_info_array": factors(1101)},
                {"position_id": "10", "factor_info_array": factors(1101)}, {"position_id": 10},
            ]},
            {"factor_extend_array": [None, {"position_id": 1, "base_factor_id": {}, "factor_id": 1101}]},
            # Past any id a database column holds, and below it.
            {"factor_info_array": factors(2**70, -(2**70), 0)},
        ]
        TrainedUma.objects.bulk_create(
            TrainedUma(user=self.user, uma=self.oguri, source="lookup", game_data=game, **STATS) for game in strange
        )
        self.run_import(self.game_item(12, hers=(1103,)))
        good = TrainedUma.objects.get(import_key=12)
        veterans = self.held()["veterans"]
        self.assertEqual(veterans.pop(str(good.id)), [[1103], [], []])
        self.assertEqual(list(veterans.values()), [[[], [], []]] * len(strange))

    def test_at_most_three_queries_however_many_veterans(self):
        self.run_import(self.game_item(1, hers=(1101,)))
        with self.assertNumQueries(3):  # the token, the veterans, their sparks
            self.assertEqual(len(self.held()["veterans"]), 1)
        self.run_import(*(self.game_item(key, hers=(1101,), first=(3303,)) for key in range(1, 13)))
        with self.assertNumQueries(3):
            self.assertEqual(len(self.held()["veterans"]), 12)

    def test_a_guest_cannot_reach_it(self):
        self.assertEqual(APIClient().get("/trained-umas/sparks").status_code, 401)
