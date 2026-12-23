"""
Where on a course a skill can fire: its condition plus a course, as stretches
of metres (notes/course-map-plan.md, "The zones module", PR 6).

A condition is alternatives (`@`) of clauses (`&`), parsed by
skill_conditions.parse_condition. Each alternative starts as the whole course
and each clause narrows it; the alternatives' stretches are then merged.

WHAT A CLAUSE CAN DO
--------------------
* PLACE: narrows to a stretch. `fixed` (it fires there), `random` (at one
  random point in it), `point` (one spot).
* COURSE GATE (`track_id`, `rotation`, `ground_type`, `distance_type`,
  `is_basis_distance`, JP's `course_distance`): checked against the course.
  A failing gate removes its alternative; a skill whose every alternative
  fails is `never` here. A passing gate narrows nothing.
* RUNNER GATE (`running_style`): returned as `styles` for the client to match
  against the guide tab's or the veteran's style.
* EVENT GATE (`ground_condition`, `weather`, `season`): the event's own
  columns, often "Random", so they narrow nothing for now.
* NOT A PLACE (order, HP, timers, rivals...): narrows nothing.

NO GUESSING (standing rule, 2026-10-16): a place variable gets a stretch only
where its meaning is verified, the same list skill_text.py's phrases are built
on, plus corner numbers, settled with a teammate on 2026-11-02 (counted back
from the finish in fours), and `corner_random`, a random point on the LAST
corner with that number (a teammate, 2026-11-03: that corner's final appearance
in the race).
Anything else narrows nothing, so an alternative made of nothing else reads
`anywhere`. A variable this module has never seen is
caught by the test that classifies every variable in the global skills,
before a player sees a wrong zone.

WHAT A SKILL COMES OUT AS
-------------------------
    {"kind": "place" | "anywhere" | "passive" | "never",
     "zones": [{"start", "end", "kind": "fixed" | "random" | "point"}],
     "styles": ["front", ...] | None}

`passive` (an alternative of gates only, which passes: a track green) and
`anywhere` (an alternative no place narrows) win over places, because then
the skill can fire anywhere; their zones are empty.

THE PRECONDITION (what must have held EARLIER in the race) is read for two
things (`live_slots`), each slot by its own. One this module can't read, or
that can hold anywhere, says nothing.
* Whether it can hold on this course at all. An effect slot whose precondition
  can't (blocked on a corner, at Niigata's straight 1,000 m) can't fire there,
  the same as one whose own condition can't.
* The first metre where it can hold, since the slot can't fire before that:
  - `fixed` and `point` stretches are clipped to start there (Blue Rose
    Closer, whose precondition is a late-race one, on that same course).
  - `random` stretches stay whole: the point is picked over the whole stretch
    before the race, so a point before the limit is a miss, and sharing the
    odds over what is left would overstate them.
  - An alternative that names no place at all becomes one fixed zone from the
    limit to the finish (Now We're Cruisin'!). One that names a place this
    module couldn't read here (`is_finalcorner` on a course with no corners)
    stays `anywhere`: we don't know where it fires, so no zone is made up.
  - A slot with nothing left after the limit can't fire.
  It travels as one more clause on each alternative, NOT_BEFORE below.

ONCE A RACE, FIRST POINT WINS (notes/course-map-plan-2.md, section 2): a skill
that fires once a race, whose alternatives are each a random point and nothing
else, fires at whichever point the runner reaches first. So it can't fire after
the earliest of the alternatives' last metres: Swinging Maestro's four corner
points mean its first numbered corner. `zones_for(..., once_per_race=True)`
clips the zones there; any other clause keeps the union, since a later
alternative can fire when an earlier one's other clause fails.
"""

import math

from .skill_conditions import parse_condition

# The race's fractions, the course map's GAME_GEOMETRY (utils/courseGeometry.ts).
PHASE_STARTS = (0, 1 / 6, 2 / 3, 5 / 6, 1)

# The game's running_style values as the guide's style keys (PvpStyle).
STYLE_KEYS = {1: "front", 2: "pace", 3: "late", 4: "end"}
SURFACE_CODES = {"turf": 1, "dirt": 2}
ROTATION_CODES = {"right": 1, "left": 2, "straight": 4}
# pvp_track_skills.py's distance bands, by metres.
DISTANCE_BANDS = ((1400, 1), (1800, 2), (2400, 3))
BASIS_DISTANCE_STEP = 400

