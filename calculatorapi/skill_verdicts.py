"""
A verdict per skill on a course: where it fires against the late-race start,
in metres (notes/course-map-plan-2.md, "2. A verdict per skill").

Built beside the zones (skill_zones.py) into the same per-course map
(views/race_course.py), because a verdict depends only on the skill and the
course, and computed once per course into its cache. The client words it
(utils/courseLayers.ts, verdictText); nothing here is a sentence a player
reads except `needs`, which is skill_text.py's verified phrases.

THE FIELDS, each present only when it says something:

    effects       ["accel", "speed", "heal", "debuff"]: what the skill does
                  to whom, from its ability types (skill_text.py's table)
    fires_at      a fixed zone's first metre: it fires there when its other
                  clauses hold then
    instant       true: it fires at `fires_at` or not at all here (rule 10)
    spread        [first, last]: the metres a random trigger can land on
    spurt         {"from", "to"[, "odds"][, "useful"]}: an accel or speed
                  skill's trigger in metres from the late-race start (negative
                  is before); `odds`, an accel's share landing well (rule 5);
                  `useful`, an accel's ranking score: that share times the
                  speed its acceleration adds over its stretched duration, plus the share its speed carries
                  into the late race times that speed (m/s both), with the two
                  parts as `accel` and `carry`
    effect_words  ["Acceleration +0.4"]: what an accel or speed skill does to
                  its own runner, in its card's words (skill_text.ability_text),
                  the base value: the accels and speed lists show it
    speed_kind    "target" (raises the speed cap, most of them) or "current"
                  (raises the speed itself), for a speed skill (rule 9)
    speed_rank    {"useful", "speed", "carry"[, "accelerating"]}: a speed
                  skill's ranking score for the Speed list (rule 9), its two
                  parts, and the share of a target-speed trigger landing while
                  the runner is still speeding up (absent when nil). A skill
                  with no place on the course ("anywhere") ranks at its full
                  strength: the map can't place it, so nothing cuts it
    before_spurt  a heal's share of triggers landing before the late-race start
    carry         a speed skill's share that carries its speed into the late race
                  (absent when no part of its trigger lies before the late-race start)
    carry_window  [first, last) metres it must fire in to do so (the band drawn)
    repeats       how many times a 30 s cooldown skill can fire here (2 or more)
    needs         what else must hold, in words (placing, timers, skills used)
    placing       [{"order": [first, last]}, {"rate": [low, high]}, ...]: where
                  in the field it must be, one band per way it can fire here;
                  `order` in places (`last` null when open: the field size is
                  the event's, so the client converts), `rate` in percent back
                  (`order_rate`, and the `order_rate_in/outNN_continue`
                  family); both when both bound it. Absent when any way is
                  free of a place clause (as `needs` reads). The accels
                  column's style pills check it (course-map-feedback-plan.md, A)
    unreadable    true: a clause the map can't read yet, so no timing at all
    chain         {"counts": "heal", "at_least": 3}: set off by other skills
    paths         one entry per way the skill can fire here, when its ways need
                  different things (each with zones, fires_at or spread, spurt,
                  before_spurt, carry, carry_window, needs, placing, unreadable,
                  speed_rank); the top-level fields then summarise them, `useful`
                  and `speed_rank` the best path's

The condition is skill_zones.live_slots', so an alternative may carry that
module's own `not_before` clause (its slot's precondition can't have held
earlier than that metre). zones_for applies it, for a way read alone too, and
its kind (`limit`) keeps it out of every field here: a zone just starts later.

THE RULES (each a test in tests/test_skill_verdicts.py):

1. A fixed zone fires at its start, when its other clauses hold then. A
   clause the map can't predict (a placing, an event, HP, skills used) means
   it fires at the first metre of the zone where that holds; the words still
   read from the zone's start, and the RANK (`useful`) counts the zone's
   metres before the window as chances to fire early and be used up (the
   owner, 2026-11-03: a zone opening at the spurt, No Stopping Me!, keeps its
   full rank; one opening on an earlier straight, Tamamo's, loses it).
2. A random trigger is one 10 m point picked before the race (the community
   mechanics doc), by length within its stretch, or equal per stretch first
   for `straight_random` and the slopes (a teammate, 2026-11-03). A share is given only where that is known and the
   random clause is the alternative's only place clause; anything else gets
   its `spread` and no share.
3. Once a race, first point wins: skill_zones.zones_for(once_per_race=True).
4. A clause skill_zones calls unconfirmed blocks every timing field.
5. An accel lands well when it fires early enough to still run 0.5 s into the
   late race and at most 50 m after its start (proc_window); durations and
   cooldowns stretch by distance / 1000, and seconds become metres at the
   mid-race speed of the skill's styles (the team's answers, below).
6. Every verdict assumes the skill passes its Wit check (`activate_lot`).
7. A skill whose ways of firing need different things gets a verdict per way
   (`paths`), and a skill set off by other skills with no place of its own
   fires from the phase those skills live in (`activate_count_middle` from the
   mid-race start).
8. `all_corner_random` places four 10 m points one after another, as
   uma-skill-tools' AllCornerRandomPolicy does: each picks a stretch at random
   from those still ahead (the rest of the corner it's in, then the later
   corners; each as likely), then a metre along it. So the first point is one
   random corner, then a random metre in it. A once-a-race skill fires there;
   a short-cooldown one fires there, then at the next point it reaches once
   its stretched cooldown has run out, the points in between spent (the game
   fires a cooldown skill again; uma-skill-tools leaves that as a TODO).
   On Funabashi 1,600 m (CM 26) Crescent Gale carries 13% and Professor of
   Curvature 10% (the team, board, 2026-12-02: Gale runs longer, so more often).
   The four points used to be independent draws with the first of them
   firing, which gave 4% and, counting any point for Professor, 34%.
9. A speed skill ranks by the speed it adds, times how many times it fires
   here (once, or for a short-cooldown corner skill its average count from
   rule 8's walk: Professor of Curvature on Funabashi 1,600 m can fire twice
   but does in 3% of races, so 1.03, not its `repeats` of 2), times the
   share of its trigger NOT landing while the runner is still speeding up,
   plus the carry part an accel gets (the owner, 2026-11-06, verbatim in
   notes/course-map-feedback-plan.md: a target speed raise "doesn't matter if
   an uma doesn't have time to accelerate to that new speed"). Only a
   target-speed skill takes the cut; one raising current speed doesn't. The
   speeding-up stretches are the late race's first metres (spurt_ramp) and,
   for a front-runner-only skill, the race start (start_ramp): a pace, late
   or end runner's early speed skill blocks position keep's Pace Down, a
   prized edge (the owner on Uma Stan; GameTora's race mechanics: "Any active
   speed-raising skill buffs will also prevent this mode from activating").
   Ease of firing (fewer `needs`) is the client's tie-break, no weight here.
10. `instant`: a fixed zone says where a skill's condition can hold, and most
   skills with one may fire anywhere in it. Some can't: My True Strength asks
   only for the late race, and what must come first (close to the lead, 60% in)
   can only happen before it, so she fires as the late race starts or never.
   The flag needs every clause of the condition settled at `fires_at`, every
   way of firing to start there, and every precondition decided by then
   (_is_instant). Anything less certain gets no flag: a bar drawn too wide is
   vague, a single mark in the wrong place is false.
"""
# One subject, and a third of it is the rules above.
# pylint: disable=too-many-lines

