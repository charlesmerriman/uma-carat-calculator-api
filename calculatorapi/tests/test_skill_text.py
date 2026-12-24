"""
The readable conditions and effects (skill_text.py): each phrase family, the
raw fallback for what isn't verified, and two guards over every committed skill.
"""

import json
from types import SimpleNamespace

from django.test import override_settings
from django.urls import reverse

from calculatorapi import skill_scaling, skill_text
from calculatorapi.models import CustomUser, Skill, Uma, UmaSkill
from calculatorapi.skill_conditions import racecourse_names
from calculatorapi.skill_text import TextContext, describe, describe_condition
from calculatorapi.tests.base import PLAIN_TEST_STORAGES, CalculatorTestCase
from calculatorapi.tests.test_skills import SNAPSHOT_DIR

CONTEXT = TextContext(racecourses={10006: "Tokyo"}, skill_names={202051: "Professor of Curvature"},
                      characters={1002: "Silence Suzuka"})


def when(condition):
    return describe_condition(condition, CONTEXT)


def texts(phrases):
    return [item["text"] for item in phrases]


def skill(effects=None, condition="", precondition="", activate_lot=None):
    return SimpleNamespace(effects=effects or [], condition=condition, precondition=precondition,
                           activate_lot=activate_lot)


def slot(abilities, condition="always==1", duration=50000, cooldown=5000000):
    return {"precondition": "", "condition": condition, "duration": duration,
            "cooldown": cooldown, "abilities": abilities}


def ability(kind, value, target_type=1, target_value=0, value_usage=1):
    return {"type": kind, "value": value, "value_usage": value_usage, "value_level_usage": 1,
            "additional_activate_type": 0, "target_type": target_type,
            "target_value": target_value}


