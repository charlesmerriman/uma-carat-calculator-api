"""
A verdict per skill on a course (skill_verdicts.py; notes/course-map-plan-2.md,
section 2): what a skill does, where it fires against the late-race start, the
heal and carry-over shares, repeats and the words it needs, with a teammate's
answers of 2026-11-03 in the numbers.
"""


from unittest import mock

from rest_framework.test import APIClient

from calculatorapi import skill_verdicts, skill_zones
from calculatorapi.models import RaceCourse, Skill
from calculatorapi.skill_conditions import parse_condition
from calculatorapi.skill_text import TextContext
from calculatorapi.skill_verdicts import (
    accelerating_windows, carry_window, chain_for, effect_kinds, mid_race_speed, needs_for, placing_for, proc_window,
    repeats_for, speed_kind, spurt_ramp, start_ramp, verdict_for,
)
from calculatorapi.skill_zones import CourseFacts, zones_for
from calculatorapi.tests.base import CalculatorTestCase
from calculatorapi.tests.test_skill_zones import CHUKYO, NIIGATA

# Kyoto turf 3200 m (CM 24): two laps of corners, the second 1 to 4.
KYOTO_3200 = RaceCourse(
    region="jp", game_id=10811, racecourse="Kyoto", track_id=10008, surface="turf", distance=3200,
    direction="right",
    corners=[
        {"start": 458, "length": 250, "number": 3}, {"start": 708, "length": 250, "number": 4},
        {"start": 1450, "length": 200, "number": 1}, {"start": 1650, "length": 200, "number": 2},
        {"start": 2300, "length": 250, "number": 3}, {"start": 2550, "length": 247, "number": 4},
    ],
    straights=[{"start": 0, "length": 458, "front": 1}, {"start": 958, "length": 492, "front": 2},
               {"start": 1850, "length": 450, "front": 2}, {"start": 2797, "length": 403, "front": 1}],
    slopes=[],
)


# Funabashi dirt 1600 m (CM 26), from the live course.
FUNABASHI_1600 = RaceCourse(
    region="jp", game_id=11402, racecourse="Funabashi", track_id=11402, surface="dirt", distance=1600,
    direction="left",
    corners=[{"start": 260, "length": 180, "number": 1}, {"start": 440, "length": 160, "number": 2},
             {"start": 970, "length": 170, "number": 3}, {"start": 1140, "length": 152, "number": 4}],
    straights=[{"start": 0, "length": 260, "front": 1}, {"start": 600, "length": 370, "front": 2},
               {"start": 1292, "length": 308, "front": 1}],
    slopes=[],
)


def slot(kind, value=2000, duration=30000, cooldown=5_000_000, target=1):
    return {"duration": duration, "cooldown": cooldown,
            "abilities": [{"type": kind, "value": value, "target_type": target}]}


ACCEL = [slot(31)]
SPEED = [slot(27, duration=24000)]
HEAL = [slot(9, value=550, duration=0)]
MAESTRO = "corner_random==1@corner_random==2@corner_random==3@corner_random==4"


def verdict(condition, effects, course=CHUKYO):
    once = skill_verdicts.is_once_per_race(effects)
    entry = zones_for(condition, course, once_per_race=once)
    return {**entry, **verdict_for(condition, effects, course, entry, TextContext())}


class EffectTests(CalculatorTestCase):
    def test_what_a_skill_does_and_to_whom(self):
        self.assertEqual(effect_kinds(ACCEL), ["accel"])
        self.assertEqual(effect_kinds(SPEED), ["speed"])
        self.assertEqual(effect_kinds(HEAL), ["heal"])
        self.assertEqual(effect_kinds([slot(9, value=-100, target=9)]), ["debuff"])
        self.assertEqual(effect_kinds([slot(31), slot(27)]), ["accel", "speed"])
        # A track green (a stat for the whole race) does none of these.
        self.assertEqual(effect_kinds([slot(1, value=400000, duration=-1)]), [])


class SpeedTests(CalculatorTestCase):
    def test_the_mid_race_speed(self):
        # 20.8 m/s base on 1200 m, times the style's coefficient plus the
        # average section randomness at 1200 Wit (about 0.13%).
        self.assertAlmostEqual(mid_race_speed(1200, ["end"]), 20.8 * 1.0012864, places=3)
        self.assertAlmostEqual(mid_race_speed(1200, ["front"]), 20.8 * 0.9812864, places=3)
        # Any style: the four styles' mean, 0.99225.
        self.assertAlmostEqual(mid_race_speed(1200), 20.8 * 0.9935364, places=3)


