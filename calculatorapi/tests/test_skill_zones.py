"""
Where on a course a skill can fire (skill_zones.py; notes/course-map-plan.md,
"The zones module", PR 6): the table's every row on Chukyo turf 1200 m, the
merge of alternatives, the gates, the no-guessing rule, a test that every
variable the global skills use is classified, and the endpoint with its cache.
"""

import json
import re
from pathlib import Path
from unittest import mock

from rest_framework.test import APIClient

from calculatorapi import skill_zones
from calculatorapi.models import RaceCourse, Skill
from calculatorapi.skill_zones import classify, zones_for
from calculatorapi.tests.base import CalculatorTestCase

SNAPSHOT = Path(__file__).resolve().parents[2] / "scripts" / "data" / "master_snapshot" / "skills.json"

# Chukyo turf 1200 m (course 10701), the plan's worked example.
CHUKYO = RaceCourse(
    region="jp", game_id=10701, racecourse="Chukyo", track_id=10007, surface="turf", distance=1200,
    direction="left",
    corners=[{"start": 300, "length": 250, "number": 3}, {"start": 550, "length": 238, "number": 4}],
    straights=[{"start": 0, "length": 300, "front": 2}, {"start": 788, "length": 412, "front": 1}],
    slopes=[{"start": 100, "length": 775, "slope": -10000}, {"start": 875, "length": 100, "slope": 20000}],
)


def stretches(condition, course=CHUKYO):
    result = zones_for(condition, course)
    return [(zone["start"], zone["end"], zone["kind"]) for zone in result["zones"]]


class ZoneTableTests(CalculatorTestCase):
    def test_every_row_of_the_table_on_chukyo_1200(self):
        rows = {
            "phase==0": [(0, 200, "fixed")],
            "phase>=2": [(800, 1200, "fixed")],
            "phase_random==2": [(800, 1000, "random")],
            "phase_laterhalf_random==1": [(500, 800, "random")],
            "corner==4": [(550, 788, "fixed")],
            "corner==0": [(0, 300, "fixed"), (788, 1200, "fixed")],
            "corner!=0": [(300, 788, "fixed")],
            "all_corner_random==1": [(300, 788, "random")],
            # Corner skills: a random point on the last corner with that
            # number (a teammate, 2026-11-03). Swinging Maestro lists all four.
            "corner_random==3": [(300, 550, "random")],
            "corner_random==1@corner_random==2@corner_random==3@corner_random==4": [(300, 788, "random")],
            "is_finalcorner==1": [(550, 1200, "fixed")],
            "is_finalcorner_random==1": [(550, 788, "random")],
            "is_finalcorner_laterhalf==1": [(669, 788, "fixed")],
            "straight_random==1": [(0, 300, "random"), (788, 1200, "random")],
            "is_last_straight==1": [(788, 1200, "fixed")],
            "last_straight_random==1": [(788, 1200, "random")],
            "is_lastspurt==1": [(800, 1200, "fixed")],
            "distance_rate>=50": [(600, 1200, "fixed")],
            "remain_distance<=200": [(1000, 1200, "fixed")],
            "slope==1": [(875, 975, "fixed")],
            "slope==2": [(100, 875, "fixed")],
            "up_slope_random==1": [(875, 975, "random")],
            "always==1": [(0, 0, "point")],
            # Triple 7s: the point with 777 m left.
            "remain_distance<=778&remain_distance>=776": [(422, 424, "fixed")],
            # A random point that must also be in a fixed stretch: random, in both.
            "phase>=2&all_corner_random==1": [],
        }
        for condition, expected in rows.items():
            with self.subTest(condition=condition):
                if condition == "phase>=2&all_corner_random==1":
                    # Late-race starts at 800, after the last corner ends (788): never.
                    self.assertEqual(zones_for(condition, CHUKYO)["kind"], "never")
                else:
                    self.assertEqual(stretches(condition), expected)

    def test_alternatives_merge(self):
        self.assertEqual(stretches("phase==0@phase==3"), [(0, 200, "fixed"), (1000, 1200, "fixed")])
        self.assertEqual(stretches("corner==3@corner==4"), [(300, 788, "fixed")])


