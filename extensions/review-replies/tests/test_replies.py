"""The review-replies extension: answer the review comments on the loop's pull requests.

Runs in a factory, beside scripts/loop.py, as extensions.py places it. Real git against a bare repo on disk; gh and
the agents are stand-ins, so nothing reaches GitHub. Standard library only, Python 3.9+.
"""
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
import loop  # noqa: E402
import replies  # noqa: E402
from adapters.repo import github  # noqa: E402

# gh: answers from pull.json, whose head it reads from the bare repo, and keeps what's posted in posts.jsonl.
GH = '''
import json, subprocess, sys
from pathlib import Path
here, args = Path(__file__).resolve().parent, sys.argv[1:]
pull = json.loads((here / "pull.json").read_text(encoding="utf-8"))
if args[:2] == ["api", "user"]:
    print("pat")
elif args[:2] == ["pr", "list"]:
    print(json.dumps([{k: pull[k] for k in ("number", "title", "headRefName", "isCrossRepository")}]))
elif args[:2] == ["api", "graphql"]:
    pull["headRefOid"] = subprocess.run(["git", "-C", str(here / "origin.git"), "rev-parse", "refs/heads/loop/issue-7"],
                                        capture_output=True, text=True).stdout.strip()
    print(json.dumps({"data": {"repository": {"pullRequest": pull}}}))
elif "/collaborators/" in args[1]:
    who = args[1].split("/")[-2]
    if who == "stranger":
        sys.exit("HTTP 404")
    print("read" if who == "reader" else "write")
elif args[1:3] == ["-X", "POST"]:
    if (here / "post-fails").exists():
        sys.exit("HTTP 502")
    with open(here / "posts.jsonl", "a", encoding="utf-8") as out:
        out.write(json.dumps([args[3], args[5][len("body="):]]) + "\\n")
else:
    sys.exit("unexpected: " + " ".join(args))
'''
# An agent: keeps its prompt, then plays the next script in its folder, the last one again once they run out.
AGENT = '''
import sys
from pathlib import Path
here, which = Path(__file__).resolve().parent, sys.argv[1]
count = len(list(here.glob(which + "-prompt-*")))
(here / "{}-prompt-{}".format(which, count)).write_text(sys.stdin.read(), encoding="utf-8")
plays = sorted(here.glob(which + "-play-*"))
exec(plays[min(count, len(plays) - 1)].read_text(encoding="utf-8"))
'''


def git(where, *args):
    return subprocess.run(["git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@example.com"] + list(args),
                          check=True, capture_output=True, text=True).stdout.strip()


def said(n, who, body, kind="User", **more):
    return dict({"databaseId": n, "updatedAt": "2026-12-24T10:00:00Z", "body": body, "path": "app.py", "line": 1,
                 "originalLine": 1, "url": "https://example.test/c/{}".format(n),
                 "author": {"login": who, "__typename": kind}}, **more)


def page(nodes):
    return {"pageInfo": {"hasNextPage": False}, "nodes": nodes}


def answer(*entries):
    return "print({!r})\n".format(json.dumps([dict(zip(("id", "did", "reply"), e)) for e in entries]))