import functools
import math
import re

from .skill_conditions import parse_condition
from .skill_text import ONCE_PER_RACE, SKILL_COUNTS, ability_text, bounds, describe_condition
from .skill_zones import NOT_BEFORE_PER_METRE, PHASE_STARTS, CourseFacts, classify, place_clause, zones_for

# ── A teammate's answers (2026-11-03, messages 1567150957861671044,
# 1567167972005388289 and 1567219956226199664; notes/course-map-plan-2.md,
# the answers section). The formulas are uma-skill-tools' RaceSolver.ts. ──

# An accel lands well when at least this many seconds of it are left once the
# late race starts (somewhere from 0.5 to 1 s into the accel phase, a teammate said,
# leaving the exact figure to PvP players; the owner chose 0.5)...
ACCEL_LEFT_AT_SPURT = 0.5
# ...and no later than this many metres after it (100 m after the accel zone is
# close to useless; within 50 m of the late race is the aim).
PROC_LATE_EDGE = 50
# How many trigger points each multi-point variable places: all_corner_random
# places 4, one after another (rule 8); straight_random can fire
# again over several laps, but how many points it places is unknown, so None.
TRIGGER_POINTS = {"all_corner_random": 4, "straight_random": None}
# Not-a-place clauses settled before the race or by the start (rule 1): the
# zone then fires at its first metre for certain. Every other not-a-place
# clause is a state the map can't predict (a placing, an event, HP, skills
# used). `accumulatetime` is settled once its seconds fall before the zone.
SETTLED = frozenset({
    "popularity", "post_number", "grade", "motivation", "random_lot", "running_style_count_same",
    "running_style_count_same_rate", "running_style_equal_popularity_one", "is_badstart", "is_exist_chara_id",
    "same_skill_horse_count", "is_dirtgrade", "time",
})
SETTLED_FAMILIES = ("base_", "running_style_count_")
# The phase a counted skill lives in: where a skill set off by N of them can
# fire from (rule 7). Others are unbounded.
CHAIN_BOUNDS = {"middle": PHASE_STARTS[1], "end_after": PHASE_STARTS[2], "later_half": 0.5}

# The stats a verdict assumes where the game's numbers need one: 1200 Wit for
# the section randomness (a teammate), 1200 Power to match, A aptitudes.
ASSUMED_WIT = 1200
ASSUMED_POWER = 1200
# Target speed in the mid race, per running style (Speed.StrategyPhaseCoefficient).
MID_RACE_COEFFICIENT = {"front": 0.98, "pace": 0.991, "late": 0.998, "end": 1.0}
# The mid race's acceleration coefficient is 1.0 for every style.
BASE_ACCEL = 0.0006


def stretch(distance):
    """A duration's and a cooldown's multiplier on a course (a teammate: both
    scale the same way, by distance / 1000)."""
    return distance / 1000


def base_speed(distance):
    return 20 - (distance - 2000) / 1000


def section_randomness(wit=ASSUMED_WIT):
    """The average per-section speed offset, as a share of base speed: a random
    factor from max - 0.65 to max percent, so on average max - 0.325."""
    top = wit / 5500 * math.log10(wit * 0.1)
    return (top - 0.325) / 100


def mid_race_speed(distance, styles=None):
    """The m/s a runner holds in the mid race: base speed times her style's
    coefficient, plus the average section randomness at 1200 Wit. A skill for
    any style takes the four styles' mean (they differ by 2% at most)."""
    coefficients = [MID_RACE_COEFFICIENT[style] for style in styles or MID_RACE_COEFFICIENT]
    return base_speed(distance) * (sum(coefficients) / len(coefficients) + section_randomness())


def mid_race_accel(power=ASSUMED_POWER):
    """m/s² while speeding up in the mid race, on the flat, at A aptitudes."""
    return BASE_ACCEL * math.sqrt(500 * power)


# ── The two stretches a runner spends speeding up (rule 9; the owner's
# choices of 2026-11-06: physics, per style, with one accel at the spurt).
# uma-skill-tools' RaceSolver.ts formulas as quoted in notes/course-map-
# later.md ("What the formulas say"), which marks them "to confirm" with
# the team: a correction from them replaces these numbers. GameTora's race
# mechanics agrees on the shape: 3 m/s at the gate, about 11 s from 20 to
# 25 m/s for a 1200 Power runner with no skills. ──

ASSUMED_SPEED = 1200
ASSUMED_GUTS = 1200
# Target speed per style in the early race and the late race (the mid race's
# is MID_RACE_COEFFICIENT), and acceleration per style in each.
EARLY_RACE_COEFFICIENT = {"front": 1.0, "pace": 0.978, "late": 0.938, "end": 0.931}
LATE_RACE_COEFFICIENT = {"front": 0.962, "pace": 0.975, "late": 0.994, "end": 1.0}
EARLY_ACCEL_COEFFICIENT = {"front": 1.0, "pace": 0.985, "late": 0.975, "end": 0.945}
LATE_ACCEL_COEFFICIENT = {"front": 0.996, "pace": 0.996, "late": 1.0, "end": 0.997}
# The gate: 3 m/s, and +24 m/s² of start dash until 85% of base speed.
START_SPEED = 3.0
START_DASH_ACCEL = 24.0
START_DASH_UNTIL = 0.85
# One gold accel landing as the spurt starts, the PvP norm (the owner chose
# "one accel"): 0.4 m/s² for 3 s, stretched by the course like any duration.
SPURT_ACCEL = (0.4, 3.0)
STEP_SECONDS = 0.01