class SpurtVerdictTests(CalculatorTestCase):
    """The plan's CM 21 table: the late race starts at 800 m."""

    def test_the_window_a_good_accel_lands_in(self):
        # 3 s stretched x1.2 is 3.6 s; 0.5 s must be left in the late race, so
        # it may fire 3.1 s early, about 64 m at 20.67 m/s; and up to 50 m late.
        start, end = proc_window(ACCEL, 1200)
        self.assertEqual((round(start), end), (736, 850))
        # Without a duration there is no window.
        self.assertIsNone(proc_window([slot(31, duration=0)], 1200))

    def test_the_cm_21_table(self):
        # Final Push (front, 20.41 m/s): the window opens at 736.7 m, so 51.3
        # of the final corner's 238 m land well; `useful` is that share times
        # 0.2 m/s² for 3 s stretched to 3.6 s on Chukyo's 1,200 m, 0.72 m/s.
        final_push = verdict("running_style==1&is_finalcorner_random==1&order==1", ACCEL)
        self.assertEqual(final_push["spread"], [550, 788])
        self.assertEqual(
            final_push["spurt"], {"from": -250, "to": -12, "odds": 0.22, "useful": 0.155, "accel": 0.155, "carry": 0.0}
        )
        self.assertEqual(final_push["needs"], ["In the lead"])

        nsm = verdict("infront_near_lane_time>=1&is_lastspurt==1&hp_per>=1", ACCEL)
        self.assertEqual(nsm["fires_at"], 800)
        self.assertEqual(nsm["spurt"], {"from": 0, "to": 0, "odds": 1.0, "useful": 0.72, "accel": 0.72, "carry": 0.0})

        # 800 to 900 m, and only the first 50 m land well.
        neck = verdict("running_style==2&phase_firsthalf_random==2&order_rate<=50", ACCEL)
        self.assertEqual(
            neck["spurt"], {"from": 0, "to": 100, "odds": 0.5, "useful": 0.36, "accel": 0.36, "carry": 0.0}
        )

        # Rule 1: a fixed zone fires at its start, 250 m early here: no use.
        red_shift = verdict("is_finalcorner==1&order<=5&order_rate<=50", ACCEL)
        spurt = red_shift["spurt"]
        self.assertEqual((red_shift["fires_at"], spurt["from"], spurt["odds"]), (550, -250, 0.0))
        self.assertAlmostEqual(spurt["useful"], 0.274, places=2)  # GatedZoneTests

    def test_usefulness_weighs_the_speed_added(self):
        gold = [slot(31, value=4000, duration=30000)]
        # 0.4 m/s² for 3 s (3.6 s on 1,200 m) at the spurt start beats 0.2 for 3 s.
        self.assertEqual(verdict("is_lastspurt==1", gold)["spurt"]["useful"], 1.44)
        # A slope first, then a point on it: Chukyo's one downhill runs 100 to
        # 875 m, and 114 of its 775 m land from 736 m on.
        downhill = verdict("down_slope_random==1", gold)["spurt"]
        self.assertEqual((downhill["odds"], downhill["useful"]), (0.15, 0.212))

        angling = verdict("phase>=2&corner!=0&order==1", ACCEL)
        self.assertEqual(angling["kind"], "never")
        self.assertNotIn("spurt", angling)

    def test_a_speed_skill_gets_no_odds(self):
        self.assertNotIn("odds", verdict("is_lastspurt==1", SPEED)["spurt"])

    def test_an_unconfirmed_clause_blocks_every_timing(self):
        # Nothing is unconfirmed since the skill pass; the guard stays for the
        # next new variable, so a test stands one in.
        with mock.patch.object(skill_zones, "UNCONFIRMED", frozenset({"mystery_place"})):
            cheer = verdict("phase==2&mystery_place==2&order<=2", ACCEL)
        self.assertTrue(cheer["unreadable"])
        for field in ("fires_at", "spread", "spurt"):
            self.assertNotIn(field, cheer)

    def test_victory_cheer_fires_on_a_late_race_backstretch(self):
        # Kyoto 3200's second backstretch runs 1,850 to 2,300 m; the late race
        # starts at 2,133 m on it. Chukyo's only backstretch is its first 300 m.
        cheer = verdict("phase==2&straight_front_type==2&order<=2", ACCEL, KYOTO_3200)
        self.assertEqual((cheer["fires_at"], cheer["spurt"]["from"]), (2133, 0))
        self.assertEqual(cheer["needs"], ["In 2nd place or better"])
        self.assertEqual(verdict("phase==2&straight_front_type==2&order<=2", ACCEL)["kind"], "never")


class GatedZoneTests(CalculatorTestCase):
    """Rule 1 for a fixed zone with a clause the map can't predict (the
    owner, 2026-11-03): the words read from the zone's start, the rank counts
    the zone's metres before the window as chances to fire early."""

    def test_a_zone_opening_at_the_spurt_keeps_its_full_rank(self):
        # No Stopping Me!: a runner close ahead is unpredictable, but the zone
        # opens at the late-race start, so if it fires it fires perfectly.
        nsm = verdict("infront_near_lane_time>=1&is_lastspurt==1&hp_per>=1", ACCEL)
        self.assertEqual(nsm["spurt"], {"from": 0, "to": 0, "odds": 1.0, "useful": 0.72, "accel": 0.72, "carry": 0.0})

    def test_a_zone_opening_before_the_window_loses_the_early_metres(self):
        # Red Shift from the final corner at 550 m: 114 of the 300 m up to the
        # window's end land well; firing in the first 186 m uses it up.
        red_shift = verdict("is_finalcorner==1&order<=5&order_rate<=50", ACCEL)
        self.assertEqual(red_shift["fires_at"], 550)
        self.assertEqual(red_shift["spurt"]["odds"], 0.0)
        self.assertAlmostEqual(red_shift["spurt"]["useful"], 0.72 * 114.06 / 300, places=2)
        # A settled clause (a pre-race fact) leaves rule 1 whole: the rank is the odds.
        self.assertEqual(verdict("is_finalcorner==1&popularity>=4", ACCEL)["spurt"]["useful"], 0.0)

    def test_a_timer_counts_as_settled_once_its_seconds_have_passed(self):
        # 10 s at 20.7 m/s is 207 m: settled for a zone from 300 m, not from 100 m.
        self.assertTrue(skill_verdicts.is_settled("accumulatetime", ">=", 10, 300, 1200, None))
        self.assertFalse(skill_verdicts.is_settled("accumulatetime", ">=", 10, 100, 1200, None))
        self.assertTrue(skill_verdicts.is_settled("temptation_count", "==", 0, 0, 1200, None))
        self.assertFalse(skill_verdicts.is_settled("order_rate", "<=", 40, 800, 1200, None))

    def test_tamamo_s_earlier_straight_uses_her_unique_up(self):
        # Kyoto 3200: the straights after half-way run 1,850 to 2,300 m and
        # 2,797 m on. A 3 s accel stretches to 9.6 s there, so the window is
        # 1,963 to 2,183 m: 220 of the 333 m up to its end land well, and
        # firing in the first 113 m of the backstretch uses her unique up.
        tamamo = verdict("distance_rate>=50&corner==0&order_rate<=30&order_rate>=20", ACCEL, KYOTO_3200)
        self.assertEqual(tamamo["fires_at"], 1850)
        # Her 0.2 m/s² runs those 9.6 s, so the speed it adds is 0.2 x 9.6 = 1.92.
        self.assertAlmostEqual(tamamo["spurt"]["useful"], 1.92 * 220 / 333.3, places=2)

    def test_speed_carried_into_the_late_race_counts_toward_the_rank(self):
        # Tamamo's unique adds 0.2 m/s² and 0.35 m/s for 3 s (the owner: carry-over
        # is prized). On Chukyo it opens 12 m before the late race: the accel
        # lands (0.72, its 3 s stretched to 3.6 s) and the speed carries (0.35),
        # so 1.07; a 6 s one with its
        # speed only in the late race scores its acceleration alone.
        both = [{"duration": 30000, "cooldown": 5_000_000, "abilities": [
            {"type": 31, "value": 2000, "target_type": 1}, {"type": 27, "value": 3500, "target_type": 1},
        ]}]
        tamamo = verdict("distance_rate>=50&corner==0&order_rate<=30&order_rate>=20", both)
        self.assertEqual((tamamo["fires_at"], tamamo["carry"], tamamo["spurt"]["useful"]), (788, 1.0, 1.07))
        self.assertEqual(verdict("is_lastspurt==1", both)["spurt"]["useful"], 0.72)


