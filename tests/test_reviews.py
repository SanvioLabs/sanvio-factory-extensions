"""Which extensions a person has reviewed (tests/reviews.py), each test in a throwaway git repo."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "reviews.py"
HERE = "SanvioLabs/sanvio-factory-extensions"
ELSEWHERE_COMMIT = "a" * 40
GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid")


def entry(name, **more):
    found = {"name": name, "title": name, "summary": "Does " + name, "author": "Someone", "category": "build",
             "repo": HERE, "folder": "extensions/" + name}
    found.update(more)
    return found


class Reviews(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.git("init", "-q")
        self.git("config", "commit.gpgsign", "false")
        for name in ("alpha", "beta", "gamma"):
            (self.root / "extensions" / name).mkdir(parents=True)
            (self.root / "extensions" / name / "extension.json").write_text("{}\n")
        self.write([entry("alpha"), entry("beta"), entry("gamma"),
                    entry("workflows", repo="SanvioLabs/sanvio-factory", folder="workflows")])
        self.commit("start")

    def git(self, *args):
        done = subprocess.run(["git", "-C", str(self.root)] + list(args), capture_output=True, text=True, env=GIT_ENV)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def write(self, entries, categories=("build", "review", "tracker", "report")):
        data = {"categories": list(categories), "entries": entries}
        (self.root / "reviews.json").write_text(json.dumps(data, indent=2) + "\n")

    def read(self):
        return json.loads((self.root / "reviews.json").read_text())

    def run_it(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root)] + list(args),
                              capture_output=True, text=True, env=GIT_ENV)

    def listed(self):
        done = self.run_it("list")
        self.assertEqual(done.returncode, 0, done.stderr)
        return {e["name"]: e for e in json.loads(done.stdout)}

    def test_nothing_reviewed_lists_nothing_and_checks_clean(self):
        self.assertEqual(self.listed(), {})
        done = self.run_it("check")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("0 reviewed", done.stdout)

    def test_a_review_is_recorded_at_head_and_the_others_are_left_alone(self):
        before = self.read()
        head = self.git("rev-parse", "HEAD")
        done = self.run_it("record", "alpha", "--by", "a-reviewer")
        self.assertEqual(done.returncode, 0, done.stderr)
        after = self.read()
        alpha = after["entries"][0]
        self.assertEqual(alpha["commit"], head)
        self.assertEqual(alpha["reviewed_by"], "a-reviewer")
        self.assertRegex(alpha["reviewed_on"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(after["entries"][1:], before["entries"][1:])
        self.assertEqual(after["categories"], before["categories"])
        self.assertEqual(set(self.listed()), {"alpha"})  # beta, never reviewed, isn't listed
        self.assertEqual(self.run_it("check").returncode, 0)

    def test_uncommitted_changes_refuse_a_record_and_leave_the_file_as_it_was(self):
        (self.root / "extensions" / "alpha" / "new.py").write_text("x = 1\n")
        before = (self.root / "reviews.json").read_bytes()
        done = self.run_it("record", "alpha", "--by", "a-reviewer")
        self.assertEqual(done.returncode, 1)
        self.assertIn("uncommitted", done.stderr)
        self.assertEqual((self.root / "reviews.json").read_bytes(), before)
        # Another folder's changes don't count against this one.
        self.assertEqual(self.run_it("record", "beta", "--by", "a-reviewer").returncode, 0)

    def test_a_change_since_the_review_drops_it_from_the_list_and_check_names_it_but_passes(self):
        self.assertEqual(self.run_it("record", "alpha", "--by", "a-reviewer").returncode, 0)
        self.assertEqual(self.run_it("record", "beta", "--by", "a-reviewer").returncode, 0)
        self.commit("reviewed")
        (self.root / "extensions" / "alpha" / "extension.json").write_text('{"changed": true}\n')
        self.commit("alpha moves on")
        self.assertEqual(set(self.listed()), {"beta"})
        done = self.run_it("check")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("alpha: out of date", done.stdout)
        self.assertNotIn("beta:", done.stdout)

    def test_a_commit_this_checkout_lacks_isnt_listed_and_is_said(self):
        entries = self.read()["entries"]
        entries[0].update(commit="b" * 40, reviewed_by="a-reviewer", reviewed_on="2026-12-31")
        self.write(entries)
        self.assertEqual(self.listed(), {})
        done = self.run_it("check")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("alpha: can't compare", done.stdout)

    def test_another_repos_entry_is_listed_with_its_commit_and_never_compared(self):
        self.assertEqual(self.run_it("record", "workflows", "--by", "a-reviewer").returncode, 1)
        done = self.run_it("record", "workflows", "--by", "a-reviewer", "--commit", ELSEWHERE_COMMIT)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.listed()["workflows"]["commit"], ELSEWHERE_COMMIT)
        done = self.run_it("check")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("workflows", done.stdout)

    def test_a_missing_field_fails(self):
        entries = self.read()["entries"]
        del entries[1]["author"]
        entries[2]["summary"] = ""
        self.write(entries)
        done = self.run_it("check")
        self.assertEqual(done.returncode, 1)
        self.assertIn("beta: no author", done.stderr)
        self.assertIn("gamma: no summary", done.stderr)

    def test_a_category_outside_the_list_or_no_list_fails(self):
        entries = self.read()["entries"]
        entries[0]["category"] = "other"
        self.write(entries)
        done = self.run_it("check")
        self.assertEqual(done.returncode, 1)
        self.assertIn("alpha: category 'other'", done.stderr)
        self.write(self.read()["entries"], categories=())
        self.assertIn("alpha: category 'other' isn't one of the categories: none listed", self.run_it("check").stderr)
        data = self.read()
        del data["categories"]
        (self.root / "reviews.json").write_text(json.dumps(data))
        self.assertIn('needs a "categories" list', self.run_it("check").stderr)

    def test_what_a_person_hasnt_set_yet_is_named_passes_and_cant_be_reviewed(self):
        entries = self.read()["entries"]
        for one in entries:
            one.update(author="", category="")
        self.write(entries, categories=())
        self.commit("nothing set yet")
        done = self.run_it("check")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("waiting on a person: reviews.json lists no categories yet", done.stdout)
        self.assertIn("waiting on a person: alpha: no author or category yet", done.stdout)
        before = (self.root / "reviews.json").read_bytes()
        done = self.run_it("record", "alpha", "--by", "a-reviewer")
        self.assertEqual(done.returncode, 1)
        self.assertIn("alpha has no author or category yet", done.stderr)
        self.assertEqual((self.root / "reviews.json").read_bytes(), before)
        # Only author and category may wait. A title left empty still fails.
        entries[1]["title"] = ""
        self.write(entries, categories=())
        done = self.run_it("check")
        self.assertEqual(done.returncode, 1)
        self.assertIn("beta: no title", done.stderr)

    def test_a_folder_without_an_entry_fails(self):
        (self.root / "extensions" / "delta").mkdir()
        done = self.run_it("check")
        self.assertEqual(done.returncode, 1)
        self.assertIn("extensions/delta has no entry", done.stderr)

    def test_half_a_review_or_a_bad_login_is_refused(self):
        entries = self.read()["entries"]
        entries[0]["reviewed_by"] = "a-reviewer"
        self.write(entries)
        self.assertIn("alpha: a review needs all of", self.run_it("check").stderr)
        for login in ("not a login", "trailing-", "-leading", "double--hyphen", "x" * 40):
            self.assertNotEqual(self.run_it("record", "beta", "--by", login).returncode, 0, login)
        self.assertNotIn("reviewed_by", self.read()["entries"][1])
        self.assertEqual(self.run_it("record", "nobody", "--by", "a-reviewer").returncode, 1)


if __name__ == "__main__":
    unittest.main()