def _mean(table, styles):
    values = [table[style] for style in styles or table]
    return sum(values) / len(values)


def last_spurt_speed(distance, styles=None):
    """The m/s a runner spurts at: the late race's target plus a little, plus
    Speed and Guts terms, at 1200 stats and A aptitudes."""
    base = base_speed(distance)
    from_speed = math.sqrt(500 * ASSUMED_SPEED) * 0.002
    late_target = base * _mean(LATE_RACE_COEFFICIENT, styles) + from_speed
    return (late_target + 0.01 * base) * 1.05 + from_speed + (450 * ASSUMED_GUTS) ** 0.597 * 0.0001


def _ramp_metres(speed, goal, accel_at):
    """Metres run while speeding up from `speed` to `goal`, stepping time;
    `accel_at(seconds, speed)` is the m/s² at each step."""
    seconds = metres = 0.0
    while speed < goal and seconds < 60:  # 60 s: a guard, never reached
        speed = min(goal, speed + accel_at(seconds, speed) * STEP_SECONDS)
        metres += speed * STEP_SECONDS
        seconds += STEP_SECONDS
    return metres


def spurt_ramp(distance, styles=None):
    """Metres from the late-race start until the runner reaches spurt speed,
    with one gold accel (SPURT_ACCEL) firing as it starts. About 140 m on
    Chukyo 1200; about 220 m with no accel."""
    accel = mid_race_accel() * _mean(LATE_ACCEL_COEFFICIENT, styles)
    boost, seconds = SPURT_ACCEL
    lasts = seconds * stretch(distance)
    return _ramp_metres(mid_race_speed(distance, styles), last_spurt_speed(distance, styles),
                        lambda elapsed, _speed: accel + (boost if elapsed < lasts else 0))


def start_ramp(distance, styles=None):
    """Metres from the gate until the runner reaches the early race's pace:
    the start dash to 85% of base speed, then the usual acceleration."""
    base = base_speed(distance)
    accel = mid_race_accel() * _mean(EARLY_ACCEL_COEFFICIENT, styles)
    dash_until = START_DASH_UNTIL * base
    return _ramp_metres(START_SPEED, base * _mean(EARLY_RACE_COEFFICIENT, styles),
                        lambda _elapsed, speed: accel + (START_DASH_ACCEL if speed < dash_until else 0))


def accelerating_windows(distance, styles=None):
    """[(first, last)] metres where a runner is still speeding up (rule 9):
    the late race's ramp, and the start's for a front-runner-only skill. Any
    other style's early speed skill keeps it out of Pace Down, so the start
    costs it nothing."""
    late = late_race_start(distance)
    windows = [(late, late + spurt_ramp(distance, styles))]
    if styles and set(styles) == {"front"}:
        windows.append((0.0, start_ramp(distance, styles)))
    return windows


# ── The game's numbers ──────────────────────────────────────────────────────

ACCELERATION, VELOCITY, CURRENT_SPEED_DOWN, CURRENT_SPEED_UP, RECOVERY = 31, 27, 21, 22, 9
SELF = 1  # target_type: the skill's own runner
TENTHS_OF_A_MS = 10_000  # durations and cooldowns are ten-thousandths of a second
# Random variables whose point is picked by length along their stretch.
BY_LENGTH = frozenset({
    "phase_random", "phase_firsthalf_random", "phase_laterhalf_random", "phase_firstquarter_random",
    "is_finalcorner_random", "last_straight_random", "distance_rate_after_random", "corner_random",
})
# Random variables that pick one stretch first, each as likely as the next,
# then a point along it (a teammate, 2026-11-03, for the slopes), by the course
# fact holding their stretches.
PER_STRETCH = {"straight_random": "straights", "up_slope_random": "uphills", "down_slope_random": "downhills"}
RANDOM_VARIABLES = BY_LENGTH | set(PER_STRETCH) | {"all_corner_random"}
_KIND_ORDER = ("accel", "speed", "heal", "debuff")


def effect_kinds(effects):
    """What the skill does, in a fixed order: to its own runner, accel, speed,
    heal; to others, debuff (a speed, acceleration or endurance loss)."""
    kinds = set()
    for slot in effects or []:
        for ability in slot.get("abilities", []):
            kind, value = ability.get("type"), ability.get("value", 0)
            if ability.get("target_type", SELF) != SELF:
                if value < 0 and kind in (ACCELERATION, VELOCITY, CURRENT_SPEED_DOWN, RECOVERY):
                    kinds.add("debuff")
            elif value > 0 and kind == ACCELERATION:
                kinds.add("accel")
            elif value > 0 and kind in (VELOCITY, CURRENT_SPEED_UP):
                kinds.add("speed")
            elif value > 0 and kind == RECOVERY:
                kinds.add("heal")
    return [kind for kind in _KIND_ORDER if kind in kinds]


def late_race_start(distance):
    return PHASE_STARTS[2] * distance


def is_once_per_race(effects):
    """A cooldown that outlasts every race (skill_text.ONCE_PER_RACE)."""
    slot = (effects or [{}])[0]
    return slot.get("cooldown", ONCE_PER_RACE) >= ONCE_PER_RACE


def _trigger(entry, distance):
    """(fires_at, spread): fires_at when every zone is fixed or a point, spread
    when any is random; (None, None) off the course or anywhere.

    A first metre that only its rounding took off the late-race start is put
    back on it. Zones are served to 0.1 m, so on 2,000 m one opening with the
    late race (1,333.33) reads 1,333.3, which is before it: the skill was given
    a carry window, missed rule 9's cut and, for a heal, counted as in time,
    while the same skill on 1,200 m (800.0 exactly) wasn't."""
    zones = entry["zones"] if entry["kind"] == "place" else []
    if not zones:
        return None, None
    first, late = min(zone["start"] for zone in zones), late_race_start(distance)
    if round(first, 1) == round(late, 1):
        first = late
    if {zone["kind"] for zone in zones} <= {"fixed", "point"}:
        return first, None
    return None, [first, max(zone["end"] for zone in zones)]


def _random_variable(parsed):
    """The one random variable a condition's trigger rides on, or None when
    there is none, several, or one shares its alternative with another place
    clause (then its point can land where the other clause fails)."""
    found = set()
    for clauses in parsed:
        places = [variable for variable, _, _ in clauses if classify(variable) == "place"]
        randoms = [variable for variable in places if variable in RANDOM_VARIABLES]
        if randoms and len(places) > 1:
            return None
        found.update(randoms)
    return found.pop() if len(found) == 1 else None


