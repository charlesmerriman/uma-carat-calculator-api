"""
translations_check.py

Keeps two committed translation files fresh, once a day, as the second job of
.github/workflows/masterdata-check.yml:

  UmaTL's slice       scripts/data/umatl/      (scripts/fetch_umatl.py)
  GameTora's names    scripts/data/gametora/   (scripts/fetch_gametora_skill_names.py;
                                                search aliases only, never displayed)

A job of its own, on its own checkout, so nothing that goes wrong here can stop
a Global or JP snapshot PR, or the other way round.

ONE RUN
  1. Download both and compare them with the committed files BY CONTENT. A new
     commit or fetch date with the same entries is no change.
  2. If something differs, open ONE PR into develop from one fixed branch
     (BRANCH). While it waits for review, a later run does nothing if it
     already holds the same content, and rebuilds it on today's develop if the
     content moved on. It never piles up a second one, and never merges.

WHEN IT HOLDS BACK
  - A person has committed to the PR's branch: it is left alone, with a
    warning, so their work is never overwritten.
  - A JP snapshot PR is open: that PR refreshes UmaTL's slice for its own ids
    (masterdata_check.py), and two PRs changing one file would conflict. UmaTL
    waits for it; GameTora doesn't.
  - The branch is there with the same content and no open PR: someone closed it
    without merging, so it isn't opened again until the content moves.
  - Nothing differs any more while the PR is open: the PR is closed.

ONE SOURCE DOWN never stops the other. Its part of an open PR stays as it is,
and the run ends red with `::error::UmaTL skipped` (or GameTora), as
masterdata_check.py reports JP.

COUNTS AND IDS ONLY, in the log and in the PR. UmaTL's text must never reach an
AI feature (its terms), and either of those is easily pasted into one. The PR's
file diff is where a person reads the text.

Run by hand from backend/ with `gh` signed in; `--report-only` changes nothing.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import requests

# Not a package: make the sibling modules importable however this file is loaded.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_gametora_skill_names as gametora  # noqa: E402  pylint: disable=wrong-import-position,import-error
import fetch_umatl as umatl  # noqa: E402  pylint: disable=wrong-import-position,import-error
import masterdata_check as masterdata  # noqa: E402  pylint: disable=wrong-import-position,import-error

BRANCH = "data/translations"
TITLE = "chore(game-data): refreshed translations"
# A download with fewer than this share of the entries we hold, in any kind, is
# taken for a broken or rearranged file, not for news.
SMALLEST_SHARE = 0.5
# The most ids the PR names for one kind.
IDS_SHOWN = 60


class SourceError(Exception):
    """What a source answered can't be used."""


# What reading a source can raise. The messages carry a URL, a position or a
# key, never an entry's text.
SOURCE_ERRORS = (SourceError, requests.RequestException, ValueError, KeyError, TypeError, AttributeError)


# ---------------------------------------------------------------- the sources

def check_size(fresh, ours):
    """Raise unless `fresh` looks like the same kind of file as `ours`
    ({kind: {id: text}} both)."""
    for kind, entries in ours.items():
        if len(fresh.get(kind, {})) < len(entries) * SMALLEST_SHARE:
            raise SourceError(f"only {len(fresh.get(kind, {}))} {kind} against our {len(entries)}: "
                              "the file moved or changed shape. If it is real, run the fetch script by hand")


class UmaTL:
    label = "UmaTL"
    folder = "scripts/data/umatl"
    files = umatl.FILES

    @staticmethod
    def entries(files):
        return json.loads(files["text.json"])

    @staticmethod
    def kept(files):
        """The entries UmaTL no longer has and we do: {kind: ids}."""
        return {kind: set(ids) for kind, ids in json.loads(files["meta.json"]).get("kept", {}).items()}

    @classmethod
    def fetch(cls, ours):
        fetched = umatl.fetch()
        # Before the entries it dropped are put back, or a missing category
        # would look complete.
        check_size(fetched["text"], cls.entries(ours))
        return umatl.build_files(fetched, ours)

    @staticmethod
    def source_line(files):
        meta = json.loads(files["meta.json"])
        return f"https://github.com/{meta['repo']} at `{meta['commit'][:10]}` ({meta['committed_at'][:10]})"


class GameTora:
    label = "GameTora"
    folder = "scripts/data/gametora"
    files = gametora.FILES

    @staticmethod
    def entries(files):
        return {"skill_names": json.loads(files["names.json"])}

    @staticmethod
    def kept(files):  # pylint: disable=unused-argument
        return {}

    @classmethod
    def fetch(cls, ours):
        names = gametora.names_from(gametora.download())
        check_size({"skill_names": names}, cls.entries(ours))
        return gametora.build_files(names)

    @staticmethod
    def source_line(files):
        meta = json.loads(files["meta.json"])
        return f"{meta['source']}, read {meta['fetched_at'][:10]}. Search aliases only, never displayed"