class GateTests(CalculatorTestCase):
    def test_a_course_gate_that_fails_makes_the_skill_never(self):
        self.assertEqual(zones_for("track_id==10006", CHUKYO)["kind"], "never")
        self.assertEqual(zones_for("rotation==1&phase==1", CHUKYO)["kind"], "never")
        self.assertEqual(zones_for("track_id==10006@phase==3", CHUKYO)["kind"], "place")

    def test_a_course_gate_that_passes_narrows_nothing(self):
        self.assertEqual(zones_for("rotation==2", CHUKYO)["kind"], "passive")
        self.assertEqual(stretches("track_id==10007&phase==1"), [(200, 800, "fixed")])
        self.assertEqual(zones_for("distance_type==1&is_basis_distance==1", CHUKYO)["kind"], "passive")

    def test_the_runners_style_comes_back_as_styles(self):
        self.assertEqual(zones_for("running_style==1&phase==1", CHUKYO)["styles"], ["front"])
        self.assertEqual(zones_for("running_style==3@running_style==4", CHUKYO)["styles"], ["late", "end"])
        self.assertIsNone(zones_for("phase==1", CHUKYO)["styles"])

    def test_event_gates_narrow_nothing(self):
        self.assertEqual(zones_for("season==1", CHUKYO)["kind"], "passive")
        self.assertEqual(stretches("weather==3&phase==2"), [(800, 1000, "fixed")])

    def test_a_hill_skill_on_a_flat_course_is_never(self):
        fields = {f.attname: getattr(CHUKYO, f.attname) for f in RaceCourse._meta.concrete_fields}
        flat = RaceCourse(**{**fields, "slopes": []})
        self.assertEqual(zones_for("slope==1", flat)["kind"], "never")


class NoGuessingTests(CalculatorTestCase):
    def test_what_is_not_a_place_or_not_confirmed_reads_anywhere(self):
        for condition in ("order>=3", "straight_front_type==1", "hp_per<=50", "not a condition"):
            with self.subTest(condition=condition):
                self.assertEqual(zones_for(condition, CHUKYO)["kind"], "anywhere")

    def test_an_unconfirmed_clause_beside_a_place_narrows_nothing(self):
        with mock.patch.object(skill_zones, "UNCONFIRMED", frozenset({"mystery_place"})):
            self.assertEqual(stretches("phase==2&mystery_place==2"), [(800, 1000, "fixed")])

    def test_the_backstretch_is_a_place(self):
        # Victory Cheer! ("on the backstretch late-race"): Chukyo's opening
        # straight is its backstretch (`front` 2), which the late race never
        # reaches; its home straight is not one. ==1 has no rule (Global
        # never uses it), so it narrows nothing.
        self.assertEqual(stretches("straight_front_type==2"), [(0, 300, "fixed")])
        self.assertEqual(zones_for("phase==2&straight_front_type==2", CHUKYO)["kind"], "never")
        self.assertEqual(zones_for("straight_front_type==1", CHUKYO)["kind"], "anywhere")

    def test_an_announced_skill_s_variable_is_classified_too(self):
        # The snapshot above holds Global's skills only; an announced skill
        # (Magical☆Marvelous★World) brought `visiblehorse`, which the skill
        # pass found unclassified. It is race state, never a place.
        self.assertEqual(classify("visiblehorse"), "not-a-place")
        self.assertEqual(stretches("distance_rate>=40&distance_rate<=50&visiblehorse>=4"), [(480, 600, "fixed")])

    def test_every_variable_the_global_skills_use_is_classified(self):
        # A skills import that brings a new variable (JP's is_last_straight,
        # say) fails here before a player sees a zone built on a guess.
        skills = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        variables = set()
        for skill in skills:
            for key in ("condition_1", "condition_2", "precondition_1", "precondition_2"):
                variables |= set(re.findall(r"([a-z_0-9]+)\s*(?:==|!=|>=|<=|>|<)", skill.get(key) or ""))
        unknown = sorted(variable for variable in variables if classify(variable) is None)
        self.assertEqual(unknown, [])


