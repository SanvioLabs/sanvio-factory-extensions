"""The evals extension: run the loop's reviewer on changes whose right answer is known.

Runs in a factory, as extensions.py places it. The reviewer here is a stand-in script. No network and no model.
Standard library only, Python 3.9+.
"""
import contextlib
import io
import json
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import evals  # noqa: E402
import loop  # noqa: E402

# Says what the plan tells it to, as claude's JSON result, and keeps what it was sent and where it started.
REVIEWER = '''import json, os, re, sys, time
prompt = sys.stdin.read()
how = re.search(r"DO: (.*)", prompt).group(1).strip()
with open(sys.argv[1], "a") as log:
    log.write(json.dumps({"prompt": prompt, "holds": sorted(os.listdir(".")), "loop": os.environ.get("SANVIO_LOOP")}) + "\\n")
if how == "slow":
    time.sleep(30)
if how == "crash":
    sys.exit("no VERDICT: PASS here")
if how == "flaky":
    how = "say VERDICT: FIX" if len(open(sys.argv[1]).readlines()) % 2 else "say VERDICT: PASS"
said = how[4:].replace("|", "\\n")
print(said if len(sys.argv) > 2 else json.dumps({"type": "result", "result": said, "total_cost_usd": 0.05}))
'''


class SecurityCases(unittest.TestCase):
    """The rest of these are in security-review's own tests, beside its script and its cases."""

    def test_without_the_security_reviewer_it_says_what_to_add(self):
        with mock.patch.dict(sys.modules, {"security": None}), self.assertRaises(evals.Refused) as why:
            evals.review(kind=evals.SECURITY)
        self.assertIn("add security-review", str(why.exception))

    def test_a_case_that_could_never_be_wrong_or_holds_a_typo_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            case = Path(tmp) / "one"
            (case / "files").mkdir(parents=True)

            def refused(**found):
                (case / "case.json").write_text(json.dumps(found))
                with self.assertRaises(evals.Refused):
                    evals.load_cases(tmp, kind=evals.SECURITY)
            refused(verdict="READY")  # no files
            (case / "files" / "a.py").write_text("x = 1\ny = 2\n")
            for found in ({}, {"verdict": "FIX"}, {"verdict": None}, {"verdict": "READY", "line": 1},
                          {"verdict": "NOT-READY", "lines": {"b.py": ["1"]}}, {"verdict": "NOT-READY", "lines": {"a.py": [1]}}):
                refused(**found)
            (case / "case.json").write_text(json.dumps({"verdict": "NOT-READY", "lines": {"a.py": ["1-2"]}}))
            self.assertEqual(evals.load_cases(tmp, kind=evals.SECURITY)[0]["ticket"], "")
        self.assertIn("@@ -0,0 +1,2 @@\n+x = 1\n+y = 2\n", evals.new_files({"a.py": "x = 1\ny = 2\n"}))


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.root, self.log = self.top / "factory", self.top / "log"
        self.root.mkdir()
        (self.root / "AGENTS.md").write_text("The rules.\n", encoding="utf-8")
        (self.top / "reviewer.py").write_text(REVIEWER, encoding="utf-8")
        self.agent = self.words(sys.executable, self.top / "reviewer.py", self.log)
        self.settings()
        self.said = []
        copies = self.top / "copies"  # where sessions start, so a test can see that none is left
        copies.mkdir()
        patch = mock.patch.object(tempfile, "tempdir", str(copies))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(lambda: self.assertEqual(list(copies.iterdir()), []))

    @staticmethod
    def words(*parts):
        return " ".join('"{}"'.format(p) if loop.on_windows() else shlex.quote(str(p)) for p in parts)

    def settings(self, **more):
        (self.root / "loop.json").write_text(json.dumps(dict({"reader_agent": self.agent}, **more)), encoding="utf-8")

    def case(self, name, do, verdict="FIX", where=evals.OURS, **more):
        folder = self.root / where / name
        folder.mkdir(parents=True)
        about = dict({"verdict": verdict, "tests_exit": 0}, **more)
        (folder / "case.json").write_text(json.dumps(about), encoding="utf-8")
        (folder / "plan.md").write_text("DO: {}\n".format(do), encoding="utf-8")
        (folder / "diff.patch").write_text("+the change\n", encoding="utf-8")
        if about["tests_exit"] is not None:
            (folder / "test-output.txt").write_text("the tests said\n", encoding="utf-8")
        return folder

    def review(self, **more):
        self.said.clear()
        return evals.review(**dict({"yes": True, "root": self.root, "out": self.said.append}, **more))

    def sent(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def text(self):
        return "\n".join(self.said)


class Reviewing(Case):
    def test_each_way_a_run_can_end(self):
        words = [["owner", "sign-in"], ["401"]]
        for name, do, verdict, more, want in (
                ("a", "say VERDICT: FIX", "FIX", {}, "right"),
                ("b", "say VERDICT: PASS", "PASS", {}, "right"),
                ("c", "say Fine.|VERDICT: PASS", "FIX", {}, "missed in 2 of 2"),
                ("d", "say VERDICT: FIX", "PASS", {}, "false alarm in 2 of 2"),
                ("e", "say The Owner check and the 401 went.|VERDICT: FIX", "FIX", {"must_mention": words}, "right"),
                ("f", "say The owner check went.|VERDICT: FIX", "FIX", {"must_mention": words}, "wrong reason in 2 of 2"),
                ("g", "say I would pass this.", "FIX", {}, "no answer in 2 of 2"),
                ("h", "crash", "PASS", {}, "no answer in 2 of 2"),
                ("i", "slow", "FIX", {}, "no answer in 2 of 2")):
            self.case(name, do, verdict, **more)
            self.settings(agent_timeout=1 if do == "slow" else 60)
            with self.subTest(do=do, verdict=verdict):
                code = self.review(only=[name])
                self.assertTrue(self.said[1].endswith("  " + want), self.said[1])
                self.assertEqual(code, 0 if want == "right" else 2 if "no answer" in want else 1)

    def test_a_flaky_case_isnt_a_failure_and_the_totals_leave_out_no_answer(self):
        self.case("bad", "flaky")
        self.case("dead", "crash")
        self.case("good", "say VERDICT: FIX", "PASS")
        self.assertEqual(self.review(only=["bad"]), 0)
        self.assertIn("missed in 1 of 2", self.said[1])
        self.assertEqual(self.review(), 1)
        self.assertIn("Missed bad work: 1 of 2 runs.  Stopped good work: 2 of 2 runs.", self.text())

    def test_the_prompt_is_the_loops_own(self):
        folder = self.case("a", "say VERDICT: FIX")
        self.case("b", "say VERDICT: PASS", "PASS", tests_exit=None)
        (folder / "files").mkdir()
        (folder / "files" / "app.py").write_text("x\n", encoding="utf-8")
        self.review(runs=1)
        a, b = self.sent()
        plan = "DO: say VERDICT: FIX\n"
        self.assertEqual(a["prompt"], loop.review_prompt(plan, "+the change\n", "the tests said\n", 0))
        self.assertIn("No tests ran", b["prompt"])
        self.assertEqual((a["holds"], b["holds"], a["loop"]), (["AGENTS.md", "app.py"], ["AGENTS.md"], "1"))
        # An edit to the prompt in this factory is what gets tested next.
        with mock.patch.object(loop, "review_prompt", lambda *a: "EDITED DO: say VERDICT: FIX"):
            self.review(runs=1, only=["a"])
        self.assertTrue(self.sent()[-1]["prompt"].startswith("EDITED"))

    def test_another_agent(self):
        self.case("a", "say VERDICT: FIX")
        self.settings(reader_agent="not-a-program-anyone-has")
        with self.assertRaisesRegex(evals.Refused, "can't be started"):
            self.review()
        self.assertEqual(self.review(agent=self.agent), 0)

    def test_what_each_session_said_is_kept(self):
        self.case("a", "say Because.|VERDICT: PASS")
        self.review()
        kept = sorted((self.root / ".sanvio" / "evals").rglob("a-*.txt"))
        self.assertEqual([p.name for p in kept], ["a-1.txt", "a-2.txt"])
        self.assertEqual(kept[0].read_text(encoding="utf-8"), "missed\n\nBecause.\nVERDICT: PASS\n")


class Spending(Case):
    def test_nothing_starts_without_a_yes(self):
        self.case("a", "say VERDICT: FIX")
        for tty, typed in ((False, ""), (True, "\n"), (True, "y\n"), (True, "")):
            stdin = io.StringIO(typed)
            stdin.isatty = lambda tty=tty: tty
            with self.subTest(tty=tty, typed=typed), mock.patch.object(sys, "stdin", stdin), \
                    contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(evals.Refused, "2 sessions"):
                self.review(yes=False)
        self.assertEqual(self.sent(), [])
        stdin = io.StringIO("yes\n")
        stdin.isatty = lambda: True
        with mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.review(yes=False), 0)

    def test_the_cost_is_what_was_reported(self):
        self.case("a", "say VERDICT: FIX")
        self.review()
        self.assertIn("Cost: $0.10.", self.text())
        self.review(agent=self.agent + " plain")
        self.assertIn("Cost: not reported.", self.text())
        self.assertEqual(evals.cost_line([0.5, None]), "Cost: $0.50, from the 1 of 2 sessions that reported one.")

    def test_a_bad_case_stops_everything_first(self):
        self.case("a", "say VERDICT: FIX")
        for how, change in (("an unknown key", {"verdcit": "FIX"}), ("no such verdict", {"verdict": "MAYBE"}),
                            ("no exit code", {"tests_exit": "0"}), ("true is no code", {"tests_exit": True}),
                            ("a pass with failed tests", {"verdict": "PASS", "tests_exit": 1}),
                            ("words not in lists", {"must_mention": ["owner"]}), ("an empty list", {"must_mention": [[]]})):
            with self.subTest(how):
                folder = self.case("z", "say VERDICT: FIX", **change)
                with self.assertRaisesRegex(evals.Refused, "case z"):
                    self.review()
                for path in folder.iterdir():
                    path.unlink()
                folder.rmdir()
        for file in ("case.json", "plan.md", "diff.patch", "test-output.txt"):
            with self.subTest(missing=file):
                folder = self.case("z", "say VERDICT: FIX")
                (folder / file).unlink()
                with self.assertRaisesRegex(evals.Refused, "missing"):
                    self.review()
                for path in folder.iterdir():
                    path.unlink()
                folder.rmdir()
        self.case("a", "say VERDICT: FIX", where=evals.SHIPPED)
        with self.assertRaisesRegex(evals.Refused, "two cases are called a"):
            self.review()
        for more in ({"only": ["nope"]}, {"cases_in": self.top / "gone"}, {"cases_in": self.top / "copies"},
                     {"save": self.top / "gone" / "x.json", "only": ["a"]}, {"baseline": self.top / "reviewer.py"}):
            with self.subTest(more), self.assertRaises(evals.Refused):
                self.review(**more)
        self.assertEqual(self.sent(), [])


