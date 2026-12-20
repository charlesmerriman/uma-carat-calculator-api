"""
Give event rows the pictures uploaded for them (notes/carat-data-sheet-plan.md,
PR 9; scripts/upload_event_art.py puts the files in the Space).

One listing of each folder, then by name:

  legend_races/<character id>-banner.webp  a race, by its uma's game id; else
  legend_races/<character id>-logo.webp    her name logo
  story_events/story-<game id>.webp        a story event, by its game id
  story_events/campaign-<campaign id>.webp a Missions or Race Missions row, by the
                                           campaign id the game import gave it (PR 10)
  event_kinds/<slug>.webp                  a kind of event, by its slug

ADD-ONLY, like link_borderless_art: a row that has a picture keeps it, so a
hand pick in the admin survives every run. The one swap: a race still on its
own name logo moves to the banner with the uma once one arrives (a teammate,
2026-12-01: the banner wins whenever there is one). A file of another name is never
touched. Runs on every deploy (.do/app.yaml) and at the end of a sheet
import's apply.
"""

import re

from django.core.files.storage import default_storage
from django.db import transaction

from . import public_payload_cache
from .models import EventKind, LegendRaceEntry, StoryEvent, StoryEventKind
from .models.event_kind import MISSION_KINDS

LEGEND = "legend_races"
STORY = "story_events"
KINDS = "event_kinds"
LEGEND_FILE = re.compile(r"(\d+)-(banner|logo)\.webp")


def is_name_logo(image_name):
    """Whether a race's picture is her name logo alone (no portrait in it), by
    the file name this module gives it. A hand-picked file of any other name
    counts as full art."""
    match = LEGEND_FILE.fullmatch((image_name or "").rsplit("/", 1)[-1])
    return bool(match) and match.group(2) == "logo"


def _listing(folder):
    try:
        _folders, names = default_storage.listdir(folder)
    except FileNotFoundError:
        return []
    return names


def _mission_logos(campaigns):
    """[(row, "image", path)] for each Missions or Race Missions row with a
    campaign id and no picture whose logo is in the Space. Whether a logo puts
    the row on the Timeline is its kind's call (EventKind.pictures_show), off
    for both mission kinds."""
    return [
        (event, "image", campaigns[event.game_id])
        for event in StoryEvent.objects.filter(kind__in=MISSION_KINDS, game_id__isnull=False)
        if not event.image and event.game_id in campaigns
    ]


def plan():
    """[(row, field, path)] to set: every row with no picture (or a race on its
    own logo) whose file is in the Space."""
    legend = {}
    for name in _listing(LEGEND):
        match = LEGEND_FILE.fullmatch(name)
        if match:
            legend.setdefault(int(match.group(1)), {})[match.group(2)] = f"{LEGEND}/{name}"
    stories, campaigns = {}, {}
    for name in _listing(STORY):
        match = re.fullmatch(r"(story|campaign)-(\d+)\.webp", name)
        if match:
            (stories if match.group(1) == "story" else campaigns)[int(match.group(2))] = f"{STORY}/{name}"
    kinds = {}
    for name in _listing(KINDS):
        match = re.fullmatch(r"([a-z0-9_]+)\.webp", name)
        if match:
            kinds[match.group(1)] = f"{KINDS}/{name}"

    changes = []
    for race in LegendRaceEntry.objects.select_related("uma"):
        files = legend.get(race.uma.game_id or -1, {})
        best = files.get("banner") or files.get("logo")
        current = race.image.name if race.image else ""
        if best and (not current or (current == files.get("logo") and best != current)):
            changes.append((race, "image", best))
    for event in StoryEvent.objects.filter(kind=StoryEventKind.STORY, game_id__isnull=False):
        if not event.image and event.game_id in stories:
            changes.append((event, "image", stories[event.game_id]))
    changes += _mission_logos(campaigns)
    for kind in EventKind.objects.all():
        if not kind.image and kind.slug in kinds:
            changes.append((kind, "image", kinds[kind.slug]))
    return changes


@transaction.atomic
def link(changes):
    for row, field, path in changes:
        setattr(row, field, path)
        row.save(update_fields=[field])
    if changes:
        public_payload_cache.invalidate()
    return len(changes)