def slot(condition, value, precondition="", kind=27):
    """One effect slot in Skill.effects' shape: a target speed boost (31 is acceleration)."""
    return {"precondition": precondition, "condition": condition, "duration": 50000, "duration_usage": 1,
            "cooldown": 5000000, "abilities": [{"type": kind, "value": value, "value_usage": 1,
                                                "value_level_usage": 1, "target_type": 1}]}


# The Duty of Dignity Calls, as the game has it: slot 1 is Long only (4500),
# slot 2 the same trigger at any distance (3500). Board, 2026-11-27.
DIGNITY_TRIGGER = "is_finalcorner==1&corner!=0&distance_diff_rate<=30"
DIGNITY = [slot(f"{DIGNITY_TRIGGER}&distance_type==4&lastspurt==2", 4500), slot(DIGNITY_TRIGGER, 3500)]


# Niigata turf 1000 m (course 10301): one straight, no corners.
NIIGATA = RaceCourse(
    region="jp", game_id=10301, racecourse="Niigata", track_id=10003, surface="turf", distance=1000,
    direction="straight", corners=[], straights=[{"start": 0, "length": 1000, "front": 1}],
    slopes=[{"start": 0, "length": 240, "slope": 10000}, {"start": 240, "length": 60, "slope": -10000}],
)

# Budding Blossom, as the game has it: blocked on a mid-race corner first.
BLOSSOM = slot(
    "phase>=2&is_finalcorner_laterhalf==1&order>=3&order_rate<=40"
    "@phase>=2&is_finalcorner==1&corner==0&order>=3&order_rate<=40",
    4000, precondition="phase==1&blocked_side_continuetime>=2&corner!=0", kind=31,
)
# Blue Rose Closer, as the game has it: overtaken in the late race first.
BLUE_ROSE = slot("is_finalcorner==1&corner==0", 3500, precondition="phase>=2&order<=4&change_order_onetime<0")
# Every verdict field that says when or where a skill fires.
TIMING_FIELDS = {"fires_at", "spread", "spurt", "speed_rank", "before_spurt", "carry", "carry_window",
                 "carry_speed", "carry_seconds", "repeats", "paths", "instant"}


class LiveSlotsTests(CalculatorTestCase):
    def test_a_slot_gated_to_another_distance_drops_out(self):
        # Chukyo 1200 m is a sprint, so slot 1's Long gate fails and slot 2 stands alone.
        condition, effects, can_fire = skill_zones.live_slots(DIGNITY[0]["condition"], DIGNITY, CHUKYO)
        self.assertTrue(can_fire)
        self.assertEqual(condition, DIGNITY_TRIGGER)
        self.assertEqual([s["abilities"][0]["value"] for s in effects], [3500])
        self.assertEqual(zones_for(condition, CHUKYO)["kind"], "place")

    def test_where_both_slots_apply_slot_1_still_leads(self):
        long_course = RaceCourse(**{**{f.attname: getattr(CHUKYO, f.attname)
                                       for f in RaceCourse._meta.concrete_fields}, "distance": 3200})
        condition, effects, can_fire = skill_zones.live_slots(DIGNITY[0]["condition"], DIGNITY, long_course)
        self.assertTrue(can_fire)
        self.assertEqual(condition, f"{DIGNITY[0]['condition']}@{DIGNITY_TRIGGER}")
        self.assertEqual([s["abilities"][0]["value"] for s in effects], [4500, 3500])

    def test_one_slot_or_no_slot_that_can_fire_comes_back_as_stored(self):
        single = [slot("distance_type==4&phase==2", 4500)]
        self.assertEqual(skill_zones.live_slots("distance_type==4&phase==2", single, CHUKYO),
                         ("distance_type==4&phase==2", single, False))
        both_long = [slot("distance_type==4", 4500), slot("distance_type==4&phase==2", 3500)]
        self.assertEqual(skill_zones.live_slots("distance_type==4", both_long, CHUKYO),
                         ("distance_type==4", both_long, False))
        self.assertEqual(skill_zones.live_slots("phase==1", None, CHUKYO), ("phase==1", None, True))

    def test_a_slot_whose_precondition_can_t_hold_drops_out(self):
        slots = [slot(DIGNITY_TRIGGER, 4500, precondition="track_id==10005"), slot(DIGNITY_TRIGGER, 2500)]
        self.assertEqual(skill_zones.live_slots(DIGNITY_TRIGGER, slots, CHUKYO), (DIGNITY_TRIGGER, slots[1:], True))

    def test_no_slot_left_by_precondition_can_t_fire(self):
        # One slot (Budding Blossom) and two (Into High Gear!'s shape, from the late race on).
        self.assertEqual(skill_zones.live_slots(BLOSSOM["condition"], [BLOSSOM], NIIGATA),
                         (BLOSSOM["condition"], [BLOSSOM], False))
        # Niigata's downhill ends at 300 m; the late race starts at 667.
        gear = [slot("slope==0@slope==1", 3500, precondition="phase>=2&slope==2&track_id==10006"),
                slot("slope==0@slope==1", 3500, precondition="phase>=2&slope==2")]
        self.assertEqual(skill_zones.live_slots("slope==0@slope==1", gear, NIIGATA),
                         ("slope==0@slope==1", gear, False))

    def test_a_precondition_that_names_no_place_or_can_t_be_read_blocks_nothing(self):
        for precondition in ("order_rate>=50&is_overtake==1", "not a condition", "a_new_variable==1"):
            with self.subTest(precondition=precondition):
                slots = [slot("phase==2", 3500, precondition=precondition)]
                self.assertEqual(skill_zones.live_slots("phase==2", slots, NIIGATA), ("phase==2", slots, True))


