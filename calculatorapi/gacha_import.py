"""
The banner-id half of import_game_data: the snapshot's gachas.json into
GameGacha, and each normal banner tied to the site's banner for it
(notes/pull-history-plan.md, PR 1).

WHAT THE IMPORT OWNS, AND WHAT IT NEVER TOUCHES:

  overwrites  GAME_COLUMNS, on every row the file has; a missing row is created
  fills       the link to the site's banner, only while BOTH links are blank,
              so one an editor set (or corrected) stays
  never       deletes a row, changes a filled link, or creates a site banner

THE MATCH, for a normal banner (`rate_up`) that has a start. The site's
banners of the same kind whose confirmed Global start is on the same UTC day,
then:

  1. The ONE that holds every card the game rates up. Two banners of a kind
     can share a day (the launch pool and T.M. Opera O, 2025-06-26); their
     cards tell them apart.
  2. Otherwise the ONLY banner of that kind that day, unless another game
     banner already has it. The report names these.

Anything else is reported, never guessed. Measured on 2026-12-26 against the
live site's 151 past banners: 149 by their cards, 2 by the day, and 2 of the
game's (July 13 to 16, 2025) that the site has no banner for.

A linked banner that doesn't list a card the game rates up is reported on
every run: it usually means an editor picked another version of a character.
"""

import datetime

from calculatorapi.models import (
    BannerSupport,
    BannerUma,
    GachaCardType,
    GachaKind,
    GameGacha,
    SupportsOnSupportBanner,
    UmasOnUmaBanner,
)

GAME_COLUMNS = ("card_type", "kind", "title", "starts_at", "ends_at", "once_only", "pull_cost", "daily_cost",
                "featured")
LINKS = {GachaCardType.UMA: "banner_uma_id", GachaCardType.SUPPORT: "banner_support_id"}


def _instant(text):
    return datetime.datetime.fromisoformat(text) if text else None


def game_values(gacha):
    """The columns the game owns, from one entry of gachas.json."""
    return {
        "card_type": gacha["card_type"],
        # A kind this code has no name for yet is still a banner.
        "kind": gacha["kind"] if gacha["kind"] in GachaKind.values else GachaKind.OTHER,
        "title": gacha["title"],
        "starts_at": _instant(gacha["start"]),
        "ends_at": _instant(gacha["end"]),
        "once_only": gacha["once"],
        "pull_cost": gacha["pull_cost"],
        "daily_cost": gacha["daily_cost"],
        # A banner that marks its whole ★3 pool features nothing.
        "featured": [] if gacha["whole_pool"] else gacha["rate_ups"],
    }


class _SiteBanners:
    """The site's banners: which start on a day, and which cards each holds."""

    def __init__(self):
        self.names, self.cards, self.by_day = {}, {}, {}
        for kind, model, junction in (
            (GachaCardType.UMA, BannerUma, UmasOnUmaBanner.objects.values_list("banner_uma_id", "uma__game_id")),
            (GachaCardType.SUPPORT, BannerSupport, SupportsOnSupportBanner.objects.values_list(
                "banner_support_id", "support_card__game_id")),
        ):
            for pk, name, start in model.objects.values_list("id", "name", "banner_timeline__global_start_date"):
                self.names[kind, pk] = name
                self.cards[kind, pk] = set()
                if start is not None:
                    day = start.astimezone(datetime.timezone.utc).date()
                    self.by_day.setdefault((kind, day), []).append(pk)
            for pk, game_id in junction:
                if game_id is not None:
                    self.cards[kind, pk].add(game_id)

    def on_day_of(self, gacha):
        start = _instant(gacha["start"])
        if start is None:
            return []
        return self.by_day.get((gacha["card_type"], start.astimezone(datetime.timezone.utc).date()), [])

    def by_cards(self, gacha):
        """The one banner that day holding every rate-up, or None."""
        wanted = set(gacha["rate_ups"])
        found = [pk for pk in self.on_day_of(gacha) if wanted and wanted <= self.cards[gacha["card_type"], pk]]
        return found[0] if len(found) == 1 else None

    def by_day_alone(self, gacha, taken):
        """The only banner of the kind that day, unless it is taken, or None."""
        found = self.on_day_of(gacha)
        return found[0] if len(found) == 1 and (gacha["card_type"], found[0]) not in taken else None