PLACE_VARIABLES = frozenset({
    "phase", "phase_random", "phase_firsthalf_random", "phase_laterhalf_random",
    "phase_firstquarter_random", "corner", "corner_random", "all_corner_random", "is_finalcorner",
    "is_finalcorner_random", "is_finalcorner_laterhalf", "straight_random",
    "is_last_straight", "is_last_straight_onetime", "last_straight_random", "is_lastspurt",
    "distance_rate", "distance_rate_after_random", "remain_distance", "slope",
    "up_slope_random", "down_slope_random", "always", "straight_front_type",
})
COURSE_GATES = frozenset({
    "track_id", "rotation", "ground_type", "distance_type", "is_basis_distance", "course_distance",
})
EVENT_GATES = frozenset({"ground_condition", "weather", "season"})
RUNNER_GATE = "running_style"
# Place-like, but their meaning is not verified: they narrow nothing. Empty
# since the skill pass (2026-11-03) confirmed `straight_front_type==2` as the
# backstretch and `lastspurt==2` as "still going strong" (a state) from
# Global's own descriptions; the mechanism stays for the next new variable.
UNCONFIRMED = frozenset()
# The site's own clause, never the game's: `not_before>=6667` means the
# alternative can't fire in the course's first 666.7 m, because its slot's
# precondition can't have held yet. `live_slots` adds it. Slots are joined into
# one condition there and split into alternatives again by every reader
# (skill_verdicts rebuilds zones from one alternative at a time), so a limit
# that rides inside the alternative reaches them all and can't end up on
# another slot's. Its own kind in `classify` keeps it out of the words, the
# placings and the odds, which each pick their clauses by kind.
NOT_BEFORE = "not_before"
# In tenths of a metre, rounded up: the parser reads whole numbers only, and
# zones are served to the same tenth, so a limit at the late-race start can
# never be rounded to a metre before it.
NOT_BEFORE_PER_METRE = 10
# Who, when and how, never where.
NOT_A_PLACE = frozenset({
    "order", "order_rate", "accumulatetime", "change_order_onetime", "bashin_diff_behind",
    "bashin_diff_infront", "is_overtake", "distance_diff_top", "distance_diff_rate",
    "blocked_side_continuetime", "blocked_front_continuetime", "blocked_front", "popularity",
    "temptation_count", "is_temptation", "is_move_lane", "hp_per", "overtake_target_time",
    "infront_near_lane_time", "behind_near_lane_time", "post_number", "near_count",
    "is_behind_in", "is_badstart", "random_lot", "change_order_up_end_after",
    "change_order_up_finalcorner_after", "is_activate_any_skill", "is_exist_chara_id",
    "compete_fight_count", "grade", "is_surrounded", "time", "is_dirtgrade", "lane_type",
    "same_skill_horse_count", "is_other_character_activate_advantage_skill",
    "remain_distance_viewer_id", "motivation", "running_style_equal_popularity_one",
    "is_used_skill_id", "behind_near_lane_time_set1", "overtake_target_no_order_up_time",
    "visiblehorse",  # an announced skill's (Magical☆Marvelous★World): runners in view
    "lastspurt",  # ==2: "still going strong", a state the late race decides
    # ==1: the skill's other part has fired (Twin Turbo's Engines LIT! / Turbo BLAST!, the
    # December 2026 Global snapshot). A state, like is_activate_any_skill.
    "is_activate_other_skill_detail",
})
NOT_A_PLACE_FAMILIES = (
    "activate_count_", "base_", "order_rate_in", "order_rate_out", "running_style_count_",
    "temptation_opponent_count_", "running_style_temptation_opponent_count_",
)


def _kinds():
    # Read at call time, so a test can stand in a variable for UNCONFIRMED.
    return (
        ("place", PLACE_VARIABLES),
        ("course", COURSE_GATES),
        ("runner", frozenset({RUNNER_GATE})),
        ("event", EVENT_GATES),
        ("unconfirmed", UNCONFIRMED),
        ("not-a-place", NOT_A_PLACE),
        ("limit", frozenset({NOT_BEFORE})),
    )


def classify(variable):
    """Which of the module's kinds a condition variable is, or None if unknown."""
    for kind, variables in _kinds():
        if variable in variables:
            return kind
    return "not-a-place" if variable.startswith(NOT_A_PLACE_FAMILIES) else None