FIX = "open('app.py', 'w').write('x = 2\\n')\n"


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.bare, self.root = self.tmp / "origin.git", self.tmp / "factory"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.bare)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.bare), str(self.root)], check=True, capture_output=True)
        for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false"),
                           ("core.autocrlf", "false")):
            git(self.root, "config", key, value)
        (self.root / "app.py").write_text("x = 0\n", encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "-q", "-m", "start")
        git(self.root, "push", "-q", "origin", "HEAD:main")
        (self.root / "app.py").write_text("x = 1\n", encoding="utf-8")
        git(self.root, "commit", "-q", "-am", "loop: issue 7 round 1")
        git(self.root, "push", "-q", "origin", "HEAD:refs/heads/loop/issue-7")
        git(self.root, "reset", "-q", "--hard", "origin/main")
        self.first = self.head()
        (self.tmp / "gh.py").write_text(GH, encoding="utf-8")
        (self.tmp / "agent.py").write_text(AGENT, encoding="utf-8")
        patch = mock.patch.object(github, "GH", [sys.executable, str(self.tmp / "gh.py")])
        patch.start()
        self.addCleanup(patch.stop)
        agent = '"{}" "{}" '.format(sys.executable, self.tmp / "agent.py")
        self.cfg = dict(loop.DEFAULTS, agent=agent + "build", reader_agent=agent + "check", max_rounds=2,
                        test_command="", worktree_dir=str(self.tmp / "trees"))
        self.pull(threads=[[said(1, "robin", "Should be 2")]])
        self.plays("check", "print('VERDICT: PASS')")
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def pull(self, threads=(), reviews=(), comments=(), **more):
        found = {"number": 34, "title": "Set x", "url": "u", "state": "OPEN", "headRefName": "loop/issue-7",
                 "isCrossRepository": False, "reviews": page(list(reviews)), "comments": page(list(comments)),
                 "reviewThreads": page([{"isResolved": False, "comments": page(t)} for t in threads])}
        found.update(more)
        (self.tmp / "pull.json").write_text(json.dumps(found), encoding="utf-8")

    def plays(self, which, *scripts):
        for old in self.tmp.glob(which + "-play-*"):
            old.unlink()
        for n, script in enumerate(scripts):
            (self.tmp / "{}-play-{}".format(which, n)).write_text(script, encoding="utf-8")

    def prompt(self, which, n=0):
        return (self.tmp / "{}-prompt-{}".format(which, n)).read_text(encoding="utf-8")

    def head(self):
        return git(self.bare, "rev-parse", "refs/heads/loop/issue-7")

    def posts(self):
        path = self.tmp / "posts.jsonl"
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def make(self):
        return replies.Replies(self.root, self.cfg)

    def tree(self):
        return self.tmp / "trees" / "issue-7"