class ConditionTextTests(CalculatorTestCase):
    def test_shared_clauses_are_pulled_out_of_the_alternatives(self):
        # Xceleration's condition, verbatim.
        described = when(
            "order>=3&order_rate<=50&remain_distance<=200&bashin_diff_infront<=1"
            "@order>=3&order_rate<=50&remain_distance<=200&bashin_diff_behind<=1"
        )
        self.assertEqual(texts(described["all"]), [
            "In 3rd place or lower", "In the front 50% of the field", "200 m or less to go",
        ])
        self.assertEqual([texts(alt) for alt in described["any"]], [
            ["Within 1 length of the runner ahead"], ["The runner behind within 1 length"],
        ])

    def test_an_alternative_that_only_narrows_collapses(self):
        # (A and B) or A is A.
        self.assertEqual(when("phase==1&order==1@phase==1"), {"all": when("phase==1")["all"],
                                                              "any": []})

    def test_the_final_corner_and_straight_read_as_places(self):
        self.assertEqual(texts(when("is_finalcorner==1&corner==0")["all"]), ["On the final straight"])
        self.assertEqual(texts(when("is_finalcorner==1&corner!=0")["all"]), ["On the final corner"])
        self.assertEqual(texts(when("is_finalcorner==1")["all"]), ["On the final corner or later"])

    def test_phases(self):
        cases = {
            "phase==0": "Early-race", "phase==1": "Mid-race", "phase>=2": "Late-race or later",
            "phase==3": "In the last spurt phase", "phase<=1": "Early-race or mid-race",
            "phase_random==1": "At a random moment mid-race",
            "phase_laterhalf_random==1": "At a random moment in the second half of mid-race",
            "distance_rate_after_random==50": "At a random moment in the second half of the race",
        }
        for condition, expected in cases.items():
            self.assertEqual(texts(when(condition)["all"]), [expected], condition)

    def test_positions_and_distances(self):
        cases = {
            "order==1": "In the lead", "order>=1": None, "order<=5": "In 5th place or better",
            "order>=2&order<=4": "Between 2nd and 4th place",
            "order_rate>50": "Behind the front 50% of the field",
            "order_rate>=40&order_rate<=70": "Between 40% and 70% back in the field",
            "remain_distance<=201&remain_distance>=199": "At about 200 m to go",
            "remain_distance>=600": "600 m or more to go",
            "distance_rate>=50": "In the second half of the race",
            "distance_rate>=50&distance_rate<=60": "Between 50% and 60% of the race",
            "course_distance==2400": "On a 2,400 m course",
        }
        for condition, expected in cases.items():
            self.assertEqual(texts(when(condition)["all"]), [expected] if expected else [], condition)

    def test_the_race_itself(self):
        cases = {
            "distance_type==3": "In Medium races", "distance_type!=3": "Not in Medium races",
            "running_style==1": "As a Front Runner", "ground_type==2": "On dirt",
            "ground_condition==4": "On a heavy track", "season==5": "In spring",
            "weather==3": "In rainy weather", "rotation==1": "On a right-handed track",
            "slope==2": "On a downhill", "track_id==10006": "At Tokyo Racecourse",
            "time==4": "At night", "is_exist_chara_id==1002": "When Silence Suzuka is in the race",
            "is_used_skill_id==202051": "After using Professor of Curvature",
            "running_style_count_nige_otherself>=1": "With another Front Runner in the race",
        }
        for condition, expected in cases.items():
            self.assertEqual(texts(when(condition)["all"]), [expected], condition)

    def test_what_is_not_verified_stays_the_games_code(self):
        # straight_front_type's value 1 is used by no Global skill, so it has no words.
        described = when("straight_front_type==1&order==2")
        self.assertEqual(described["all"], [
            {"text": "straight_front_type==1", "raw": True}, {"text": "In 2nd place", "raw": False},
        ])
        # A racecourse global has no skill for, so no name: raw too.
        self.assertTrue(when("track_id==10999")["all"][0]["raw"])
        # Not the game's grammar at all: the whole string, raw.
        self.assertEqual(when("phase==1&order>>2"), {
            "all": [{"text": "phase==1&order>>2", "raw": True}], "any": [],
        })

    def test_the_skill_pass_phrases(self):
        # notes/course-map-skill-pass.md, B5: each from Global's own description.
        cases = {
            "is_overtake==1": "While trying to pass another runner",
            "straight_front_type==2": "On the backstretch",
            "lastspurt==2": "While still going strong",
            "distance_diff_top<=10": "Within 4 lengths of the lead",
            "distance_diff_top<=5": "Within 2 lengths of the lead",
            "distance_diff_top>=7": "2.8 lengths or more behind the lead",
            "distance_diff_rate<=10": "Close to the lead",
            "distance_diff_rate<=50": "Toward the front of the field",
            "distance_diff_rate>=75": "Around the very back",
            "change_order_up_end_after>=3": "After passing another runner 3 times late-race",
            "change_order_up_end_after>=1": "After passing another runner once late-race",
            "change_order_up_finalcorner_after>=2": "After passing another runner 2 times on the final corner or later",
            "corner==3": "On corner 3",
            "corner_random==3": "At a random moment on corner 3",
            "is_behind_in==1": "On the outside",
            "grade==100": "In a G1 or similarly major race",
            "motivation==5": "In great mood",
            "motivation>=4": "In good or great mood",
            "order_rate_in20_continue==1": "Having stayed in the front 20% so far",
            "order_rate_out40_continue==1": "Having stayed behind the front 40% so far",
            "visiblehorse>=4": "With 4 or more runners in view",
            "is_activate_any_skill==1": "Just as another skill activates",
            "random_lot==30": "30% chance, rolled before the race",
            "running_style_count_same<=1": "With no other runner on the same strategy",
            "running_style_count_same_rate>=40": "With many runners on the same strategy",
            "same_skill_horse_count==1": "As the only runner with this skill",
            "same_skill_horse_count>=5": "With 5 or more runners carrying this skill",
            "is_dirtgrade==1": "In a collaborative graded race",
            "running_style_equal_popularity_one==1": "When the favorite runs the same strategy",
            "temptation_opponent_count_behind>=1": "With a rushed runner behind",
            "running_style_temptation_opponent_count_nige>=1": "With a rushed Front Runner in the race",
            "activate_count_end_after>=3": "After using 3 or more skills late-race",
            "activate_count_later_half>=2": "After using 2 or more skills in the second half",
            "remain_distance_viewer_id>=800&remain_distance_viewer_id<=850":
                "When that runner has between 800 and 850 m to go",
            "is_other_character_activate_advantage_skill==9": "When a runner uses a recovery skill",
        }
        for condition, expected in cases.items():
            with self.subTest(condition=condition):
                self.assertEqual(texts(when(condition)["all"]), [expected])

    def test_the_wording_pass_phrases(self):
        # 2026-11-18: each from the game's own text of the skills named in
        # skill_text.py (Global's description, else the JP client's).
        context = TextContext(racecourses={**skill_text.OVERSEAS_RACECOURSES, 10006: "Tokyo"},
                              skill_names={203061: "No Second Thoughts", 203071: "No Third Chances",
                                           201631: "Sympathy"})
        cases = {
            "phase_corner_random==1": "At a random moment on a corner mid-race",
            "phase_straight_random==2": "At a random moment on a straight late-race",
            "phase_firsthalf==1": "In the first half of mid-race",
            "phase_firsthalf==3": "In the first half of the last spurt phase",
            "phase_laterhalf==0": "In the second half of early-race",
            "phase_firstquarter==2": "In the first quarter of late-race",
            "phase_firsthalf_random==3": "At a random moment in the first half of the last spurt phase",
            "phase_first_half_straight_random==2": "At a random moment on a straight in the first half of late-race",
            "phase_latter_half_straight_random==1": "At a random moment on a straight in the second half of mid-race",
            "run_at_full_speed_random==1": "At a random moment while spurting at full strength",
            "up_slope_random_later_half==1": "At a random moment on an uphill in the second half of the race",
            "furlong==1": "In the race's 2nd furlong (200 m)",
            "order_rate_out50_continue==1": "Having stayed behind the front 50% so far",
            "order_rate_in40_continue==1": "Having stayed in the front 40% so far",
            "change_order_up_middle>=3": "After passing another runner 3 times mid-race",
            "distance_diff_rate>=50": "Toward the back of the field",
            "distance_diff_top_float<=25": "Within 1 length of the lead",
            "course_distance!=2200": "Not on a 2,200 m course",
            "corner!=3": "Not on corner 3",
            "motivation<=4": "Not in great mood",
            "base_power>=1000&base_power<1200": "Power 1,000 to 1,199",
            "is_goodstart==1": "After a good start",
            "is_abroad==1": "At an overseas racecourse",
            "corner_count==0": "On a course with no corners",
            "near_infront_count==0": "With no runner close ahead",
            "is_activate_heal_skill==1": "After recovering endurance with a skill",
            "is_dirtgrade!=1": "Not in a collaborative graded race",
            "activate_count_middle==7": "After using exactly 7 skills mid-race",
            "activate_count_all<=6": "Having used 6 or fewer skills",
            "activate_count_all_team>=6": "After your team uses 6 or more skills",
            "activate_count_param_skill>=7": "With 7 or more green skills activated",
            "fan_count>=146738": "With 146,738 or more fans",
            "succession_skill_count>=3": "Holding 3 or more inherited skills",
            "overtake_target_no_order_up_time>=2": "On another runner's heels for 2 s or more without passing",
            "is_other_character_activate_advantage_skill==31": "When a runner uses an acceleration skill",
            "is_other_character_activate_advantage_skill==27": "When a runner uses a speed skill",
            "is_popularity_top_character_activate_advantage_skill==-1": "When the favorite uses a skill",
            "track_id==10201": "At Longchamp Racecourse",
            "track_id>=10001&track_id<=10010": "At a central (JRA) racecourse",
            "is_used_skill_id==203061&is_used_skill_id==203071": "After using No Second Thoughts and No Third Chances",
            "is_exist_skill_id==201631": "When a runner in the race has Sympathy",
            "running_style==4": "As an End Closer",
        }
        for condition, expected in cases.items():
            with self.subTest(condition=condition):
                self.assertEqual(texts(describe_condition(condition, context)["all"]), [expected])

    def test_a_precondition_reads_as_only_after(self):
        # V Is for Victory!
        described = describe(skill(effects=[{
            "precondition": "is_finalcorner==1&blocked_side_continuetime>=2",
            "condition": "is_finalcorner==1&corner==0&order<=5",
            "duration": 50000, "cooldown": 5000000, "abilities": [ability(27, 2500)],
        }]), CONTEXT)
        [part] = described["slots"]
        self.assertEqual(texts(part["after"]["all"]),
                         ["On the final corner or later", "Blocked at the side for 2 s or more"])
        self.assertEqual(texts(part["when"]["all"]), ["On the final straight", "In 5th place or better"])


