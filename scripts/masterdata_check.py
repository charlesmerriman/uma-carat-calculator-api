"""
masterdata_check.py

The daily masterdata check, run by .github/workflows/masterdata-check.yml on a
GitHub runner (never on the web server: it downloads and extracts a 17.7 MB
database). Plan: notes/masterdata-cdn-plan.md (notes repo).

ONE RUN, IN ORDER
  1. GET /game-data/versions: what the site already knows, and which version a
     person has marked live.
  2. Read the CDN (scripts/cdn_masterdata.py):
     - FIRST one version known to exist (the live one, else the committed
       snapshot's). On this CDN a missing version and a refused request both
       answer 403, so a miss means nothing until a hit proves the CDN is
       answering us. If that check fails, the run fails red.
     - every known version still in play (new or live), for a revision. A
       known version that stops answering also fails the run: it was withdrawn,
       or the CDN is refusing us, and either way a person should look.
     - the multiples of 5 above the newest known one, 1,000 numbers ahead
       (SCAN_STEP, SCAN_PROBES: Global's versions end in 0 or, rarely, 5).
     - LAST, the first version once more. The scan is a burst of requests, and
       a CDN that starts refusing partway through looks exactly like "no more
       versions"; if the known version no longer answers, the run fails red.
     - any version a person named (--also-check, the workflow's "versions"
       box): the way in for one beyond the scan's reach, since nothing lists
       the CDN and a row can't be added in the admin. A named number that
       doesn't answer fails the run, so a typo can't pass as "nothing new".
  3. POST what it saw. The site records it and tells #calc-ops about anything
     new or revised, once per version and hash.
  4. If a version is LIVE and differs from the committed snapshot
     (scripts/data/master_snapshot/meta.json's cdn_version / cdn_master_hash),
     extract it and open a snapshot PR into develop, on a branch named after
     the version and hash. If that branch already exists, the PR is already
     open, so nothing is done. A staged version never becomes a PR.

JP, ALONGSIDE (add-on C, 2026-12-01). JP can't be scanned: a build is named by
a token whose checksum can't be guessed (cdn_masterdata.py, "JP"). So step 2
also reads JP's CURRENT token from uma.moe and walks the JP CDN to its master
entry; step 3 posts it with Global's; and step 4 opens a JP snapshot PR when
that build differs from jp_snapshot/meta.json. No "mark live" for JP: the
token is the build the JP game runs, and everything JP is shown as JP-only
anyway. The JP PR keeps the icons an earlier refresh filled (--keep-icons) and
names any skill still without one. UmaTL being down doesn't stop it: the PR
opens with the committed slice and says so. A JP failure (uma.moe down, say) never
stops Global's part: Global runs to the end, then the run fails red for JP.

The PR is the review: game data still reaches production only as a committed
snapshot that a deploy imports (CLAUDE.md, "nothing loads content INTO prod").

The workflow's second job keeps UmaTL's and GameTora's files fresh between JP
builds: scripts/translations_check.py.

ENVIRONMENT
  GAME_DATA_URL           the API route, e.g. https://umacaratcalculator.com/api/game-data/versions
  GAME_DATA_SYNC_SECRET   must equal the API's, byte for byte
  GH_TOKEN                for `gh pr create` (the workflow's own token)

Run by hand from backend/ with the same variables; `--report-only` skips step 4,
and `--also-check "10010500, 10010505"` reads those versions too.
"""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import requests

# Not a package: make the sibling module importable however this file is loaded.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdn_masterdata  # noqa: E402  pylint: disable=wrong-import-position,import-error

BACKEND = Path(__file__).resolve().parent.parent
META = BACKEND / "scripts" / "data" / "master_snapshot" / "meta.json"
JP_META = BACKEND / "scripts" / "data" / "jp_snapshot" / "meta.json"
JP_SKILLS = BACKEND / "scripts" / "data" / "jp_snapshot" / "skills.json"
# A JP snapshot PR also refreshes UmaTL's slice: its ids follow the JP snapshot.
JP_SNAPSHOT_PATHS = ["scripts/data/jp_snapshot", "scripts/data/umatl",
                     "calculatorapi/data/character_colours.json"]