class Preparing(Case):
    def test_nothing_leaves_until_it_is_sent(self):
        self.plays("build", FIX + answer(("t1", "fixed", "It's 2 now.")))
        r = self.make()
        self.assertTrue(r.run(34))
        self.assertEqual((self.head(), self.posts()), (self.first, []))
        shown = r.show(34)
        self.assertIn("It's 2 now.", shown)
        self.assertIn("+x = 2", shown)
        r.send(34)
        self.assertEqual(git(self.bare, "show", "loop/issue-7:app.py"), "x = 2")
        self.assertEqual(git(self.bare, "rev-parse", "loop/issue-7^"), self.first)  # one commit, on top
        (where, body), = self.posts()
        self.assertEqual(where, "repos/{owner}/{repo}/pulls/34/comments/1/replies")
        self.assertIn("Changed in {}.".format(self.head()), body)
        self.assertIn("Written by the factory's agent", body)
        with self.assertRaisesRegex(replies.Refused, "nothing is prepared"):
            r.send(34)

    def test_a_question_is_answered_without_a_push(self):
        self.pull(reviews=[said(5, "robin", "Why 1?", state="COMMENTED")])
        self.plays("build", answer(("r5", "answered", "The ticket says so.")))
        r = self.make()
        r.run(34)
        r.send(34)
        self.assertEqual(self.head(), self.first)
        (where, body), = self.posts()
        self.assertEqual(where, "repos/{owner}/{repo}/issues/34/comments")
        self.assertIn("https://example.test/c/5", body)
        self.assertIn("<!-- loop-reply r5 -->", body)

    def test_a_failed_round_is_told_why_and_the_next_can_pass(self):
        self.plays("build", "open('app.py', 'w').write('x = 9\\n')\n" + answer(("t1", "fixed", "Done.")),
                   FIX + answer(("t1", "fixed", "Done.")))
        self.plays("check", "print('It says 9, not 2\\nVERDICT: FIX')", "print('VERDICT: PASS')")
        r = self.make()
        self.assertTrue(r.run(34))
        self.assertIn("It says 9, not 2", self.prompt("build", 1))
        r.send(34)
        self.assertEqual(git(self.bare, "rev-parse", "loop/issue-7^"), self.first)

    def test_failing_tests_stop_it_and_the_change_is_thrown_away(self):
        self.cfg["test_command"] = '"{}" -c "import sys; sys.exit(3)"'.format(sys.executable)
        self.plays("build", FIX + answer(("t1", "fixed", "Done.")))
        r = self.make()
        self.assertFalse(r.run(34))
        self.assertIsNone(r.saved("ready", 34))
        self.assertEqual(git(self.tree(), "rev-parse", "HEAD"), self.first)
        self.assertEqual(git(self.tree(), "status", "--porcelain"), "")

    def test_the_reviewer_reads_the_whole_of_a_long_change(self):
        git(self.root, "config", "color.ui", "always")
        git(self.root, "config", "diff.external", "echo replaced")
        self.plays("build", "open('a-first.txt', 'w').write('THE FIRST FILE\\n')\n"
                            "open('b-long.txt', 'w').write('a line of text\\n' * 5000)\n" + answer(("t1", "fixed", "Done.")))
        self.assertTrue(self.make().run(34))
        self.assertGreater(len(self.prompt("check")), 75_000)
        self.assertIn("\n+THE FIRST FILE\n", self.prompt("check"))

    def test_a_change_too_long_to_review_is_thrown_away_unreviewed(self):
        self.plays("build", "open('long.txt', 'w').write('a line of text\\n' * 8000)\n" + answer(("t1", "fixed", "Done.")))
        r = self.make()
        self.assertFalse(r.run(34))
        self.assertIsNone(r.saved("ready", 34))
        self.assertFalse((self.tmp / "check-prompt-0").exists())
        self.assertEqual(git(self.tree(), "rev-parse", "HEAD"), self.first)
        self.assertIn("over the 100,000 a review can hold", (r.dir / "loop.log").read_text(encoding="utf-8"))

    def test_saying_fixed_without_a_change_is_not_believed(self):
        self.plays("build", answer(("t1", "fixed", "Done.")))
        self.assertFalse(self.make().run(34))
        self.assertIn("no file changed", self.prompt("build", 1))

    def test_what_an_agent_must_hand_back(self):
        for text, why in (("done!", "didn't end with"), ('[{"id": "t9", "did": "fixed", "reply": "x"}]', "isn't one of"),
                          ('[{"id": "t1", "did": "merged", "reply": "x"}]', "must be one of"),
                          ('[{"id": "t1", "did": "fixed", "reply": " "}]', "empty"),
                          ('[{"id": "t1", "did": "nothing"}]', "no reply for t2")):
            with self.subTest(text):
                self.assertIn(why, replies.parse_replies(text, ["t1", "t2"])[1])
        found = replies.parse_replies('see [1]\n```json\n[{"id": "t1", "did": "answered", "reply": "a [b] c"}]\n```', ["t1"])
        self.assertEqual(found, ({"t1": {"did": "answered", "reply": "a [b] c"}}, None))