class EffectTextTests(CalculatorTestCase):
    def effects(self, *abilities):
        return texts(describe(skill(effects=[slot(list(abilities))]), CONTEXT)["slots"][0]["effects"])

    def test_the_verified_kinds_with_their_units(self):
        self.assertEqual(self.effects(
            ability(27, 3500), ability(31, 2000), ability(1, 600000), ability(9, 550),
            ability(21, -1500, target_type=18, target_value=1), ability(8, 100000),
        ), [
            "Velocity +0.35", "Acceleration +0.2", "+60 Speed", "Recovers 5.5% endurance",
            "Current speed -0.15 (Front Runners)", "Field of view +10",
        ])

    def test_targets(self):
        self.assertEqual(self.effects(
            ability(9, -50, target_type=9, target_value=18),
            ability(21, -500, target_type=10, target_value=2),
            ability(21, -500, target_type=9, target_value=1),
            ability(1, 400000, target_type=22, target_value=1002),
        ), [
            "Drains 0.5% endurance (runners ahead)", "Current speed -0.05 (up to 2 runners behind)",
            "Current speed -0.05 (the runner ahead)", "+40 Speed (Silence Suzuka)",
        ])

    def test_unconfirmed_units_give_the_direction_only(self):
        self.assertEqual(self.effects(ability(10, 4000)), ["Less time lost to a slow start"])
        # The other direction was never seen, so it isn't worded: raw.
        effect = describe(skill(effects=[slot([ability(10, -4000)])]), CONTEXT)["slots"][0]["effects"][0]
        self.assertTrue(effect["raw"])

    def test_the_wording_pass_effects(self):
        self.assertEqual(self.effects(ability(32, 200000)), ["+20 all stats"])
        self.assertEqual(self.effects(ability(32, -200000)), ["-20 all stats"])
        self.assertEqual(self.effects(ability(37, 20000)), ["Activates 2 rare skills regardless of their conditions"])
        self.assertEqual(self.effects(ability(37, 10000)), ["Activates 1 rare skill regardless of their conditions"])
        self.assertEqual(self.effects(ability(29, 100000)), ["Higher chance of being rushed"])

    def test_unknown_kinds_and_targets_stay_raw(self):
        described = describe(skill(effects=[slot([ability(42, 10000), ability(27, 1000, target_type=2)])]),
                             CONTEXT)
        self.assertTrue(all(item["raw"] for item in described["slots"][0]["effects"]))
        self.assertFalse(described["complete"])

    def test_a_scaling_value_names_its_range_and_basis(self):
        # Code 12 is fan count, x0.8 to x1.2 of the skill's own base: the
        # inherited copy (0.15) gets its own range from the same rule.
        self.assertEqual(self.effects(ability(27, 3500, value_usage=12)),
                         ["Velocity +0.28 to +0.42, by fan count"])
        self.assertEqual(self.effects(ability(27, 1500, value_usage=12)),
                         ["Velocity +0.12 to +0.18, by fan count"])
        # A flat bonus adds the same amount whatever the base (code 19, +0.1).
        self.assertEqual(self.effects(ability(27, 500, value_usage=19)),
                         ["Velocity +0.05 to +0.15, by distance behind the leader"])

    def test_a_scaled_value_carries_its_bands_for_the_table(self):
        described = describe(skill(effects=[slot([ability(27, 3500, value_usage=12)])]), CONTEXT)
        table = described["slots"][0]["effects"][0]["scaling"]
        self.assertEqual(table["heading"], "Fans")
        self.assertEqual([(row["when"], row["value"]) for row in table["rows"]], [
            ("Under 20,000", "+0.28"), ("20,000 to 49,999", "+0.315"), ("50,000 to 99,999", "+0.35"),
            ("100,000 to 159,999", "+0.385"), ("160,000 or more", "+0.42"),
        ])
        # A fixed value has no table.
        fixed = describe(skill(effects=[slot([ability(27, 3500)])]), CONTEXT)
        self.assertNotIn("scaling", fixed["slots"][0]["effects"][0])

    def test_a_random_drain_reads_as_its_real_share(self):
        # Nothing Ventured: a -100% base times a random 0, 0.02 or 0.04. It
        # used to read "Drains 100% endurance".
        self.assertEqual(self.effects(ability(9, -10000, value_usage=8)),
                         ["Drains 0% to 4% endurance, at random"])

    def test_an_unexplained_code_still_says_varies(self):
        self.assertEqual(self.effects(ability(27, 3500, value_usage=40)), ["Velocity +0.35 (varies)"])

    def test_a_repeating_effect_says_when_and_how_often(self):
        repeat = {**ability(31, 1000), "additional_activate_type": 1}
        self.assertEqual(self.effects(ability(31, 1000), repeat), [
            "Acceleration +0.1", "Acceleration +0.1 more on each overtake, up to 3 times",
        ])
        flare = {**ability(27, 250), "additional_activate_type": 3}
        self.assertEqual(self.effects(flare),
                         ["Velocity +0.025 more each time another skill activates, up to 2 times"])

    def test_every_band_has_a_label_and_moves_the_number(self):
        # A guard over the whole table: no empty label, and no code whose
        # bands all give the same number (that would be a typo, not a scale).
        for table in (skill_scaling.VALUE, skill_scaling.DURATION):
            for code, scaling in table.items():
                with self.subTest(code=code):
                    self.assertTrue(all(band.when for band in scaling.bands))
                    self.assertGreater(len({band.apply(1.0) for band in scaling.bands}), 1)

    def test_duration_cooldown_and_wit_check(self):
        passive = describe(skill(effects=[slot([ability(1, 400000)], duration=-1, cooldown=0)],
                                 activate_lot=0), CONTEXT)
        self.assertEqual((passive["slots"][0]["duration"], passive["slots"][0]["cooldown"]),
                         ("Whole race", None))
        self.assertIs(passive["wit_check"], False)
        timed = describe(skill(effects=[slot([ability(27, 3500)], duration=24000, cooldown=300000)],
                               activate_lot=1), CONTEXT)
        self.assertEqual((timed["slots"][0]["duration"], timed["slots"][0]["cooldown"]),
                         ("2.4 s per 1,000 m", "30 s per 1,000 m"))
        self.assertIs(timed["wit_check"], True)
        self.assertIsNone(describe(skill(), CONTEXT)["wit_check"])

    def test_a_scaling_duration_names_its_range_and_basis(self):
        # Code 3: HP left, x1 to x4 of the base time.
        scaled = {**slot([ability(27, 1500)], duration=50000), "duration_usage": 3}
        described = describe(skill(effects=[scaled]), CONTEXT)["slots"][0]
        self.assertEqual(described["duration"], "5 to 20 s per 1,000 m, by HP left when it fires")
        self.assertEqual(described["duration_scaling"]["rows"][0], {"when": "Under 2,000", "value": "5 s"})
        # Code 4 adds a flat second per overtake, the same on an inherited copy.
        overtakes = {**slot([ability(31, 500)], duration=12000), "duration_usage": 4}
        self.assertEqual(describe(skill(effects=[overtakes]), CONTEXT)["slots"][0]["duration"],
                         "1.2 to 4.2 s per 1,000 m, by overtakes while it lasts")
        # A code nobody has explained keeps the mark, and no table.
        unknown = {**slot([ability(27, 3500)], duration=24000), "duration_usage": 99}
        unexplained = describe(skill(effects=[unknown]), CONTEXT)["slots"][0]
        self.assertEqual(unexplained["duration"], "2.4 s per 1,000 m (varies)")
        self.assertNotIn("duration_scaling", unexplained)

    def test_two_slots_are_triggers_unless_the_second_waits_for_the_first(self):
        # The game fires the first slot whose conditions hold: alternatives.
        either = describe(skill(effects=[slot([ability(27, 3500)], condition="phase==1"),
                                         slot([ability(27, 1500)], condition="phase==2")]), CONTEXT)
        self.assertIs(either["chained"], False)
        # A slot waiting on the other's firing makes them parts, one after the other.
        chained = describe(skill(effects=[
            slot([ability(27, 500)], condition="order==1"),
            slot([ability(21, -500)], condition="phase==3&is_activate_other_skill_detail==1"),
        ]), CONTEXT)
        self.assertIs(chained["chained"], True)
        self.assertIn("After Part 1 fires", texts(chained["slots"][1]["when"]["all"]))
        self.assertTrue(chained["complete"])

    def test_a_third_part_waits_for_the_second(self):
        # JP's 100751 (2026-12-01): three parts, each after the one before.
        three = describe(skill(effects=[
            slot([ability(27, 500)], condition="phase==1"),
            slot([ability(27, 500)], condition="is_activate_other_skill_detail==1&phase==2"),
            slot([ability(27, 2500)], condition="is_activate_other_skill_detail==2&phase==3"),
        ]), CONTEXT)
        self.assertIs(three["chained"], True)
        self.assertIn("After Part 2 fires", texts(three["slots"][2]["when"]["all"]))
        self.assertTrue(three["complete"])

    def test_a_skill_without_effects_still_reads_its_condition(self):
        described = describe(skill(condition="phase==1"), CONTEXT)
        self.assertEqual(texts(described["slots"][0]["when"]["all"]), ["Mid-race"])
        self.assertEqual(described["slots"][0]["effects"], [])