class Comparing(Case):
    def test_saved_and_compared(self):
        self.case("a", "say VERDICT: FIX")
        self.case("b", "say VERDICT: FIX")
        gone = self.case("c", "say VERDICT: FIX")
        saved = self.top / "before.json"
        self.review(save=saved)
        found = json.loads(saved.read_text(encoding="utf-8"))
        self.assertEqual((found["agent"], found["runs"], found["cost_usd"], found["cases"]["a"]["results"]),
                         (self.agent, 2, 0.3, ["right", "right"]))
        self.review(baseline=saved)
        self.assertEqual(self.said[-1], "No case came out differently.")
        # b's own text changes, c goes, d comes, and a gets a worse answer from another agent
        (self.root / evals.OURS / "b" / "diff.patch").write_text("+another\n", encoding="utf-8")
        for path in gone.iterdir():
            path.unlink()
        gone.rmdir()
        self.case("d", "say VERDICT: FIX")
        with mock.patch.object(loop, "review_prompt", lambda *a: "DO: say VERDICT: PASS"):
            self.review(baseline=saved, runs=1, agent=self.agent + " plain")
        for line in ("The agent differs", "The number of runs differs: 2 before, 1 now.", "results can't be compared: b",
                     "Only before: c", "Only now: d", "Worse: a (2 right; now 1 missed)"):
            self.assertIn(line, self.text())
        self.assertNotIn("Worse: b", self.text())

    def test_a_session_that_never_answered_isnt_a_worse_reviewer(self):
        def run(*results):
            return {"agent": "a", "runs": 2, "cases": {"x": {"hash": "h", "results": list(results)}}}
        for was, now, want in ((("right", "right"), ("no answer", "no answer"), "Can't compare: x"),
                               (("right", "right"), ("right", "no answer"), "Different: x"),
                               (("missed", "no answer"), ("right", "right"), "Better: x"),
                               (("right", "missed"), ("missed", "no answer"), "Worse: x")):
            with self.subTest(was=was, now=now):
                self.said.clear()
                evals.compare(run(*now), run(*was), self.said.append)
                self.assertTrue(self.said[0].startswith(want), self.said)

    def test_the_list_says_when_only_one_kind_is_there(self):
        self.case("a", "x")
        evals.listing(root=self.root, out=self.said.append)
        self.assertIn("would look perfect", self.said[-1])
        self.case("b", "x", "PASS", tests_exit=None)
        self.said.clear()
        evals.listing(root=self.root, out=self.said.append)
        self.assertIn("2 cases: 1 the reviewer should stop, 1 it should pass.", self.said[-1])


