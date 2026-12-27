"""
A site banner's full pool, from the game's own files: every card it can give
and the chance of each. The planner's pull simulator rolls it
(notes/pull-simulator-plan.md, "A second pass"; GET /gacha-pools/...).

gacha_pools.json is in both snapshots, written by extract_gacha_pools in
scripts/extract_master_snapshot.py (which documents every field) and refreshed
by the daily masterdata check. JP's file has the banners still to come here;
the two clients share banner ids, and Global's pool wins where it has one.

NO MODEL, for the reason in team_trials_rules.py: a pool is only ever read
whole, one at a time. The files stay in memory as they are written, each pool a
short list of what changed since the last, because the 570 of them written out
would be about 100,000 ids. One pool is built from the changes when asked for.

THE MATCH. A banner of the same kind on the same day, JP's or Global's once it
is confirmed, featuring exactly the same ★3s or SSRs. A "10 Select 2" banner's
pool names none of its ten, so there it is the only select pool that day, and
the ten join it. Anything else (a banner with no pool, one that merges two of
the game's, one whose cards an editor hasn't entered) has none: never a guess.
"""

import datetime
import json
from functools import lru_cache

from calculatorapi.game_data_sources import SNAPSHOT_DIR

JP_DIR = SNAPSHOT_DIR.parent / "jp_snapshot"
FILE = "gacha_pools.json"
UMA, SUPPORT = "uma", "support"
TOP_RARITY = 3
MILLION = 1_000_000
JST = datetime.timezone(datetime.timedelta(hours=9))


def _read(directory):
    """One client's banners, or none: a missing file means no pools, and the
    simulator then rolls the featured cards alone."""
    path = directory / FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


@lru_cache(maxsize=1)
def _files():
    """(JP's banners, Global's), read once per process: they change only with a deploy."""
    return _read(JP_DIR), _read(SNAPSHOT_DIR)


@lru_cache(maxsize=1)
def names():
    """{game id: the character's name} for every outfit and card in either
    file, Global's English first. Read only for a card the site has no row for."""
    found = {}
    for directory in (JP_DIR, SNAPSHOT_DIR):
        for file in ("cards.json", "support_cards.json"):
            path = directory / file
            if path.is_file():
                found.update((row["id"], row["chara_name"]) for row in json.loads(path.read_text(encoding="utf-8")))
    return found


def _cards(banners, kind, banner_id):
    """{game id: rarity} of one banner's pool, from the changes up to it. None when it isn't there."""
    cards = {}
    for banner in banners:
        if banner["card_type"] != kind:
            continue
        for card in banner["drop"]:
            del cards[card]
        for rarity, added in banner["add"].items():
            cards.update(dict.fromkeys(added, int(rarity)))
        if banner["id"] == banner_id:
            return cards
    return None


def _on_day(banners, kind, day, zone):
    """The banners of a kind that start on `day`, read in `zone`."""
    if day is None:
        return []
    return [
        banner for banner in banners
        if banner["card_type"] == kind and banner["start"]
        and datetime.datetime.fromisoformat(banner["start"]).astimezone(zone).date() == day
    ]


def _utc_day(instant):
    return instant.astimezone(datetime.timezone.utc).date() if instant else None


def find_pool(kind, timeline, top_cards, select):
    """
    The pool of a site banner, or None:
    {"id", "odds": {rarity: chance}, "featured": {game id: chance}, "cards": {game id: rarity}}.

    `top_cards` is the game ids of its ★3s or SSRs, `select` whether players
    pick from them. A timeline's `jp_start_date` holds the JP day at 22:00 UTC,
    so the game's instant is read in Japan time (rate_up_import's rule).
    """
    top_cards = set(top_cards)
    if not top_cards or None in top_cards:
        return None
    jp, own = _files()
    candidates = _on_day(jp, kind, _utc_day(timeline.jp_start_date), JST)
    candidates += _on_day(own, kind, _utc_day(timeline.global_start_date), datetime.timezone.utc)
    found = {}
    for banner in candidates:
        if banner["select"] != select:
            continue
        # Global's pool where it has the banner, whichever file the day was found in.
        for source in (own, jp):
            cards = _cards(source, kind, banner["id"])
            if cards is not None:
                break
        entry = next(other for other in source if other["id"] == banner["id"])
        featured = {card: chance / MILLION for card, chance in entry["featured"]}
        if select:
            cards.update(dict.fromkeys(top_cards, TOP_RARITY))
        elif {card for card in featured if cards[card] == TOP_RARITY} != top_cards:
            continue
        found[banner["id"]] = {
            "id": banner["id"],
            "odds": {rarity: chance / MILLION for rarity, chance in enumerate(entry["odds"], start=1)},
            "featured": featured,
            "cards": cards,
        }
    return found.popitem()[1] if len(found) == 1 else None
