"""The aws-code-review extension: the files it writes for AWS's agents, and the findings a team accepts.

Runs in a factory, as extensions.py places it. gh here is a stand-in, and nothing calls AWS. Standard library only,
Python 3.9+.
"""
import contextlib
import datetime
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import aws_code_review as acr  # noqa: E402

TODAY = datetime.date(2026, 12, 24)
LOOK = {"id": "look-for-example", "kind": "look-for", "text": "Something to check."}
LIMIT = {"id": "no-merge", "kind": "boundary", "text": "Never merge a pull request."}
AGENTS = "# How to work here\n\n## Done means the gate passes\n\nIts gate passed.\nShow the output.\n\nMore.\n\n## Next\n"


def accepted(**changes):
    return dict({"id": "ignore-example", "kind": "ignore", "text": "A finding.", "reason": "It's an example.",
                 "date": "2026-12-01", "review_by": "2027-03-01", "issue": 12}, **changes)


class Factory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.clone = self.root / "projects" / "app"
        self.clone.mkdir(parents=True)
        (self.root / "steering").mkdir()
        (self.root / "AGENTS.md").write_text(AGENTS, encoding="utf-8")
        self.rules(LOOK, LIMIT)
        self.calls, self.seen, self.opened = [], "PRIVATE", "https://github.com/o/r/issues/42"

    def rules(self, *rules):
        (self.root / acr.RULES).write_text(json.dumps(rules), encoding="utf-8")

    def exceptions(self, *rules):
        (self.root / acr.EXCEPTIONS).write_text(json.dumps(rules), encoding="utf-8")

    def kept(self):
        path = self.root / acr.EXCEPTIONS
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    def gh(self, command, **_):
        self.calls.append(command)
        said = self.seen if command[1] == "repo" else self.opened
        return subprocess.CompletedProcess(command, 1 if said is None else 0, (said or "").encode(), b"HTTP 401")

    def run_it(self, *argv):
        said = io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said), \
                mock.patch.object(acr.subprocess, "run", self.gh):
            code = acr.main(list(argv), self.root, TODAY)
        return code, said.getvalue()

    def security(self, *more):
        return self.run_it("security", "--project", str(self.clone), *more)

    def devops(self, *more):
        return self.run_it("devops", "--project", str(self.clone), *more)

    def accept(self, *more, finding="No rate limit on /health", reason="It returns a constant"):
        return self.run_it("except", "--finding", finding, "--reason", reason, *more)

    def filtering(self):
        return (self.clone / acr.FILTERING).read_text(encoding="utf-8")


class Rules(Factory):
    def test_the_ones_that_come_with_it_hold_and_fit_aws(self):
        rules = json.loads((ROOT / acr.RULES).read_text(encoding="utf-8"))
        self.assertEqual(acr.problems(rules), [])
        self.assertFalse([rule for rule in rules if rule["kind"] == "ignore"])
        self.rules(*rules)
        self.assertEqual(self.run_it("pack", "--out", str(self.root / "pack"))[0], 0)
        self.assertEqual(self.devops("--out", str(self.root / "out"))[0], 0)

    def test_the_security_rules_are_the_security_reviewers_own_words(self):
        rules = json.loads((ROOT / acr.RULES).read_text(encoding="utf-8"))
        quoted = [rule for rule in rules if "source" in rule]
        self.assertGreaterEqual(len(quoted), 7)
        for rule in quoted:
            text = (ROOT / rule["source"]["file"]).read_text(encoding="utf-8")
            part = text.split("## {}\n".format(rule["source"]["heading"]), 1)[1].split("\n## ", 1)[0]
            self.assertIn("- " + rule["text"], acr.one_line(part), rule["id"])
            self.assertEqual(part.count("\n- "), len(quoted), "a thing to look for has no rule")

    def test_each_shape_that_is_wrong_is_named(self):
        for change, why in (({"id": "Not_Kebab"}, "needs an id"), ({"kind": "watch"}, "needs a kind"), ({"text": " "}, "its text"),
                            ({"source": {"file": "x.md"}}, "source without"), ({"projects": ["a/b"]}, "projects"),
                            ({"projects": []}, "projects"), ({"reason": ""}, "a reason"), ({"date": "2026-02-30"}, "YYYY-MM-DD"),
                            ({"review_by": None}, "YYYY-MM-DD"), ({"review_by": "2026-11-30"}, "before its date"),
                            ({"issue": True}, "issue's number"), ({"issue": 0}, "issue's number"), ({"issue": "none"}, "issue_reason"),
                            ({"path": ""}, "empty path"), ({"skip": "a/**"}, "skip"), ({"skip": ["a\nb"]}, "skip")):
            said = acr.problems([accepted(**change)])
            self.assertEqual(len(said), 1, change)
            self.assertIn(why, said[0], change)
        self.assertEqual(acr.problems([accepted(), accepted(id="two", issue="none", issue_reason="Nothing left to do.")]), [])
        self.assertIn("used twice", acr.problems([LOOK, LOOK])[0])
        self.assertIn("ignore rule", acr.problems([dict(LOOK, skip=["a"])])[0])
        self.assertTrue(acr.problems({}) and acr.problems(["x"]))

    def test_rules_that_dont_hold_write_nothing(self):
        for write in (lambda: self.rules(dict(LOOK, text="")), lambda: self.exceptions(accepted(reason="")),
                      lambda: (self.root / acr.RULES).write_text("{", encoding="utf-8")):
            write()
            code, said = self.security()
            self.assertEqual(code, 1)
            self.assertIn("Refused", said)
            self.assertFalse((self.clone / acr.FILTERING).exists())