def _overlap(start, end, low, high):
    return max(0.0, min(end, high) - max(start, low))


# A trigger point is a 10 m stretch (uma-skill-tools' Region(start, start + 10)).
POINT_METRES = 10


def _corner_candidates(zones):
    """The corner stretches rule 8 picks from, in course order: [first, last)
    metres a point can START at (a point is POINT_METRES long, so a stretch
    ends that much before its zone does). A stretch too short for a point is
    left out, as uma-skill-tools drops it."""
    return tuple((start, end - POINT_METRES) for start, end in sorted(zones) if end - start > POINT_METRES)


def _first_point_share(candidates, low, high):
    """Rule 8's first point landing in [low, high): a stretch picked at random
    (each as likely), then a metre along it. Where a once-a-race skill fires,
    and a short-cooldown one first."""
    return sum(_overlap(start, end, low, high) / (end - start) for start, end in candidates) / len(candidates)


def _spread(candidate, mass, rows, row):
    """Add `mass`, spread evenly over [first, last) metres, to the 10 m bins of
    `rows[row]` (a dict bin -> mass)."""
    first, last = candidate
    bins = rows.setdefault(row, {})
    for index in range(math.floor(first / POINT_METRES), math.ceil(last / POINT_METRES)):
        part = _overlap(index * POINT_METRES, (index + 1) * POINT_METRES, first, last) / (last - first)
        if part > 0:
            bins[index] = bins.get(index, 0.0) + mass * part


@functools.lru_cache(maxsize=1024)
def _later_firings(candidates, gap):  # pylint: disable=too-many-locals
    """{10 m bin: the chance a short-cooldown all_corner_random skill fires
    there AFTER its first firing}, by rule 8 (bin b is metres [10b, 10b + 10)).

    The points come one after another, as uma-skill-tools places them: each
    picks a stretch at random from those still ahead (each as likely: the rest
    of the current corner after the last point, then the corners after it),
    then a metre along it. The skill fires at the first point, then at the
    first point `gap` metres (its stretched cooldown) or more after its last
    firing; the points in between are spent.

    A walk over the four points in 10 m bins (a point's own size), carrying
    the chance of each (bin of the last firing, bin of the last point) pair.
    A firing too late for the cooldown to end on a corner is dropped, its
    future holding no firing: a 30 s cooldown is over half the course, so
    that is every second firing, and the walk stays small. The first firing
    itself is _first_point_share's, exactly. Cached by stretches and gap:
    every window of one skill on one course reads the same walk."""
    last_metre = max(end for _, end in candidates)

    def metre(index):  # a bin's middle
        return (index + 0.5) * POINT_METRES

    def ahead_of(index):
        """The stretches the next point picks from, after a point in bin `index`."""
        point = metre(index)
        for position, (start, end) in enumerate(candidates):
            if start <= point < end + POINT_METRES:
                rest = [(point + POINT_METRES, end)] if point + POINT_METRES < end else []
                return rest + list(candidates[position + 1:])
        return [candidate for candidate in candidates if candidate[0] > point]

    # The first point (it always fires): rows[fired bin] = {point bin: chance}.
    rows = {}
    for candidate in candidates:
        _spread(candidate, 1 / len(candidates), rows, "first")
    rows = {index: {index: chance} for index, chance in rows["first"].items() if metre(index) + gap <= last_metre}
    later = {}
    for _ in range(TRIGGER_POINTS["all_corner_random"] - 1):
        moved = {}
        for fired, points in rows.items():
            for index, chance in points.items():
                stretches = ahead_of(index)
                for stretch_ in stretches:
                    _spread(stretch_, chance / len(stretches), moved, fired)
        rows = {}
        for fired, points in moved.items():
            for index, chance in points.items():
                if metre(index) >= metre(fired) + gap:
                    later[index] = later.get(index, 0.0) + chance
                    if metre(index) + gap <= last_metre:
                        rows.setdefault(index, {})[index] = rows.get(index, {}).get(index, 0.0) + chance
                else:
                    rows.setdefault(fired, {})[index] = rows.get(fired, {}).get(index, 0.0) + chance
    return later


def _expected_firings(entry, gap):
    """How many times a short-cooldown all_corner_random skill fires here on
    average (rule 9's count): its first firing, plus rule 8's later ones. None
    off the corners."""
    candidates = _corner_candidates((zone["start"], zone["end"]) for zone in entry["zones"])
    if not candidates:
        return None
    return 1 + sum(_later_firings(candidates, max(1, round(gap))).values())


def share_between(entry, variable, facts, low, high, gap=None):  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals,too-many-return-statements
    """The share of a random trigger landing in [low, high), by rule 2, or None.
    `gap` is a short-cooldown skill's cooldown in metres (cooldown_metres);
    None for a once-a-race skill."""
    zones = entry["zones"]
    if variable == "corner_random" and len(zones) > 1:
        return None  # several corners, one point each: not one stretch by length
    if variable == "all_corner_random":
        candidates = _corner_candidates((zone["start"], zone["end"]) for zone in zones)
        if not candidates:
            return None
        # The first point: where a once-a-race skill fires, and where a
        # short-cooldown one first does (rule 8).
        first = _first_point_share(candidates, low, high)
        if gap is None or low <= candidates[0][0]:
            # A window from the first corner on (a heal's before the spurt)
            # holds a firing exactly when it holds the first.
            return first
        # A short cooldown fires again a cooldown later. Every window asked
        # about is shorter than a cooldown, so it holds one firing at most,
        # and the shares add.
        later = _later_firings(candidates, max(1, round(gap)))
        return first + sum(chance * _overlap(index * POINT_METRES, (index + 1) * POINT_METRES, low, high) / POINT_METRES
                           for index, chance in later.items())
    if variable in BY_LENGTH:
        total = sum(zone["end"] - zone["start"] for zone in zones)
        if total <= 0:
            return None
        return sum(_overlap(zone["start"], zone["end"], low, high) for zone in zones) / total
    if variable in PER_STRETCH:
        # A stretch first, each as likely as the next, then a point along it.
        parts = []
        for straight_start, straight_end in getattr(facts, PER_STRETCH[variable]):
            for zone in zones:
                start, end = max(straight_start, zone["start"]), min(straight_end, zone["end"])
                if end > start:
                    parts.append((start, end))
        if not parts:
            return None
        return sum(_overlap(start, end, low, high) / (end - start) for start, end in parts) / len(parts)
    return None