class CommittedSkillTextTests(CalculatorTestCase):
    """Every skill global has, read through the tables."""

    @classmethod
    def setUpTestData(cls):
        rows = json.loads((SNAPSHOT_DIR / "skills.json").read_text(encoding="utf-8"))
        # Racecourse names as the site finds them: off the racecourse skills.
        context = TextContext(racecourses=racecourse_names(
            SimpleNamespace(name=row["name"], condition=row["condition_1"]) for row in rows
        ))
        cls.described = [
            describe(skill(
                effects=[{"precondition": row.get(f"precondition_{n}", ""),
                          "condition": row.get(f"condition_{n}", ""), **part}
                         for n, part in enumerate(row["effects"], start=1)],
                activate_lot=row["activate_lot"],
            ), context)
            for row in rows
        ]

    def phrases(self):
        for described in self.described:
            for part in described["slots"]:
                for condition in (part["after"], part["when"]):
                    yield from condition["all"]
                    for alternative in condition["any"]:
                        yield from alternative
                yield from part["effects"]

    def test_no_phrase_has_an_em_dash(self):
        # The copy rule (.claude/rules/copy.md) holds for generated text too.
        self.assertFalse([item["text"] for item in self.phrases() if "—" in item["text"]])

    def test_most_skills_read_in_full(self):
        # A floor, not a target: 79% on 2026-10-23 (every skill, JP included,
        # read 98% after the 2026-11-18 wording pass). A table edit that breaks a
        # common variable drops far below it.
        complete = sum(described["complete"] for described in self.described)
        self.assertGreaterEqual(complete / len(self.described), 0.75)