class Security(Factory):
    def test_accepted_findings_and_skipped_paths_and_nothing_to_look_for(self):
        self.exceptions(accepted(skip=["generated/**", "**/*.snap"]), accepted(id="two", text="Another.", path="old/**"),
                        accepted(id="three", text="Only the web's.", projects=["web"]))
        self.assertEqual(self.security()[0], 0)
        said = self.filtering()
        self.assertIn("\n## Code Review\n\n### IgnorePatterns\n\ngenerated/**\n\n**/*.snap\n\n### ContextHints\n\n"
                      "- A finding. Reason: It's an example. (2026-12-01)\n"
                      "- Another. Applies to old/**. Reason: It's an example. (2026-12-01)\n", said)
        self.assertNotIn("web", said)
        self.assertNotIn("Something to check", said)

    def test_past_awss_limits_it_writes_nothing_and_names_the_rule(self):
        many = [accepted(id="n-{}".format(n), text="Finding {}.".format(n)) for n in range(21)]
        for rules, name in ((many, "n-20"), ([accepted(id="long", text="x" * 500)], "long"),
                            ([accepted(id="globs", skip=["p{}/**".format(n) for n in range(1001)])], "globs")):
            self.exceptions(*rules)
            code, said = self.security()
            self.assertEqual(code, 1)
            self.assertIn(name, said)
            self.assertFalse((self.clone / acr.FILTERING).exists())
        self.exceptions(*many[:20])
        self.assertEqual(self.security()[0], 0)

    def test_check_writes_nothing_and_fails_on_a_difference(self):
        self.exceptions(accepted())
        self.assertEqual(self.security("--check")[0], 1)
        self.assertFalse((self.clone / acr.FILTERING).exists())
        self.security()
        self.assertEqual(self.security("--check")[0], 0)
        (self.clone / acr.FILTERING).write_text(self.filtering().replace("an example", "changed"), encoding="utf-8")
        code, said = self.security("--check")
        self.assertEqual(code, 1)
        self.assertIn("+- A finding. Reason: It's an example.", said)
        self.assertIn("changed", self.filtering())

    def test_a_folder_that_isnt_there(self):
        self.assertEqual(self.run_it("security", "--project", str(self.root / "gone"))[0], 1)
        self.assertFalse((self.root / "gone").exists())


class DevopsAndPack(Factory):
    def yaml(self):
        return (self.clone / acr.CODE_REVIEW).read_text(encoding="utf-8")

    def test_the_deep_review_is_for_the_branch_the_loop_works_from(self):
        self.devops()
        self.assertIn('    - when:\n        target_branch: "main"\n      review_depth: verification-testing\n', self.yaml())
        (self.root / "loop.json").write_text('{"projects": {"app": {"base": "trunk"}}}', encoding="utf-8")
        self.assertEqual(self.devops("--check")[0], 1)
        self.devops()
        self.assertIn('"trunk"', self.yaml())
        (self.clone / "loop.json").write_text('{"base": "develop"}', encoding="utf-8")
        self.devops()
        self.assertIn('"develop"', self.yaml())

    def test_the_instructions_hold_the_limits_and_what_done_means(self):
        out = self.root / "out"
        self.assertEqual(self.devops("--out", str(out))[0], 0)
        self.assertEqual((out / "instructions.md").read_text(encoding="utf-8"), "# Instructions\n\n## Boundaries\n\n"
                         "- Never merge a pull request.\n\n## Done\n\nIts gate passed.\nShow the output.\n")
        (out / "instructions.md").write_text("other\n", encoding="utf-8")
        self.assertEqual(self.devops("--out", str(out), "--check")[0], 1)

    def test_with_no_meaning_of_done_or_too_much_text_nothing_is_written(self):
        for agents, rules in (("# Hello\n", [LIMIT]), ("\n## Done means the gate passes\n\n## Next\n", [LIMIT]),
                              (AGENTS, [dict(LIMIT, id="n-{}".format(n), text="y" * 499) for n in range(60)])):
            (self.root / "AGENTS.md").write_text(agents, encoding="utf-8")
            self.rules(*rules)
            self.assertEqual(self.devops("--out", str(self.root / "out"))[0], 1)
            self.assertFalse((self.root / "out").exists() or (self.clone / acr.CODE_REVIEW).exists())

    def test_the_pack_is_a_file_for_each_thing_to_look_for(self):
        self.exceptions(accepted())
        out = self.root / "pack"
        self.assertEqual(self.run_it("pack", "--out", str(out))[0], 0)
        self.assertEqual([path.name for path in out.iterdir()], ["look-for-example.json"])
        self.assertEqual(json.loads((out / "look-for-example.json").read_text(encoding="utf-8")),
                         {"name": "look-for-example", "description": "Something to check.", "id": "look-for-example"})

    def test_a_requirement_over_awss_limits_writes_none(self):
        for bad in (dict(LOOK, id="long", text="x" * 501), dict(LOOK, id="x" * 81)):
            self.rules(LOOK, bad)
            code, said = self.run_it("pack", "--out", str(self.root / "pack"))
            self.assertEqual(code, 1)
            self.assertIn(bad["id"], said)
            self.assertFalse((self.root / "pack").exists())


