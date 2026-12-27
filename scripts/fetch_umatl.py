"""
fetch_umatl.py

Saves the slice of UmaTL's English translation this project uses: the names
and descriptions of skills, and the text of skill evolution conditions, for
the ids in the JP snapshot. Written to scripts/data/umatl/ and COMMITTED, like
the game snapshots, so the import never reaches the network and a translation
change shows up as a reviewable diff.

UmaTL (https://github.com/UmaTL/hachimi-tl-en) translates the JP client's text.
Its `localized_data/text_data_dict.json` mirrors the game's `text_data` table
as {category: {index: text}}, the same key the extractor reads:

  47   skill names                  by skill id
  48   skill descriptions           by skill id
  290  evolution condition text     by skill_upgrade_condition id
  5    outfit titles                by outfit id ("[Special Dreamer]")
  76   support card titles          by support card id
  155  unique effect sentences      by support card id
  28   race names                   by race instance id, for the races on
                                    the JP snapshot's career routes

The last four fill JP-only Encyclopedia pages (owner, 2026-11-14,
notes/encyclopedia-jp-fills-plan.md): an outfit's or card's title, a card's
unique effect, a career goal's race.

WHERE IT RANKS. Global's own English always wins; a translation is shown only
while a skill (or a title, a unique effect, a race) has no global text
(skills-plan-3.md, "Sources"). An editor's English title beats it too. The slice keeps
every JP id anyway, global ones included: an old translated name stays useful
as an alias after global names the skill, so a guide that wrote it still links.

TERMS. UmaTL is not openly licensed. Its data may be used with attribution, in
community projects whose scope differs from UmaTL's. ATTRIBUTION.md travels
with the slice, and the site credits UmaTL wherever its text shows.

Each run pins one commit (a branch or tag is resolved to its sha) and records
it in meta.json, so a refresh is always a deliberate, dated step.

WHEN UMATL DROPS AN ENTRY we had, ours is KEPT: a blank title is worse for a
reader than an old one. On 2026-12-06 it removed 51 support card titles in one
cleanup, each spelled exactly as the JP game spells it (the game's own title
was already in English), so there was nothing to translate. Nothing here falls
back to the Japanese title, so those cards would have lost theirs. A kept entry
is no longer in the pinned commit, so meta.json's `kept` names the last commit
fetched that had it, and ATTRIBUTION.md says so. `--drop-vanished` lets them go.

Run from backend/, after the JP snapshot exists (the daily check does it too:
scripts/translations_check.py):
    python scripts/fetch_umatl.py                   # latest main
    python scripts/fetch_umatl.py --ref <sha>       # a specific commit
    python scripts/fetch_umatl.py --drop-vanished   # and keep nothing UmaTL dropped

GH_TOKEN (or GITHUB_TOKEN), when set, goes with the one api.github.com call:
without it GitHub allows 60 an hour per address, shared on a GitHub runner.
"""

import argparse
import datetime
import json
import os
from pathlib import Path

import requests

REPO = "UmaTL/hachimi-tl-en"
SOURCE_PATH = "localized_data/text_data_dict.json"
DATA = Path(__file__).parent / "data"
DEFAULT_SNAPSHOT = DATA / "jp_snapshot"
DEFAULT_OUT = DATA / "umatl"

# text_data categories, as in extract_master_snapshot.py.
CATEGORIES = {
    "skill_names": "47",
    "skill_descriptions": "48",
    "evolution_conditions": "290",
    "outfit_titles": "5",
    "card_titles": "76",
    "unique_effects": "155",
    "race_names": "28",
}

# UmaTL's sentences carry the client's line breaks ("Skill Pt bonus and
# initial \nWit increase") and stray double spaces. For these categories the
# whitespace is collapsed to single spaces; the words are never changed. The
# skill categories keep their text as it was first sliced.
COLLAPSED = {"outfit_titles", "card_titles", "unique_effects", "race_names"}

