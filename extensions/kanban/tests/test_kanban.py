"""Tests for scripts/kanban.py, with a stand-in for gh. From the kanban extension."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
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
        self.calls, self.fail = [], False

    def edits(self):
        return [call for call in self.calls if call[:2] in (["issue", "edit"], ["label", "create"])]

    def __call__(self, args):
        self.calls.append(list(args))
        if self.fail:
            raise kanban.GhFailed("HTTP 502")
        if args[:2] == ["issue", "list"]:
            return json.dumps([{"number": n, "labels": [{"name": l} for l in i["labels"]]}
                               for n, i in sorted(self.issues.items()) if i["state"] == "OPEN"])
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
        patches = [mock.patch.object(kanban, "run_gh", self.gh),
                   mock.patch.object(kanban, "loop_labels", lambda root: (READY, BLOCKED))]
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
        self.gh.issues[2]["labels"].append(BLOCKED)
        self.hook(at="post:issue", issue=2, outcome="blocked")
        self.assertEqual(self.kanban_labels(2), ["kanban:blocked"])
        self.gh.issues[2]["labels"].remove(BLOCKED)  # a person takes the blocked label off
        self.hook(at="pre:discover")
        self.assertEqual(self.kanban_labels(2), ["kanban:ready"])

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

    real_run_gh = staticmethod(kanban.run_gh)  # the one setUp replaces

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