class Except(Factory):
    def test_it_opens_an_issue_and_adds_the_finding_to_the_teams_file(self):
        before = (self.root / acr.RULES).read_bytes()
        code, said = self.accept("--project", "app", "--path", "api/**")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.kept(), [{
            "id": "ignore-no-rate-limit-on-health", "kind": "ignore", "text": "No rate limit on /health",
            "reason": "It returns a constant", "date": "2026-12-24", "review_by": "2027-03-24", "path": "api/**",
            "projects": ["app"], "issue": 42}])
        self.assertEqual((self.root / acr.RULES).read_bytes(), before)
        self.assertEqual(self.calls[0][1:], acr.SEEN_BY)
        self.assertEqual(self.calls[1][1:4], ["issue", "create", "--title=Exception: No rate limit on /health"])
        self.security()
        self.assertIn("No rate limit on /health", self.filtering())
        self.accept()
        self.assertEqual([rule["id"] for rule in self.kept()], ["ignore-no-rate-limit-on-health", "ignore-no-rate-limit-on-health-2"])

    def test_a_public_repo_needs_a_yes(self):
        for seen in ("PUBLIC", "", "SECRET", None):
            self.seen = seen
            self.assertEqual(self.accept()[0], 1, seen)
        self.assertEqual((self.kept(), [call for call in self.calls if call[1] == "issue"]), ([], []))
        self.seen = "PUBLIC"
        self.assertEqual(self.accept("--public-ok")[0], 0)
        self.assertEqual(len(self.kept()), 1)

    def test_nothing_is_written_without_an_issue(self):
        for opened in (None, "done"):
            self.opened = opened
            self.assertEqual(self.accept()[0], 1)
        self.assertEqual(self.kept(), [])

    def test_what_cant_be_used_opens_no_issue(self):
        self.assertEqual(self.accept(reason=" ")[0], 1)
        self.assertEqual(self.accept(finding="x" * 500)[0], 1)
        self.exceptions(*[accepted(id="n-{}".format(n)) for n in range(20)])
        self.assertEqual(self.accept()[0], 1)
        self.assertEqual(self.calls, [])

    def test_a_dry_run_changes_nothing(self):
        code, said = self.accept("--dry-run")
        self.assertEqual((code, self.calls, self.kept()), (0, [], []))
        self.assertIn("gh issue create", said)

    def test_due_lists_what_is_past_its_date(self):
        self.exceptions(accepted(review_by="2026-12-23"), accepted(id="today", review_by="2026-12-24"))
        code, said = self.run_it("due")
        self.assertEqual((code, said), (1, "ignore-example  2026-12-23  issue 12\n"))
        self.exceptions(accepted())
        self.assertEqual(self.run_it("due")[0], 0)


class Alone(unittest.TestCase):
    def test_the_file_commands_run_without_the_factory_and_name_no_aws_command(self):
        """REQ-004, and what a product repo's CI needs: only this script and the rules."""
        source = (ROOT / "scripts" / "aws_code_review.py").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"subprocess\.(?:run|Popen|call|check_\w+)\((.*?),", source), ['["gh"] + args'])
        self.assertNotRegex(source, r"(?m)^(import|from) (loop|security|aws_scan|urllib|http|socket|boto)")
        with tempfile.TemporaryDirectory() as tmp:
            for path in ("scripts/aws_code_review.py", acr.RULES):
                (Path(tmp) / path).parent.mkdir(exist_ok=True)
                (Path(tmp) / path).write_bytes((ROOT / path).read_bytes())
            done = subprocess.run([sys.executable, "scripts/aws_code_review.py", "security", "--project", "."], cwd=tmp,
                                  capture_output=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue((Path(tmp) / acr.FILTERING).exists())


if __name__ == "__main__":
    unittest.main()