# ── Stretches ───────────────────────────────────────────────────────────────

def _intersect(a, b):
    out = []
    for start, end in a:
        for other_start, other_end in b:
            low, high = max(start, other_start), min(end, other_end)
            if low < high or (low == high and (start == end or other_start == other_end)):
                out.append((low, high))
    return out


def _complement(stretches, distance):
    out, reached = [], 0
    for start, end in sorted(stretches):
        if start > reached:
            out.append((reached, start))
        reached = max(reached, end)
    if reached < distance:
        out.append((reached, distance))
    return out


def _compare(op, value):
    """The clause's comparison, for a rule that reads it as a stretch."""
    return {
        ">=": lambda limit: (limit, None), ">": lambda limit: (limit, None),
        "<=": lambda limit: (None, limit), "<": lambda limit: (None, limit),
    }.get(op, lambda limit: None)(value)


class CourseFacts:
    """The parts of a course the rules read, in metres."""

    def __init__(self, course):
        self.distance = course.distance
        self.corners = sorted((c["start"], c["start"] + c["length"], c["number"]) for c in course.corners)
        self.straights = sorted((s["start"], s["start"] + s["length"]) for s in course.straights)
        # The course record's `front`: 1 the home straight (the stand side), 2
        # the backstretch; `straight_front_type==2` is the backstretch (Global:
        # Victory Cheer!, Break It Down!, "on the backstretch").
        self.backstretches = sorted(
            (s["start"], s["start"] + s["length"]) for s in course.straights if s.get("front") == 2
        )
        self.uphills = [(s["start"], s["start"] + s["length"]) for s in course.slopes if s["slope"] > 0]
        self.downhills = [(s["start"], s["start"] + s["length"]) for s in course.slopes if s["slope"] < 0]

    @property
    def final_straight(self):
        """The straight that runs to the finish (a metre of slack), or None."""
        final = self.straights[-1] if self.straights else None
        return final if final and final[1] >= self.distance - 1 else None

    @property
    def final_corner(self):
        return self.corners[-1][:2] if self.corners else None

    def phase(self, number):
        if not 0 <= number <= 3:
            return None
        return (PHASE_STARTS[number] * self.distance, PHASE_STARTS[number + 1] * self.distance)


def _phase_clause(facts, variable, op, value):
    """The phase variables: a whole phase, or a random point in it or in a part of it."""
    phase = facts.phase(value)
    if variable == "phase":
        if phase is None:
            return None
        start, end = phase
        stretches = {
            "==": [(start, end)], "!=": _complement([(start, end)], facts.distance),
            ">=": [(start, facts.distance)], ">": [(end, facts.distance)],
            "<=": [(0, end)], "<": [(0, start)],
        }.get(op)
        return (stretches, "fixed") if stretches is not None else None
    if op != "==" or phase is None:
        return None
    start, end = phase
    middle = (start + end) / 2
    part = {
        "phase_random": (start, end),
        "phase_firsthalf_random": (start, middle),
        "phase_laterhalf_random": (middle, end),
        "phase_firstquarter_random": (start, start + (end - start) / 4),
    }[variable]
    return [part], "random"


def _flag_clause(facts, variable, value):
    """The `== 1` (or 0) place flags, as stretches."""
    corners = [(start, end) for start, end, _ in facts.corners]
    final_corner, final_straight = facts.final_corner, facts.final_straight
    rules = {
        ("all_corner_random", 1): (corners, "random"),
        ("straight_random", 1): (facts.straights, "random"),
        ("up_slope_random", 1): (facts.uphills, "random"),
        ("down_slope_random", 1): (facts.downhills, "random"),
        ("slope", 1): (facts.uphills, "fixed"),
        ("slope", 2): (facts.downhills, "fixed"),
        ("slope", 0): (_complement(facts.uphills + facts.downhills, facts.distance), "fixed"),
        ("always", 1): ([(0, 0)], "point"),
        ("straight_front_type", 2): (facts.backstretches, "fixed"),  # ==1 is unused by Global: no rule
    }
    if final_corner:
        rules.update({
            ("is_finalcorner", 1): ([(final_corner[0], facts.distance)], "fixed"),
            ("is_finalcorner", 0): ([(0, final_corner[0])], "fixed"),
            ("is_finalcorner_random", 1): ([final_corner], "random"),
            ("is_finalcorner_laterhalf", 1): ([((final_corner[0] + final_corner[1]) / 2, final_corner[1])], "fixed"),
        })
    if final_straight:
        rules.update({
            ("is_last_straight", 1): ([final_straight], "fixed"),
            ("is_last_straight_onetime", 1): ([(final_straight[0], final_straight[0])], "point"),
            ("last_straight_random", 1): ([final_straight], "random"),
        })
    rules[("is_lastspurt", 1)] = ([(PHASE_STARTS[2] * facts.distance, facts.distance)], "fixed")
    return rules.get((variable, value))