class StretchAndWordsTests(CalculatorTestCase):
    """An accel's part of the rank runs its stretched duration (team board,
    2026-11-20), and the lists show the skill's own words, base value (the team)."""

    def test_the_same_accel_adds_more_on_a_longer_course(self):
        gold = [slot(31, value=4000, duration=40000)]
        short = verdict("is_lastspurt==1", gold)["spurt"]["useful"]
        long = verdict("is_lastspurt==1", gold, KYOTO_3200)["spurt"]["useful"]
        # 0.4 m/s² for 4 s: 4.8 s on 1,200 m, 12.8 s on 3,200 m.
        self.assertAlmostEqual(short, 0.4 * 4.8, places=2)
        self.assertAlmostEqual(long, 0.4 * 12.8, places=2)

    def test_the_words_are_the_skills_own_base_value(self):
        unique = verdict("is_lastspurt==1", [slot(31, value=4000, duration=40000)])
        inherited = verdict("is_lastspurt==1", [slot(31, value=2000, duration=24000)], KYOTO_3200)
        self.assertEqual(unique["effect_words"], ["Acceleration +0.4"])
        self.assertEqual(inherited["effect_words"], ["Acceleration +0.2"])
        self.assertNotIn("effect_words", verdict("is_lastspurt==1", HEAL))


class PathTests(CalculatorTestCase):
    """Rule 7: one verdict per way of firing, when the ways need different things."""

    TAMAMO = ("distance_rate>=50&corner==0&order_rate>=70&order_rate<=75&is_overtake==1"
              "@distance_rate>=50&corner==0&order_rate<=30&order_rate>=20")

    def test_each_way_words_its_own_needs(self):
        tamamo = verdict(self.TAMAMO, ACCEL)
        self.assertEqual([path["needs"] for path in tamamo["paths"]], [
            ["Between 70% and 75% back in the field", "While trying to pass another runner"],
            ["Between 20% and 30% back in the field"],
        ])
        self.assertEqual([path["fires_at"] for path in tamamo["paths"]], [788, 788])
        # The summary: the stretch the paths cover, the best path's rank, no odds.
        self.assertEqual(tamamo["spread"], [788, 788])
        self.assertEqual(tamamo["spurt"], {"from": -12, "to": -12, "useful": 0.72, "accel": 0.72, "carry": 0.0})
        self.assertNotIn("fires_at", tamamo)

    def test_ways_needing_the_same_things_stay_one_verdict(self):
        # Lightning Surge: a Sprint way and a Mile way, both the same otherwise.
        surge = verdict(
            "distance_type==1&phase>=2&order_rate>=50&is_overtake==1"
            "@distance_type==2&phase>=2&order_rate>=50&is_overtake==1",
            ACCEL,
        )
        self.assertNotIn("paths", surge)
        self.assertEqual(surge["fires_at"], 800)
        self.assertNotIn("paths", verdict(MAESTRO, HEAL))

    def test_a_way_that_can_t_fire_here_is_left_out(self):
        # Moving Past, and Beyond's second way needs the final corner in the
        # mid race: on Chukyo the final corner is in the late race, so only
        # the first way is live and the verdict is one.
        moving = verdict(
            "phase>=2&corner!=0&is_finalcorner==0&order_rate>=50"
            "@phase==1&corner!=0&is_finalcorner==1&order_rate>=50&temptation_count==0",
            ACCEL,
        )
        self.assertNotIn("paths", moving)


class PlacingTests(CalculatorTestCase):
    """`placing`: where in the field a skill must be, for the accels column's
    style pills (course-map-feedback-plan.md, lane A). The owner's three
    examples (2026-11-06) are the first three tests."""

    def test_pump_some_iron_is_a_rate_band(self):
        iron = verdict("phase>=2&corner!=0&order_rate>=65&order_rate<=70", ACCEL)
        self.assertEqual(iron["placing"], [{"rate": [65, 70]}])

    def test_moving_past_and_beyond_reads_one_band_from_both_ways(self):
        # Both of its ways need the same 50-70%, so one band, not two.
        moving = verdict(
            "phase>=2&corner!=0&is_finalcorner==0&temptation_count==0&order_rate>=50&order_rate<=70"
            "@phase==1&corner!=0&is_finalcorner==1&temptation_count==0&order_rate>=50&order_rate<=70",
            ACCEL,
        )
        self.assertEqual(moving["placing"], [{"rate": [50, 70]}])

    def test_angling_and_scheming_is_a_place(self):
        # A place, left in places: the field size is the event's (9 in a CM),
        # so the client turns it into a percentage.
        angling = verdict("phase>=2&corner!=0&order==1", ACCEL)
        self.assertEqual(angling["placing"], [{"order": [1, 1]}])

    def test_a_place_and_a_rate_together(self):
        # Budding Blossom: 3rd or lower AND in the front 40%. The open end of
        # the place is null, since the server doesn't know the field size.
        blossom = verdict("phase>=2&is_finalcorner==1&corner==0&order>=3&order_rate<=40", ACCEL)
        self.assertEqual(blossom["placing"], [{"order": [3, None], "rate": [0, 40]}])

    def test_an_or_between_two_placings_keeps_both(self):
        tamamo = verdict(PathTests.TAMAMO, ACCEL)
        self.assertEqual(tamamo["placing"], [{"rate": [70, 75]}, {"rate": [20, 30]}])
        # ...and each path carries its own.
        self.assertEqual([path["placing"] for path in tamamo["paths"]], [[{"rate": [70, 75]}], [{"rate": [20, 30]}]])

    def test_no_place_clause_means_no_placing(self):
        self.assertNotIn("placing", verdict("phase>=2&corner!=0", ACCEL))
        # A way with no place clause frees the whole skill, as `needs` reads.
        self.assertIsNone(placing_for(parse_condition("phase==2&order==1@phase==3")))
        # Clauses that bound nothing: 1st or lower is every place; != is left free.
        self.assertIsNone(placing_for(parse_condition("phase>=2&order>=1")))
        self.assertIsNone(placing_for(parse_condition("phase>=2&order!=1")))

    def test_the_continue_family_is_a_rate_band(self):
        # Keep Pushing Ahead: stayed in the front 20%. Schwarzes Schwert: in
        # the front 80% and behind the front 40%, so 40-80%, and 3rd or lower.
        self.assertEqual(placing_for(parse_condition("distance_rate>=50&order_rate_in20_continue==1")),
                         [{"rate": [0, 20]}])
        self.assertEqual(
            placing_for(parse_condition(
                "temptation_count==0&order>=3&is_finalcorner==1&corner==0"
                "&order_rate_in80_continue==1&order_rate_out40_continue==1"
            )),
            [{"order": [3, None], "rate": [40, 80]}],
        )

    def test_a_way_that_can_t_fire_here_brings_no_band(self):
        # The second way needs the final corner in the early race, which
        # Chukyo's (from 550 m) never is: only the first way's 20-30% counts.
        self.assertEqual(
            placing_for(parse_condition("phase>=2&order_rate>=20&order_rate<=30@phase==0&is_finalcorner==1&order==1"),
                        CHUKYO),
            [{"rate": [20, 30]}],
        )