SOURCES = (UmaTL, GameTora)


# ---------------------------------------------------------------- the comparison

def compare(source, ours, theirs):
    """
    {kind: {"new", "changed", "gone", "removed", "back"}}, each a list of ids,
    for the kinds that differ; {} when the content is the same.

      gone      no longer upstream, kept by us (UmaTL only)
      removed   out of our file: GameTora dropped it, or the JP snapshot no
                longer has the id
      back      kept until now, and upstream has it again
    """
    old, new = source.entries(ours), source.entries(theirs)
    old_kept, new_kept = source.kept(ours), source.kept(theirs)
    changes = {}
    for kind in sorted(old.keys() | new.keys()):
        before, after = old.get(kind, {}), new.get(kind, {})
        was, now = old_kept.get(kind, set()), new_kept.get(kind, set())
        found = {
            "new": after.keys() - before.keys(),
            "changed": {key for key in after.keys() & before.keys() if after[key] != before[key]},
            "gone": now - was,
            "removed": before.keys() - after.keys(),
            "back": (was - now) & after.keys(),
        }
        if any(found.values()):
            changes[kind] = {name: sorted(ids, key=int) for name, ids in found.items()}
    return changes


def id_list(ids):
    return ", ".join(ids[:IDS_SHOWN]) + (f" and {len(ids) - IDS_SHOWN} more" if len(ids) > IDS_SHOWN else "")


def describe(source, theirs, changes):
    """One source's part of the PR body."""
    lines = [f"### {source.label}", "", f"{source.source_line(theirs)}.", "",
             "| Kind | New | Changed | Gone upstream |", "|---|---|---|---|"]
    for kind, found in changes.items():
        lines.append(f"| {kind} | {len(found['new'])} | {len(found['changed'])} "
                     f"| {len(found['gone']) + len(found['removed'])} |")
    for kind, found in changes.items():
        for name, words in (
            ("gone", "**{n} {kind} VANISHED upstream.** Ours are kept (`meta.json` says from which commit); "
                     "`python scripts/fetch_umatl.py --drop-vanished` on this branch lets them go"),
            ("removed", "**{n} {kind} VANISHED** (from the source, or from the JP snapshot) and are out of our file"),
            ("back", "{n} {kind} we had kept are upstream again"),
            ("new", "New {kind}"),
            ("changed", "Changed {kind}"),
        ):
            if found[name]:
                lines += ["", f"{words.format(n=len(found[name]), kind=kind)}: {id_list(found[name])}."]
    return "\n".join(lines)


def pr_body(parts):
    return "\n\n".join([
        "The daily check found newer translations than the committed ones. "
        "Counts and ids only here; the text is in the file diff.",
        *parts,
        "Before merging: `python manage.py import_game_data --dry-run` on this branch. Until it is "
        "merged or closed, the check updates this PR when the content moves on, unless a person "
        "has committed to it. Ships with the next release.",
    ])


# ---------------------------------------------------------------- git and GitHub

def open_prs():
    """This repo's open PRs (a fork's branch can carry any name)."""
    listed = masterdata.run("gh", "pr", "list", "--base", "develop", "--state", "open", "--limit", "100",
                            "--json", "number,url,headRefName,isCrossRepository").stdout
    return [pr for pr in json.loads(listed) if not pr["isCrossRepository"]]


def committed_by_a_person(number):
    """Has anyone but the workflow committed to the PR? Bringing develop into
    the branch (GitHub's "Update branch" button) doesn't count: a rebuild does
    that anyway."""
    commits = json.loads(masterdata.run("gh", "pr", "view", str(number), "--json", "commits").stdout)["commits"]
    return any(author["email"] != masterdata.BOT_EMAIL
               for commit in commits if not commit["messageHeadline"].startswith("Merge branch 'develop'")
               for author in commit["authors"])


def branch_head():
    """The sha BRANCH is at on GitHub, or None when there is no such branch."""
    line = masterdata.run("git", "ls-remote", "--heads", "origin", f"refs/heads/{BRANCH}").stdout.strip()
    return line.split()[0] if line else None


def files_at(source, sha):
    """A source's files as they are at a commit on GitHub. Read through the
    API: fetching the branch would need its history, or make a full clone
    shallow."""
    return {name: masterdata.run("gh", "api", "-H", "Accept: application/vnd.github.raw+json",
                                 f"repos/{{owner}}/{{repo}}/contents/{source.folder}/{name}?ref={sha}").stdout
            for name in source.files}


