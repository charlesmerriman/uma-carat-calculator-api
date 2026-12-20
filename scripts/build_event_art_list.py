"""
Build scripts/data/event_art.csv: which of a teammate's Drive files becomes which
event picture in the Space (notes/carat-data-sheet-plan.md, PR 9).

    python scripts/build_event_art_list.py <usable-sets.csv> > scripts/data/event_art.csv

The input is the list of Drive files that fit an event row, made from a listing
of the Drive's `Output/Event Images` folder (notes/carat-data-sheet/tools/drive_usable_sets.py).
Global's file wins where both exist (the rule the story logos already follow);
JP's stands in until Global has its own (a teammate, 2026-12-01).

What it names, and what reads each name (link_event_art):

  legend_races/<character id>-banner.webp  the race banner with the uma, where the game has one
  legend_races/<character id>-logo.webp    her name logo, for every character
  story_events/story-<game id>.webp        a story event's logo
  story_events/campaign-<campaign id>.webp a Missions or Race Missions row's logo, by the
                                           campaign the game import ties it to (PR 10)
  event_kinds/<slug>.webp                  one logo for a whole kind of event
"""

import csv
import sys

# The Drive set that holds each kind's one logo, by the kind's slug.
KIND_SETS = {
    "kind_logo_agnes_tachyon": "agnes_tachyon",
    "kind_logo_trainer_skill_test": "trainer_skill_test",
    "kind_logo_aim_for_the_strongest_team": "aim_for_the_strongest_team",
    "kind_logo_racing_carnival": "racing_carnival",
    "kind_logo_masters_challenge": "masters_challenge",
}


def name_for(row):
    """The Space name a Drive file becomes, or None for a set this list skips."""
    kind, game_id = row["set"], int(row["game_id"])
    if kind == "legend_banner":
        return f"legend_races/{game_id}-banner.webp"
    if kind == "legend_name_logo":
        return f"legend_races/{game_id}-logo.webp"
    if kind == "story_logo":
        return f"story_events/story-{game_id}.webp"
    # Campaign 0 is the game's placeholder logo, no campaign's own.
    if kind == "campaign_mission_logo" and game_id:
        return f"story_events/campaign-{game_id}.webp"
    if kind in KIND_SETS:
        return f"event_kinds/{KIND_SETS[kind]}.webp"
    return None


def main():
    chosen = {}
    with open(sys.argv[1], newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            name = name_for(row)
            if name is None:
                continue
            # Global first; among one region's files, the lowest game id (a
            # kind's first logo, "_00").
            rank = (row["region"] != "global", int(row["game_id"]))
            if name not in chosen or rank < chosen[name][0]:
                chosen[name] = (rank, row)
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(("name", "drive_file_id", "region", "drive_file"))
    for name in sorted(chosen):
        row = chosen[name][1]
        out.writerow((name, row["drive_file_id"], row["region"], row["file"]))


if __name__ == "__main__":
    main()