class ChainBoundTests(CalculatorTestCase):
    def test_a_chained_skill_with_no_place_fires_from_its_skills_phase(self):
        # Lightning Flare: two mid-race skills first, so from the mid-race start.
        flare = verdict("activate_count_middle>=2", SPEED)
        self.assertEqual((flare["kind"], flare["zones"]), ("place", [{"start": 200, "end": 1200, "kind": "fixed"}]))
        self.assertEqual(flare["fires_at"], 200)
        self.assertEqual(flare["chain"], {"counts": "middle", "at_least": 2})
        self.assertEqual(verdict("activate_count_later_half>=2", SPEED)["fires_at"], 600)
        # Counts without a phase stay unbound.
        self.assertEqual(verdict("activate_count_heal>=3", SPEED)["kind"], "anywhere")


class CornerPointTests(CalculatorTestCase):
    """Rule 8: all_corner_random's four points, one after another, the first a
    random corner then a random metre in it (uma-skill-tools' policy). Each
    case's numbers agree with a brute-force copy of that policy (300,000
    races) to within 0.1 point."""

    def test_a_once_a_race_skill_fires_at_one_random_corner_point(self):
        # Sprint Corners on Chukyo 1200: one corner stretch, 300 to 788 m, so
        # its first point starts anywhere in 300 to 778 m (a point is 10 m).
        # 38 of those 478 m are in the carry window (740 to 791 m): 8%. As the
        # first of four independent draws it was nil.
        corners = verdict("distance_type==1&all_corner_random==1", SPEED)
        self.assertEqual(corners["carry_window"], [740, 791])
        self.assertEqual(corners["carry"], 0.08)

    def test_a_short_cooldown_spends_the_points_inside_its_cooldown(self):
        # Corner Connoisseur on Chukyo: a 30 s cooldown stretched to 36 s,
        # about 745 m, longer than the corner: once it fires at its first point
        # it can't fire again here. So it lands well exactly as often as a
        # once-a-race skill: 42 of 478 m, 9% (it read 36% counting any point).
        gold = [slot(31, value=4000, duration=30000, cooldown=300000)]
        once = [slot(31, value=4000, duration=30000)]
        connoisseur = verdict("all_corner_random==1", gold)
        self.assertEqual(connoisseur["spurt"]["odds"], 0.09)
        self.assertEqual(connoisseur["spurt"]["odds"], verdict("all_corner_random==1", once)["spurt"]["odds"])

    def test_a_cooldown_longer_than_the_course_is_the_once_a_race_share(self):
        corners = ((458.0, 958.0), (1450.0, 1850.0), (2300.0, 2797.0))
        entry = {"zones": [{"start": start, "end": end, "kind": "random"} for start, end in corners]}
        facts = CourseFacts(KYOTO_3200)
        for low, high in ((500, 600), (1990, 2125), (2700, 2797)):
            self.assertAlmostEqual(
                skill_verdicts.share_between(entry, "all_corner_random", facts, low, high, gap=10_000),
                skill_verdicts.share_between(entry, "all_corner_random", facts, low, high),
                places=4,
            )

    def test_the_teams_cm_26_carry_over(self):
        # Board, 2026-12-02: on Funabashi dirt 1,600 m both fire at a random
        # corner, and Crescent Gale (once a race, 3 s) should carry more often
        # than Professor of Curvature (2.4 s). The first point is corners 1-2
        # or corners 3-4, each half the time, then a metre along it: Gale's
        # window (971 to 1,052 m) is 81 of the second stretch's 312 m, so
        # 0.5 x 81/312 = 13%; Professor's (989 to 1,051 m) 62 m, 10%. Its 30 s
        # cooldown is 973 m here, so a firing in corner 1 or 2 locks it out of
        # its window. It read 34% (any of four points), then 3% and Gale 4%
        # (the first of four independent points).
        professor_effects = [slot(27, value=3500, duration=24000, cooldown=300000)]
        professor = verdict("all_corner_random==1", professor_effects, FUNABASHI_1600)
        gale = verdict("running_style==1&all_corner_random==1", [slot(27, value=3500, duration=30000)], FUNABASHI_1600)
        self.assertEqual((gale["carry"], professor["carry"]), (0.13, 0.1))
        self.assertEqual(professor["repeats"], 2)
        # It can fire twice but does in about 3% of races: 1.03 firings on
        # average, so rule 9 counts 0.35 x 1.03, less the 20% landing in the
        # spurt's ramp; Gale's carry still ranks it higher.
        self.assertEqual(professor["speed_rank"]["speed"], 0.288)
        self.assertGreater(gale["speed_rank"]["useful"], professor["speed_rank"]["useful"])


