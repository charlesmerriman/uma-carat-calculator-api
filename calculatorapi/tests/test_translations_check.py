"""
scripts/translations_check.py: the daily refresh of UmaTL's slice and GameTora's
skill names. What counts as a change, what is kept when UmaTL drops it, and
what happens to the one PR on the runs after it opens.

No test touches the network. The two downloads are faked, git runs for real
against a bare repository in a temp folder (the branch is rebuilt and pushed
over, which a mock would only pretend to check), and `gh` is a small stand-in.
"""

import json
import os
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

import requests

from .base import CalculatorTestCase
from .test_snapshot_scripts import load_script

check = load_script("translations_check")
masterdata, umatl, gametora = check.masterdata, check.umatl, check.gametora

UMATL, GAMETORA = check.UmaTL, check.GameTora
PERSON = ("-c", "user.name=Editor", "-c", "user.email=editor@example.test")
REAL_RUN = masterdata.run


def full_file(titles):
    """UmaTL's whole file, with `titles` as its card titles and one entry of each other kind."""
    full = {category: {"1": "Same"} for category in umatl.CATEGORIES.values()}
    full[umatl.CATEGORIES["card_titles"]] = titles
    return full


def wanted(*card_ids):
    return {kind: {"1"} for kind in umatl.CATEGORIES} | {"card_titles": set(card_ids)}


def slice_files(titles, commit="c0", ours=None, ids=("1", "2", "3", "4")):
    needed = wanted(*ids)
    return umatl.build_files({"text": umatl.slice_text(full_file(titles), needed), "commit": commit,
                              "committed_at": "2026-12-01T00:00:00Z", "wanted": needed}, ours)


class KeptEntryTests(CalculatorTestCase):
    def test_an_entry_umatl_drops_is_kept_with_the_commit_that_last_had_it(self):
        first = slice_files({"1": "One", "2": "Two"}, "c1")
        second = slice_files({"1": "One"}, "c2", ours=first)
        third = slice_files({"3": "Three"}, "c3", ours=second)
        self.assertEqual(json.loads(third["text.json"])["card_titles"], {"1": "One", "2": "Two", "3": "Three"})
        # 2 went between c1 and c2, 1 between c2 and c3; a later run doesn't move 2's.
        self.assertEqual(json.loads(third["meta.json"])["kept"], {"card_titles": {"1": "c2", "2": "c1"}})
        self.assertEqual(json.loads(third["meta.json"])["counts"]["card_titles"], 3)

    def test_the_attribution_says_when_entries_are_older_than_its_commit(self):
        first = slice_files({"1": "One", "2": "Two"}, "c1")
        self.assertNotIn("kept", first["ATTRIBUTION.md"])
        self.assertNotIn("kept", json.loads(first["meta.json"]))
        second = slice_files({"1": "One"}, "c2", ours=first)
        self.assertIn("Commit: `c2`", second["ATTRIBUTION.md"])
        self.assertIn("removed 1 of these entries", second["ATTRIBUTION.md"])

    def test_a_kept_entry_ends_when_it_returns_or_its_id_goes(self):
        kept = slice_files({"1": "One"}, "c2", ours=slice_files({"1": "One", "2": "Two"}, "c1"))
        back = slice_files({"1": "One", "2": "New"}, "c3", ours=kept)
        self.assertNotIn("kept", json.loads(back["meta.json"]))
        self.assertEqual(json.loads(back["text.json"])["card_titles"]["2"], "New")
        unwanted = slice_files({"1": "One"}, "c3", ours=kept, ids=("1",))
        self.assertEqual(json.loads(unwanted["text.json"])["card_titles"], {"1": "One"})

    def test_keeping_nothing_is_a_choice(self):
        self.assertEqual(json.loads(slice_files({"1": "One"}, "c2")["text.json"])["card_titles"], {"1": "One"})