def place_clause(facts, variable, op, value):
    """One place clause as (stretches, kind), or None when it narrows nothing."""
    if variable.startswith("phase"):
        return _phase_clause(facts, variable, op, value)
    if variable == "corner":
        return _corner_clause(facts, op, value)
    if variable == "corner_random":
        # A random point on the last corner with that number: on a course
        # over one lap, the final lap's (a teammate, 2026-11-03).
        numbered = [(start, end) for start, end, number in facts.corners if number == value]
        return (sorted(numbered)[-1:], "random") if op == "==" else None
    if variable in ("distance_rate", "remain_distance", "distance_rate_after_random"):
        return _distance_clause(facts.distance, variable, op, value)
    if op == "==":
        return _flag_clause(facts, variable, value)
    return None


def _corner_clause(facts, op, value):
    """corner==0 is "not on a corner" (the straights, and any gap); a number is
    every corner the game gives that number (one per lap)."""
    if value == 0 and op in ("==", "!="):
        corners = [(start, end) for start, end, _ in facts.corners]
        return (_complement(corners, facts.distance) if op == "==" else corners), "fixed"
    numbered = [(start, end) for start, end, number in facts.corners if number == value]
    return {
        "==": (numbered, "fixed"),
        "!=": (_complement(numbered, facts.distance), "fixed"),
    }.get(op)


def _distance_clause(distance, variable, op, value):
    """Shares of the race and metres left, as stretches."""
    if variable == "distance_rate_after_random":
        return ([(value * distance / 100, distance)], "random") if op == "==" else None
    bounds = _compare(op, value)
    if bounds is None:
        return None
    low, high = bounds
    if variable == "distance_rate":
        # "from N% of the race" (low) or "up to N%" (high).
        return [(low * distance / 100, distance) if low is not None else (0, high * distance / 100)], "fixed"
    # remain_distance: low ("N or more left") is the stretch BEFORE the last N.
    return [(0, distance - low) if low is not None else (distance - high, distance)], "fixed"


def course_gate_holds(course, variable, op, value):
    """A course gate against the course: True, False, or None when it can't say."""
    actual = {
        "track_id": course.track_id,
        "rotation": ROTATION_CODES.get(course.direction),
        "ground_type": SURFACE_CODES.get(course.surface),
        "distance_type": next((band for limit, band in DISTANCE_BANDS if course.distance <= limit), 4),
        "is_basis_distance": int(course.distance % BASIS_DISTANCE_STEP == 0),
        "course_distance": course.distance,
    }.get(variable)
    if actual is None:
        return None
    return {
        "==": actual == value, "!=": actual != value, ">=": actual >= value,
        "<=": actual <= value, ">": actual > value, "<": actual < value,
    }[op]


def _alternative(facts, course, clauses):
    """One alternative as (kind, stretches, stretch kind, styles, has_other),
    `has_other` saying a clause that isn't a place or a gate was there."""
    stretches = [(0, facts.distance)]
    stretch_kind = None
    styles = None
    has_other = False
    for variable, op, value in clauses:
        kind = classify(variable)
        if kind == "course":
            if course_gate_holds(course, variable, op, value) is False:
                return "never", [], None, None, False
        elif kind == "runner":
            allowed = {value} if op == "==" else set(STYLE_KEYS) - {value} if op == "!=" else set(STYLE_KEYS)
            styles = allowed if styles is None else styles & allowed
        elif kind == "place":
            narrowed = place_clause(facts, variable, op, value)
            if narrowed is None:
                has_other = True
                continue
            part, part_kind = narrowed
            stretches = _intersect(stretches, part)
            # A random point or a single spot, once anywhere in the clauses, is the kind.
            if part_kind == "point" or stretch_kind == "point":
                stretch_kind = "point"
            elif part_kind == "random" or stretch_kind == "random":
                stretch_kind = "random"
            else:
                stretch_kind = "fixed"
        elif kind in ("unconfirmed", "not-a-place") or kind is None:
            has_other = True
        # Event gates narrow nothing and say nothing; a limit is _limited's.
    if stretch_kind is not None:
        if not stretches:
            return "never", [], None, None, False
        return "place", stretches, stretch_kind, styles, has_other
    return ("anywhere" if has_other else "passive"), [], None, styles, has_other