class FirstPointWinsTests(CalculatorTestCase):
    def test_a_once_a_race_skill_fires_on_its_first_point(self):
        self.assertEqual(zones_for(MAESTRO, CHUKYO)["zones"], [{"start": 300, "end": 788, "kind": "random"}])
        self.assertEqual(zones_for(MAESTRO, CHUKYO, once_per_race=True)["zones"],
                         [{"start": 300, "end": 550, "kind": "random"}])

    def test_on_two_laps_it_fires_on_the_last_lap_s_corner_1(self):
        # Each corner_random is the last lap's corner (a teammate, 2026-11-03):
        # 1 at 1,450, 2 at 1,650, 3 at 2,300, 4 at 2,550 m. Corner 1 comes first.
        zones = zones_for(MAESTRO, KYOTO_3200, once_per_race=True)["zones"]
        self.assertEqual([(z["start"], z["end"]) for z in zones], [(1450, 1650)])

    def test_another_clause_keeps_every_alternative(self):
        zones = zones_for("corner_random==3&order==1@corner_random==4", CHUKYO, once_per_race=True)["zones"]
        self.assertEqual([(z["start"], z["end"]) for z in zones], [(300, 788)])


class HealTests(CalculatorTestCase):
    def test_the_share_landing_before_the_late_race(self):
        self.assertEqual(verdict(MAESTRO, HEAL)["before_spurt"], 1.0)
        self.assertEqual(verdict("running_style==2&phase_random==1", HEAL)["before_spurt"], 1.0)
        # A random point from 600 m to the finish: 200 of 600 m before 800 m.
        self.assertEqual(verdict("distance_rate_after_random==50", HEAL)["before_spurt"], 0.33)
        self.assertEqual(verdict("is_lastspurt==1", HEAL)["before_spurt"], 0.0)

    def test_straight_random_weighs_each_straight_the_same(self):
        # 0 to 300 m all before; 788 to 1200 m, 12 of 412 m before: (1 + 0.03) / 2.
        self.assertEqual(verdict("straight_random==1", HEAL)["before_spurt"], 0.51)

    def test_a_slope_first_then_a_point_on_it(self):
        # Chukyo's one downhill, 100 to 875 m: 700 of 775 m before 800 m.
        self.assertEqual(verdict("down_slope_random==1", HEAL)["before_spurt"], 0.9)

    def test_no_share_where_the_trigger_can_miss(self):
        # A random point that must also be on a straight can land where it can't fire.
        self.assertNotIn("before_spurt", verdict("phase_random==1&corner==0", HEAL))


class CarryOverTests(CalculatorTestCase):
    def test_a_target_speed_skill_must_fire_in_time_to_reach_its_speed(self):
        # 2.4 s stretched x1.2 at 20.67 m/s: from 59.5 m before 800 m. It needs
        # 0.2 / 0.465 m/s² = 0.43 s (8.9 m) to reach its new target speed, so
        # firing in the last 9 m before the late race does nothing.
        start, end = carry_window(SPEED, 1200)
        self.assertEqual((round(start), round(end)), (740, 791))
        carried = verdict("remain_distance<=455&remain_distance>=445", SPEED)
        self.assertEqual((carried["carry"], carried["carry_window"]), (1.0, [740, 791]))
        # What it carries, for the accels column's words: 0.2 m/s for 2.4 s
        # stretched to Chukyo's 1200 m.
        self.assertEqual((carried["carry_speed"], carried["carry_seconds"]), (0.2, 2.9))

    def test_a_trigger_in_the_late_race_has_nothing_to_carry(self):
        # Lights of Vaudeville fires with 300 m to go, 100 m into Chukyo's late
        # race: no band to draw and no share to word (a final-straight unique
        # drew a "Carry-over window" it can never fire in).
        late = verdict("remain_distance<=300", SPEED)
        self.assertEqual(late["fires_at"], 900)
        for field in ("carry", "carry_window", "carry_speed", "carry_seconds"):
            self.assertNotIn(field, late)
        # A random point wholly in the late race, the same.
        self.assertNotIn("carry_window", verdict("phase_random==2", SPEED))
        # One wholly before the band keeps it, for "Ends before the late race".
        self.assertEqual(verdict("phase==0", SPEED).get("carry_window"), [740, 791])
        # One that straddles the start keeps its share, even a small one.
        self.assertIn("carry", verdict("distance_rate_after_random==50", SPEED))

    def test_one_that_also_adds_current_speed_helps_up_to_the_late_race(self):
        mixed = [{"duration": 24000, "cooldown": 5_000_000, "abilities": [
            {"type": 27, "value": 2000, "target_type": 1}, {"type": 22, "value": 1000, "target_type": 1},
        ]}]
        start, end = carry_window(mixed, 1200)
        self.assertEqual((round(start), end), (740, 800))


class LateRaceRoundingTests(CalculatorTestCase):
    """The late race starts at two thirds of the distance, and zones are served
    to 0.1 m. On 2,000 m that start (1,333.33) rounds down to before itself, on
    1,600 m (1,066.67) up, and on 1,200 m it is whole. A skill opening with the
    late race must read the same on all three."""

    COURSES = [
        RaceCourse(region="jp", game_id=1, racecourse="Test", track_id=1, surface="turf", distance=distance,
                   direction="left", corners=[], straights=[{"start": 0, "length": distance, "front": 1}], slopes=[])
        for distance in (1200, 1400, 1600, 2000, 2600, 3200)
    ]

    def check(self, condition, effects, expect):
        """`expect(verdict)` on every course, a failure naming its distance."""
        for course in self.COURSES:
            with self.subTest(distance=course.distance):
                expect(verdict(condition, effects, course))

    def test_a_late_race_speed_skill_gets_no_carry_and_the_whole_cut(self):
        def expect(found):
            self.assertEqual(found["spurt"], {"from": 0, "to": 0})
            self.assertNotIn("carry_window", found)
            self.assertEqual(found["speed_rank"], {"useful": 0.0, "speed": 0.0, "carry": 0.0, "accelerating": 1.0})

        self.check("phase>=2", SPEED, expect)

    def test_a_random_late_race_trigger_carries_nothing_either(self):
        self.check("phase_random==2", SPEED,
                   lambda found: self.assertFalse({"carry", "carry_window"} & found.keys()))

    def test_a_heal_as_the_late_race_starts_is_not_in_time(self):
        self.check("phase>=2", HEAL, lambda found: self.assertEqual(found["before_spurt"], 0))

    def test_a_trigger_truly_before_the_late_race_is_left_alone(self):
        self.check("distance_rate>=66", SPEED, lambda found: self.assertIn("carry_window", found))