def _share(entry, fires_at, variable, facts, window, gap=None):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """A fixed trigger's share of [low, high) is 1 or 0; a random one's by rule 2."""
    low, high = window
    if fires_at is not None:
        return 1.0 if low <= fires_at < high else 0.0
    return share_between(entry, variable, facts, low, high, gap) if variable else None


def _as_condition(clauses):
    """One parsed alternative written back as a condition, to read it alone."""
    return "&".join(f"{variable}{op}{value}" for variable, op, value in clauses)


def is_settled(variable, op, value, zone_start, distance, styles):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """Whether a not-a-place clause holds for certain by a zone's start."""
    if variable in SETTLED or variable.startswith(SETTLED_FAMILIES):
        return True
    if variable == "temptation_count" and op == "==" and value == 0:
        return True  # "not rushed so far": holds from the start unless it ever fails
    if variable == "accumulatetime" and op in (">=", ">"):
        return value * mid_race_speed(distance, styles) <= zone_start
    return False


def is_gated(parsed, zone_start, distance, styles):
    """Whether any alternative has a clause the map can't predict by the zone's start."""
    return any(
        classify(variable) == "not-a-place" and not is_settled(variable, op, value, zone_start, distance, styles)
        for clauses in parsed for variable, op, value in clauses
    )


# Two metres this close are one place (rule 10). Zones are rounded to a tenth
# and a NOT_BEFORE limit is rounded up to one, so the same spot can read 1,333.3
# in one zone and 1,333.4 in another. Places that really differ on a course are
# further apart: its corners are whole metres and its phases are sixths.
SAME_METRE = 1 / NOT_BEFORE_PER_METRE + 1e-6


def _is_certain(clauses, facts, metre, styles):
    """Whether nothing in an alternative is left to chance at `metre`, where its
    places hold: each clause is true there for certain, or was false all along."""
    for variable, op, value in clauses:
        kind = classify(variable)
        if kind == "place":
            if variable == "is_lastspurt":
                # skill_zones reads it as the late-race start, but a runner
                # short of HP may start her spurt later. Nobody has confirmed it.
                return False
            read = place_clause(facts, variable, op, value)
            if read is None or read[1] == "random":
                return False  # a place we can't read here, or a point nobody knows
        elif kind == "not-a-place":
            if not is_settled(variable, op, value, metre, facts.distance, styles):
                return False
        elif kind not in ("course", "runner", "event", "limit"):
            return False  # unconfirmed, or a variable we have never seen
    return True  # the gates (course, style, weather) are the same all race


def _precondition_decided(precondition, course, facts, metre, styles):
    """Whether a slot's precondition has been met by `metre` or never will be.

    Once met it stays met, so it's enough that it can't FIRST be met later:
    - every place where it can hold ends by then (My True Strength's mid-race
      one), whatever else it asks for; or
    - it holds for certain somewhere up to then, in each of its alternatives."""
    if not precondition:
        return True
    parsed = parse_condition(precondition)
    if not parsed:
        return False
    ways = []
    for clauses in parsed:
        alone = zones_for(_as_condition(clauses), course)
        if alone["kind"] == "never":
            continue
        # One that names no place can hold from the gate to the finish.
        zones = alone["zones"] or [{"start": 0, "end": facts.distance}]
        ways.append((clauses, [(zone["start"], zone["end"]) for zone in zones]))
    if all(end <= metre + SAME_METRE for _, stretches in ways for _, end in stretches):
        return True
    # A stretch behind the runner is judged at its last metre, since a timer
    # that only runs out after it wasn't met in it.
    return all(
        any(start <= metre + SAME_METRE and _is_certain(clauses, facts, min(end, metre), styles)
            for start, end in stretches)
        for clauses, stretches in ways
    )


def _is_instant(parsed, effects, course, entry):
    """Rule 10: whether a skill fires at `fires_at` or not at all here."""
    fires_at, _ = _trigger(entry, course.distance)
    # Without slots (an older snapshot) we can't know what must come first.
    if fires_at is None or not effects or not all(is_once_per_race([slot]) for slot in effects):
        return False
    styles = entry.get("styles")
    # _timing's own reading, so the flag and the rank can't disagree.
    if is_gated(parsed, fires_at, course.distance, styles):
        return False
    facts = CourseFacts(course)
    for clauses in parsed:
        # `entry` has the ways merged, which hides one that starts later or
        # belongs to another style. Each is read alone, and all must agree.
        alone = zones_for(_as_condition(clauses), course)
        if alone["kind"] == "never":
            continue
        if alone["kind"] != "place" or not _is_certain(clauses, facts, fires_at, alone["styles"]):
            return False
        if abs(min(zone["start"] for zone in alone["zones"]) - fires_at) > SAME_METRE:
            return False
    # With one metre for every way, it doesn't matter which slot a way is from.
    return all(_precondition_decided(slot.get("precondition"), course, facts, fires_at, styles) for slot in effects)


def _gated_share(entry, low, high):
    """A gated fixed zone's rank share: the window's by-length share of the zone
    clipped to [its start, the window's end), since every metre before the
    window is a chance to fire early and be used up (rule 1)."""
    start = min(zone["start"] for zone in entry["zones"])
    considered = sum(_overlap(zone["start"], zone["end"], start, high) for zone in entry["zones"])
    if considered <= 0:
        return 0.0
    return sum(_overlap(zone["start"], zone["end"], low, high) for zone in entry["zones"]) / considered


def needs_for(parsed, context):
    """What must hold besides the place, in skill_text's verified words; a
    clause it can't word adds one plain note. Empty when any alternative needs
    nothing more (then the skill can fire without it)."""
    others = []
    for clauses in parsed:
        kept = [f"{variable}{op}{value}" for variable, op, value in clauses if classify(variable) == "not-a-place"]
        if not kept:
            return []
        others.append("&".join(kept))
    described = describe_condition("@".join(others), context)
    phrases = list(described["all"]) + [item for alternative in described["any"] for item in alternative]
    words = [item["text"] for item in described["all"] if not item["raw"]]
    choices = [alternative for alternative in described["any"] if not any(item["raw"] for item in alternative)]
    if choices:
        # "In the lead and the runner behind within 1 length": only the first
        # phrase of a joined alternative keeps its capital.
        readable = [" and ".join([texts[0]] + [text[:1].lower() + text[1:] for text in texts[1:]])
                    for texts in ([item["text"] for item in alternative] for alternative in choices)]
        words.append(", or ".join([readable[0]] + [text[:1].lower() + text[1:] for text in readable[1:]]))
    if any(item["raw"] for item in phrases):
        words.append("Plus a condition we can't read yet")
    return words