@override_settings(STORAGES=PLAIN_TEST_STORAGES)
class SkillAdminTextTests(CalculatorTestCase):
    def test_the_change_page_shows_the_text_and_who_gets_it(self):
        base = Skill.objects.create(game_id=201351, name="Gourmand", rarity=2, group_id=20135, tier=2)
        evolved = Skill.objects.create(
            game_id=100101111, name="Gluttonous Ruler", rarity=6, group_id=10010111, tier=1,
            availability="announced", evolves_from=base, activate_lot=1,
            effects=[slot([ability(9, 550), ability(27, 1500)], condition="phase_random==1")],
        )
        week = Uma.objects.create(name="Special Week", game_id=100101)
        UmaSkill.objects.create(uma=week, skill=evolved, source="evolved", level=3)
        self.client.force_login(CustomUser.objects.create_superuser(username="boss", password="x"))

        page = self.client.get(reverse("admin:calculatorapi_skill_change", args=[evolved.pk]))

        self.assertContains(page, "At a random moment mid-race")
        self.assertContains(page, "Recovers 5.5% endurance; Velocity +0.15")
        self.assertContains(page, "Rolls against Wit before it fires.")
        self.assertContains(page, "Special Week</a> (evolved, level 3)")
        self.assertContains(page, "Evolves from Gourmand")

    def test_context_from_the_database_names_characters_and_racecourses(self):
        Skill.objects.create(game_id=200191, name="Tokyo Racecourse ◎", rarity=1, group_id=20019,
                             tier=2, condition="track_id==10006")
        Uma.objects.create(name="Silence Suzuka (Summer)", game_id=100202)
        context = skill_text.context_from_database()
        # Global's racecourse skills name the Japanese courses; the overseas
        # ones, which no Global skill names yet, come from OVERSEAS_RACECOURSES.
        self.assertEqual(context.racecourses, {**skill_text.OVERSEAS_RACECOURSES, 10006: "Tokyo"})
        self.assertEqual(context.characters[1002], "Silence Suzuka")
        self.assertEqual(context.skill_names[200191], "Tokyo Racecourse ◎")