def publish(changed, body, head, number):
    """Rebuild BRANCH as one commit on the current develop, push it, and open
    the PR or update its text. Returns its URL (None on an update).

    The push replaces the branch, so the PR never conflicts with a develop
    that moved. The lease makes GitHub refuse it if the branch is not still
    where this run read it (`head`; empty means it must not exist yet)."""
    run = masterdata.run
    start = run("git", "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    run("git", "switch", "-C", BRANCH)
    try:
        for source, files in changed.items():
            for name, contents in files.items():
                (masterdata.BACKEND / source.folder / name).write_text(contents, encoding="utf-8")
        paths = [source.folder for source in changed]
        run("git", "add", "--", *paths)
        run("git", *masterdata.BOT, "commit", "-m", TITLE, "--", *paths)
        run("git", "push", f"--force-with-lease=refs/heads/{BRANCH}:{head or ''}", "origin",
            f"HEAD:refs/heads/{BRANCH}")
    finally:
        run("git", "switch", start)
    if number is None:
        return run("gh", "pr", "create", "--head", BRANCH, "--base", "develop",
                   "--title", TITLE, "--body", body).stdout.strip()
    # Not `gh pr edit`: it also reads the repo's classic projects, which fails.
    run("gh", "api", "-X", "PATCH", f"repos/{{owner}}/{{repo}}/pulls/{number}", "-f", f"body={body}")
    return None


# ---------------------------------------------------------------- the run

def read_committed(source):
    folder = masterdata.BACKEND / source.folder
    return {name: (folder / name).read_text(encoding="utf-8") for name in source.files}


def gather(committed, waiting=()):
    """({source: its files as they should be}, {source: why it was skipped}).
    A source whose content is the same keeps the committed files, dates and
    all. `waiting` sources are still read, so an outage is reported."""
    wanted, errors = {}, {}
    for source in SOURCES:
        try:
            theirs = source.fetch(committed[source])
            moved = bool(compare(source, committed[source], theirs)) and source not in waiting
            wanted[source] = theirs if moved else committed[source]
        except SOURCE_ERRORS as exc:
            errors[source] = f"{type(exc).__name__}: {exc}"
    return wanted, errors


def print_changes(changes):
    for source, kinds in changes.items():
        for kind, found in kinds.items():
            print(f"{source.label} {kind}: " + ", ".join(f"{len(ids)} {name}" for name, ids in found.items() if ids))
    if not any(changes.values()):
        print("The committed translations are up to date.")


def settle(report_only):
    """The whole run. Returns the sources it had to skip."""
    committed = {source: read_committed(source) for source in SOURCES}
    prs = open_prs()
    pr = next((pr for pr in prs if pr["headRefName"] == BRANCH), None)
    waiting = ()
    if any(row["headRefName"].startswith(masterdata.JP_BRANCHES) for row in prs):
        print("A JP snapshot PR is open and carries UmaTL's slice: UmaTL waits for it")
        waiting = (UmaTL,)

    wanted, errors = gather(committed, waiting)
    head = branch_head()
    on_branch = {source: files_at(source, head) for source in SOURCES} if head else None
    for source in errors:
        # Unknown today: what the open PR already proposes for it stands.
        wanted[source] = on_branch[source] if pr and on_branch and source not in waiting else committed[source]

    changes = {source: compare(source, committed[source], wanted[source]) for source in SOURCES}
    changed = {source: wanted[source] for source in SOURCES if changes[source]}
    print_changes(changes)

    if report_only:
        print("--report-only: no PR touched")
    elif not changed and pr is None:
        pass
    elif changed and on_branch and not any(compare(source, on_branch[source], wanted[source]) for source in SOURCES):
        print(f"{pr['url']} already holds this content, nothing to do" if pr else
              f"{BRANCH} holds this content with no open PR (closed unmerged?), nothing to do")
    elif pr and committed_by_a_person(pr["number"]):
        print(f"::warning::{pr['url']} is out of date, but a person has committed to it: left alone")
    elif not changed:
        masterdata.run("gh", "pr", "close", str(pr["number"]), "--comment",
                       "Closed by the daily check: develop no longer differs in what this PR would change "
                       "(or a JP snapshot PR now carries it).")
        print(f"Closed {pr['url']}: nothing left in it")
    else:
        body = pr_body([describe(source, files, changes[source]) for source, files in changed.items()])
        url = publish(changed, body, head, pr and pr["number"])
        print(f"Opened {url}" if url else f"Updated {pr['url']}")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    parser.add_argument("--report-only", action="store_true", help="compare and report; never touch a PR")
    args = parser.parse_args(argv)
    try:
        errors = settle(args.report_only)
    except subprocess.CalledProcessError as exc:
        # Not its stdout: `gh api` prints a file's text there.
        print(f"::error::{' '.join(exc.cmd[:3])} failed:\n{exc.stderr}")
        return 1
    for source, reason in errors.items():
        print(f"::error::{source.label} skipped: {reason}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
