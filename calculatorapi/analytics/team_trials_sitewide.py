"""
Team Trials across every player (notes/team-trials-plan-2.md, gated add-ons 7
and 8, built at the owner's word of 2026-12-17). Two tallies the Rankings
page's Team Trials tab reads beside analytics/team_trials.tally():

  match_tally()     from stored matches (TeamTrialsMatchRunner): each uma's
                    average score per race, and how often each skill fires
                    when a runner carries it
  training_tally()  from the veterans players run: the support cards in their
                    decks and their parents, overall, per race and per uma

COUNTS, NEVER SENT. Like every Rankings payload these are built with counts
(the week's snapshot keeps them); rankings_shares.team_trials_shares turns
them into averages, rates and shares before anything leaves the server.

NO FLOOR (owner, 2026-12-17: "minimum player count doesn't matter"). Every
row is kept. What stops one lucky run from topping a list is the ORDER, not a
floor: the shares put an average from few runs under the ones from many, with
trust marks, the way CM Runs' win rates are sent (rankings_shares.run_shares).

THE GAME'S IDS ARE MAPPED HERE. A stored runner's skills and a veteran's deck
and lineage hold the game's ids; the page draws by the site's. Each is mapped
once per build (Skill / SupportCard / Uma `game_id`), and an id the site does
not have is left out. Skills map through Skill.objects.on_global(), the team
builder's catalogue, so the page can draw every skill it is sent.

WHICH VETERANS "TRAIN WITH WHAT". A veteran a player fields: linked to a slot
of a non-staff CURRENT lineup, or linked to a runner of a stored match. Each
is counted ONCE (per race she runs in, and once overall), however many
matches she ran, so one player who stores many matches is still one deck.
Plans (TeamTrialsPlannedRunner) are left out: they say what people mean to
train, and the tab is about what they run. A hand-typed veteran has no game
data, so a card's share is out of the veterans WITH a deck and a parent's out
of those with a lineage.

A RACE WITH NO REPLAY. A stored runner's `fired` is [] both when nothing fired
and when the file had no replay for her race, and the server cannot tell the
two apart from one runner. A race of a match counts toward fire rates only
when one of its three runners fired something; a race where all three fired
nothing is read as a race with no replay, never as three misses.

Staff are left out, as everywhere in this package. AGGREGATES ONLY: nothing
here returns a match, a veteran or anything of an account.
"""

from collections import Counter, defaultdict
from itertools import groupby

from django.db.models import Q

from ..models import (
    Skill, SupportCard, TeamTrialsLineupKind, TeamTrialsMatchRunner, TeamTrialsRace, TeamTrialsSlot, TrainedUma,
    Uma,
)

RACES = tuple(TeamTrialsRace.values)
# A veteran's two parents in her game object (succession_chara_array).
PARENT_POSITIONS = (10, 20)
# An uma's own deck and parents, as an opened row shows them: the top few.
UMA_CARDS_TOP = 6
UMA_PARENTS_TOP = 4


def _most_first(counter):
    """(id, count), most first, ties to the lower id so the order is stable."""
    return sorted(counter.items(), key=lambda item: (-item[1], item[0]))