def _links(gachas, rows, banners):
    """({game id: site banner id} to fill, the ids matched by the day alone)."""
    open_ones = [
        gacha for gacha in gachas
        if gacha["kind"] == GachaKind.RATE_UP and gacha["start"] and not (
            gacha["id"] in rows and (rows[gacha["id"]].banner_uma_id or rows[gacha["id"]].banner_support_id)
        )
    ]
    taken = {(GachaCardType.UMA, row.banner_uma_id) for row in rows.values()}
    taken |= {(GachaCardType.SUPPORT, row.banner_support_id) for row in rows.values()}
    links = {}
    # Cards first for every banner, so a match by the day alone can't take a
    # banner that another game banner has the cards for.
    for gacha in open_ones:
        banner_id = banners.by_cards(gacha)
        if banner_id is not None:
            links[gacha["id"]] = banner_id
            taken.add((gacha["card_type"], banner_id))
    by_day = []
    for gacha in open_ones:
        if gacha["id"] in links:
            continue
        banner_id = banners.by_day_alone(gacha, taken)
        if banner_id is not None:
            links[gacha["id"]] = banner_id
            taken.add((gacha["card_type"], banner_id))
            by_day.append(gacha["id"])
    return links, by_day


def plan_gachas(gachas):
    """What a run would write, without writing anything."""
    plan = {"label": "game banners", "gachas": True, "changed": [], "created": [], "unchanged": 0,
            "linked": 0, "by_day": [], "unlinked": [], "other_cards": []}
    if not gachas:
        return plan
    rows = GameGacha.objects.in_bulk()
    banners = _SiteBanners()
    links, by_day = _links(gachas, rows, banners)
    for gacha in gachas:
        link = LINKS[gacha["card_type"]]
        values = game_values(gacha)
        if gacha["id"] in links:
            values[link] = links[gacha["id"]]
        row = rows.get(gacha["id"])
        if row is None:
            plan["created"].append(GameGacha(id=gacha["id"], **values))
        else:
            diff = {column: value for column, value in values.items() if getattr(row, column) != value}
            if diff:
                plan["changed"].append((row, diff))
            else:
                plan["unchanged"] += 1
        if gacha["kind"] != GachaKind.RATE_UP:
            continue
        banner_id = links.get(gacha["id"]) or (getattr(row, link) if row else None)
        if banner_id is None:
            plan["unlinked"].append(f"{gacha['id']} {gacha['title']} ({(gacha['start'] or 'no date')[:10]})")
            continue
        plan["linked"] += 1
        name = banners.names[gacha["card_type"], banner_id]
        if gacha["id"] in by_day:
            plan["by_day"].append(f"{gacha['id']} is {name!r}")
        missing = set(gacha["rate_ups"]) - banners.cards[gacha["card_type"], banner_id]
        if missing and not gacha["whole_pool"]:
            plan["other_cards"].append(
                f"{gacha['id']} rates up {', '.join(map(str, sorted(missing)))}, which {name!r} doesn't list"
            )
    return plan


def report_lines(plan, dry_run):
    """The import's report for this plan, as (text, is_warning) pairs."""
    lines = [(
        f"\ngame banners: {'would update' if dry_run else 'updating'} {len(plan['changed'])}, "
        f"{'would create' if dry_run else 'creating'} {len(plan['created'])}, "
        f"already current {plan['unchanged']}; {plan['linked']} tied to a site banner", False,
    )]
    lines += [(f"    matched by the day alone: {line}", True) for line in plan["by_day"]]
    lines += [(f"    other cards: {line}", True) for line in plan["other_cards"]]
    lines += [(f"    no site banner: {line}", True) for line in plan["unlinked"]]
    return lines


def write_gachas(plan):
    """Apply a plan from plan_gachas. Runs inside the import's transaction."""
    for row, diff in plan["changed"]:
        for column, value in diff.items():
            setattr(row, column, value)
        row.save(update_fields=list(diff))
    GameGacha.objects.bulk_create(plan["created"])
    return len(plan["changed"]) + len(plan["created"])