ATTRIBUTION = """\
# UmaTL translations

The files in this folder are a slice of **UmaTL**'s English translation of the
Umamusume: Pretty Derby JP client: skill names, skill descriptions, skill
evolution conditions, outfit and support card titles, support card unique
effects and race names.

- Source: https://github.com/{repo} (`{path}`)
- Commit: `{commit}` ({committed_at})
- Credits: https://github.com/UmaTL/hachimi-tl-en/wiki/Translation-Progress

UmaTL is a fan community project. It is **not** released under an open licence:
its data may only be used, with attribution, in community projects relevant to
the game whose scope differs from UmaTL's. Underlying translations belong to
their contributors and sources, and original game data is the copyright of
Cygames. See UmaTL's README ("Data usage") for the full terms.

This project shows this text only where the global game has no official English
yet, and credits UmaTL wherever it appears. Regenerate with
`python scripts/fetch_umatl.py`; don't edit by hand.
"""

# Added while the slice still carries entries its commit no longer has.
ATTRIBUTION_KEPT = """
## Entries kept from an earlier commit

UmaTL has since removed {count} of these entries, so they are not in the commit
above. They are its text all the same, as of the commit `meta.json` names for
each one under `kept`.
"""

FILES = ("text.json", "meta.json", "ATTRIBUTION.md")


def wanted_ids(snapshot_dir):
    """{output key: set of str ids} the JP snapshot needs text for."""
    skills = json.loads((snapshot_dir / "skills.json").read_text(encoding="utf-8"))
    evolutions = json.loads((snapshot_dir / "evolutions.json").read_text(encoding="utf-8"))
    skill_ids = {str(skill["id"]) for skill in skills}
    outfit_ids = {str(card["id"]) for card in read(snapshot_dir, "cards.json")}
    card_ids = {str(card["id"]) for card in read(snapshot_dir, "support_cards.json")}
    # Optional: a JP snapshot from before 2026-11-14 has no career routes.
    routes = read(snapshot_dir, "objectives.json") if (snapshot_dir / "objectives.json").is_file() else []
    race_ids = {str(goal["race_instance_id"]) for route in routes for goal in route["goals"]
                if "race_instance_id" in goal}
    condition_ids = {
        str(condition["id"])
        for kind in evolutions.values()
        for evolution in kind
        for condition in evolution["conditions"]
    }
    return {
        "skill_names": skill_ids,
        "skill_descriptions": skill_ids,
        "evolution_conditions": condition_ids,
        "outfit_titles": outfit_ids,
        "card_titles": card_ids,
        "unique_effects": card_ids,
        "race_names": race_ids,
    }


def read(snapshot_dir, name):
    return json.loads((snapshot_dir / name).read_text(encoding="utf-8"))


def slice_text(full, wanted):
    """
    Keep only the wanted ids of each category, sorted by id, with the
    whitespace of the COLLAPSED categories collapsed.

    Blank entries are dropped: an empty translation is no translation, and
    keeping it would make the import treat the skill as translated.
    """
    out = {}
    for key, category in CATEGORIES.items():
        texts = full.get(category, {})
        out[key] = {
            index: " ".join(texts[index].split()) if key in COLLAPSED else texts[index]
            for index in sorted(wanted.get(key, set()) & texts.keys(), key=int)
            if texts[index].strip()
        }
    return out


def keep_vanished(fresh, ours, our_meta, wanted):
    """
    (text, kept): `fresh` plus every entry of `ours` it no longer has, and
    which those are, {category: {id: commit}}. The commit is the last one
    fetched that had the entry: an entry kept before keeps the commit it was
    first kept from. An id the JP snapshot no longer has is let go.
    """
    before = our_meta.get("kept", {})
    text, kept = {}, {}
    for key, entries in fresh.items():
        gone = [index for index in ours.get(key, {}) if index not in entries and index in wanted.get(key, set())]
        carried = {**entries, **{index: ours[key][index] for index in gone}}
        text[key] = {index: carried[index] for index in sorted(carried, key=int)}
        if gone:
            kept[key] = {index: before.get(key, {}).get(index, our_meta["commit"])
                         for index in sorted(gone, key=int)}
    return text, kept