class TokenTests(CalculatorTestCase):
    def test_the_token_goes_to_the_api_and_nowhere_else(self):
        answer = mock.Mock()
        answer.json.return_value = {"sha": "abc", "commit": {"committer": {"date": "2026-12-01"}}}
        with mock.patch.dict(os.environ, {"GH_TOKEN": "t0k"}), \
                mock.patch.object(umatl.requests, "get", return_value=answer) as get:
            umatl.resolve_commit("main")
            umatl.download("abc")
        api, raw = get.call_args_list
        self.assertTrue(api.args[0].startswith("https://api.github.com/"))
        self.assertEqual(api.kwargs["headers"], {"Authorization": "Bearer t0k"})
        self.assertNotIn("headers", raw.kwargs)

    def test_no_token_is_an_anonymous_call(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("GH_TOKEN", None)
            os.environ.pop("GITHUB_TOKEN", None)
            self.assertEqual(umatl.github_headers(), {})


class CompareTests(CalculatorTestCase):
    def test_a_new_commit_or_date_alone_is_no_change(self):
        ours = slice_files({"1": "One"}, "c1")
        theirs = slice_files({"1": "One"}, "c2", ours=ours)
        self.assertNotEqual(ours["meta.json"], theirs["meta.json"])
        self.assertEqual(check.compare(UMATL, ours, theirs), {})

    def test_each_kind_of_change_is_told_apart(self):
        ours = slice_files({"1": "One", "2": "Two", "3": "Three"}, "c1")
        theirs = slice_files({"1": "Uno", "3": "Three", "4": "Four"}, "c2", ours=ours)
        found = check.compare(UMATL, ours, theirs)
        self.assertEqual(found, {"card_titles": {"new": ["4"], "changed": ["1"], "gone": ["2"],
                                                 "removed": [], "back": []}})
        # Merged, the kept entry is no longer news.
        self.assertEqual(check.compare(UMATL, theirs, slice_files(
            {"1": "Uno", "3": "Three", "4": "Four"}, "c3", ours=theirs)), {})
        returned = slice_files({"1": "Uno", "2": "Two", "3": "Three", "4": "Four"}, "c4", ours=theirs)
        self.assertEqual(check.compare(UMATL, theirs, returned)["card_titles"]["back"], ["2"])

    def test_gametora_is_mirrored(self):
        ours, theirs = gametora.build_files({"1": "One", "2": "Two"}), gametora.build_files({"1": "One"})
        self.assertEqual(check.compare(GAMETORA, ours, theirs)["skill_names"]["removed"], ["2"])

    def test_the_pr_carries_counts_and_ids_but_never_text(self):
        ours = slice_files({"1": "Alpha", "2": "Bravo", "3": "Delta"}, "c1")
        theirs = slice_files({"1": "Charlie", "3": "Delta", "4": "Echo"}, "c2", ours=ours)
        body = check.pr_body([check.describe(UMATL, theirs, check.compare(UMATL, ours, theirs))])
        self.assertIn("| card_titles | 1 | 1 | 1 |", body)
        self.assertIn("**1 card_titles VANISHED upstream.**", body)
        self.assertIn("lets them go: 2.", body)
        for text in ("Alpha", "Bravo", "Charlie", "Delta", "Echo"):
            self.assertNotIn(text, body)

    def test_a_long_list_of_ids_is_cut(self):
        self.assertTrue(check.id_list([str(n) for n in range(check.IDS_SHOWN + 5)]).endswith(" and 5 more"))

    def test_a_file_that_lost_most_of_a_kind_is_refused(self):
        ours = {"skill_names": {str(n): "x" for n in range(10)}, "race_names": {"1": "x"}}
        check.check_size({"skill_names": {str(n): "x" for n in range(5)}, "race_names": {"1": "x"}}, ours)
        with self.assertRaisesRegex(check.SourceError, "only 4 skill_names against our 10"):
            check.check_size({"skill_names": {str(n): "x" for n in range(4)}, "race_names": {"1": "x"}}, ours)
        with self.assertRaisesRegex(check.SourceError, "race_names"):
            check.check_size({"skill_names": ours["skill_names"]}, ours)


class FakeGitHub:
    """`gh`, over a bare repository: the PRs it was asked to open, change and close."""

    def __init__(self, bare):
        self.bare = bare
        self.prs = []
        self.calls = []

    def git(self, *command):
        return subprocess.run(["git", "-C", str(self.bare), *command], check=True,
                              capture_output=True, text=True).stdout

    def answer(self, command):  # pylint: disable=too-many-return-statements
        verb = command[1:3]
        if verb == ("pr", "list"):
            return json.dumps([pr for pr in self.prs if pr["open"]])
        if verb == ("pr", "view"):
            commits = self.git("log", "--format=%ae%x09%s", f"develop..{check.BRANCH}").splitlines()
            return json.dumps({"commits": [
                {"messageHeadline": line.split("\t")[1], "authors": [{"email": line.split("\t")[0]}]}
                for line in commits]})
        if verb[0] == "api" and "PATCH" not in command:
            path, sha = command[-1].split("contents/")[1].split("?ref=")
            return self.git("show", f"{sha}:{path}")
        self.calls.append(command)
        if verb == ("pr", "create"):
            self.open(command[command.index("--head") + 1], command[command.index("--body") + 1])
            return self.prs[-1]["url"] + "\n"
        number = int(command[3] if verb == ("pr", "close") else command[4].rsplit("/", 1)[1])
        pr = next(pr for pr in self.prs if pr["number"] == number)
        if verb == ("pr", "close"):
            pr["open"] = False
        else:
            pr["body"] = command[-1].removeprefix("body=")
        return ""

    def open(self, branch, body=""):
        number = len(self.prs) + 1
        self.prs.append({"number": number, "url": f"https://example.test/pull/{number}", "headRefName": branch,
                         "isCrossRepository": False, "open": True, "body": body})


class DailyRunTests(CalculatorTestCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        self.repo, bare = Path(tmp.name) / "work", Path(tmp.name) / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "develop", str(bare)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "develop", str(self.repo)], check=True)
        self.git("remote", "add", "origin", str(bare))
        self.hub = FakeGitHub(bare)
        self.titles, self.names, self.commit = {"1": "One", "2": "Two"}, {"1": "Uma One"}, "c1"
        self.save(UMATL, slice_files(self.titles, "c1"))
        self.save(GAMETORA, gametora.build_files(self.names))
        self.commit_develop("the committed files")

        def run(*command, check=True):  # pylint: disable=redefined-outer-name
            if command[0] == "gh":
                return mock.Mock(stdout=self.hub.answer(command), returncode=0)
            return REAL_RUN(*command, check=check)

        for patch in (
            mock.patch.object(masterdata, "BACKEND", self.repo),
            mock.patch.object(masterdata, "run", side_effect=run),
            mock.patch.object(umatl, "wanted_ids", return_value=wanted("1", "2", "3", "4")),
            mock.patch.object(umatl, "resolve_commit", side_effect=lambda ref: (self.commit, "2026-12-02T00:00:00Z")),
            mock.patch.object(umatl, "download", side_effect=lambda sha: full_file(self.titles)),
            mock.patch.object(gametora, "download", side_effect=lambda: [
                {"id": key, "name_en": name} for key, name in self.names.items()]),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        printed = mock.patch("builtins.print")
        self.printed = printed.start()
        self.addCleanup(printed.stop)

    def git(self, *command):
        return subprocess.run(["git", "-C", str(self.repo), *command], check=True,
                              capture_output=True, text=True).stdout.strip()

    def save(self, source, files):
        folder = self.repo / source.folder
        folder.mkdir(parents=True, exist_ok=True)
        for name, contents in files.items():
            (folder / name).write_text(contents, encoding="utf-8")

    def commit_develop(self, message):
        self.git("add", ".")
        self.git(*PERSON, "commit", "-q", "-m", message)
        self.git("push", "-q", "origin", "develop")

    def log(self):
        return "\n".join(str(call.args[0]) for call in self.printed.call_args_list)

    def on_branch(self, source):
        name = source.files[0]
        return source.entries({name: self.hub.git("show", f"{check.BRANCH}:{source.folder}/{name}")})

    def branch_commits(self):
        return self.hub.git("log", "--format=%ae", f"develop..{check.BRANCH}").split()

    def move_content(self):
        self.titles, self.names, self.commit = {"1": "One", "3": "Three"}, {"1": "Uma One", "2": "Uma Two"}, "c2"

    def test_nothing_new_touches_nothing(self):
        self.commit = "c9"  # a newer commit with the same text
        self.assertEqual(check.main([]), 0)
        self.assertEqual(self.hub.calls, [])
        self.assertIn("up to date", self.log())

    def test_one_pr_for_both_and_none_the_next_day(self):
        self.move_content()
        self.assertEqual(check.main([]), 0)
        self.assertEqual([pr["headRefName"] for pr in self.hub.prs], [check.BRANCH])
        self.assertEqual(self.on_branch(UMATL)["card_titles"], {"1": "One", "2": "Two", "3": "Three"})
        self.assertEqual(self.on_branch(GAMETORA)["skill_names"], {"1": "Uma One", "2": "Uma Two"})
        self.assertIn("### UmaTL", self.hub.prs[0]["body"])
        self.assertIn("### GameTora", self.hub.prs[0]["body"])
        self.assertEqual(self.branch_commits(), [masterdata.BOT_EMAIL])
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD"), "develop")

        head, calls = check.branch_head(), len(self.hub.calls)
        self.assertEqual(check.main([]), 0)
        self.assertEqual((check.branch_head(), len(self.hub.calls)), (head, calls))
        for text in ("Uma Two", "Three"):
            self.assertNotIn(text, self.log() + self.hub.prs[0]["body"])

    def test_content_that_moves_on_updates_the_same_pr_on_todays_develop(self):
        self.move_content()
        check.main([])
        (self.repo / "other.txt").write_text("someone else's merge", encoding="utf-8")
        self.commit_develop("develop moves")
        self.names["4"] = "Uma Four"
        self.assertEqual(check.main([]), 0)
        self.assertEqual(len(self.hub.prs), 1)
        self.assertIn("| skill_names | 2 | 0 | 0 |", self.hub.prs[0]["body"])
        self.assertIn("4", self.on_branch(GAMETORA)["skill_names"])
        # One commit, straight on the develop that moved.
        self.assertEqual(self.branch_commits(), [masterdata.BOT_EMAIL])
        self.assertEqual(self.hub.git("rev-parse", f"{check.BRANCH}~1"), self.hub.git("rev-parse", "develop"))

    def test_one_source_down_leaves_the_other_working_and_ends_red(self):
        self.move_content()
        with mock.patch.object(umatl, "resolve_commit", side_effect=requests.HTTPError("429")):
            self.assertEqual(check.main([]), 1)
        self.assertIn("::error::UmaTL skipped: HTTPError: 429", self.log())
        self.assertEqual(self.on_branch(GAMETORA)["skill_names"], {"1": "Uma One", "2": "Uma Two"})
        self.assertNotIn("### UmaTL", self.hub.prs[0]["body"])

    def test_a_source_down_later_keeps_its_part_of_the_open_pr(self):
        self.move_content()
        check.main([])
        self.names["4"] = "Uma Four"
        with mock.patch.object(umatl, "download", side_effect=requests.ConnectionError("down")):
            self.assertEqual(check.main([]), 1)
        self.assertIn("3", self.on_branch(UMATL)["card_titles"])
        self.assertIn("### UmaTL", self.hub.prs[0]["body"])
        self.assertIn("4", self.on_branch(GAMETORA)["skill_names"])

    def test_a_persons_commit_on_the_branch_is_never_overwritten(self):
        self.move_content()
        check.main([])
        self.git("switch", "-q", check.BRANCH)
        (self.repo / "note.txt").write_text("a reviewer's fix", encoding="utf-8")
        self.git("add", ".")
        self.git(*PERSON, "commit", "-q", "-m", "fix a title")
        self.git("push", "-q", "origin", check.BRANCH)
        self.git("switch", "-q", "develop")
        head = check.branch_head()
        self.names["4"] = "Uma Four"
        self.assertEqual(check.main([]), 0)
        self.assertEqual(check.branch_head(), head)
        self.assertIn("::warning::", self.log())

    def test_umatl_waits_for_an_open_jp_snapshot_pr(self):
        self.hub.open("data/jp-masterdata-10021600-abcdef12")
        self.move_content()
        self.assertEqual(check.main([]), 0)
        self.assertEqual(self.on_branch(UMATL)["card_titles"], {"1": "One", "2": "Two"})
        self.assertIn("2", self.on_branch(GAMETORA)["skill_names"])
        self.assertNotIn("### UmaTL", self.hub.prs[1]["body"])

    def test_a_pr_closed_unmerged_stays_closed_until_the_content_moves(self):
        self.move_content()
        check.main([])
        self.hub.prs[0]["open"] = False
        self.assertEqual(check.main([]), 0)
        self.assertEqual(len(self.hub.prs), 1)
        self.names["4"] = "Uma Four"
        check.main([])
        self.assertEqual([pr["open"] for pr in self.hub.prs], [False, True])

    def test_a_pr_with_nothing_left_in_it_is_closed(self):
        self.move_content()
        check.main([])
        self.titles, self.names = {"1": "One", "2": "Two"}, {"1": "Uma One"}
        self.assertEqual(check.main([]), 0)
        self.assertFalse(self.hub.prs[0]["open"])

    def test_report_only_touches_nothing(self):
        self.move_content()
        self.assertEqual(check.main(["--report-only"]), 0)
        self.assertEqual((self.hub.calls, check.branch_head()), ([], None))
        self.assertIn("UmaTL card_titles: 1 new, 1 gone", self.log())


class JpPrWithoutUmaTLTests(CalculatorTestCase):
    def test_the_jp_pr_opens_without_the_slice_and_says_so(self):
        finding = {"version": 10021600, "master_hash": "ab" * 16}

        def run(*command, check=True):  # pylint: disable=unused-argument,redefined-outer-name
            if command[-1] == "scripts/fetch_umatl.py":
                raise subprocess.CalledProcessError(1, command)
            return mock.Mock(returncode=0)

        with mock.patch.object(masterdata, "run", side_effect=run), \
                mock.patch.object(masterdata, "branch_exists", return_value=False), \
                mock.patch.object(masterdata, "load_meta", return_value={"cdn_master_hash": "ab" * 16}), \
                mock.patch.object(masterdata, "commit_and_open", return_value="url") as opened, \
                mock.patch("builtins.print"):
            self.assertEqual(masterdata.open_jp_snapshot_pr(finding, "10021600:x", {}), "url")
        self.assertTrue(opened.call_args.args[0].startswith(masterdata.JP_BRANCHES))
        self.assertIn("UmaTL could not be read", opened.call_args.args[3])