# What a snapshot PR may change: the snapshot, and the colours the extractor
# refreshes alongside characters.json.
SNAPSHOT_PATHS = ["scripts/data/master_snapshot", "calculatorapi/data/character_colours.json"]
# How far past the newest known version the scan looks. Global's versions end
# in 0 or, rarely, 5 (a teammate, 2026-12-10), so only multiples of 5 are tried,
# and 200 of them reach 1,000 numbers ahead: from anywhere, past the next round
# thousand. Until then the scan tried every one of the next 40 numbers, and
# when 10008810 was followed by 10008900 (a jump of 90) it never got there,
# while the run stayed green. Nothing on the CDN lists versions, so a jump past
# this window is missed the same silent way: --also-check hands the run that
# version by number, and the next scan starts above it.
SCAN_STEP = 5
SCAN_PROBES = 200
# The most versions one run takes by hand. A person types these, and the API
# takes 50 findings a call (views/game_data_versions.py, MAX_FINDINGS).
ALSO_CHECK_MAX = 10
REGION = "global"
SYNC_HEADER = "X-Game-Data-Sync-Key"
TIMEOUT = 30
IN_PLAY = ("new", "live")
# Who the workflow's commits are by.
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
BOT = ("-c", "user.name=github-actions[bot]", "-c", f"user.email={BOT_EMAIL}")
JP_BRANCHES = "data/jp-masterdata-"


class CheckError(Exception):
    """Something a person should look at. The run exits 1 (a red X)."""


# ---------------------------------------------------------------- the API

def api(method, url, secret, body=None):
    """One call to /game-data/versions. Redirects are NOT followed: requests
    would carry the key to wherever Location points, and a moved site should
    say so (the same reasoning as patreon-sync.yml)."""
    response = requests.request(method, url, json=body, timeout=TIMEOUT, allow_redirects=False,
                                headers={SYNC_HEADER: secret})
    if 300 <= response.status_code < 400:
        raise CheckError(f"{url} redirects to {response.headers.get('Location')}: update GAME_DATA_URL")
    if response.status_code != 200:
        raise CheckError(f"{method} {url} answered HTTP {response.status_code}: {response.text[:300]}")
    return response.json()


# ---------------------------------------------------------------- the decisions

def load_meta(path=META):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def parse_versions(text):
    """--also-check's value: version numbers with commas or spaces between
    them. Digits only, so the workflow's free-text box can't carry anything
    else into the run."""
    parts = [part for part in re.split(r"[,\s]+", text.strip()) if part]
    bad = [part for part in parts if not re.fullmatch(r"[0-9]{1,12}", part)]
    if bad:
        raise argparse.ArgumentTypeError(f"not a version number: {', '.join(bad)}")
    if len(parts) > ALSO_CHECK_MAX:
        raise argparse.ArgumentTypeError(f"at most {ALSO_CHECK_MAX} versions in one run")
    return [int(part) for part in parts]