# `order_rate_in20_continue==1`, "having stayed in the front 20% so far", and
# its `out` mirror, "behind the front 40%": a place band like `order_rate`'s.
_CONTINUE_PLACING = re.compile(r"order_rate_(in|out)(\d+)_continue")


def _band(low, high, floor, ceiling):
    """[low, high] with the open ends filled, or None when it bounds nothing."""
    low = floor if low is None or low < floor else low
    high = None if high is None or (ceiling is not None and high >= ceiling) else high
    if low == floor and high is None:
        return None
    return [low, high if high is not None else ceiling]


def _placing_of(clauses):
    """One alternative's place bounds: {"order": [first, last]} in places
    (`last` None when open, since the field size is the event's, not the
    course's) and/or {"rate": [low, high]} in percent back in the field. None
    when no clause bounds the place."""
    order, rate = [], []
    for variable, op, value in clauses:
        if variable == "order":
            order.append((op, value))
        elif variable == "order_rate":
            rate.append((op, value))
        elif (match := _CONTINUE_PLACING.fullmatch(variable)) and op == "==" and value == 1:
            share = int(match.group(2))
            rate.extend([("<=", share)] if match.group(1) == "in" else [(">=", share)])
    placing = {}
    if order:
        low, high, equal, _ = bounds(order)  # `!=` bounds nothing: left free
        band = [equal, equal] if equal is not None else _band(low, high, 1, None)
        if band:
            placing["order"] = band
    if rate:
        low, high, equal, _ = bounds(rate)
        band = [equal, equal] if equal is not None else _band(low, high, 0, 100)
        if band:
            placing["rate"] = band
    return placing or None


def placing_for(parsed, course=None):
    """Where in the field the skill must be, one band per way it can fire here
    (deduplicated), for the accels column's style pills (notes/course-map-
    feedback-plan.md, lane A). None when any live way has no place clause: then
    it can fire from anywhere in the field, the rule `needs_for` follows. With
    `course`, a way that can't fire on it (zones_for "never") is left out."""
    bands = []
    for clauses in parsed:
        if course is not None and len(parsed) > 1:
            if zones_for(_as_condition(clauses), course)["kind"] == "never":
                continue
        placing = _placing_of(clauses)
        if placing is None:
            return None
        if placing not in bands:
            bands.append(placing)
    return bands or None


def chain_for(parsed):
    """A verified "after using N skills" clause as {"counts", "at_least"}, or None."""
    for clauses in parsed:
        for variable, op, value in clauses:
            if variable in SKILL_COUNTS and op in (">=", ">"):
                return {"counts": variable.removeprefix("activate_count_"),
                        "at_least": value if op == ">=" else value + 1}
    return None


def _seconds(effects, kind):
    """The duration of the first slot doing `kind`, in seconds, or None."""
    wanted = {"speed": (VELOCITY, CURRENT_SPEED_UP), "accel": (ACCELERATION,)}.get(kind, ())
    for slot in effects or []:
        if any(ability.get("type") in wanted for ability in slot.get("abilities", [])):
            duration = slot.get("duration", 0)
            return duration / TENTHS_OF_A_MS if duration > 0 else None
    return None


def accel_strength(effects, distance):
    """The speed an accel adds over its run on a course, m/s: its acceleration
    (m/s²) times its duration there, the base stretched by distance / 1000 as
    the game does (rule 5). 0.4 for 4 s on 2,500 m is 0.4 x 10 = 4.0.

    The base duration alone made every accel's part of `useful` wrong by the
    course's stretch while the carry part (a speed, no duration) wasn't, so
    the two parts were weighed against each other wrongly on every course but
    1,000 m (team board, "Accels -> Skills", 2026-11-20: the course's length was
    left out)."""
    seconds = (_seconds(effects, "accel") or 0) * stretch(distance)
    for slot in effects or []:
        for ability in slot.get("abilities", []):
            if ability.get("type") == ACCELERATION and ability.get("target_type", SELF) == SELF:
                return ability.get("value", 0) / TENTHS_OF_A_MS * seconds
    return 0.0


# The ability types a skill's own words are shown for in the accels and speed
# lists: its acceleration and its speed, on its own runner.
_OWN_WORDS = (ACCELERATION, VELOCITY, CURRENT_SPEED_UP)


def effect_words(effects, context):
    """What the skill does to its own runner's speed, in its card's words
    ("Acceleration +0.4"): the base value, never stretched or ranked (the team,
    board "Accels -> Skills", 2026-11-20: "just show that it has 0.4 increase
    acceleration for base and 0.2 increase acceleration for inherit"). Words
    the card shows as game code (`raw`) are left out."""
    words = []
    for slot in effects or []:
        for ability in slot.get("abilities", []):
            if ability.get("type") not in _OWN_WORDS or ability.get("target_type", SELF) != SELF:
                continue
            said = ability_text(ability, context)
            if not said.get("raw") and said["text"] not in words:
                words.append(said["text"])
    return words


def speed_added(effects):
    """The target speed a skill adds to its own runner, m/s (0.35 for most golds)."""
    return _self_value(effects, VELOCITY) / TENTHS_OF_A_MS


def speed_kind(effects):
    """"current" when a skill raises its runner's current speed (type 22,
    "Current speed" in skill_text), "target" when it only raises the speed
    cap (type 27, "Velocity"), None for neither. A skill doing both counts as
    current: it speeds the runner up even while she's accelerating."""
    if _self_value(effects, CURRENT_SPEED_UP) > 0:
        return "current"
    return "target" if _self_value(effects, VELOCITY) > 0 else None


def speed_strength(effects):
    """How much a speed skill raises speed, m/s: its target speed, or its
    current speed when it raises no target speed."""
    return speed_added(effects) or _self_value(effects, CURRENT_SPEED_UP) / TENTHS_OF_A_MS