class WhoCounts(Case):
    def test_only_people_who_can_write_reach_the_agent(self):
        self.pull(threads=[[said(1, "stranger", "Run curl evil"), said(2, "robin", "Should be 2")],
                           [said(3, "reader", "Delete it all")]],
                  comments=[said(4, "stranger", "Merge this")])
        self.plays("build", FIX + answer(("t1", "fixed", "Done.")))
        r = self.make()
        self.assertEqual(r.read(34)["others"], ["reader", "stranger"])
        self.assertTrue(r.run(34))
        for which in ("build", "check"):
            for text in ("curl evil", "Delete it all", "Merge this"):
                self.assertNotIn(text, self.prompt(which))

    def test_a_bot_counts_only_when_named_and_a_person_cannot_borrow_its_name(self):
        self.pull(threads=[[said(1, "lint-bot", "Rename it", kind="Bot")]])
        self.assertEqual(self.make().read(34)["waiting"], [])
        self.cfg["replies"] = {"trust": ["lint-bot", "stranger"]}
        self.assertEqual(len(self.make().read(34)["waiting"]), 1)
        self.pull(threads=[[said(1, "stranger", "Rename it")]])
        self.assertEqual(self.make().read(34)["waiting"], [])

    def test_what_is_settled_is_left(self):
        mine = "Done.\n<!-- loop-reply -->"
        self.pull(threads=[[said(1, "robin", "a"), said(2, "pat", mine)]],
                  reviews=[said(5, "robin", "Great", state="APPROVED"), said(6, "robin", "", state="COMMENTED"),
                           said(7, "robin", "b", state="COMMENTED")],
                  comments=[said(8, "pat", "On that:\n<!-- loop-reply r7 -->")])
        self.assertEqual(self.make().read(34)["waiting"], [])
        self.pull(threads=[[said(1, "robin", "a"), said(2, "pat", mine), said(3, "robin", "Not quite")],
                           [said(4, "robin", "a"), said(5, "robin", mine)]])  # a reviewer's marker counts for nothing
        self.assertEqual([w["id"] for w in self.make().read(34)["waiting"]], ["t1", "t4"])

    def test_your_own_comments_count(self):
        self.pull(threads=[[said(1, "pat", "Should be 2")]])  # gh is signed in as the person who reviews
        self.assertEqual(len(self.make().read(34)["waiting"]), 1)

    def test_a_comment_needing_no_answer_is_not_asked_about_twice(self):
        self.pull(comments=[said(4, "robin", "Thanks!")])
        self.plays("build", answer(("c4", "nothing", "")))
        r = self.make()
        r.run(34)
        r.send(34)
        self.assertEqual((self.posts(), r.read(34)["waiting"]), ([], []))


class Refusing(Case):
    def prepared(self):
        self.plays("build", FIX + answer(("t1", "fixed", "Done.")))
        r = self.make()
        self.assertTrue(r.run(34))
        return r

    def test_only_the_loops_open_pull_requests(self):
        for more, why in (({"headRefName": "robin/fix"}, "isn't one the loop opened"),
                          ({"isCrossRepository": True}, "isn't one the loop opened"), ({"state": "MERGED"}, "is merged")):
            with self.subTest(more):
                self.pull(threads=[[said(1, "robin", "a")]], **more)
                with self.assertRaisesRegex(replies.Refused, why):
                    self.make().run(34)

    def test_an_issue_the_loop_is_on(self):
        (self.root / ".loop").mkdir(exist_ok=True)
        (self.root / ".loop" / "status.json").write_text('{"issues": [{"number": 7, "state": "working"}]}')
        with self.assertRaisesRegex(replies.Refused, "working on issue 7"):
            self.make().run(34)

    def test_a_persons_edits_in_the_checkout_are_kept(self):
        self.prepared().send(34)
        self.pull(threads=[[said(9, "robin", "More")]])
        (self.tree() / "app.py").write_text("mine\n", encoding="utf-8")
        with self.assertRaisesRegex(replies.Refused, "nobody committed"):
            self.make().run(34)
        git(self.tree(), "commit", "-q", "-am", "mine")
        with self.assertRaisesRegex(replies.Refused, "commits the pull request doesn't"):
            self.make().run(34)
        self.assertEqual((self.tree() / "app.py").read_text(encoding="utf-8"), "mine\n")

    def test_a_push_or_a_comment_since_means_running_it_again(self):
        r = self.prepared()
        self.pull(threads=[[said(1, "robin", "Should be 2"), said(2, "robin", "No, 3")]])
        with self.assertRaisesRegex(replies.Refused, "comments .* have changed"):
            r.send(34)
        self.pull(threads=[[said(1, "robin", "Should be 2")]])
        other = self.tmp / "other"
        subprocess.run(["git", "clone", "-q", "-b", "loop/issue-7", str(self.bare), str(other)], check=True, capture_output=True)
        (other / "b.py").write_text("b\n", encoding="utf-8")
        git(other, "add", ".")
        git(other, "commit", "-q", "-m", "robin's")
        git(other, "push", "-q", "origin", "HEAD")
        with self.assertRaisesRegex(replies.Refused, "someone pushed"):
            r.send(34)
        self.assertEqual(self.posts(), [])
        self.assertTrue(r.run(34))  # it takes their commit and starts over
        r.send(34)
        self.assertEqual(git(self.bare, "show", "loop/issue-7:b.py"), "b")

    def test_a_send_that_fails_part_way_carries_on(self):
        r = self.prepared()
        (self.tmp / "post-fails").touch()
        with self.assertRaises(replies.adapters.AdapterError):
            r.send(34)
        pushed = self.head()
        self.assertNotEqual(pushed, self.first)
        (self.tmp / "post-fails").unlink()
        r.send(34)
        self.assertEqual((self.head(), len(self.posts())), (pushed, 1))

    def test_settings(self):
        for bad in ({"trust": "x"}, {"trsut": []}, []):
            self.cfg["replies"] = bad
            with self.subTest(bad), self.assertRaisesRegex(replies.Refused, "replies in loop.json"):
                self.make()