def collect(versions, meta, cdn=cdn_masterdata, session=None, also=()):
    """Step 2: read the CDN and return the findings to post. `also` holds the
    versions a person named. Raises CheckError when the CDN's answers can't be
    trusted."""
    known = [v for v in versions if v["region"] == REGION]
    live = next((v["version"] for v in known if v["status"] == "live"), None)
    anchor = live or meta.get("cdn_version")
    if anchor is None:
        raise CheckError("no version to start from: mark one live in the admin, or commit a "
                         "snapshot made with extract_master_snapshot.py --cdn-version")

    sentinel = cdn.master_entry(anchor, session)
    if sentinel is None:
        raise CheckError(f"{anchor} is known to exist but the CDN says it doesn't: "
                         "it was withdrawn, or the CDN is refusing this machine")

    findings = {anchor: sentinel}
    for row in known:
        if row["status"] not in IN_PLAY or row["version"] in findings:
            continue
        entry = cdn.master_entry(row["version"], session)
        if entry is None:
            raise CheckError(f"{row['version']} ({row['status']}) no longer answers on the CDN")
        findings[row["version"]] = entry

    # Named by hand. They don't move `newest`: this run still scans its usual
    # window, and from the next run on a named version is a known row, so the
    # scan starts above it. Whatever lies between the two is never scanned;
    # a person who wants one of those names it too.
    for number in also:
        if number in findings:
            continue
        entry = cdn.master_entry(number, session)
        if entry is None:
            raise CheckError(f"{number} was asked for by hand, but it is not on the CDN. "
                             "Nothing was recorded.")
        findings[number] = entry

    newest = max([v["version"] for v in known] + [anchor])
    # The first multiple of SCAN_STEP above `newest`. Stepping from newest + 1
    # would try 811, 816, 821... and find nothing, without any error.
    start = (newest // SCAN_STEP + 1) * SCAN_STEP
    for number in cdn.scan(start, SCAN_PROBES, session, step=SCAN_STEP):
        entry = cdn.master_entry(number, session)
        if entry is not None:
            findings[number] = entry

    # A miss is only trusted between two hits. The anchor answered before the
    # scan; if it doesn't now, the CDN began refusing this machine somewhere in
    # those requests, and the misses after that point say nothing.
    if not cdn.version_exists(anchor, session):
        raise CheckError(f"{anchor} stopped answering during the scan: the CDN is refusing "
                         "this machine, so the scan can't be trusted. Nothing was recorded.")

    return [{"region": REGION, "version": e["version"], "master_size": e["size"],
             "master_hash": e["hash"]} for _, e in sorted(findings.items())]


def snapshot_needed(versions, meta):
    """Step 4's question: the live row, when it differs from the committed
    snapshot; else None."""
    live = next((v for v in versions if v["region"] == REGION and v["status"] == "live"), None)
    if live is None:
        return None
    committed = (meta.get("cdn_version"), meta.get("cdn_master_hash"))
    return None if committed == (live["version"], live["master_hash"]) else live


def branch_name(live, region=REGION):
    return f"data/{region}-masterdata-{live['version']}-{live['master_hash'][:8]}"


def collect_jp(cdn=cdn_masterdata, session=None):
    """JP's current build: (its finding to post, its token). Raises CdnError
    when uma.moe or the JP CDN can't be read."""
    token = cdn.fetch_jp_token(session)
    entry = cdn.jp_master_entry(token, session)
    return ({"region": "jp", "version": entry["version"], "master_size": entry["size"],
             "master_hash": entry["hash"]}, token)


def jp_snapshot_needed(finding, jp_meta):
    """True when JP's current build differs from the committed JP snapshot."""
    return (jp_meta.get("cdn_version"), jp_meta.get("cdn_master_hash")) != (
        finding["version"], finding["master_hash"])


def blank_icons(skills_path=JP_SKILLS):
    """The skills a snapshot left without an icon (the teammate's CSV fills them)."""
    return [s["id"] for s in json.loads(Path(skills_path).read_text(encoding="utf-8")) if not s["icon_id"]]


def icon_note(ids):
    if not ids:
        return "Every skill has an icon (the blanks were kept from the committed snapshot)."
    shown = ", ".join(map(str, ids[:20])) + (" and more" if len(ids) > 20 else "")
    return (f"**{len(ids)} skill(s) have no icon** (the game leaves them blank): {shown}. "
            "Before merging, re-run the extract with the teammate's `skill_data_processed.csv` "
            "for this build (`--skill-icons <csv>`) and push it to this branch.")


def count_changes(old_meta, new_meta):
    """The PR body's table: every count that moved, old to new."""
    old, new = old_meta.get("counts", {}), new_meta.get("counts", {})
    rows = [f"| {name} | {old.get(name, 0)} | {new[name]} |"
            for name in sorted(new) if old.get(name, 0) != new[name]]
    if not rows:
        return "No row counts changed (the revision changed values only)."
    return "| File | Before | After |\n|---|---|---|\n" + "\n".join(rows)


# ---------------------------------------------------------------- the PR

def run(*command, check=True):
    return subprocess.run(command, cwd=BACKEND, check=check, capture_output=True, text=True)


def branch_exists(branch):
    if run("git", "ls-remote", "--exit-code", "--heads", "origin", branch, check=False).returncode == 0:
        print(f"{branch} already exists: its PR is open, nothing to do")
        return True
    return False


def commit_and_open(branch, paths, title, body):
    """Commit `paths` on a new branch, push it, open the PR, and come back to
    the branch the run started on, so a second PR starts clean. Returns the
    PR's URL."""
    start = run("git", "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    run("git", "switch", "-c", branch)
    run("git", "add", "--", *paths)
    run("git", *BOT, "commit", "-m", title)
    run("git", "push", "-u", "origin", branch)
    url = run("gh", "pr", "create", "--head", branch, "--base", "develop",
              "--title", title, "--body", body).stdout.strip()
    run("git", "switch", start)
    return url


def open_snapshot_pr(live, old_meta):
    """Extract the live version and open the PR. Returns the PR's URL, or None
    when there was nothing to do."""
    branch = branch_name(live)
    if branch_exists(branch):
        return None

    run(sys.executable, "scripts/extract_master_snapshot.py", "--cdn-version", str(live["version"]))
    new_meta = load_meta()
    if new_meta.get("cdn_master_hash") != live["master_hash"]:
        # Revised again between the check and the download. Tomorrow's run
        # sees the new hash and starts over; a PR from bytes nobody recorded
        # would be the wrong one.
        raise CheckError(f"{live['version']} changed on the CDN during this run; it will be retried")

    before = old_meta.get("cdn_version") or "the Steam client's mdb"
    body = (
        f"The daily masterdata check: version {live['version']} is marked live and differs "
        f"from the committed snapshot ({before}). Hash `{live['master_hash']}`.\n\n"
        f"{count_changes(old_meta, new_meta)}\n\n"
        "Before merging: `python manage.py import_game_data --dry-run` on this branch. "
        "Ships with the next release."
    )
    return commit_and_open(branch, SNAPSHOT_PATHS,
                           f"chore(game-data): Global masterdata {live['version']}", body)


def open_jp_snapshot_pr(finding, token, old_meta):
    """The JP twin of open_snapshot_pr: extract JP's current build from its
    CDN, refresh UmaTL's slice, and open the PR. None when it is already open."""
    branch = branch_name(finding, "jp")
    if branch_exists(branch):
        return None

    run(sys.executable, "scripts/extract_master_snapshot.py", "--region", "jp",
        "--cdn-token", token, "--keep-icons")
    new_meta = load_meta(JP_META)
    if new_meta.get("cdn_master_hash") != finding["master_hash"]:
        raise CheckError(f"JP {token} changed on the CDN during this run; it will be retried")
    slice_note = "UmaTL's English slice is refreshed with it."
    try:
        run(sys.executable, "scripts/fetch_umatl.py")
    except subprocess.CalledProcessError:
        # JP's data is worth having without it, and the script writes nothing
        # until its downloads are in. translations_check.py catches the slice
        # up once this PR is merged, and goes red itself while UmaTL is down.
        print("::warning::UmaTL could not be read: the JP PR opens without a refreshed slice")
        slice_note = ("**UmaTL could not be read, so its slice is not refreshed here.** The daily check "
                      "opens a PR for it after this one is merged.")

    before = old_meta.get("cdn_token") or "a teammate's file"
    body = (
        f"The daily masterdata check: JP's current build is `{token}` (from uma.moe), which "
        f"differs from the committed JP snapshot ({before}). Hash `{finding['master_hash']}`.\n\n"
        f"{count_changes(old_meta, new_meta)}\n\n"
        f"{icon_note(blank_icons())}\n\n"
        f"{slice_note} Before merging: "
        "`python manage.py import_game_data --dry-run` on this branch. "
        "Ships with the next release."
    )
    return commit_and_open(branch, JP_SNAPSHOT_PATHS,
                           f"chore(game-data): JP masterdata {finding['version']}", body)


# ---------------------------------------------------------------- main

def jp_step(jp, report_only):
    """Step 4 for JP: a PR when JP's current build differs from the snapshot."""
    finding, token = jp
    jp_meta = load_meta(JP_META)
    if not jp_snapshot_needed(finding, jp_meta):
        print("The committed JP snapshot matches JP's current build.")
    elif report_only:
        print(f"JP {token} differs from the JP snapshot; --report-only, no PR")
    else:
        pr = open_jp_snapshot_pr(finding, token, jp_meta)
        if pr:
            print(f"Opened {pr}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    parser.add_argument("--report-only", action="store_true", help="record and report; never open a PR")
    parser.add_argument("--also-check", type=parse_versions, default=[], metavar="VERSIONS",
                        help="version numbers to read as well, for one past the scan's reach "
                             "(commas or spaces between several)")
    args = parser.parse_args(argv)

    url = os.environ.get("GAME_DATA_URL", "")
    secret = os.environ.get("GAME_DATA_SYNC_SECRET", "")
    if not url or not secret:
        print("GAME_DATA_URL and GAME_DATA_SYNC_SECRET must both be set.")
        return 1
    jp_error = None
    jp = None
    try:
        meta = load_meta()
        versions = api("GET", url, secret)["versions"]
        findings = collect(versions, meta, also=args.also_check)
        try:
            jp = collect_jp()
            findings.append(jp[0])
        except (cdn_masterdata.CdnError, requests.RequestException) as exc:
            # Global carries on; the run still ends red (below).
            jp_error = exc
        answer = api("POST", url, secret, {"findings": findings})
        for change in answer["changes"]:
            print(f"{change['region']} {change['version']}: {change['change']}")
        live = snapshot_needed(answer["versions"], meta)
        if live is None:
            print("The committed snapshot matches the live version (or none is live).")
        elif args.report_only:
            print(f"{live['version']} is live and differs from the snapshot; --report-only, no PR")
        else:
            pr = open_snapshot_pr(live, meta)
            if pr:
                print(f"Opened {pr}")
        if jp is not None:
            jp_step(jp, args.report_only)
    except (CheckError, cdn_masterdata.CdnError, requests.RequestException) as exc:
        print(f"::error::{exc}")
        return 1
    except subprocess.CalledProcessError as exc:
        print(f"::error::{' '.join(exc.cmd)} failed:\n{exc.stdout}\n{exc.stderr}")
        return 1
    if jp_error is not None:
        print(f"::error::JP skipped: {jp_error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
