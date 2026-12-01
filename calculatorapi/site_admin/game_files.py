"""
Drafts from the game's own committed files (notes/admin-mode-plan.md, PR 15,
round 2's p; the owner's nod of 2026-11-30). CLAUDE.md "Safety & data" names
this the fourth narrow exception to "nothing loads content into prod": an
editor's ONE-record draft, shown before anything is saved and saved by the
editor through the admin's form. A GET here writes nothing, and nothing here
reaches the network: it reads the snapshots in the repo, as the import does.

ONLY WHAT A FILE STATES (the no-guessing rule). A banner's name is the
editor's; the snapshot has no uma gacha file, so the uma banner is typed by
hand; SR and R cards are left to the deploy's import, which adds them.

  support_gachas_not_on_site()  the import's own "no banner with the same day
                                and SSRs" list (rate_up_import.plan_rate_ups),
                                each with its JP and Global dates and its SSRs,
                                and which of two cases it is: no window starts
                                that JP day (draft one), or one does but lacks
                                those SSRs (offer the cards for it)
  global_dates_known()          predicted windows whose support gacha the
                                global file now defines, with its dates
  race_draft(kind, number)      a CM's or LoH's course and conditions, from the
                                race links Link courses reads
"""

import datetime

from ..admin_course_import import event_values, load_race_links
from ..game_data_sources import SNAPSHOT_DIR, snapshot_cards
from ..models import BannerSupport, BannerTimeline, RaceCourse, SupportCard, SupportsOnSupportBanner
from ..rate_up_import import JST, SSR, merge_gachas, plan_rate_ups

JP_DIR = SNAPSHOT_DIR.parent / "jp_snapshot"


def _gacha_files():
    return snapshot_cards("support_gachas"), snapshot_cards("support_gachas", JP_DIR)


def _raw_by_id(gachas):
    return {gacha["id"]: gacha for gacha in gachas}


def _iso(text):
    """A Global instant as the site keeps it: the file's own (22:00 and 21:59:59 UTC already)."""
    return datetime.datetime.fromisoformat(text).astimezone(datetime.timezone.utc).isoformat().replace("+00:00", "Z") \
        if text else None


def _jp_day(text, time):
    """A JP instant as the site keeps it: its Japan-time day at `time` UTC (a
    window's JP start is that day at 22:00, its end at 21:59:59; checked
    against every stored window on 2026-12-01)."""
    if not text:
        return None
    return f"{datetime.datetime.fromisoformat(text).astimezone(JST).date().isoformat()}T{time}Z"


def _ssr_cards(rate_ups):
    """The gacha's SSRs, each with the site's row when there is one."""
    game_ids = [card["card"] for card in rate_ups if card["rarity"] == SSR]
    rows = {game_id: (pk, name) for pk, game_id, name in
            SupportCard.objects.filter(game_id__in=game_ids).values_list("pk", "game_id", "name")}
    # The site's name, else the global file's, else the JP file's (a card JP
    # has run and Global hasn't yet is only there).
    names = {card["id"]: card.get("name", "") for card in snapshot_cards("support_cards", JP_DIR)}
    names.update({card["id"]: card.get("name", "") for card in snapshot_cards("support_cards") if card.get("name")})
    return [
        {"game_id": game_id, "name": rows[game_id][1] if game_id in rows else names.get(game_id, ""),
         "id": rows[game_id][0] if game_id in rows else None}
        for game_id in game_ids
    ]


def _windows_on_jp_day(day):
    windows = BannerTimeline.objects.exclude(jp_start_date=None).values_list("pk", "name", "jp_start_date")
    return [
        {"id": pk, "label": name}
        for pk, name, jp_start in windows
        if jp_start.astimezone(datetime.timezone.utc).date() == day
    ]


def _first_window_day():
    """The JP day of the site's earliest window, or None with no windows yet."""
    first = BannerTimeline.objects.exclude(jp_start_date=None).order_by("jp_start_date") \
        .values_list("jp_start_date", flat=True).first()
    return first.astimezone(datetime.timezone.utc).date() if first else None