def placed(slots, course=CHUKYO, once_per_race=False):
    """(kind, stretches) of a skill with these slots, read as the endpoint reads it."""
    condition, _, can_fire = skill_zones.live_slots(slots[0]["condition"], slots, course)
    if not can_fire:
        return "never", []
    result = zones_for(condition, course, once_per_race=once_per_race)
    return result["kind"], [(zone["start"], zone["end"], zone["kind"]) for zone in result["zones"]]


class PreconditionLimitTests(CalculatorTestCase):
    """A slot can't fire before the first metre where its precondition can hold."""

    def test_a_fixed_zone_starts_where_the_precondition_can_first_hold(self):
        self.assertEqual(placed([BLUE_ROSE], NIIGATA), ("place", [(666.7, 1000, "fixed")]))
        # Into High Gear!: a downhill from the mid-race (200 m) on, then the
        # flat or an uphill. Chukyo's flat first 100 m comes too early.
        gear = slot("slope==0@slope==1", 3500, precondition="phase>=1&slope==2&order_rate>=50")
        self.assertEqual(placed([gear]), ("place", [(875, 1200, "fixed")]))

    def test_it_reads_as_if_the_condition_said_so_itself(self):
        for course in (CHUKYO, NIIGATA):
            with self.subTest(course=course.racecourse):
                self.assertEqual(placed([slot("corner==0", 3500, precondition="phase>=2")], course),
                                 placed([slot("phase>=2&corner==0", 3500)], course))

    def test_a_limit_at_the_late_race_start_never_rounds_to_before_it(self):
        # Two thirds of 2,000 m is 1,333.33, which rounds to a metre before itself.
        longer = RaceCourse(**{**{f.attname: getattr(NIIGATA, f.attname)
                                  for f in RaceCourse._meta.concrete_fields}, "distance": 2000})
        _, zones = placed([slot("slope==0", 3500, precondition="phase>=2")], longer)
        self.assertEqual(zones, [(1333.4, 2000, "fixed")])

    def test_a_skill_naming_no_place_fires_from_the_limit_to_the_finish(self):
        # Now We're Cruisin'!, from half-way on.
        cruisin = slot("compete_fight_count>0", 3500, precondition="distance_rate>=50&order_rate_out40_continue==1")
        self.assertEqual(placed([cruisin]), ("place", [(600, 1200, "fixed")]))
        # A condition of gates that pass names no place either.
        self.assertEqual(placed([slot("rotation==2", 3500, precondition="phase>=2")]),
                         ("place", [(800, 1200, "fixed")]))

    def test_a_place_that_can_t_be_read_here_stays_anywhere(self):
        # Sunny Breeze where there is no final corner: a zone from half-way on
        # would claim a place for a skill we can't place at all.
        breeze = slot("is_finalcorner_laterhalf==1&distance_diff_rate<=50", 3500,
                      precondition="distance_rate>=50&order_rate_out20_continue==1", kind=31)
        self.assertEqual(placed([breeze], NIIGATA), ("anywhere", []))
        self.assertEqual(placed([breeze]), ("place", [(669, 788, "fixed")]))
        # The same for a variable this module has never seen.
        self.assertEqual(placed([slot("a_new_variable==1", 3500, precondition="phase>=2")]), ("anywhere", []))

    def test_a_random_stretch_is_kept_whole_or_dropped(self):
        # The limit is 480 m, inside the mid-race: the point is still picked over all of it.
        late_start = "distance_rate>=40"
        self.assertEqual(placed([slot("phase_random==1", 3500, precondition=late_start)]),
                         ("place", [(200, 800, "random")]))
        # A straight before the limit still takes its share of the points.
        self.assertEqual(placed([slot("straight_random==1", 3500, precondition=late_start)]),
                         ("place", [(0, 300, "random"), (788, 1200, "random")]))
        self.assertEqual(placed([slot("phase_random==0", 3500, precondition=late_start)]), ("never", []))

    def test_a_random_point_before_the_limit_doesn_t_use_the_skill_up(self):
        # First point wins only when the first point reached always fires.
        # Corner 3 (300 to 550) can pass before 480 m, and then corner 4 fires.
        corners = slot("corner_random==3@corner_random==4", 3500, precondition="distance_rate>=40")
        self.assertEqual(placed([corners], once_per_race=True), ("place", [(300, 788, "random")]))
        self.assertEqual(placed([{**corners, "precondition": ""}], once_per_race=True),
                         ("place", [(300, 550, "random")]))

    def test_a_slot_wholly_before_its_limit_drops_out(self):
        early = slot("phase==0", 4500, precondition="phase>=2")
        self.assertEqual(placed([early]), ("never", []))
        other = slot("phase==1", 3500)
        self.assertEqual(skill_zones.live_slots("phase==0", [early, other], CHUKYO), ("phase==1", [other], True))
        # A single spot before the limit goes the same way; one after it stays.
        self.assertEqual(placed([slot("always==1", 3500, precondition="phase>=2")]), ("never", []))
        self.assertEqual(placed([slot("is_last_straight_onetime==1", 3500, precondition="phase>=1")]),
                         ("place", [(788, 788, "point")]))

    def test_each_slot_keeps_its_own_limit(self):
        slots = [slot("slope==2", 4500, precondition="distance_rate>=50"),
                 slot("corner==3", 3500, precondition="distance_rate>=40"), slot("phase==0", 2500)]
        self.assertEqual(placed(slots), ("place", [(0, 200, "fixed"), (480, 550, "fixed"), (600, 875, "fixed")]))

    def test_nothing_is_added_without_a_limit_or_a_readable_condition(self):
        for condition, precondition in (("phase==2", "phase==0"), ("phase==2", "phase>=2@order==1"),
                                        ("not a condition", "phase>=2"), ("", "phase>=2")):
            with self.subTest(condition=condition, precondition=precondition):
                slots = [slot(condition, 3500, precondition=precondition)]
                self.assertEqual(skill_zones.live_slots(condition, slots, CHUKYO), (condition, slots, True))