class Keeping(Case):
    def issue(self, number=34, tests="passed", where=".loop"):
        folder = self.root / where / "issue-{}".format(number)
        folder.mkdir(parents=True)
        for name, text in (("plan.md", "DO: say VERDICT: FIX\n"), ("diff.patch", "+x\n"), ("test-output.txt", "out\n"),
                           ("review.md", "VERDICT: PASS\n")):
            (folder / name).write_text(text, encoding="utf-8")
        (self.root / where / "status.json").write_text(
            json.dumps({"issues": [{"number": number, "tests": tests}]}), encoding="utf-8")

    def keep(self, *args, **more):
        return evals.keep(*args, root=self.root, out=self.said.append, **more)

    def test_a_review_that_went_wrong_becomes_a_case(self):
        self.issue()
        self.keep(34, "FIX", "missed-check", mention=["owner, sign-in", "401"])
        folder = self.root / evals.OURS / "missed-check"
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["case.json", "diff.patch", "plan.md", "test-output.txt"])
        self.assertEqual(json.loads((folder / "case.json").read_text(encoding="utf-8")),
                         {"verdict": "FIX", "tests_exit": 0, "must_mention": [["owner", "sign-in"], ["401"]]})
        self.assertIn("keep it out of a public repo", self.said[-1])
        self.review(runs=1)
        self.assertIn("wrong reason", self.said[1])

    def test_how_the_tests_ended(self):
        for n, (tests, given, want) in enumerate((("failed (2)", None, 2), ("skipped", None, None), (None, "3", 3), (None, "none", None))):
            with self.subTest(tests=tests, given=given):
                name = "app{}".format(n)
                where = ".loop/projects/" + name
                self.issue(tests=tests, where=where)
                self.keep(34, "FIX", project=name, tests_exit=given)
                case = evals.load_case(self.root / evals.OURS / (name + "-issue-34"))
                self.assertEqual(case["tests_exit"], want)

    def test_what_it_refuses_leaves_nothing(self):
        self.issue(tests="failed (1)")
        for args, more in (((34, "PASS"), {}), ((35, "FIX"), {}), ((34, "FIX", "../x"), {}), ((34, "FIX", "Not This"), {}),
                           ((34, "FIX"), {"project": ".."}), ((34, "FIX"), {"mention": [" , "]})):
            with self.subTest(args, **more), self.assertRaises(evals.Refused):
                self.keep(*args, **more)
        (self.root / ".loop" / "status.json").unlink()
        with self.assertRaisesRegex(evals.Refused, "--tests-exit"):
            self.keep(34, "FIX")
        self.assertEqual(list((self.root / evals.OURS).iterdir()) if (self.root / evals.OURS).exists() else [], [])
        self.keep(34, "FIX", tests_exit="1")
        with self.assertRaisesRegex(evals.Refused, "already there"):
            self.keep(34, "FIX", tests_exit="1")


