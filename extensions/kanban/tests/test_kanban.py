"""Tests for scripts/kanban.py, with a stand-in for gh. From the kanban extension."""
import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import kanban  # noqa: E402

READY, BLOCKED = "loop-ready", "loop-blocked"


class FakeGh:
    """A repo's tickets, labels and pull requests, answered as gh answers, with every call kept."""

    def __init__(self):
        self.issues = {}  # {number: {"labels": [...], "state": "OPEN"}}
        self.prs = {}  # {link: state}
        self.repo_labels = {READY, BLOCKED, "bug"}
        self.calls, self.fail, self.fail_on = [], False, set()
        self.unlisted = set()  # tickets and links too old for a list, which only a question of their own finds

    def edits(self):
        return [call for call in self.calls if call[:2] in (["issue", "edit"], ["label", "create"])]

    def __call__(self, args):
        self.calls.append(list(args))
        if self.fail or (args[:2] in (["issue", "view"], ["issue", "edit"]) and int(args[2]) in self.fail_on):
            raise kanban.GhFailed("HTTP 502")
        if args[:2] == ["repo", "view"]:
            return json.dumps({"url": "https://github.com/o/r"})
        if args[:2] == ["issue", "list"]:
            want = args[args.index("--state") + 1].upper()
            return json.dumps([{"number": n, "labels": [{"name": l} for l in i["labels"]]}
                               for n, i in sorted(self.issues.items()) if i["state"] == want and n not in self.unlisted])
        if args[:2] == ["pr", "list"]:
            return json.dumps([{"url": link, "state": state} for link, state in self.prs.items()
                               if link not in self.unlisted])
        if args[:2] == ["issue", "view"]:
            return json.dumps({"labels": [{"name": l} for l in self.issues[int(args[2])]["labels"]]})
        if args[:2] == ["pr", "view"]:
            return json.dumps({"state": self.prs[args[2]]})
        if args[:2] == ["label", "list"]:
            return json.dumps([{"name": l} for l in sorted(self.repo_labels) if l.startswith("kanban:")])
        if args[:2] == ["label", "create"]:
            self.repo_labels.add(args[2])
            return ""
        if args[:2] == ["issue", "edit"]:
            labels = self.issues[int(args[2])]["labels"]
            rest = args[3:]
            for flag, value in zip(rest[::2], rest[1::2]):
                for label in value.split(","):
                    if flag == "--add-label":
                        assert label in self.repo_labels, label
                        labels.append(label)
                    elif flag == "--remove-label":
                        labels.remove(label)
            return ""
        raise AssertionError("gh {} wasn't expected".format(args))


class KanbanTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / ".loop").mkdir()
        self.gh = FakeGh()
        self.loop_is = True
        self.cfg = {"tracker": "github", "ready_label": READY, "blocked_label": BLOCKED}
        self.origins = {}  # {folder's name: owner/repo}, and o/r for the factory
        patches = [mock.patch.object(kanban, "run_gh", self.gh),
                   mock.patch.object(kanban.Place, "settings", lambda place: self.cfg),
                   mock.patch.object(kanban, "origin", lambda folder: self.origins.get(folder.name, "o/r")),
                   mock.patch.object(kanban, "loop_running", lambda root, state: self.loop_is)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.rows = []

    def issue(self, number, *labels, state="OPEN"):
        self.gh.issues[number] = {"labels": list(labels), "state": state}

    def row(self, number, state, pr=None):
        self.rows.insert(0, {"number": number, "state": state, "step": "BUILD", "pr": pr})
        (self.dir / ".loop" / "status.json").write_text(json.dumps({"issues": self.rows}), encoding="utf-8")

    def run_kanban(self, *argv, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = kanban.main(list(argv), io.StringIO(stdin), self.dir)
        return code, out.getvalue(), err.getvalue()

    def hook(self, **event):
        return self.run_kanban("hook", stdin=json.dumps(event))

    def kanban_labels(self, number):
        return [l for l in self.gh.issues[number]["labels"] if l.startswith("kanban:")]

    def test_each_move(self):
        self.issue(1)
        self.run_kanban("sync")
        self.assertEqual(self.kanban_labels(1), ["kanban:backlog"])
        self.gh.issues[1]["labels"].append(READY)
        self.run_kanban("sync")
        self.assertEqual(self.kanban_labels(1), ["kanban:ready"])
        self.hook(at="pre:build", issue=1)
        self.assertEqual(self.kanban_labels(1), ["kanban:building"])
        self.row(1, "working")
        self.run_kanban("sync")
        self.assertEqual(self.kanban_labels(1), ["kanban:building"])
        self.gh.prs["https://github.com/o/r/pull/9"] = "OPEN"
        self.row(1, "pr", "https://github.com/o/r/pull/9")
        self.hook(at="post:issue", issue=1, outcome="pr", pr="https://github.com/o/r/pull/9")
        self.assertEqual(self.kanban_labels(1), ["kanban:review"])
        self.gh.prs["https://github.com/o/r/pull/9"] = "MERGED"
        self.gh.issues[1]["state"] = "CLOSED"  # the merge closes it
        self.run_kanban("sync")
        self.assertEqual(self.kanban_labels(1), ["kanban:done"])

    def test_blocked_and_back(self):
        self.issue(2, READY, "kanban:building")
        self.row(2, "blocked")
        # Blocking takes the ready label off as well, as the loop's adapters do.
        self.gh.issues[2]["labels"] = [BLOCKED, "kanban:building"]
        self.hook(at="post:issue", issue=2, outcome="blocked")
        self.assertEqual(self.kanban_labels(2), ["kanban:blocked"])
        # A person unblocks it the loop's way, as the monitor's Try again does: blocked replaced with ready.
        self.gh.issues[2]["labels"].remove(BLOCKED)
        self.gh.issues[2]["labels"].append(READY)
        self.hook(at="pre:discover")
        self.assertEqual(self.kanban_labels(2), ["kanban:ready"])

    def test_blocked_label_off_without_the_ready_one_is_backlog(self):
        self.issue(13, BLOCKED, "kanban:blocked")
        self.row(13, "blocked")
        self.gh.issues[13]["labels"].remove(BLOCKED)  # the loop won't take it until it has the ready label
        self.run_kanban("sync")
        self.assertEqual(self.kanban_labels(13), ["kanban:backlog"])

    def test_a_working_row_left_by_a_stopped_loop_isnt_building(self):
        self.issue(14, READY, "kanban:building")
        self.row(14, "working")
        self.loop_is = False
        self.run_kanban("sync")
        self.assertEqual(self.kanban_labels(14), ["kanban:ready"])
        self.loop_is = None  # can't tell: the loop's own word stands
        self.run_kanban("sync")
        self.assertEqual(self.kanban_labels(14), ["kanban:building"])

    def test_a_pull_request_link_from_elsewhere_is_never_asked_about(self):
        for number, link in enumerate(["https://evil.example/o/r/pull/9", "--repo=evil/r", "-https://github.com/o/r/pull/9",
                                       "https://github.com/other/r/pull/9", "http://github.com/o/r/pull/9",
                                       "https://github.com/o/r/pull/9?x=1", "https://github.com/o/r/issues/9"], 20):
            self.issue(number, READY)
            self.row(number, "pr", link)
        self.run_kanban("sync")
        self.assertEqual([call for call in self.gh.calls if call[:2] == ["pr", "view"]], [])
        for number in range(20, 27):
            self.assertEqual(self.kanban_labels(number), ["kanban:ready"])
        self.gh.prs["https://github.com/o/r/pull/9"] = "OPEN"
        self.issue(27, READY)
        self.row(27, "pr", "https://github.com/o/r/pull/9")
        self.run_kanban("sync")
        self.assertEqual(self.kanban_labels(27), ["kanban:review"])

    def test_one_ticket_gh_fails_on_doesnt_stop_the_rest(self):
        self.issue(30, READY)
        self.issue(31, READY)
        self.issue(32)
        self.gh.fail_on = {31}
        code, _, err = self.run_kanban("sync")
        self.assertEqual(code, 0)
        self.assertIn("#31 left as it was", err)
        self.assertEqual((self.kanban_labels(30), self.kanban_labels(32)), (["kanban:ready"], ["kanban:backlog"]))
        self.gh.fail_on = set()
        self.run_kanban("sync")
        self.assertEqual(self.kanban_labels(31), ["kanban:ready"])

    def test_more_tickets_than_it_looks_at_is_said(self):
        for number in (40, 41, 42):
            self.issue(number)
        with mock.patch.object(kanban, "LISTED", 3):
            _, _, err = self.run_kanban("sync")
        self.assertIn("3 or more open tickets", err)
        _, _, err = self.run_kanban("sync")
        self.assertNotIn("open tickets", err)

    def test_the_hook_points_are_ones_the_loop_takes(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        try:
            import loop
        except ImportError:
            self.skipTest("no loop here")
        if not hasattr(loop, "hooks_problem"):
            self.skipTest("this skeleton is from before 2027.01")
        for at in ("pre:discover", "pre:build", "post:issue"):
            self.assertIsNone(loop.hooks_problem({"hooks": [
                {"at": at, "run": "{python} scripts/kanban.py hook", "timeout": 60}]}), at)

    def test_a_pull_request_on_a_blocked_ticket_leaves_it_blocked(self):
        self.issue(12, READY, BLOCKED, "kanban:building")
        self.hook(at="post:issue", issue=12, outcome="pr", pr="https://github.com/o/r/pull/12")
        self.assertEqual(self.kanban_labels(12), ["kanban:blocked"])

    def test_one_kanban_label_at_a_time(self):
        self.issue(3, READY, "kanban:backlog", "kanban:review", "kanban:ready")
        self.run_kanban("sync")
        self.assertEqual(self.kanban_labels(3), ["kanban:ready"])
        self.run_kanban("move", "3", "Review")
        self.assertEqual(self.kanban_labels(3), ["kanban:review"])

    def test_sync_twice_changes_nothing_the_second_time(self):
        self.issue(4, READY)
        self.issue(5)
        self.run_kanban("sync")
        before, asked = len(self.gh.edits()), len(self.gh.calls)
        self.assertTrue(before)
        self.run_kanban("sync")
        self.assertEqual(len(self.gh.edits()), before)
        # It has to read the tickets again to know nothing moved, but that's all it does.
        self.assertEqual([call[:2] for call in self.gh.calls[asked:]], [["issue", "list"]])

    def test_finished_tickets_cost_a_few_calls_however_many_there_are(self):
        """The loop looks every minute, and a call or two for each would use up what GitHub allows in an hour."""
        for number in range(50, 70):
            link = "https://github.com/o/r/pull/{}".format(number)
            self.issue(number, "kanban:done", state="CLOSED")
            self.gh.prs[link] = "MERGED"
            self.row(number, "merged", link)
        self.run_kanban("sync")
        self.assertEqual(self.gh.edits(), [])
        self.assertLessEqual(len(self.gh.calls), 4, self.gh.calls)

    def test_a_ticket_too_old_to_be_listed_is_asked_about_by_itself(self):
        link = "https://github.com/o/r/pull/71"
        self.issue(71, "kanban:review", state="CLOSED")
        self.gh.prs[link] = "MERGED"
        self.row(71, "pr", link)
        self.gh.unlisted = {71, link}
        self.run_kanban("sync")
        self.assertEqual(self.kanban_labels(71), ["kanban:done"])

    def project(self, name, repo, rows):
        """A project beside the factory, with a stand-in for the projects extension."""
        (self.dir / "projects" / name / ".git").mkdir(parents=True)
        (self.dir / "scripts").mkdir(exist_ok=True)
        (self.dir / "scripts" / "projects.py").write_text("", encoding="utf-8")
        state = self.dir / ".loop" / "projects" / name
        state.mkdir(parents=True)
        (state / "status.json").write_text(json.dumps({"issues": rows}), encoding="utf-8")
        self.origins[name] = repo
        stand_in = types.SimpleNamespace(NAME=re.compile(r"^\w+$"),
                                         state_dir=lambda root, one: root / ".loop" / "projects" / one)
        patch = mock.patch.dict(sys.modules, projects=stand_in)
        patch.start()
        self.addCleanup(patch.stop)

    def repos_asked(self):
        return [call[call.index("--repo") + 1] for call in self.gh.calls if "--repo" in call]

    def test_a_projects_ticket_is_never_placed_by_the_factorys_of_the_same_number(self):
        self.issue(5)
        self.row(5, "working")  # the factory's own #5
        self.project("shop", "o/Shop", [])
        self.hook(at="pre:discover", repo="o/shop")
        self.assertEqual(self.kanban_labels(5), ["kanban:backlog"])
        self.assertEqual(set(self.repos_asked()), {"o/Shop"})
        self.hook(at="pre:discover", repo="o/r")
        self.assertEqual(self.kanban_labels(5), ["kanban:building"])

    def test_a_project_goes_by_its_own_loops_word(self):
        self.issue(5)
        self.project("shop", "o/shop", [{"number": 5, "state": "working"}])
        self.hook(at="post:issue", issue=5, repo="o/shop", outcome="stopped")
        self.assertEqual(self.kanban_labels(5), ["kanban:building"])

    def test_a_repo_that_isnt_this_factorys_is_left_alone(self):
        self.issue(5)
        code, _, err = self.hook(at="pre:discover", repo="o/other")
        self.assertEqual((code, self.gh.calls), (0, []))
        self.assertIn("o/other isn't", err)

    def test_a_sync_by_hand_covers_the_projects_and_one_that_fails_doesnt_stop_the_rest(self):
        self.project("blog", "o/blog", [])
        self.project("shop", "o/shop", [])
        with mock.patch.object(kanban.Place, "settings", lambda place: dict(
                self.cfg, tracker="jira" if place.name == "blog" else "github")):
            code, _, err = self.run_kanban("sync")
        self.assertEqual((code, self.repos_asked()), (0, ["o/r", "o/shop"]))
        self.assertIn("blog left as it was (blog uses jira", err)

    def test_a_factory_on_another_tracker_labels_nothing(self):
        """Its tickets' numbers would be other tickets on GitHub."""
        self.cfg["tracker"] = "jira"
        self.issue(5)
        for code, _, err in (self.hook(at="pre:build", issue=5, repo="o/r"), self.run_kanban("move", "5", "ready")):
            self.assertEqual(code, 0)
            self.assertIn("uses jira", err)
        self.assertEqual(self.gh.calls, [])

    def test_settings_that_are_refused_never_hold_the_loop(self):
        with mock.patch.object(kanban.Place, "settings", side_effect=RuntimeError("no test_command")):
            code, _, err = self.hook(at="pre:discover", repo="o/r")
        self.assertEqual(code, 0)
        self.assertIn("no test_command", err)

    def test_the_repo_is_read_from_origin_without_who_signs_in(self):
        for url in ("https://github.com/o/r.git", "git@github.com:o/r.git", "https://someone@github.com/o/r"):
            with mock.patch.object(kanban.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=url + "\n")):
                self.assertEqual(self.real_origin("x"), "o/r", url)

    def test_missing_label_is_made_once(self):
        self.issue(6)
        self.issue(7)
        self.run_kanban("sync")
        made = [c for c in self.gh.calls if c[:2] == ["label", "create"]]
        self.assertEqual([c[2] for c in made], ["kanban:backlog"])

    def test_gh_failing_exits_0_and_the_next_run_fixes_it(self):
        self.issue(8, READY)
        self.gh.fail = True
        code, _, err = self.run_kanban("sync")
        self.assertEqual(code, 0)
        self.assertIn("HTTP 502", err)
        self.assertEqual(self.kanban_labels(8), [])
        code, _, err = self.hook(at="pre:build", issue=8)
        self.assertEqual(code, 0)
        self.gh.fail = False
        self.run_kanban("sync")
        self.assertEqual(self.kanban_labels(8), ["kanban:ready"])

    def test_other_labels_are_never_touched(self):
        self.issue(9, READY, BLOCKED, "bug", "kanban:ready")
        self.issue(10, "bug")
        self.run_kanban("sync")
        self.run_kanban("move", "10", "ready")
        self.gh.issues[9]["labels"].remove(BLOCKED)
        self.run_kanban("sync")
        for call in self.gh.edits():
            if call[:2] == ["issue", "edit"]:
                for flag, value in zip(call[3::2], call[4::2]):
                    if flag != "--repo":
                        self.assertTrue(all(l.startswith("kanban:") for l in value.split(",")), call)
        self.assertEqual(self.gh.issues[9]["labels"], [READY, "bug", "kanban:ready"])
        # A move by hand lasts until the next sync, which puts 10 back in Backlog: it has no ready label.
        self.assertEqual(self.gh.issues[10]["labels"], ["bug", "kanban:backlog"])

    def test_a_wrong_column_or_issue_is_refused(self):
        self.issue(11)
        code, _, err = self.run_kanban("move", "11", "someday")
        self.assertEqual(code, 2)
        self.assertIn("columns:", err)
        self.assertEqual(self.gh.edits(), [])

    real_run_gh, real_origin = staticmethod(kanban.run_gh), staticmethod(kanban.origin)  # the ones setUp replaces

    def test_run_gh_says_why_it_failed(self):
        failed = subprocess.CompletedProcess(["gh"], 1, stdout="", stderr="not signed in\n")
        with mock.patch.object(kanban.subprocess, "run", return_value=failed):
            with self.assertRaisesRegex(kanban.GhFailed, "not signed in"):
                self.real_run_gh(["issue", "list"])
        with mock.patch.object(kanban.subprocess, "run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(kanban.GhFailed, "isn't installed"):
                self.real_run_gh(["issue", "list"])


if __name__ == "__main__":
    unittest.main()
