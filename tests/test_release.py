"""The monthly release's dates and draft notes (.github/release.py)."""
import datetime
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / ".github" / "release.py"
spec = importlib.util.spec_from_file_location("release", SCRIPT)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

COMMIT = "0123456789abcdef0123456789abcdef01234567"
OLD = "# What's new\n\nNewest first.\n\n## 2026-12-01 · Old one\n\nAlready out.\n\n**Do:** nothing.\n"
NEW = OLD.replace("Newest first.\n", """Newest first.

## 2026-12-20 · A new check

It reads [`a.py`](scripts/a.py) and
says what's wrong.

More detail nobody needs here.

**Do:** run
`python3 a.py`.

## 2026-12-10: Quiet one.

Nothing to act on.

**Do:** nothing.
""")


class TestRelease(unittest.TestCase):
    def test_one_cut_a_month_a_week_before_its_last_tuesday(self):
        day, cuts = datetime.date(2027, 1, 1), []
        while day.year == 2027:
            if release.version(day):
                cuts.append((day, release.version(day)))
            day += datetime.timedelta(days=1)
        self.assertEqual(len(cuts), 12)
        self.assertEqual(cuts[0], (datetime.date(2027, 1, 19), "2027.01"))
        self.assertEqual(cuts[2], (datetime.date(2027, 3, 23), "2027.03"))  # a month with five Tuesdays

    def test_the_notes_carry_only_what_is_new(self):
        notes = release.notes(OLD, NEW)
        self.assertNotIn("Old one", notes)
        self.assertIn("- **A new check.** It reads `a.py` and says what's wrong.\n", notes)
        self.assertIn("- **Quiet one.** Nothing to act on.\n", notes)
        self.assertNotIn("More detail", notes)

    def test_only_entries_that_ask_for_something_are_things_to_do(self):
        asks = release.notes(OLD, NEW).split("## What's new")[0]
        self.assertIn("- **A new check:** run `python3 a.py`.\n", asks)
        self.assertNotIn("Quiet one", asks)
        self.assertNotIn("What you need to do", release.notes(OLD, OLD))

    def test_a_long_month_still_fits_a_pull_request(self):
        many = "".join("## 2026-12-20: Entry {}\n\n{}\n\n**Do:** {}\n\n".format(n, "word " * 90, "step " * 40)
                       for n in range(300))
        notes = release.notes(OLD, many)
        self.assertLessEqual(len(notes), release.LIMIT)
        self.assertIn("- Entry 299\n", notes)

    def test_this_repos_changelog_reads(self):
        text = (SCRIPT.parent.parent / "CHANGELOG.md").read_text(encoding="utf-8")
        headings = [line for line in text.splitlines() if line.startswith("## 20")]
        self.assertEqual(len(release.entries(text)), len(headings))

    def make_repo(self, root, names):
        """A made-up extensions folder: for each (folder, name), an extension.json naming it."""
        for folder, name in names:
            (root / folder).mkdir(parents=True)
            (root / folder / "extension.json").write_text(json.dumps({"name": name}), encoding="utf-8")
        return root

    def test_each_extension_gets_a_file_with_four_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(Path(temp) / "extensions", [("alpha", "alpha"), ("beta", "beta")])
            out = Path(temp) / "files"
            release.files(COMMIT, out, repo)
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["alpha.json", "beta.json"])
            self.assertEqual(json.loads((out / "beta.json").read_text(encoding="utf-8")),
                             {"name": "beta", "repo": release.REPO, "path": "extensions/beta", "commit": COMMIT})

    def test_a_name_that_is_not_its_folder_stops_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(Path(temp) / "extensions", [("alpha", "alpha"), ("beta", "gamma")])
            out = Path(temp) / "files"
            with self.assertRaises(SystemExit) as stop:
                release.files(COMMIT, out, repo)
            self.assertIn("'gamma'", str(stop.exception.code))
            self.assertFalse(out.exists())

    def test_a_commit_that_is_not_40_hex_characters_stops(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = self.make_repo(Path(temp) / "extensions", [("alpha", "alpha")])
            out = Path(temp) / "files"
            for commit in (COMMIT[:7], "g" * 40):
                with self.assertRaises(SystemExit) as stop:
                    release.files(commit, out, repo)
                self.assertIn("40 hex characters", str(stop.exception.code))
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