class RepeatsTests(CalculatorTestCase):
    def test_the_corner_family_spaced_a_stretched_cooldown_apart(self):
        corner_speed = [slot(27, duration=24000, cooldown=300000)]
        parsed, facts = parse_condition("all_corner_random==1"), CourseFacts(KYOTO_3200)
        # 30 s stretched x3.2 at 18.68 m/s is about 1,793 m: 458 and 2,300 m.
        self.assertEqual(repeats_for(parsed, corner_speed, facts), 2)
        self.assertEqual(verdict("all_corner_random==1", corner_speed, KYOTO_3200)["repeats"], 2)
        # A once-a-race skill never repeats.
        self.assertIsNone(repeats_for(parsed, SPEED, facts))

    def test_straights_wait_on_how_many_points_there_are(self):
        # A teammate: they can fire again over several laps, but nothing is known
        # beyond the description, so no count.
        straight_speed = [slot(27, duration=24000, cooldown=300000)]
        self.assertIsNone(repeats_for(parse_condition("straight_random==1"), straight_speed, CourseFacts(KYOTO_3200)))


class SpeedRankTests(CalculatorTestCase):
    """Rule 9, the owner's rule of 2026-11-06 (course-map-feedback-plan.md,
    lane B): a target-speed skill is worth less the more often it fires while
    the runner is still speeding up, unless it carries into the late race.
    SPEED adds 0.2 m/s; Chukyo's late race starts at 800 m."""

    CURRENT = [slot(22, duration=24000)]

    def test_target_or_current_speed(self):
        self.assertEqual(speed_kind(SPEED), "target")
        self.assertEqual(speed_kind(self.CURRENT), "current")
        # Both: it speeds the runner up even mid-acceleration.
        self.assertEqual(speed_kind([slot(27), slot(22)]), "current")
        self.assertIsNone(speed_kind(ACCEL))
        self.assertEqual(verdict("is_lastspurt==1", self.CURRENT)["speed_kind"], "current")

    def test_the_two_ramps(self):
        # From mid-race speed (20.67 m/s, any style) to spurt speed (25.12),
        # 0.465 m/s² plus one gold accel's 0.4 for 3.6 s: about 151 m.
        self.assertEqual(round(spurt_ramp(1200)), 151)
        with mock.patch.object(skill_verdicts, "SPURT_ACCEL", (0, 3.0)):
            self.assertEqual(round(spurt_ramp(1200)), 220)
        # From the gate at 3 m/s to the early race's pace: a front runner's
        # 20.8 m/s takes about 126 m, an end closer's slower 19.4 about 68.
        self.assertEqual((round(start_ramp(1200, ["front"])), round(start_ramp(1200, ["end"]))), (126, 68))

    def test_the_start_counts_only_for_a_front_runner(self):
        # Any other style's early speed skill keeps it out of Pace Down (the
        # owner on Uma Stan), so the start costs it nothing.
        self.assertEqual(len(accelerating_windows(1200, ["front"])), 2)
        self.assertEqual(len(accelerating_windows(1200, ["end"])), 1)
        self.assertEqual(len(accelerating_windows(1200)), 1)
        self.assertEqual(verdict("running_style==1&phase==0", SPEED)["speed_rank"],
                         {"useful": 0.0, "speed": 0.0, "carry": 0.0, "accelerating": 1.0})
        self.assertEqual(verdict("running_style==4&phase==0", SPEED)["speed_rank"]["useful"], 0.2)

    def test_the_plan_s_table(self):
        # Mid race, 200 to 800 m: never while speeding up. 51 of its 600 m
        # also carry into the late race (the 740 to 791 m window).
        self.assertEqual(verdict("phase_random==1", SPEED)["speed_rank"],
                         {"useful": 0.217, "speed": 0.2, "carry": 0.017})
        # The final straight, 788 to 1,200 m: 151 of its 412 m are the ramp.
        final = verdict("last_straight_random==1", SPEED)["speed_rank"]
        self.assertEqual((final["accelerating"], final["speed"]), (0.37, 0.127))
        # Right at the late-race start: always while speeding up, so nothing...
        self.assertEqual(verdict("is_lastspurt==1", SPEED)["speed_rank"]["useful"], 0.0)
        # ...unless it raises current speed.
        self.assertEqual(verdict("is_lastspurt==1", self.CURRENT)["speed_rank"],
                         {"useful": 0.2, "speed": 0.2, "carry": 0.0})
        # In the carry window: its speed, plus the carry part, uncut.
        self.assertEqual(verdict("remain_distance<=455&remain_distance>=445", SPEED)["speed_rank"],
                         {"useful": 0.4, "speed": 0.2, "carry": 0.2})

    def test_how_often_it_fires_multiplies_the_speed(self):
        # Kyoto 3200: three corner stretches and a 1,793 m cooldown. It can fire
        # twice (`repeats`), and does on average 1.22 times (rule 8's walk; a
        # brute-force run of 300,000 races gave 1.221), so 0.2 x 1.22.
        corner_speed = [slot(27, duration=24000, cooldown=300000)]
        corners = verdict("all_corner_random==1", corner_speed, KYOTO_3200)
        self.assertEqual(corners["repeats"], 2)
        self.assertEqual(corners["speed_rank"]["speed"], 0.244)

    def test_a_skill_with_no_place_ranks_at_full_strength(self):
        # Uma Stan: near 3 runners after 5 s. The map can't place it.
        stan = verdict("near_count>=3&accumulatetime>=5", [slot(27, value=1500)])
        self.assertEqual(stan["kind"], "anywhere")
        self.assertNotIn("spurt", stan)
        self.assertEqual(stan["speed_rank"], {"useful": 0.15, "speed": 0.15, "carry": 0.0})

    def test_ways_of_firing_rank_by_the_best(self):
        tamamo = verdict(PathTests.TAMAMO, SPEED)
        self.assertIn("paths", tamamo)
        best = max((path["speed_rank"] for path in tamamo["paths"]), key=lambda rank: rank["useful"])
        self.assertEqual(tamamo["speed_rank"], best)

    def test_an_accel_gets_no_speed_rank(self):
        self.assertNotIn("speed_rank", verdict("is_lastspurt==1", ACCEL))