def support_gachas_not_on_site():
    global_gachas, jp_gachas = _gacha_files()
    unmatched = plan_rate_ups(global_gachas, jp_gachas)["unmatched_ids"]
    global_raw, jp_raw = _raw_by_id(global_gachas), _raw_by_id(jp_gachas)
    merged = merge_gachas(global_gachas, jp_gachas)
    first_day = _first_window_day()
    out = []
    for gacha_id in unmatched:
        jp, glob = jp_raw.get(gacha_id), global_raw.get(gacha_id)
        start = merged[gacha_id]["jp_start"]
        # Older than the site's first window: before what the site tracks, on
        # purpose (the 2021 launch gacha), so never a banner it is missing.
        # The owner's call, 2026-12-01.
        if start and first_day and start.astimezone(JST).date() < first_day:
            continue
        ssrs = _ssr_cards(merged[gacha_id]["rate_ups"])
        if not ssrs:
            continue  # A gacha with no SSR rate-up is no banner the site draws.
        # The site keeps a JP start as the JP day at 22:00 UTC (rate_up_import's rule).
        windows = _windows_on_jp_day(start.astimezone(JST).date()) if start else []
        out.append({
            "gacha": gacha_id,
            "jp_start": _jp_day(jp["start"], "22:00:00") if jp else None,
            "jp_end": _jp_day(jp["end"], "21:59:59") if jp else None,
            "global_start": _iso(glob["start"]) if glob else None,
            "global_end": _iso(glob["end"]) if glob else None,
            "ssrs": ssrs,
            "case": "window-lacks-ssrs" if windows else "new-window",
            "windows": windows,
        })
    return out


def _predicted_support_banners():
    """Each support banner on a predicted window: (window id, window name, its
    JP day, the banner's SSR game ids)."""
    predicted = {
        pk: (name, jp_start.astimezone(datetime.timezone.utc).date())
        for pk, name, jp_start in BannerTimeline.objects.filter(global_start_date=None)
        .exclude(jp_start_date=None).values_list("pk", "name", "jp_start_date")
    }
    ssrs = {}
    for banner_id, game_id in SupportsOnSupportBanner.objects.filter(
            banner_support__banner_timeline__in=predicted).values_list("banner_support_id", "support_card__game_id"):
        ssrs.setdefault(banner_id, set()).add(game_id)
    return [
        (timeline_id, *predicted[timeline_id], ssrs.get(banner_id, set()))
        for banner_id, timeline_id in BannerSupport.objects.filter(banner_timeline__in=predicted)
        .values_list("pk", "banner_timeline_id")
    ]


def global_dates_known():
    """Predicted windows (no Global dates yet) one of whose support banners
    holds every SSR of a gacha the GLOBAL file defines: the file has the
    dates. Matched as the import matches, by the JP day and the SSRs."""
    global_gachas, jp_gachas = _gacha_files()
    global_raw = _raw_by_id(global_gachas)
    banners = _predicted_support_banners()
    found = {}
    for gacha_id, gacha in merge_gachas(global_gachas, jp_gachas).items():
        raw = global_raw.get(gacha_id)
        if raw is None or gacha["jp_start"] is None:
            continue
        wanted = {card["card"] for card in gacha["rate_ups"] if card["rarity"] == SSR}
        day = gacha["jp_start"].astimezone(JST).date()
        for timeline_id, name, jp_day, held in banners:
            if wanted and jp_day == day and wanted <= held:
                found[timeline_id] = {"id": timeline_id, "label": name, "gacha": gacha_id,
                                      "global_start": _iso(raw["start"]), "global_end": _iso(raw["end"])}
    return sorted(found.values(), key=lambda item: item["global_start"] or "")


KINDS = {"championsmeeting": "champions", "leagueofheroes": "heroes"}


def race_draft(resource, number):
    """{field: value} for a CM or LoH by its number, or None when the file has no
    such event (or no file at all). `course` is the site's row for the game's
    course when it has been imported."""
    try:
        links = load_race_links()
    except ValueError:
        return None
    link = links.get(KINDS.get(resource, ""), {}).get(str(number))
    if link is None:
        return None
    course = RaceCourse.objects.filter(region=RaceCourse.Region.JP, game_id=link.get("course")).first()
    values = event_values(course, link)
    if course is not None:
        values["course"] = course.pk
    return values