class SkillZonesEndpointTests(CalculatorTestCase):
    def setUp(self):
        self.course = RaceCourse.objects.create(**{
            f.attname: getattr(CHUKYO, f.attname) for f in RaceCourse._meta.concrete_fields if f.attname != "id"
        })
        values = {"description": "Does a thing.", "rarity": 1, "tier": 1, "icon_id": 10011,
                  "availability": "global"}
        self.speed = Skill.objects.create(game_id=200011, name="Corner Speed", group_id=20001,
                                          condition="corner!=0", **values)

    def url(self, course_id=None):
        return f"/race-courses/{course_id or self.course.id}/skill-zones"

    def test_the_map_has_every_global_skill(self):
        body = APIClient().get(self.url()).json()
        self.assertEqual(body[str(self.speed.id)]["zones"], [{"start": 300, "end": 788, "kind": "fixed"}])

    def test_a_skill_whose_slot_1_is_long_only_fires_on_a_sprint(self):
        dignity = Skill.objects.create(
            game_id=100131, name="The Duty of Dignity Calls", group_id=10013, condition=DIGNITY[0]["condition"],
            effects=DIGNITY, description="Does a thing.", rarity=5, tier=1, icon_id=20013, availability="global",
        )
        body = APIClient().get(self.url()).json()
        # The final corner on Chukyo 1200 m, not "Can't fire on this course".
        self.assertEqual(body[str(dignity.id)]["kind"], "place")
        self.assertEqual(body[str(dignity.id)]["zones"], [{"start": 550, "end": 788, "kind": "fixed"}])

    def entry(self, slots, course=None):
        """The endpoint's entry for a skill with these slots, on `course` (Chukyo 1200 m unless given)."""
        # One row, rewritten by each call: the save drops the cached map.
        skill, _ = Skill.objects.update_or_create(game_id=100511, defaults={
            "name": "Under Test", "group_id": 10051, "condition": slots[0]["condition"], "effects": slots,
            "description": "Does a thing.", "rarity": 5, "tier": 1, "icon_id": 20043, "availability": "global",
        })
        course_id = self.course.id
        if course is not None:
            course_id = RaceCourse.objects.create(**{
                f.attname: getattr(course, f.attname) for f in RaceCourse._meta.concrete_fields if f.attname != "id"
            }).id
        return APIClient().get(self.url(course_id)).json()[str(skill.id)]

    def test_a_precondition_no_metre_can_meet_means_never(self):
        # No corners, so no mid-race corner to be blocked on, though the
        # condition itself still finds a place in the late race.
        self.assertEqual(zones_for(BLOSSOM["condition"], NIIGATA)["kind"], "place")
        blossom = self.entry([BLOSSOM], NIIGATA)
        self.assertEqual((blossom["kind"], blossom["zones"], blossom["styles"]), ("never", [], None))
        self.assertEqual(TIMING_FIELDS & blossom.keys(), set())
        # What it does and needs is still said, as for any other `never` skill.
        self.assertEqual(blossom["effects"], ["accel"])
        self.assertEqual(blossom["placing"], [{"order": [3, None], "rate": [0, 40]}])

    def test_a_precondition_that_can_hold_before_the_zone_changes_nothing(self):
        # A mid-race corner from 300 m on, and a condition from the late race (800 m).
        with_it = self.entry([BLOSSOM])
        self.assertEqual(with_it["kind"], "place")
        self.assertIn("fires_at", with_it)
        self.assertEqual(self.entry([{**BLOSSOM, "precondition": ""}]), with_it)

    def test_a_late_race_precondition_moves_the_firing_metre(self):
        rose = self.entry([BLUE_ROSE], NIIGATA)
        self.assertEqual(rose["zones"], [{"start": 666.7, "end": 1000, "kind": "fixed"}])
        self.assertEqual(rose["fires_at"], 667)
        self.assertEqual(rose["spurt"]["from"], 0)
        # It fires in the late race, so it has nothing to carry into it.
        self.assertNotIn("carry_window", rose)

    def test_a_skill_that_fires_at_one_spot_or_not_at_all_says_so(self):
        # Dream Run, the first metre after the final corner. Blue Rose Closer
        # asks for the same place, but may only be overtaken further on.
        run = self.entry([slot(BLUE_ROSE["condition"], 3500)])
        self.assertEqual((run["fires_at"], run["instant"]), (788, True))
        self.assertNotIn("instant", self.entry([BLUE_ROSE]))
        # Budding Blossom's precondition is over by then, but its placing can come later.
        self.assertNotIn("instant", self.entry([BLOSSOM]))

    def test_the_limit_is_never_worded(self):
        # No clause of its own to need, and the limit isn't one.
        self.assertNotIn("needs", self.entry([BLUE_ROSE]))
        needy = self.entry([slot("order==1&corner!=0", 3500, precondition="distance_rate>=50")])
        self.assertEqual((needy["fires_at"], needy["needs"]), (600, ["In the lead"]))
        self.assertEqual(needy["placing"], [{"order": [1, 1]}])
        self.assertNotIn(skill_zones.NOT_BEFORE, json.dumps(needy))

    def test_each_way_of_firing_honours_the_limit(self):
        # `paths` reads every way's zones again from its own alternative.
        ways = "phase>=1&order_rate>=70&is_overtake==1@phase>=1&order_rate<=30"
        entry = self.entry([slot(ways, 4000, precondition="distance_rate>=50", kind=31)])
        self.assertEqual([(path["zones"], path["fires_at"]) for path in entry["paths"]],
                         [([{"start": 600, "end": 1200, "kind": "fixed"}], 600)] * 2)
        self.assertEqual([path["placing"] for path in entry["paths"]], [[{"rate": [70, 100]}], [{"rate": [0, 30]}]])
        self.assertNotIn(skill_zones.NOT_BEFORE, json.dumps(entry))

    def test_a_slot_1_for_another_racecourse_leaves_slot_2_s_value(self):
        # Dreams Donned with Pride!'s shape: slot 1 is Nakayama's, by precondition alone.
        pride = self.entry([slot(DIGNITY_TRIGGER, 4500, precondition="track_id==10005"), slot(DIGNITY_TRIGGER, 2500)])
        self.assertEqual(pride["zones"], [{"start": 550, "end": 788, "kind": "fixed"}])
        self.assertEqual(pride["carry_speed"], 0.25)

    def test_a_never_skill_with_two_ways_has_no_paths(self):
        # Two ways needing different things: a verdict per way (`paths`) where
        # it can fire, and none where the precondition rules the skill out,
        # though each way alone still has a place on the course.
        ways = "phase>=2&order_rate>=70&is_overtake==1@phase>=2&order_rate<=30"
        blocked = slot(ways, 4000, precondition="corner!=0", kind=31)
        entry = self.entry([blocked], NIIGATA)
        self.assertEqual(entry["kind"], "never")
        self.assertEqual(TIMING_FIELDS & entry.keys(), set())
        self.assertEqual(len(self.entry([blocked])["paths"]), 2)

    def test_a_hidden_or_missing_course_is_a_404(self):
        RaceCourse.objects.filter(pk=self.course.id).update(show_map=False)
        self.assertEqual(APIClient().get(self.url()).status_code, 404)
        self.assertEqual(APIClient().get(self.url(99999)).status_code, 404)

    def test_a_skill_edit_drops_the_cached_map(self):
        APIClient().get(self.url())
        self.speed.condition = "phase==0"
        self.speed.save()
        body = APIClient().get(self.url()).json()
        self.assertEqual(body[str(self.speed.id)]["zones"], [{"start": 0, "end": 200, "kind": "fixed"}])


class CornerSkillsOverLapsTests(CalculatorTestCase):
    def test_a_corner_skill_uses_the_last_lap_s_corner(self):
        # A two-lap course numbers its corners 1 to 4 twice (Nakayama 3600):
        # corner_random==1 is a random point on the second corner 1, that
        # corner's final appearance in the race (a teammate, 2026-11-03).
        two_laps = RaceCourse(
            region="jp", game_id=10507, racecourse="Nakayama", track_id=10005, surface="turf",
            distance=3600, direction="right",
            corners=[{"start": 290, "length": 250, "number": 1}, {"start": 1975, "length": 250, "number": 1}],
            straights=[], slopes=[],
        )
        self.assertEqual(stretches("corner_random==1", two_laps), [(1975, 2225, "random")])