def _whole(value):
    """`value` if it is a whole number (and not a bool), else None."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# ── Matches ──────────────────────────────────────────────────────────────────


def match_tally():
    """Every non-staff stored runner, counted. Two queries.

    {
      "replayed": runners in a race with a replay (fire rates' runners)
      "skills":   [{"skill", "carried", "fired"}] most carried first
      "by_race":  {race: {"umas": [{"uma", "runs", "total"}] most runs first,
                          "replayed", "skills"}}
    }

    `total` is the sum of her scores as the game shows them (Victory and the
    bonuses in), so total / runs is her average. A runner whose outfit the
    site doesn't have yet (no uma) scores nothing here.
    """
    # ONE PASS, ONE RACE OF ONE MATCH AT A TIME. A runner row carries her two
    # skill lists (about 2.7 KB in Python), so holding every row at once grew
    # with every stored match: some 270 MB at 100,000 runners, on a 0.5 GB
    # web container. Rows stream in (match, race) order and only one race's
    # three runners are held, the most the replay check needs.
    skill_ids = dict(Skill.objects.on_global().exclude(game_id=None).values_list("game_id", "id"))
    races = {race: _RaceRuns() for race in RACES}
    rows = (
        TeamTrialsMatchRunner.objects.filter(match__user__is_staff=False)
        .order_by("match_id", "race")
        .values_list("match_id", "race", "uma_id", "score", "skills", "fired")
        .iterator(chunk_size=2000)
    )
    for (_, race), group in groupby(rows, key=lambda row: (row[0], row[1])):
        group = list(group)
        counts = races[race]
        replayed = any(fired for *_, fired in group)
        for _, _, uma_id, score, skills, fired in group:
            if uma_id is not None:
                counts.runs[uma_id] += 1
                counts.totals[uma_id] += score
            if replayed:
                counts.add_skills(
                    {skill_ids[game_id] for game_id in _carried_ids(skills) if game_id in skill_ids},
                    {skill_ids[game_id] for game_id in _ids(fired) if game_id in skill_ids},
                )

    everywhere = _RaceRuns()
    for counts in races.values():
        everywhere.replayed += counts.replayed
        everywhere.carried.update(counts.carried)
        everywhere.fired.update(counts.fired)
    return {
        "replayed": everywhere.replayed,
        "skills": everywhere.skill_rows(),
        "by_race": {race: counts.rows() for race, counts in races.items()},
    }


class _RaceRuns:
    """One race's stored runners, counted: her runs and her scores' sum per
    uma, and per skill how many runners in a replayed race carried it and,
    of those, fired it."""

    def __init__(self):
        self.runs, self.totals = Counter(), Counter()
        self.carried, self.fired = Counter(), Counter()
        self.replayed = 0

    def add_skills(self, held, went):
        self.replayed += 1
        self.carried.update(held)
        # Counted only where she also carries it: a fire rate is out of carriers.
        self.fired.update(went & held)

    def skill_rows(self):
        return [
            {"skill": skill, "carried": count, "fired": self.fired[skill]} for skill, count in _most_first(self.carried)
        ]

    def rows(self):
        return {
            "umas": [{"uma": uma, "runs": count, "total": self.totals[uma]} for uma, count in _most_first(self.runs)],
            "replayed": self.replayed,
            "skills": self.skill_rows(),
        }


def _ids(values):
    """The whole numbers in a stored list (`fired`), anything else passed over."""
    return {value for value in values if _whole(value) is not None} if isinstance(values, list) else set()


def _carried_ids(skills):
    """The skill ids in a stored `skills` list ([[id, level], ...])."""
    if not isinstance(skills, list):
        return set()
    return {
        entry[0] for entry in skills
        if isinstance(entry, list) and entry and _whole(entry[0]) is not None
    }


# ── Veterans ─────────────────────────────────────────────────────────────────


def training_tally():
    """The decks and parents of every veteran players field, counted. Five
    queries at most (two for which veterans and where, one for their deck
    and lineage, one each to map cards and parents).

    {
      "decks", "lineages", "cards": [{"card", "veterans"}],
      "parents": [{"uma", "veterans"}]          every fielded veteran
      "by_race": {race: the same four}          the veterans run in that race
      "by_uma":  [{"uma", "decks", "lineages",
                   "cards", "parents"}]          each uma's own veterans, her top
                                                UMA_CARDS_TOP cards and
                                                UMA_PARENTS_TOP parents
    }

    `decks` counts the veterans with a deck, `lineages` those with a parent:
    the wholes a card's and a parent's shares are out of.
    """
    races = _fielded_races()
    overall, by_race, by_uma = _Tally(), defaultdict(_Tally), defaultdict(_Tally)
    for veteran_id, uma_id, deck, lineage in _builds(races):
        overall.add(deck, lineage)
        by_uma[uma_id].add(deck, lineage)
        for race in races.get(veteran_id, ()):
            by_race[race].add(deck, lineage)

    return {
        **overall.rows(),
        "by_race": {race: by_race[race].rows() for race in RACES},
        "by_uma": [
            {"uma": uma, **tally.rows(UMA_CARDS_TOP, UMA_PARENTS_TOP)}
            for uma, tally in sorted(by_uma.items())
            if tally.decks or tally.lineages
        ],
    }


class _Tally:
    """Veterans' decks and lineages, counted: a card once per deck, a parent
    once per veteran."""

    def __init__(self):
        self.decks = self.lineages = 0
        self.cards, self.parents = Counter(), Counter()

    def add(self, deck, lineage):
        if deck:
            self.decks += 1
            self.cards.update(deck)
        if lineage:
            self.lineages += 1
            self.parents.update(lineage)

    def rows(self, cards_top=None, parents_top=None):
        return {
            "decks": self.decks,
            "lineages": self.lineages,
            "cards": [{"card": card, "veterans": count} for card, count in _most_first(self.cards)[:cards_top]],
            "parents": [{"uma": uma, "veterans": count} for uma, count in _most_first(self.parents)[:parents_top]],
        }


def _builds(races):
    """(veteran id, uma id, {card ids}, {parent uma ids}) for every fielded
    veteran, by the SITE's ids. Three queries: her deck and lineage (only
    those two keys of her game object, never all of it), and one each to map
    the game's card and outfit ids. None when nobody is fielded. A lineage
    with its sparks is some 20 KB in Python, so the rows stream in and only
    the ids are kept."""
    if not races:
        return []
    fielded = Q(id__in=_slot_veterans().values("trained_uma_id")) | Q(
        id__in=_run_veterans().values("trained_uma_id")
    )
    rows = [
        (veteran_id, uma_id, _deck_ids(deck), _parent_ids(lineage))
        for veteran_id, uma_id, deck, lineage in TrainedUma.objects.filter(fielded).values_list(
            "id", "uma_id", "game_data__support_card_list", "game_data__succession_chara_array",
        ).iterator(chunk_size=500)
    ]
    card_ids = set().union(*(cards for _, _, cards, _ in rows))
    parent_ids = set().union(*(parents for _, _, _, parents in rows))
    cards = dict(SupportCard.objects.filter(game_id__in=card_ids).values_list("game_id", "id")) if card_ids else {}
    umas = dict(Uma.objects.filter(game_id__in=parent_ids).values_list("game_id", "id")) if parent_ids else {}
    return [
        (
            veteran_id, uma_id,
            {cards[card] for card in deck if card in cards},
            {umas[parent] for parent in lineage if parent in umas},
        )
        for veteran_id, uma_id, deck, lineage in rows
    ]


def _slot_veterans():
    return TeamTrialsSlot.objects.filter(
        lineup__user__is_staff=False, lineup__kind=TeamTrialsLineupKind.CURRENT, trained_uma__isnull=False,
    )


def _run_veterans():
    return TeamTrialsMatchRunner.objects.filter(match__user__is_staff=False, trained_uma__isnull=False)


def _fielded_races():
    """{veteran id: {races she runs in}}, from current lineups and stored matches. Two queries."""
    races = defaultdict(set)
    for queryset in (_slot_veterans(), _run_veterans()):
        for veteran_id, race in queryset.values_list("trained_uma_id", "race"):
            races[veteran_id].add(race)
    return races


def _deck_ids(deck):
    """The game's card ids in a veteran's `support_card_list`, as a set (a
    card once per deck). Nothing about the shape is trusted: it came from the
    player's file (trained_umas.spark_names reads the same way)."""
    if not isinstance(deck, list):
        return set()
    return {
        row["support_card_id"] for row in deck
        if isinstance(row, dict) and _whole(row.get("support_card_id")) is not None
    }


def _parent_ids(lineage):
    """The game's outfit ids of a veteran's two parents (positions 10 and 20
    of `succession_chara_array`; 11, 12, 21 and 22 are grandparents)."""
    if not isinstance(lineage, list):
        return set()
    return {
        row["card_id"] for row in lineage
        if isinstance(row, dict)
        and row.get("position_id") in PARENT_POSITIONS
        and _whole(row.get("card_id")) is not None
    }