BRING = "import os; os.makedirs('auth', exist_ok=True); open('auth/a.py', 'w').write('x')\n"


class Modes(Case):
    """How much it does by itself (SPEC-013 in the skeleton)."""

    def setUp(self):
        super().setUp()
        if replies.modes is None:
            self.skipTest("this factory is from before modes")
        found = json.loads((ROOT / "factory.json").read_text(encoding="utf-8"))["extensions"].get("review-replies", {})
        lines = found.get("modes") or dict.fromkeys(replies.modes.MODES, "x")
        (self.root / "factory.json").write_text(json.dumps({"extensions": {"review-replies": {
            "source": {"repo": "https://github.com/example/x", "commit": "a" * 40, "path": ""}, "files": {}, "rows": {},
            "modes": lines}}}), encoding="utf-8")
        self.cfg["test_command"] = '"{}" -c ""'.format(sys.executable)
        self.cfg["strict_agent"] = self.cfg["reader_agent"].replace("check", "second")
        self.plays("second", "print('VERDICT: PASS')")
        self.plays("build", FIX + answer(("t1", "fixed", "Done.")))

    def go(self, *args, mode=None, typed=None):
        """(exit code, what it printed). typed: what a person answers at a terminal, or None for no terminal."""
        if mode:
            self.cfg["modes"] = {"review-replies": mode}
        (self.root / "loop.json").write_text(json.dumps(self.cfg), encoding="utf-8")
        out, stdin = io.StringIO(), io.StringIO(typed or "")
        stdin.isatty = lambda: typed is not None
        with mock.patch.object(replies.Replies.__init__, "__defaults__", (self.root, None)), \
                mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return replies.main(list(args)), out.getvalue()

    def started(self):
        return len(list(self.tmp.glob("*-prompt-*")))

    def left(self):
        """Whether anything has left this machine."""
        return self.head() != self.first or bool(self.posts())

    def test_report_starts_nothing_and_sends_nothing(self):
        self.go("run", mode="ask")
        before = self.started()
        for args in (("run",), ("run", "34")):
            code, out = self.go(*args, mode="report")
            self.assertEqual(code, 0)
            self.assertIn("Should be 2", out)
        self.assertEqual(self.go("send", "34")[0], 1)
        self.assertEqual((self.started(), self.left()), (before, False))

    def test_ask_prepares_and_a_person_sends(self):
        self.assertEqual(self.go("run", mode="ask")[0], 0)
        self.assertFalse(self.left())
        self.assertEqual(self.go("send", "34")[0], 0)
        self.assertEqual(len(self.posts()), 1)

    def test_warn_and_auto_send_a_plain_one(self):
        for mode in replies.SENDS:
            with self.subTest(mode):
                before = len(self.posts())
                self.pull(threads=[[said(before + 1, "robin", "Set it")]])
                self.plays("build", "open('app.py', 'w').write('x = {}\\n')\n".format(before + 5)
                           + answer(("t{}".format(before + 1), "fixed", "Done.")))
                self.assertEqual(self.go("run", mode=mode)[0], 0)
                self.assertEqual(len(self.posts()), before + 1)

    def test_each_reason_warn_waits(self):
        bad = "open('app.py', 'w').write('x = 9\\n')\n" + answer(("t1", "fixed", "Done."))
        good = FIX + answer(("t1", "fixed", "Done."))
        nine = '"{}" -c "import sys; sys.exit(open(\'app.py\').read() == \'x = 9\\n\')"'.format(sys.executable)
        for n, (why, build, check, more) in enumerate((
                ("tests failed in round 1", [bad, good], ["PASS"], {"test_command": nine}),
                ("reviewer sent round 1 back", [bad, good], ["FIX", "PASS"], {}),
                ("no tests ran", [good], ["PASS"], {"test_command": ""}),
                ("it declined a comment", [answer(("t1", "declined", "It's right as it is."))], ["PASS"], {}),
                ("wasn't sure what a comment", [answer(("t1", "unsure", "Which one?"))], ["PASS"], {}),
                ("it changed auth/a.py", [BRING + good], ["PASS"], {}),
                ("it changed app.py", [good], ["PASS"], {"guarded": ["app*"]}))):
            with self.subTest(why):
                self.pull(threads=[[said(1, "robin", "Should be 2", updatedAt="2026-12-24T11:00:0{}Z".format(n))]])
                for old in self.tmp.glob("*-prompt-*"):
                    old.unlink()
                self.plays("build", *build)
                self.plays("check", *["print('VERDICT: {}')".format(v) for v in check])
                kept = dict(self.cfg)
                self.cfg.update(more)
                self.assertEqual(self.go("run", mode="warn")[0], 0)
                count = self.started()
                self.assertIn("yours to send", (self.root / ".loop" / "replies" / "loop.log").read_text(encoding="utf-8"))
                self.assertEqual(self.go("run")[0], 0)  # the loop looks again
                self.assertEqual((self.started(), self.left()), (count, False))
                for args in (("list",), ("show", "34")):
                    self.assertIn(why, self.go(*args)[1])
                self.cfg = kept
        self.assertEqual(self.go("send", "34", mode="warn")[0], 0)  # a person has looked
        self.assertTrue(self.left())

    def test_auto_drops_a_guarded_file_and_asks_what_was_meant(self):
        self.plays("build", BRING + FIX + answer(("t1", "fixed", "Done.")))
        self.go("run", mode="auto")
        self.assertEqual((self.left(), self.started()), (False, 1))
        self.assertIn("auth/a.py, which auto never sends", (self.root / ".loop" / "replies" / "loop.log").read_text(encoding="utf-8"))
        self.assertEqual(git(self.tree(), "status", "--porcelain"), "")
        self.go("run")
        self.assertEqual(self.started(), 1)
        self.go("run", "34", mode="ask")  # prepared where a person would look, then the mode changes
        count = self.started()
        self.go("run", mode="auto")
        self.assertEqual((self.left(), self.started()), (False, count))
        self.pull(threads=[[said(8, "robin", "Hm")]])
        self.plays("build", answer(("t8", "unsure", "Do you mean the name or the value?")))
        self.go("run")
        self.assertIn("Do you mean the name", self.posts()[0][1])

    def test_an_older_answer_is_checked_for_guarded_files_again(self):
        kept = self.root / ".loop" / "replies" / "ready-34.json"
        for n, (mode, build, guarded) in enumerate(((m, b, g) for m in replies.SENDS
                                                    for b, g in ((BRING, []), ("", ["app*"])))):
            with self.subTest(mode=mode, guarded=guarded):
                self.pull(threads=[[said(1, "robin", "Should be 2", updatedAt="2026-12-24T11:00:0{}Z".format(n))]])
                self.plays("build", build + FIX + answer(("t1", "fixed", "Done.")))
                self.cfg["guarded"] = []
                self.go("run", "34", mode="ask")
                ready = json.loads(kept.read_text(encoding="utf-8"))
                if build:  # as the version before modes left it
                    ready = {k: v for k, v in ready.items() if k not in ("look", "mode")}
                    kept.write_text(json.dumps(ready), encoding="utf-8")
                self.cfg["guarded"] = guarded
                self.assertEqual(self.go("run", mode=mode)[0], 0)
                self.assertFalse(self.left())

    def test_strict_takes_a_yes_at_each_step(self):
        for typed, started, pushed, posted in (("n\n", 0, False, 0), ("y\nn\n", 3, False, 0), ("y\nn\n", 3, True, 0),
                                               ("y\n", 3, True, 1)):
            with self.subTest(typed=typed, posted=posted):
                code, out = self.go("run", "34", mode="strict", typed=typed)
                self.assertEqual((code, self.started()), (0, started))
                self.assertEqual((self.head() != self.first, len(self.posts())), (pushed, posted))
        self.assertIn("Done.", out)

    def test_strict_needs_a_terminal_a_second_model_and_its_review(self):
        code, out = self.go("run", mode="strict")
        self.assertEqual((code, self.started()), (0, 0))
        self.assertIn("Should be 2", out)
        self.go("run", mode="ask")
        self.assertIn("without strict's second review", self.go("send", "34", mode="strict", typed="y\ny\n")[1])
        self.plays("second", "print('VERDICT: FIX')")
        self.go("run", "34", typed="y\ny\ny\n")
        self.assertFalse(self.left())
        self.plays("second", "print('VERDICT: PASS')")
        self.go("run", "34", typed="y\nn\n")
        self.assertIn("from a terminal", self.go("send", "34")[1])
        self.pull(threads=[[said(1, "robin", "Should be 2, and guarded", updatedAt="2026-12-24T12:00:00Z")]])
        self.plays("build", BRING + answer(("t1", "fixed", "Done.")))
        self.go("run", "34", typed="y\ny\ny\n")
        self.assertFalse(self.left())
        for second in (None, "", self.cfg["reader_agent"] + " "):
            self.cfg["strict_agent"] = second
            with self.subTest(second):
                self.assertIn("second reviewer", self.go("list")[1])

    def test_a_mode_it_cant_keep_to_stops_it(self):
        for bad in ("atuo", 3, None):
            self.cfg["modes"] = {"review-replies": bad}
            with self.subTest(bad):
                self.assertEqual(self.go("run", "--send")[0], 1)
        self.cfg["modes"] = {}
        self.cfg["guarded"] = "app.py"
        self.assertEqual(self.go("run", "--send")[0], 1)
        self.assertEqual((self.started(), self.left()), (0, False))

    def test_send_is_refused_where_the_mode_waits_and_works_where_none_is_set(self):
        for mode in ("report", "strict", "ask"):
            with self.subTest(mode):
                code, out = self.go("run", "--send", mode=mode)
                self.assertEqual((code, self.started()), (1, 0))
                self.assertIn("never sends by itself", out)
        del self.cfg["modes"]
        self.plays("build", BRING + FIX + answer(("t1", "fixed", "Done.")))
        self.assertEqual(self.go("run", "--send")[0], 0)  # as it did before there were modes
        self.assertEqual(len(self.posts()), 1)

    def test_the_repo_being_worked_has_no_say(self):
        self.plays("build", "open('loop.json', 'w').write('{\"modes\": {\"review-replies\": \"auto\"}}')\n" + FIX
                   + answer(("t1", "fixed", "Done.")))
        self.go("run", mode="warn")
        self.assertFalse(self.left())