def _limited(facts, clauses, read):
    """An alternative's reading (_alternative's tuple) with its NOT_BEFORE
    clause applied, by the module docstring's rules; as it is without one."""
    limits = [value for variable, _, value in clauses if variable == NOT_BEFORE]
    kind, stretches, stretch_kind, styles, _ = read
    if not limits or kind == "never":
        return read
    limit = max(limits) / NOT_BEFORE_PER_METRE
    after = [(limit, facts.distance)]
    if kind != "place":
        if any(classify(variable) in ("place", "unconfirmed", None) for variable, _, _ in clauses):
            return read  # it names a place we couldn't read here, so where it fires stays unknown
        stretches, stretch_kind = after, "fixed"
    elif stretch_kind == "random":
        # Whole or not at all: a stretch before the limit still takes its share of the points.
        stretches = stretches if any(end > limit for _, end in stretches) else []
    else:
        stretches = _intersect(stretches, after)
    if not stretches:
        return "never", [], None, None, False
    # has_other is True: a random point before the limit passes without firing,
    # so the first point reached doesn't always win (_first_point_wins).
    return "place", stretches, stretch_kind, styles, True


def _live_alternatives(condition, course):
    """The alternatives of a condition that can fire on a course, as
    _alternative's tuples with their limits applied (an empty list when none
    can), or None for an empty condition or one the parser can't read."""
    parsed = parse_condition(condition) if condition else None
    if not parsed:
        return None
    facts = CourseFacts(course)
    read = [_limited(facts, clauses, _alternative(facts, course, clauses)) for clauses in parsed]
    return [alt for alt in read if alt[0] != "never"]


def _first_point_wins(live):
    """The live alternatives' stretches, clipped where a once-a-race skill made
    only of random points must already have fired; None when the rule doesn't
    apply (the module docstring)."""
    if len(live) < 2 or any(alt[0] != "place" or alt[2] != "random" or alt[4] for alt in live):
        return None
    bound = min(max(end for _, end in alt[1]) for alt in live)
    return [(start, min(end, bound)) for alt in live for start, end in alt[1] if start < bound]


def zones_for(condition, course, once_per_race=False):
    """A skill's condition on a course, in the module docstring's shape.
    `once_per_race`: the skill's cooldown outlasts the race (most skills)."""
    live = _live_alternatives(condition, course)
    if live is None:
        return {"kind": "anywhere", "zones": [], "styles": None}
    if not live:
        return never_entry()

    style_keys = _style_keys(live)
    clipped = _first_point_wins(live) if once_per_race else None

    kinds = {alt[0] for alt in live}
    for summary in ("passive", "anywhere"):
        if summary in kinds:
            return {"kind": summary, "zones": [], "styles": style_keys}

    zones = []
    if clipped is not None:
        zones = [{"start": round(start, 1), "end": round(end, 1), "kind": "random"} for start, end in clipped]
    else:
        for _, stretches, stretch_kind, _, _ in live:
            zones += [{"start": round(start, 1), "end": round(end, 1), "kind": stretch_kind}
                      for start, end in stretches]
    return {"kind": "place", "zones": _merge(zones), "styles": style_keys}


def never_entry():
    """The entry of a skill that can't fire on a course (a new dict each time,
    since the caller adds the verdict fields to it)."""
    return {"kind": "never", "zones": [], "styles": None}