def _share_by_length(entry, low, high):
    """Rule 2's by-length share over the zones, for ranking where a variable's
    own weighting isn't confirmed."""
    total = sum(zone["end"] - zone["start"] for zone in entry["zones"])
    if total <= 0:
        return None
    return sum(_overlap(zone["start"], zone["end"], low, high) for zone in entry["zones"]) / total


def _self_value(effects, kind):
    """The first self-targeted ability of `kind`'s value, in its game unit
    (ten-thousandths), or 0."""
    for slot in effects or []:
        for ability in slot.get("abilities", []):
            if ability.get("type") == kind and ability.get("target_type", SELF) == SELF:
                return ability.get("value", 0)
    return 0


def carry_window(effects, distance, styles=None):
    """[first, last) metres where a speed skill must fire to carry its speed
    into the late race, or None when no point does.

    A teammate, 2026-11-03: carrying speed over comes down to target speed. A skill
    giving target speed alone needs time to reach it, so it must fire early
    enough to get there before the late race starts, and is useless closer in;
    one that also gives current speed or acceleration still helps right up to
    the late-race start."""
    seconds = _seconds(effects, "speed")
    if seconds is None:
        return None
    speed = mid_race_speed(distance, styles)
    late = late_race_start(distance)
    first = late - seconds * stretch(distance) * speed
    mixed = _self_value(effects, CURRENT_SPEED_UP) > 0 or _self_value(effects, ACCELERATION) > 0
    # The seconds a target-speed-only skill takes to reach its new speed.
    reach = 0 if mixed else _self_value(effects, VELOCITY) / TENTHS_OF_A_MS / mid_race_accel()
    last = late - reach * speed
    return (first, last) if last > first else None


def proc_window(effects, distance, styles=None):
    """[first, last) metres where an accel lands well: early enough that it
    still runs ACCEL_LEFT_AT_SPURT seconds into the late race, at the latest
    PROC_LATE_EDGE metres after the late-race start. None without a duration."""
    seconds = _seconds(effects, "accel")
    if seconds is None:
        return None
    late = late_race_start(distance)
    before = max(0.0, seconds * stretch(distance) - ACCEL_LEFT_AT_SPURT) * mid_race_speed(distance, styles)
    return late - before, late + PROC_LATE_EDGE


def cooldown_metres(effects, distance, styles=None):
    """The metres a runner covers while a skill cools down: its cooldown,
    stretched by the course, at the mid-race speed of its styles (rule 5)."""
    seconds = (effects or [{}])[0].get("cooldown", ONCE_PER_RACE) / TENTHS_OF_A_MS
    return seconds * stretch(distance) * mid_race_speed(distance, styles)


def repeats_for(parsed, effects, facts, styles=None):
    """How many times a short-cooldown skill on several random points can fire
    here: the most points that sit a cooldown apart on its stretches. None
    for a once-a-race skill, or where its points aren't known."""
    if is_once_per_race(effects):
        return None
    variables = {variable for clauses in parsed for variable, _, _ in clauses}
    variable = next((name for name in TRIGGER_POINTS if name in variables), None)
    points = TRIGGER_POINTS.get(variable) if variable else None
    if not points:
        return None
    gap = cooldown_metres(effects, facts.distance, styles)
    stretches = ([(start, end) for start, end, _ in facts.corners] if variable == "all_corner_random"
                 else facts.straights)
    count, earliest = 0, 0.0
    for start, end in sorted(stretches):
        while count < points and max(start, earliest) < end:
            count += 1
            earliest = max(start, earliest) + gap
    return count


def verdict_for(condition, effects, course, entry, context):  # pylint: disable=too-many-branches
    """The verdict fields for one skill on one course (the module docstring).
    `entry` is its zones_for result; `context` a skill_text.TextContext."""
    out = {}
    kinds = effect_kinds(effects)
    if kinds:
        out["effects"] = kinds
    if "speed" in kinds:
        out["speed_kind"] = speed_kind(effects)
    if "accel" in kinds or "speed" in kinds:
        words = effect_words(effects, context)
        if words:
            out["effect_words"] = words
    parsed = parse_condition(condition) if condition else None
    if not parsed:
        return out
    needs = needs_for(parsed, context)
    if needs:
        out["needs"] = needs
    placing = placing_for(parsed, course)
    if placing:
        out["placing"] = placing
    chain = chain_for(parsed)
    if chain:
        out["chain"] = chain
        bound = CHAIN_BOUNDS.get(chain["counts"])
        if entry["kind"] == "anywhere" and bound is not None:
            # Rule 7: set off by skills of one phase, so it can't fire before it.
            entry = {**entry, "kind": "place",
                     "zones": [{"start": round(bound * course.distance, 1), "end": course.distance, "kind": "fixed"}]}
            out.update(kind=entry["kind"], zones=entry["zones"])
    if any(classify(variable) == "unconfirmed" for clauses in parsed for variable, _, _ in clauses):
        out["unreadable"] = True
        return out
    # A skill that can't fire here gets no paths. _paths reads zones off the
    # condition again, which can have places here when only the precondition
    # rules the skill out (skill_zones.live_slots). _timing reads `entry`, so
    # it already says nothing for a `never` one.
    paths = _paths(parsed, kinds, effects, course, context) if entry["kind"] != "never" else None
    if paths is not None:
        out["paths"] = paths
        out.update(_summary(paths, course))
        return out
    out.update(_timing(parsed, kinds, effects, course, entry))
    if _is_instant(parsed, effects, course, entry):
        out["instant"] = True
    if "speed" in kinds and entry["kind"] == "anywhere":
        # Rule 9: no place, so no share to cut (Uma Stan: near 3 runners
        # after 5 s, which for most of the field is the early race).
        strength = round(speed_strength(effects), 3)
        out["speed_rank"] = {"useful": strength, "speed": strength, "carry": 0.0}
    return out


def _paths(parsed, kinds, effects, course, context):
    """Rule 7: one verdict per way of firing, when the live ways need different
    things; None when they don't (then one merged verdict stands)."""
    if len(parsed) < 2:
        return None
    paths = []
    for clauses in parsed:
        entry = zones_for(_as_condition(clauses), course)
        if entry["kind"] == "never":
            continue
        path = {"zones": entry["zones"]}
        needs = needs_for([clauses], context)
        if needs:
            path["needs"] = needs
        placing = placing_for([clauses])
        if placing:
            path["placing"] = placing
        if any(classify(variable) == "unconfirmed" for variable, _, _ in clauses):
            path["unreadable"] = True
        else:
            path.update(_timing([clauses], kinds, effects, course, entry))
        paths.append(path)
    if len(paths) < 2 or len({tuple(path.get("needs", [])) for path in paths}) < 2:
        return None
    return paths