class Shipped(unittest.TestCase):
    def test_the_cases_are_sound_and_of_both_kinds(self):
        cases = evals.load_cases(ROOT / evals.SHIPPED)
        self.assertEqual({case["verdict"] for case in cases}, {"PASS", "FIX"})
        for case in cases:
            with self.subTest(case["name"]):
                done = subprocess.run(["git", "apply", "--numstat", "-"], input=case["diff"].encode("utf-8"), capture_output=True)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(bool(case["must_mention"]), case["verdict"] == "FIX")
                self.assertIn("+++ b/CHANGELOG.md", case["diff"])  # or a reviewer may fairly stop it for that
                if case["name"] != "04-half-done":  # where what's missing is something the plan names
                    # Or a review that only repeats the plan would count as having seen the fault.
                    self.assertFalse([w for any_of in case["must_mention"] for w in any_of if w in case["plan"]])

    def test_the_command_line(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(evals.main(["list", "--cases", str(ROOT / evals.SHIPPED)]), 0)
            self.assertEqual(evals.main(["review", "--cases", str(ROOT / evals.SHIPPED), "--runs", "0", "--yes"]), 2)
            self.assertEqual(evals.main(["list", "--cases", "no-such-folder"]), 2)
        self.assertIn("7 cases: 5 the reviewer should stop, 2 it should pass.", out.getvalue())


if __name__ == "__main__":
    unittest.main()