def _slot_condition(slot, condition, course):
    """One effect slot's condition as it applies on a course, or None when the
    slot can't fire there: its precondition or its condition has no place, or
    every place of its condition lies before the precondition's first metre.

    `condition` is the slot's own. It comes back with a NOT_BEFORE clause on
    each alternative when the precondition has a first metre past the start,
    and as it is otherwise. An empty or unreadable precondition says nothing,
    and an empty or unreadable condition is never added to."""
    earlier = _live_alternatives(slot.get("precondition"), course)
    if earlier is not None and not earlier:
        return None
    # A precondition that can hold anywhere (one alternative without a place is
    # enough) has no first metre. The start is read before zones_for rounds it:
    # 1,333.3 for two thirds of 2,000 m would already be before the late race.
    if earlier and all(alt[0] == "place" for alt in earlier) and condition and parse_condition(condition):
        first = min(start for alt in earlier for start, _ in alt[1])
        # The inner round drops float noise, so 200.00000000000003 stays 200.
        limit = math.ceil(round(first * NOT_BEFORE_PER_METRE, 6))
        if limit > 0:
            condition = "@".join(f"{alternative}&{NOT_BEFORE}>={limit}" for alternative in condition.split("@"))
    return None if zones_for(condition, course)["kind"] == "never" else condition


def live_slots(condition, effects, course):
    """A skill's condition and effect slots as they apply on one course:
    `(condition, effects, can_fire)`, the first two for zones_for and
    skill_verdicts.verdict_for.

    The game can give a skill two slots, each with its own condition and
    values, and it fires when either slot's condition holds. `Skill.condition`
    is slot 1's alone, so a skill whose slot 1 is gated to one distance read
    `never` on every other course. The Duty of Dignity Calls is the case that
    showed it (board, 2026-11-27): slot 1 is Long only at 4500, slot 2 the
    same trigger at any distance at 3500, so a mile CM listed it as unable to
    fire. 88 global skills had slots whose conditions differ.

    So: drop the slots that can't fire on this course, by their own condition
    or by their precondition (Dreams Donned with Pride!'s slot 1 has the same
    condition as slot 2 and a precondition of Nakayama), and join the
    conditions of the rest as alternatives (`@`). The kept slots stay in the
    game's order, so where both apply slot 1 still leads, and on a mile the
    verdict reads slot 2's own value instead of the Long one. When no slot can
    fire, or the skill has none (an older snapshot), the stored condition and
    effects come back as they are.

    A slot whose precondition can first hold some way into the race can't fire
    before that metre, so each alternative of its condition comes back with a
    NOT_BEFORE clause saying so, a one-slot skill's too. The returned condition
    is therefore for zones_for and verdict_for, not for showing to anyone.

    `can_fire` is False when the skill has slots and none of them can fire.
    The caller must then use `never_entry()` and not ask zones_for: the
    returned condition may well have a place here, since only the precondition
    rules the skill out (Budding Blossom on a course with no corners). A skill
    with no slots is True, and its condition alone decides.
    """
    slots = effects or []
    if not slots:
        return condition, effects, True
    # A one-slot skill's stored condition is its slot's, and stands in for a
    # slot that carries none of its own.
    stored = condition if len(slots) == 1 else ""
    read = [(slot, _slot_condition(slot, slot.get("condition") or stored or "", course)) for slot in slots]
    live = [(slot, applied) for slot, applied in read if applied is not None]
    if not live:
        return condition, effects, False
    conditions = [applied for _, applied in live]
    # A slot with no condition fires anywhere, and so does the skill. Joining
    # an empty string into the `@` list would parse as a broken alternative.
    joined = "@".join(conditions) if all(conditions) else ""
    return joined, [slot for slot, _ in live], True


def _style_keys(live):
    """The union of the styles of the alternatives that can fire, in the game's
    order (front first, as the guide's tabs run); None when one has no style
    clause, since then every style can."""
    styles = set()
    for _, _, _, alt_styles, _ in live:
        if alt_styles is None:
            return None
        styles |= alt_styles
    return [STYLE_KEYS[style] for style in sorted(styles)]


def _merge(zones):
    """Touching or overlapping stretches of one kind become one."""
    merged = []
    for zone in sorted(zones, key=lambda z: (z["kind"], z["start"], z["end"])):
        if not merged:
            merged.append(dict(zone))
            continue
        last = merged[-1]
        if last["kind"] == zone["kind"] != "point" and zone["start"] <= last["end"]:
            last["end"] = max(last["end"], zone["end"])
        elif last != zone:
            merged.append(dict(zone))
    return sorted(merged, key=lambda z: (z["start"], z["end"]))