def github_headers():
    """The workflow's token when there is one. For api.github.com only."""
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    return {"Authorization": f"Bearer {token}"} if token else {}


def resolve_commit(ref):
    """The sha and commit date a branch, tag or sha points at."""
    response = requests.get(f"https://api.github.com/repos/{REPO}/commits/{ref}",
                            headers=github_headers(), timeout=30)
    response.raise_for_status()
    body = response.json()
    return body["sha"], body["commit"]["committer"]["date"]


def download(sha):
    url = f"https://raw.githubusercontent.com/{REPO}/{sha}/{SOURCE_PATH}"
    response = requests.get(url, timeout=120)
    response.raise_for_status()
    return response.json()


def dump(payload):
    return json.dumps(payload, indent=1, ensure_ascii=False) + "\n"


def fetch(ref="main", snapshot_dir=DEFAULT_SNAPSHOT):
    """The slice as UmaTL has it at `ref`: {"text", "commit", "committed_at", "wanted"}."""
    wanted = wanted_ids(snapshot_dir)
    sha, committed_at = resolve_commit(ref)
    return {"text": slice_text(download(sha), wanted), "commit": sha,
            "committed_at": committed_at, "wanted": wanted}


def build_files(fetched, ours=None):
    """
    {file name: contents} for the slice's folder. `ours` is the folder's
    files as they are now, whose entries UmaTL has dropped are kept; None
    keeps nothing.
    """
    text, kept = fetched["text"], {}
    if ours:
        text, kept = keep_vanished(text, json.loads(ours["text.json"]), json.loads(ours["meta.json"]),
                                   fetched["wanted"])
    meta = {
        "repo": REPO,
        "path": SOURCE_PATH,
        "commit": fetched["commit"],
        "committed_at": fetched["committed_at"],
        "fetched_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "counts": {key: len(entries) for key, entries in text.items()},
    }
    attribution = ATTRIBUTION.format(repo=REPO, path=SOURCE_PATH, commit=fetched["commit"],
                                     committed_at=fetched["committed_at"])
    if kept:
        meta["kept"] = kept
        attribution += ATTRIBUTION_KEPT.format(count=sum(map(len, kept.values())))
    return {"text.json": dump(text), "meta.json": dump(meta), "ATTRIBUTION.md": attribution}


def read_files(folder):
    """The slice's files as they are in `folder`, or None when it has none."""
    if not all((folder / name).is_file() for name in FILES):
        return None
    return {name: (folder / name).read_text(encoding="utf-8") for name in FILES}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    parser.add_argument("--ref", default="main", help="branch, tag or commit (default: main)")
    parser.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT, help="the JP snapshot")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output directory")
    parser.add_argument("--dry-run", action="store_true", help="print counts, write nothing")
    parser.add_argument("--drop-vanished", action="store_true",
                        help="let go of entries UmaTL no longer has (kept by default)")
    args = parser.parse_args()

    if not (args.snapshot / "skills.json").is_file():
        raise SystemExit(f"no JP snapshot at {args.snapshot}; run extract_master_snapshot.py --region jp first")

    fetched = fetch(args.ref, args.snapshot)
    files = build_files(fetched, None if args.drop_vanished else read_files(args.out))
    meta = json.loads(files["meta.json"])
    # Counts only: UmaTL's text is never printed (it could end up in front of
    # an AI feature, which its terms forbid).
    for key, count in meta["counts"].items():
        kept = len(meta.get("kept", {}).get(key, {}))
        print(f"{key:<22} {count:>6} of {len(fetched['wanted'][key])}"
              + (f", {kept} kept that UmaTL no longer has" if kept else ""))

    if args.dry_run:
        print(f"\nDry run at {fetched['commit']}: nothing written.")
        return

    args.out.mkdir(parents=True, exist_ok=True)
    for name, contents in files.items():
        (args.out / name).write_text(contents, encoding="utf-8")
    print(f"\nWrote {args.out} at {fetched['commit']}")


if __name__ == "__main__":
    main()