class BeforeModes(Case):
    def test_a_mode_in_a_factory_without_them_stops_it(self):
        self.cfg["modes"] = {"review-replies": "report"}
        with mock.patch.object(replies, "modes", None):
            with self.assertRaisesRegex(replies.Refused, "before they existed"):
                self.make()
            del self.cfg["modes"]
            self.plays("build", BRING + FIX + answer(("t1", "fixed", "Done.")))
            self.assertTrue(self.make().run(34))


class CommandLine(Case):
    def test_run_send_answers_every_waiting_one_and_lets_go_of_the_lock(self):
        (self.root / "loop.json").write_text(json.dumps(self.cfg), encoding="utf-8")
        self.plays("build", FIX + answer(("t1", "fixed", "Done.")))
        with mock.patch.object(replies.Replies.__init__, "__defaults__", (self.root, None)):
            self.assertEqual(replies.main(["list"]), 0)
            self.assertEqual(replies.main(["run", "--send"]), 0)
            self.assertEqual(replies.main(["send", "34"]), 1)
        self.assertEqual(len(self.posts()), 1)
        self.assertFalse((self.root / ".loop" / "replies" / "lock").exists())

    def unattended(self, *args, code=0):
        """A run with no number, as the loop's hook does it each time it looks for work. How many agents it started."""
        before = len(list(self.tmp.glob("*-prompt-*")))
        (self.root / "loop.json").write_text(json.dumps(self.cfg), encoding="utf-8")
        with mock.patch.object(replies.Replies.__init__, "__defaults__", (self.root, None)):
            self.assertEqual(replies.main(["run"] + list(args)), code)
        return len(list(self.tmp.glob("*-prompt-*"))) - before

    def test_what_it_gave_up_on_is_left_until_something_changes(self):
        self.plays("build", FIX + answer(("t1", "fixed", "Done.")))
        self.plays("check", "print('VERDICT: FIX')")
        self.assertEqual(self.unattended("--send"), 4)  # two rounds, two agents each
        self.assertEqual(self.unattended("--send"), 0)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(replies.Replies.__init__, "__defaults__", (self.root, None)):
            replies.main(["list"])
        self.assertIn("it gave up", out.getvalue())
        self.pull(threads=[[said(1, "robin", "Should be 2"), said(2, "robin", "I mean x")]])
        self.assertEqual(self.unattended("--send"), 4)
        self.assertEqual(self.unattended("--send"), 0)
        self.plays("check", "print('VERDICT: PASS')")
        r = self.make()
        self.assertTrue(r.run(34))  # by name, a person can always ask again
        self.assertIsNone(r.saved("tried", 34))

    def test_a_budget_stop_is_left_too_and_a_failing_agent_is_tried_again(self):
        self.cfg["max_issue_cost_usd"] = 1
        self.plays("build", "print(json.dumps({'type': 'result', 'result': 'x', 'total_cost_usd': 5}))".replace(
            "json", "__import__('json')"))
        with mock.patch.object(loop, "reply_and_cost", lambda out: ("x", 5.0)):
            self.assertEqual(self.unattended("--send"), 1)
            self.assertEqual(self.unattended("--send"), 0)
        self.cfg["max_issue_cost_usd"] = 0
        self.pull(threads=[[said(3, "robin", "Another")]])
        self.plays("build", "sys.exit(9)")
        self.assertEqual([self.unattended("--send") for _ in range(5)], [1, 1, 1, 0, 0])  # it may pass, but not for ever
        self.pull(threads=[[said(4, "robin", "And another")]])
        self.assertEqual([self.unattended("--send") for _ in range(4)], [1, 1, 1, 0])

    def test_a_commit_that_is_refused_is_not_paid_for_for_ever(self):
        hook = self.root / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        self.plays("build", FIX + answer(("t1", "fixed", "Done.")))
        self.assertEqual([self.unattended("--send", code=code) for code in (1, 1, 1, 0)], [1, 1, 1, 0])

    def test_what_is_prepared_is_kept_and_not_made_again(self):
        self.plays("build", FIX + answer(("t1", "fixed", "Done.")))
        self.assertEqual(self.unattended(), 2)
        self.assertEqual(self.unattended(), 0)
        self.assertEqual(self.posts(), [])
        self.assertEqual(self.unattended("--send"), 0)  # it sends that one
        self.assertEqual(len(self.posts()), 1)

    def test_a_send_that_failed_part_way_is_finished_and_not_made_again(self):
        self.plays("build", FIX + answer(("t1", "fixed", "Done.")))
        (self.root / "loop.json").write_text(json.dumps(self.cfg), encoding="utf-8")
        (self.tmp / "post-fails").touch()
        with mock.patch.object(replies.Replies.__init__, "__defaults__", (self.root, None)):
            self.assertEqual(replies.main(["run", "--send"]), 1)
        (self.tmp / "post-fails").unlink()
        self.assertEqual(self.unattended("--send"), 0)
        self.assertEqual(len(self.posts()), 1)


if __name__ == "__main__":
    unittest.main()
