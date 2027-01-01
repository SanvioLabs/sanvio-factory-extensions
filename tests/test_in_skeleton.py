"""Which extensions a pull request tests (tests/in_skeleton.py --changed-since), each test in a throwaway git repo."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import in_skeleton  # noqa: E402 (after the sys.path line above)

ROOT = in_skeleton.ROOT
WORKFLOW = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
# As much of the skeleton as the script uses.
SKELETON = """
import json
def read_extension(text): return dict({"requires": [], "commands": {}}, **json.loads(text))
def expand(files, held): return files
def check_to(path): pass
"""


class Changed(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "repo"
        for name, requires in (("alpha", []), ("beta", ["alpha"]), ("gamma", ["beta"]), ("lone", []), ("user", [])):
            folder = "extensions/{}/".format(name)
            files = [{"from": folder + path, "to": path} for path in ("scripts/{}.py".format(name), "tests/test_{}.py".format(name))]
            self.put(folder + "extension.json", json.dumps({"name": name, "requires": requires, "files": files}))
            self.put(files[0]["from"], "")
            self.put(files[1]["from"], "import unittest\nclass T(unittest.TestCase):\n    def test_{}_ran(self): pass\n".format(name))
        self.put("README.md", "hello\n")
        self.git("init", "-q")
        self.start = self.commit()
        for patch in (mock.patch.object(in_skeleton, "ROOT", self.root),
                      mock.patch.object(in_skeleton, "USES", {"user": ["lone"]})):
            patch.start()
            self.addCleanup(patch.stop)

    def put(self, path, text):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def git(self, *args, where=None):
        done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
                              + list(args), cwd=str(where or self.root), stdout=subprocess.PIPE, check=True)
        return done.stdout.decode().strip()

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "a change")
        return self.git("rev-parse", "HEAD")

    def chosen(self, *paths):
        for path in paths:
            self.put(path, "changed\n")
        self.commit()
        found = in_skeleton.changed(self.start)
        return found if found is None else sorted(found)

    def test_an_extension_that_changed_and_no_other(self):
        self.assertEqual(self.chosen("extensions/gamma/scripts/gamma.py", "CHANGELOG.md"), ["gamma"])

    def test_what_requires_it_however_far_up(self):
        self.assertEqual(self.chosen("extensions/alpha/scripts/alpha.py"), ["alpha", "beta", "gamma"])

    def test_what_uses_it_when_its_there(self):
        self.assertEqual(self.chosen("extensions/lone/scripts/lone.py"), ["lone", "user"])

    def test_none_for_a_change_to_words_or_to_other_tools(self):
        self.assertEqual(self.chosen("README.md", "CHANGELOG.md", "reviews.json", ".github/release.py"), [])

    def test_every_one_for_any_file_it_doesnt_know(self):
        for path in (".github/workflows/ci.yml", "tests/in_skeleton.py", "projects/extension.json", "extensions/README.md",
                     "docs/README.md", "new.txt"):
            with self.subTest(path):
                self.git("reset", "-q", "--hard", self.start)
                self.assertIsNone(self.chosen(path, "extensions/gamma/scripts/gamma.py"))

    def test_every_one_when_an_extension_is_taken_out(self):
        self.git("rm", "-rq", "extensions/gamma")
        self.commit()
        self.assertIsNone(in_skeleton.changed(self.start))

    def test_both_sides_of_a_file_that_moved(self):
        self.git("mv", "extensions/gamma/scripts/gamma.py", "extensions/lone/scripts/gamma.py")
        self.commit()
        self.assertEqual(sorted(in_skeleton.changed(self.start)), ["gamma", "lone", "user"])

    def test_a_name_git_would_quote(self):
        self.assertEqual(self.chosen("extensions/gamma/docs/caf\u00e9.md"), ["gamma"])

    def test_every_one_when_git_cant_say(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(in_skeleton.changed("f" * 40))
            self.assertIsNone(in_skeleton.changed("--output=x"))
        self.assertFalse((self.root / "x").exists())

    def run_it(self, *args):
        """(exit code, what it printed, the tests that ran, the files in the skeleton)."""
        skeleton = self.root.parent / "skeleton"
        (skeleton / "scripts").mkdir(parents=True)
        (skeleton / "scripts" / "extensions.py").write_text(SKELETON, encoding="utf-8")
        (skeleton / "tests").mkdir()
        self.git("init", "-q", where=skeleton)
        code = ("import sys; sys.path.insert(0, {!r}); import in_skeleton, pathlib; in_skeleton.ROOT = pathlib.Path({!r});"
                "in_skeleton.USES = {{}}; in_skeleton.old_folder = lambda: []; in_skeleton.main(sys.argv[1:])").format(
                    str(Path(in_skeleton.__file__).parent), str(self.root))
        done = subprocess.run([sys.executable, "-c", code, str(skeleton)] + list(args), stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT)
        said = done.stdout.decode("utf-8", "replace")
        ran = [name for name in ("alpha", "beta", "gamma", "lone", "user") if "test_{}_ran".format(name) in said]
        return done.returncode, said, ran, sorted(path.stem for path in (skeleton / "scripts").glob("*.py"))

    def test_the_rest_are_still_checked_and_placed_as_when_every_one_is_tested(self):
        self.put("extensions/gamma/scripts/gamma.py", "changed = 1\n")
        self.commit()
        code, said, ran, there = self.run_it("--changed-since=" + self.start)
        self.assertEqual((code, ran), (0, ["gamma"]), said)
        self.assertEqual(there, ["alpha", "beta", "extensions", "gamma", "lone", "user"])
        self.assertIn("testing gamma; the other 4 are checked, not tested", said)

    def test_a_folder_thats_wrong_fails_though_it_isnt_tested(self):
        self.put("extensions/gamma/scripts/gamma.py", "changed = 1\n")
        self.commit()
        self.put("extensions/alpha/stray.txt", "in no extension.json\n")
        code, said, ran, _ = self.run_it("--changed-since=" + self.start)
        self.assertEqual((code, ran), (1, ["gamma"]), said)
        self.assertIn("failed: alpha", said)

    def test_every_one_without_it_or_when_its_empty(self):
        for args in ((), ("--changed-since=",)):
            with self.subTest(args):
                code, said, ran, _ = self.run_it(*args)
                self.assertEqual((code, ran), (0, ["alpha", "beta", "gamma", "lone", "user"]), said)
                in_skeleton.shutil.rmtree(str(self.root.parent / "skeleton"), ignore_errors=True)

    def test_none_changed_still_passes_and_says_so(self):
        self.put("README.md", "changed\n")
        self.commit()
        code, said, ran, _ = self.run_it("--changed-since=" + self.start)
        self.assertEqual((code, ran), (0, []), said)
        self.assertIn("testing none", said)


class ThisRepo(unittest.TestCase):
    def test_what_uses_lists_is_here(self):
        for name, used in in_skeleton.USES.items():
            for each in [name] + used:
                self.assertTrue((ROOT / "extensions" / each / "extension.json").is_file(), each)

    def test_only_a_pull_request_that_isnt_to_main_leaves_any_out(self):
        self.assertIn("SINCE: ${{ github.event_name == 'pull_request' && github.base_ref != 'main' && "
                      "github.event.pull_request.base.sha || '' }}", WORKFLOW)
        self.assertEqual(WORKFLOW.count('--changed-since="$SINCE"'), 2)

    def test_only_a_pull_requests_own_runs_are_cancelled(self):
        self.assertIn("group: ci-${{ github.event.pull_request.number || github.run_id }}", WORKFLOW)
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", WORKFLOW)


if __name__ == "__main__":
    unittest.main()