def way(condition, precondition="", cooldown=5_000_000):
    """One effect slot with its own condition and precondition (a target speed boost)."""
    return {**slot(27, cooldown=cooldown), "condition": condition, "precondition": precondition}


def served(slots, course=CHUKYO):
    """A skill with these slots on a course, read as the endpoint reads it."""
    condition, effects, can_fire = skill_zones.live_slots(slots[0]["condition"], slots, course)
    assert can_fire
    return verdict(condition, effects, course)


# My True Strength, Beast Mode and Ravenous Beast, as the game has them.
TRUE_STRENGTH = way("distance_type==4&running_style==2&phase==2", "distance_diff_top<=10&distance_rate>=60&phase==1")
DREAM_RUN = "is_finalcorner==1&corner==0"
HIGH_GEAR = way("slope==0@slope==1", "phase>=1&slope==2&order_rate>=50&order_rate<=80")


class InstantTests(CalculatorTestCase):
    """Rule 10: it fires at `fires_at` or not at all."""

    def flagged(self, slots, course=CHUKYO):
        """The firing metre of a flagged skill, None for one without the flag."""
        entry = served(slots, course)
        if "instant" not in entry:
            return None
        self.assertIs(entry["instant"], True)  # absent, never false
        return entry["fires_at"]

    def test_my_true_strength_fires_as_the_late_race_starts_or_never(self):
        self.assertEqual(self.flagged([TRUE_STRENGTH], KYOTO_3200), 2133)
        # The flag is all it adds: the zone still runs on to 5/6 of the race.
        self.assertEqual(served([TRUE_STRENGTH], KYOTO_3200)["zones"],
                         [{"start": 2133.3, "end": 2666.7, "kind": "fixed"}])

    def test_rounding_doesn_t_decide_it_at_any_distance(self):
        # The late race starts on a third of a metre on most of these.
        for course in LateRaceRoundingTests.COURSES:
            with self.subTest(distance=course.distance):
                self.assertEqual(self.flagged([way("phase==2", "phase==1&order==1")], course),
                                 round(course.distance * 2 / 3))
                # A limit is rounded up to the next tenth, and is still the same spot.
                self.assertIsNotNone(self.flagged([way("rotation==2", "phase>=2"), way("phase==2")], course))
                self.assertIsNone(self.flagged([way("phase==2", "distance_rate<=67&order==1")], course))

    def test_only_a_once_a_race_skill(self):
        recovery = "phase==1&corner==0"  # Straightaway Recovery
        self.assertEqual(self.flagged([way(recovery)]), 200)
        self.assertIsNone(self.flagged([way(recovery, cooldown=300_000)]))
        # Either slot can fire it again.
        self.assertIsNone(self.flagged([way(recovery), way(recovery, cooldown=300_000)]))

    def test_a_point_counts_and_a_random_stretch_doesn_t(self):
        self.assertEqual(self.flagged([way("is_last_straight_onetime==1")]), 788)
        self.assertIsNone(self.flagged([way("phase_random==2")]))
        self.assertIsNone(self.flagged([way("corner_random==4")]))

    def test_nothing_in_the_condition_is_left_to_chance(self):
        self.assertEqual(self.flagged([way("running_style==1&phase==0")]), 0)  # Early Lead
        for clause in ("order==1", "hp_per>=50", "a_new_variable==1", "lastspurt==2"):
            with self.subTest(clause=clause):
                self.assertIsNone(self.flagged([way(f"phase==2&{clause}")]))
        # A fact of the race (its weather, how popular she is) has one answer throughout.
        self.assertEqual(self.flagged([way("phase==2&weather==1&popularity>=4")]), 800)
        # Moxie: ten seconds have passed by the uphill at 875 m. After-School
        # Stroll: not by the downhill at 100 m.
        self.assertEqual(self.flagged([way("running_style==1&slope==1&accumulatetime>=10")]), 875)
        self.assertIsNone(self.flagged([way("running_style==4&slope==2&accumulatetime>=10")]))

    def test_an_unpredictable_precondition_must_end_by_then(self):
        # Blue Rose Closer and Louder! Tracen Cheer!: still open past the final corner.
        for precondition in ("phase>=2&order<=4&change_order_onetime<0",
                             "distance_rate>=50&order_rate_out70_continue==1&temptation_count==0"):
            with self.subTest(precondition=precondition):
                self.assertIsNone(self.flagged([way(DREAM_RUN, precondition)]))
        self.assertEqual(self.flagged([way(DREAM_RUN, "corner==3&order<=4")]), 788)
        # No place at all, or one way of meeting it (the last here) that ends too late.
        self.assertIsNone(self.flagged([way("phase==2", "order<=4")]))
        self.assertEqual(self.flagged([way("phase==2", "phase==1&order<=4@corner==4&order<=4")]), 800)
        self.assertIsNone(self.flagged([way("phase==2", "phase==1&order<=4@slope==1&order<=4")]))
        # A random point, once its whole stretch is behind and before that.
        self.assertEqual(self.flagged([way("phase==2", "phase_random==1")]), 800)
        self.assertIsNone(self.flagged([way("distance_rate>=50", "phase_random==1")]))

    def test_a_certain_precondition_must_be_met_by_then(self):
        self.assertEqual(self.flagged([way("rotation==2", "phase>=2")]), 800)
        # One way of meeting it, for a favourite, is early; the other comes later.
        self.assertIsNone(self.flagged([way("phase>=1", "popularity==1&phase==0@phase>=2")]))
        # Ten seconds are up by the late race, not by the start.
        self.assertEqual(self.flagged([way("phase==2", "accumulatetime>=10")]), 800)
        self.assertIsNone(self.flagged([way("phase==0", "accumulatetime>=10")]))
        # On the flat after ten seconds: Chukyo's is its first 100 m, too early, then from 975 m.
        self.assertIsNone(self.flagged([way("distance_rate>=50", "slope==0&accumulatetime>=10")]))

    def test_a_precondition_we_can_t_read_means_no_flag(self):
        for precondition in ("not a condition", "a_new_variable==1", "is_finalcorner==1"):
            with self.subTest(precondition=precondition):
                self.assertIsNone(self.flagged([way("phase==2", precondition)], NIIGATA))
        # Nor do we know it for a skill stored without its slots.
        self.assertNotIn("instant", verdict("phase==2", None))

    def test_an_unconfirmed_clause_means_no_flag(self):
        with mock.patch.object(skill_zones, "UNCONFIRMED", frozenset({"mystery_place"})):
            self.assertTrue(served([way("phase==2&mystery_place==2")])["unreadable"])
            self.assertIsNone(self.flagged([way("phase==2&mystery_place==2")]))
            self.assertIsNone(self.flagged([way("phase==2", "mystery_place==2")]))

    def test_every_way_of_firing_agrees_on_the_metre(self):
        # Into High Gear!: after Chukyo's downhill comes an uphill (875 m), then
        # the flat (975 m). On Niigata's straight only the flat is left, at 300 m.
        self.assertIsNone(self.flagged([HIGH_GEAR]))
        self.assertEqual(self.flagged([HIGH_GEAR], NIIGATA), 300)
        # The same across slots, a way that can't fire here aside.
        self.assertIsNone(self.flagged([way("phase==1"), way("phase==2")]))
        self.assertEqual(self.flagged([way("phase==1&distance_type==4"), way("phase==2")]), 800)
        # Slot 2 fires there too, but could still be set off later.
        self.assertIsNone(self.flagged([way("phase==2"), way("phase==2", "phase>=1&order==1")]))

    def test_every_style_agrees_on_the_metre(self):
        self.assertIsNone(self.flagged([way("running_style==1&phase==0@running_style==4&phase==2")]))
        self.assertEqual(self.flagged([way("running_style==1&phase==2@running_style==4&phase>=2")]), 800)

    def test_ways_with_verdicts_of_their_own_get_no_flag(self):
        entry = served([way("phase==2&popularity==1@phase==2&popularity>=4")])
        self.assertEqual([path["fires_at"] for path in entry["paths"]], [800, 800])
        self.assertFalse([part for part in [entry, *entry["paths"]] if "instant" in part])

    def test_a_place_this_course_doesn_t_have_means_no_flag(self):
        self.assertEqual(self.flagged([way(DREAM_RUN)]), 788)
        # Without corners the final corner can't be read, and "not on a corner"
        # alone puts it at the gate.
        self.assertEqual(served([way(DREAM_RUN)], NIIGATA)["fires_at"], 0)
        self.assertIsNone(self.flagged([way(DREAM_RUN)], NIIGATA))

    def test_the_last_spurt_is_not_taken_for_the_late_race_start(self):
        # Encroaching Shadow, and the same with the late race in its place.
        self.assertIsNone(self.flagged([way("running_style==4&is_lastspurt==1&corner==0")]))
        self.assertEqual(self.flagged([way("running_style==4&phase>=2&corner==0")]), 800)
        self.assertIsNone(self.flagged([way("rotation==2", "is_lastspurt==1")]))