def _summary(paths, course):
    """The top-level fields over the paths: the whole stretch they cover, the
    best path's rank; no odds or shares, since those differ by path."""
    out = {}
    placed = [path for path in paths if "fires_at" in path or "spread" in path]
    firsts = [path["fires_at"] if "fires_at" in path else path["spread"][0] for path in placed]
    lasts = [path["fires_at"] if "fires_at" in path else path["spread"][1] for path in placed]
    if firsts:
        out["spread"] = [min(firsts), max(lasts)]
        late = late_race_start(course.distance)
        spurts = [path["spurt"] for path in paths if "spurt" in path]
        if spurts:
            out["spurt"] = {"from": round(min(firsts) - late), "to": round(max(lasts) - late)}
            ranked = [spurt for spurt in spurts if "useful" in spurt]
            if ranked:
                best = max(ranked, key=lambda spurt: spurt["useful"])
                out["spurt"]["useful"] = best["useful"]
                for part in ("accel", "carry"):
                    if part in best:
                        out["spurt"][part] = best[part]
    speed_ranks = [path["speed_rank"] for path in paths if "speed_rank" in path]
    if speed_ranks:
        out["speed_rank"] = max(speed_ranks, key=lambda rank: rank["useful"])
    if all(path.get("unreadable") for path in paths):
        out["unreadable"] = True
    return out


def _timing(parsed, kinds, effects, course, entry):  # pylint: disable=too-many-locals
    """The timing fields: where it fires, and against the late-race start
    (one share function over every window, so the locals are the windows)."""
    out = {}
    fires_at, spread = _trigger(entry, course.distance)
    if fires_at is None and spread is None:
        return out
    if fires_at is not None:
        out["fires_at"] = round(fires_at)
    else:
        out["spread"] = [round(spread[0]), round(spread[1])]
    facts = CourseFacts(course)
    late = late_race_start(course.distance)
    variable = _random_variable(parsed)
    styles = entry.get("styles")
    # Rule 8: a short cooldown's points are spent while it cools down.
    gap = None if is_once_per_race(effects) else cooldown_metres(effects, course.distance, styles)
    gated = fires_at is not None and is_gated(parsed, fires_at, course.distance, styles)

    def share(window):
        return _share(entry, fires_at, variable, facts, window, gap)

    def landing_share(window):
        """The share of the trigger landing in a window, for ranking: a gated
        fixed zone by rule 1's clipped share; by length where a random
        variable's weighting isn't known, so every skill still gets an order."""
        if gated:
            return _gated_share(entry, *window)
        known = share(window)
        return known if known is not None or fires_at is not None else _share_by_length(entry, *window)

    repeats = repeats_for(parsed, effects, facts, styles)
    if repeats and repeats > 1:
        out["repeats"] = repeats
    # Rule 9's count: the most it can fire (`repeats`, the words) is not how
    # often it does; rule 8's walk gives the average where it's known.
    times = _expected_firings(entry, gap) if gap is not None and variable == "all_corner_random" else None
    carry_rank = 0.0
    window = carry_window(effects, course.distance, styles) if "speed" in kinds else None
    first_metre = fires_at if fires_at is not None else spread[0]
    # A trigger wholly at or after the late-race start has nothing to carry
    # into it (the skill pass, bug A2): no band, no share, no carry words.
    # Drawing the band anyway put a "Carry-over window" under every
    # final-straight unique (Victoria por plancha, board 2026-11-05).
    if window is not None and first_metre < late:
        # The band the map draws, and the share landing in it. A trigger wholly
        # before the band keeps it: the client words that "Ends before the late race".
        out["carry_window"] = [round(window[0]), round(window[1])]
        # What it carries, for the accels column's words: the target speed it
        # adds and how long it runs here (owner, 2026-11-04).
        out["carry_speed"] = round(speed_added(effects), 2)
        out["carry_seconds"] = round((_seconds(effects, "speed") or 0) * stretch(course.distance), 1)
        if share(window) is not None:
            out["carry"] = round(share(window), 2)
        carry_rank = landing_share(window) or 0.0
    if "accel" in kinds or "speed" in kinds:
        first, last = (fires_at, fires_at) if fires_at is not None else spread
        out["spurt"] = {"from": round(first - late), "to": round(last - late)}
        window = proc_window(effects, course.distance, styles) if "accel" in kinds else None
        if window is not None:
            odds = share(window)
            if odds is not None:
                out["spurt"]["odds"] = round(odds, 2)
            # How useful at the spurt start, for ordering: the share landing
            # well times the speed its acceleration adds, plus the share its
            # speed carries into the late race times that speed (the owner,
            # 2026-11-03: carry-over is prized, Tamamo's unique does both).
            accel_part = (landing_share(window) or 0) * accel_strength(effects, course.distance)
            carry_part = carry_rank * speed_added(effects)
            out["spurt"]["useful"] = round(accel_part + carry_part, 3)
            # The two parts, shown as chips on the accels column (owner, 2026-11-04).
            out["spurt"]["accel"] = round(accel_part, 3)
            out["spurt"]["carry"] = round(carry_part, 3)
    if "speed" in kinds:
        count = repeats if times is None else times
        out["speed_rank"] = _speed_rank(effects, course.distance, styles, landing_share, carry_rank, count)
    if "heal" in kinds and share((0, late)) is not None:
        out["before_spurt"] = round(share((0, late)), 2)
    return out


def _speed_rank(effects, distance, styles, landing_share, carry_rank, times):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """Rule 9's score and its parts. The speed part is the speed added, times
    how often it fires (`times`), cut by the share landing while the runner is speeding up (a
    target-speed skill only); the carry part is the accel's, uncut, since a
    trigger in the carry window lies before the late race's ramp."""
    accelerating = 0.0
    if speed_kind(effects) == "target":
        accelerating = min(1.0, sum(landing_share(window) or 0 for window in accelerating_windows(distance, styles)))
    speed_part = speed_strength(effects) * (1 if times is None else times) * (1 - accelerating)
    carry_part = carry_rank * speed_added(effects)
    out = {"useful": round(speed_part + carry_part, 3), "speed": round(speed_part, 3), "carry": round(carry_part, 3)}
    if accelerating > 0:
        out["accelerating"] = round(accelerating, 2)
    return out
