"""Sparks the Agnes Tachyon event raised: trained_umas.spark_upgrades, and what reads it."""

from calculatorapi import trained_umas
from calculatorapi.tests.test_gallery_parents import PostFixture
from calculatorapi.tests.test_pvp_team_parents import MILE_2, RIGHT_HANDED_1, SHIP_GREEN_2, SPEED_3, STAMINA_2
from calculatorapi.tests.test_trained_umas import VeteranFixture, game_object


def upgrade(place, base, spark, when="2026-12-25 16:55:56"):
    """One row of the game's `factor_extend_array`."""
    return {"position_id": place, "base_factor_id": base, "factor_id": spark, "register_time": when}


class SparkUpgradeTests(VeteranFixture):

    def test_an_upgraded_spark_is_read_as_what_it_is_now(self):
        """The Agnes Tachyon event: the old id stays in the list, the new one is beside it."""
        game = {
            "factor_info_array": [{"factor_id": 201}, {"factor_id": 1201}, {"factor_id": 103}],
            "succession_chara_array": [
                {"position_id": 10, "factor_info_array": [{"factor_id": 201}, {"factor_id": 3402}]},
                {"position_id": 20, "factor_info_array": [{"factor_id": 201}]},
            ],
            "factor_extend_array": [
                # Raised twice, and the game lists the newer one first.
                upgrade(1, 1201, 1203, "2026-12-21 08:28:33"),
                upgrade(1, 1201, 1202, "2026-12-20 23:39:04"),
                upgrade(10, 201, 203, "2026-12-25 16:55:56"),
                None, {"position_id": True, "base_factor_id": 1, "factor_id": 2}, upgrade(1, "103", 101, None),
            ],
        }
        upgrades = trained_umas.spark_upgrades(game)
        self.assertEqual(upgrades, {trained_umas.HERSELF: {1201: 1203}, 10: {201: 203}})
        self.assertEqual(trained_umas.sparks_of(game, upgrades[trained_umas.HERSELF]), [201, 1203, 103])
        # The same first spark on two relatives: only the one that was raised moves.
        first, second = game["succession_chara_array"]
        self.assertEqual(trained_umas.sparks_of(first, upgrades.get(10)), [203, 3402])
        self.assertEqual(trained_umas.sparks_of(second, upgrades.get(20)), [201])
        # Named before and after, for a page that only knows the old id.
        self.assertEqual(trained_umas.spark_ids(game), {201, 203, 1201, 1203, 103, 3402})
        for strange in (None, {}, {"factor_extend_array": "x"}, {"factor_extend_array": None}):
            self.assertEqual(trained_umas.spark_upgrades(strange), {})

    def test_the_list_counts_her_upgrades_without_loading_her_game_data(self):
        raised = [upgrade(1, 103, 3402)]
        self.run_import(
            self.item(12, game_data=game_object(trained_chara_id=12, factor_extend_array=raised)),
            self.item(13, game_data=game_object(trained_chara_id=13, factor_extend_array="strange")),
        )
        self.add()
        listed = {each["import_key"]: each["spark_upgrades"] for each in self.client.get("/trained-umas").json()}
        self.assertEqual(listed, {12: 1, 13: 0, None: 0})


class PostedUpgradeTests(PostFixture):  # pylint: disable=too-many-ancestors

    def test_a_post_shows_the_sparks_as_upgraded(self):
        """Her own (position 1 in her file) and her parent's (10) move, each on its own."""
        self.borrowed.game_data["factor_extend_array"] = [
            upgrade(1, STAMINA_2, SPEED_3), upgrade(10, SPEED_3, STAMINA_2),
        ]
        self.borrowed.save()
        shown = {parent["position"]: parent["sparks"] for parent in self.post_with(*self.family)}
        self.assertEqual(shown[2], [SPEED_3, SHIP_GREEN_2, RIGHT_HANDED_1])
        self.assertEqual(shown[21], [STAMINA_2, MILE_2])
        self.assertEqual(shown[22], [STAMINA_2])