class WordsTests(CalculatorTestCase):
    def test_alternatives_read_as_or(self):
        needs = needs_for(parse_condition(
            "running_style==1&phase<=1&change_order_onetime>0&accumulatetime>=5"
            "@running_style==1&phase<=1&blocked_side_continuetime>=2&accumulatetime>=5"
        ), TextContext())
        self.assertEqual(needs, [
            "After 5 s of racing", "Just after being passed, or blocked at the side for 2 s or more",
        ])

    def test_a_joined_alternative_keeps_one_capital(self):
        # Red Ace: in the lead with a runner close behind, or 2nd and pressured from behind.
        needs = needs_for(parse_condition(
            "distance_rate>=50&order==1&bashin_diff_behind<=1@distance_rate>=50&order==2&overtake_target_time>=1"
        ), TextContext())
        self.assertEqual(needs, [
            "In the lead and the runner behind within 1 length, "
            "or in 2nd place and pressured from behind for 1 s or more",
        ])

    def test_a_clause_without_verified_words_is_a_plain_note(self):
        self.assertEqual(needs_for(parse_condition("phase==2&behind_near_lane_time_set1>=1"), TextContext()),
                         ["Plus a condition we can't read yet"])

    def test_an_alternative_needing_nothing_needs_nothing(self):
        self.assertEqual(needs_for(parse_condition("phase==2&order==1@phase==3"), TextContext()), [])

    def test_chains(self):
        self.assertEqual(chain_for(parse_condition("activate_count_heal>=3&distance_rate>=50")),
                         {"counts": "heal", "at_least": 3})
        self.assertEqual(chain_for(parse_condition("activate_count_middle>2")), {"counts": "middle", "at_least": 3})
        # Not verified (skill_text.SKILL_COUNTS): no chain.
        self.assertIsNone(chain_for(parse_condition("is_activate_any_skill==1")))


class EndpointTests(CalculatorTestCase):
    def test_the_map_carries_the_verdicts(self):
        course = RaceCourse.objects.create(**{
            f.attname: getattr(CHUKYO, f.attname) for f in RaceCourse._meta.concrete_fields if f.attname != "id"
        })
        values = {"description": "Does a thing.", "rarity": 1, "tier": 1, "icon_id": 10011, "availability": "global"}
        push = Skill.objects.create(game_id=200551, name="Final Push", group_id=20055,
                                    condition="running_style==1&is_finalcorner_random==1&order==1",
                                    effects=ACCEL, **values)
        body = APIClient().get(f"/race-courses/{course.id}/skill-zones").json()[str(push.id)]
        self.assertEqual((body["effects"], body["spread"], body["needs"]), (["accel"], [550, 788], ["In the lead"]))
