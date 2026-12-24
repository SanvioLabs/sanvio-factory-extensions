"""The discovery extension: a session's record, and the check that its report cites real sources.

Runs in a factory, as extensions.py places it. No agent and no network. Standard library only, Python 3.9+.
"""
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import discovery  # noqa: E402

REPORT = """# Discovery: acme

## In short

Start with dependency updates.

## Where the factory fits

| Work | Why it fits | Done when | Source |
|---|---|---|---|
| Dependency updates | They come back weekly | The tests pass | [Q2] [S1 src/app.py:2] |

## Not a good fit

| Work | Why | Source |
|---|---|---|
| Pricing | A person decides | [Q6] |

## What to put in place first

Nothing is missing.

## First tickets

- ticket-1.md, ticket-2.md and ticket-3.md

## Open questions

- Who approves tools? The security lead may know.

## Next step

The team lead reads ticket-1.md.
"""
TICKET = "## What and why\n\nUpdate it.\n\n## Done means\n\n- The tests pass\n\n## Out of scope\n\n- Everything else\n"


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for name, value in (("ROOT", self.root), ("SESSIONS", self.root / "sessions")):
            patch = mock.patch.object(discovery, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.repo = self.root / "projects" / "app"
        self.write("src/app.py", "import os\n# TODO: tidy this\nprint(os.name)\n")

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_it(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = discovery.main(list(args))
        return code, out.getvalue()

    def answer(self, *numbers):
        path = self.root / "sessions" / "acme" / "answers.md"
        text = path.read_text(encoding="utf-8")
        for n in numbers:
            heading = "## Q{}. {}\n".format(n, discovery.QUESTIONS[n - 1])
            self.assertIn(heading, text)
            text = text.replace(heading, heading + "\nWe said this.\n")
        path.write_text(text, encoding="utf-8")

    def allow(self, said="Yes, all of it. The team lead, 2026-12-24."):
        path, heading = self.root / "sessions" / "acme" / "answers.md", "## {}\n".format(discovery.ALLOWED)
        text = path.read_text(encoding="utf-8")
        self.assertIn(heading, text)
        path.write_text(text.replace(heading, heading + "\n" + said + "\n"), encoding="utf-8")


class Sessions(Case):
    def test_it_picks_up_where_it_left_off(self):
        code, said = self.run_it("start", "acme")
        self.assertEqual(code, 0)
        self.assertIn("0 of 10", said)
        self.assertIn("Ask next: Q1.", said)
        self.answer(1, 2)
        code, said = self.run_it("start", "acme")
        self.assertIn("2 of 10", said)
        self.assertIn("Ask next: Q3.", said)

    def test_it_says_when_nobody_has_said_the_model_may_read(self):
        self.assertIn("Not saved yet: whether the AI model may read", self.run_it("start", "acme")[1])
        self.allow()
        self.assertNotIn("Not saved yet", self.run_it("status", "acme")[1])
        self.assertEqual(discovery.Session("acme").allowed(), "Yes, all of it. The team lead, 2026-12-24.")
        self.assertIn("0 of 10", self.run_it("status", "acme")[1])  # it isn't one of the ten

    def test_a_source_keeps_its_label(self):
        self.run_it("start", "acme")
        self.assertIn("S1 is projects/app", self.run_it("repo", "acme", str(self.repo))[1])
        self.assertIn("S2 is Release guide", self.run_it("page", "acme", "Release  guide")[1])
        self.assertIn("S1 is projects/app", self.run_it("repo", "acme", str(self.repo))[1])
        self.assertEqual(len(discovery.Session("acme").sources()), 2)

    def test_what_it_refuses(self):
        self.assertEqual(self.run_it("status", "nobody")[0], 2)
        self.assertEqual(self.run_it("start", "../out")[0], 2)
        self.run_it("start", "acme")
        self.assertEqual(self.run_it("repo", "acme", str(self.root / "nope"))[0], 2)
        self.assertEqual(self.run_it("page", "acme", "  ")[0], 2)


class Reading(Case):
    def test_what_a_repo_shows(self):
        self.write("tests/test_app.py", "pass\n")
        self.write("tests/__init__.py", "")
        self.write("package.json", '{"scripts": {"test": "jest"}}')
        self.write(".github/workflows/ci.yml", "on: push\n")
        self.write("README.md", "# App\n")
        self.write("node_modules/x/index.js", "// TODO: not theirs\n")
        found = discovery.facts(self.repo)
        self.assertEqual(found["tests"], ["tests/test_app.py"])
        self.assertEqual((found["test_command"], found["test_command_from"]), ("npm test", "package.json"))
        self.assertEqual(found["ci"], [".github/workflows/ci.yml"])
        self.assertEqual(found["markers"], [("src/app.py", 2)])
        self.assertIsNone(found["commits"])
        self.assertIn("[S1 src/app.py:2]", discovery.facts_page("S1", "app", found))

    def test_npms_placeholder_is_not_a_test_command(self):
        self.write("package.json", '{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}')
        self.assertIsNone(discovery.facts(self.repo)["test_command"])
        self.write("package.json", "[not json")
        self.assertIsNone(discovery.facts(self.repo)["test_command"])

    def test_people_are_counted_and_never_named_and_git_settings_start_nothing(self):
        marker = self.root / "ran"

        def git(*args):
            subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=Robin Example",
                            "-c", "user.email=robin@example.com"] + list(args), check=True, capture_output=True)
        git("init", "-q")
        for n in range(3):
            self.write("src/app.py", "print({})\n".format(n))
            git("add", ".")
            git("commit", "-q", "--no-gpg-sign", "-m", "change {}".format(n))
        git("config", "core.fsmonitor", "touch '{}' #".format(marker.as_posix()))
        self.run_it("start", "acme")
        self.run_it("repo", "acme", str(self.repo))
        page = discovery.Session("acme").read("facts-S1.md")
        self.assertIn("3 commits by 1 person; 3 touched three files or fewer", page)
        self.assertIn("[S1 src/app.py]", page)
        self.assertNotIn("obin", page)
        self.assertFalse(marker.exists())


class Checking(Case):
    def setUp(self):
        super().setUp()
        self.run_it("start", "acme")
        self.run_it("repo", "acme", str(self.repo))
        self.allow()
        self.answer(2, 6)
        self.session = discovery.Session("acme")
        self.session.write("report.md", REPORT)
        for n in (1, 2, 3):
            self.session.write("ticket-{}.md".format(n), TICKET)

    def wrong(self, old=None, new=""):
        if old:
            self.assertIn(old, REPORT)
            self.session.write("report.md", REPORT.replace(old, new))
        code, said = self.run_it("check", "acme")
        self.assertEqual(code, 1)
        return said

    def test_a_sourced_report_passes(self):
        code, said = self.run_it("check", "acme")
        self.assertEqual((code, said.strip()), (0, "PASS every claim in the report has a source"))

    def test_a_citation_has_to_be_real(self):
        for cite, why in (("[Q3]", "isn't an answered question"), ("[Q99]", "isn't an answered question"),
                          ("[S4]", "isn't a source"), ("[S1 src/gone.py]", "isn't in projects/app"),
                          ("[S1 ../../sessions/acme/answers.md]", "isn't in projects/app"),
                          ("[S1 src/app.py:900]", "no such line"), ("[S1 src/app.py:0]", "no such line")):
            with self.subTest(cite):
                self.assertIn(why, self.wrong("[S1 src/app.py:2]", cite))

    def test_the_model_has_to_be_allowed_to_read(self):
        path = self.session.dir / "answers.md"
        path.write_text(path.read_text(encoding="utf-8").replace("Yes, all of it. The team lead, 2026-12-24.", ""), encoding="utf-8")
        self.assertIn(discovery.ALLOWED, self.wrong())

    def test_every_row_needs_one(self):
        self.assertIn("cites nothing", self.wrong("[Q6]", "obvious"))

    def test_every_section_is_there_and_filled(self):
        self.assertIn('"Next step" is missing', self.wrong("## Next step\n", ""))
        self.assertIn('"Next step" is empty', self.wrong("The team lead reads ticket-1.md.", ""))
        self.assertIn("at least 1 row", self.wrong("| Pricing | A person decides | [Q6] |\n", ""))

    def test_no_placeholder_is_left(self):
        for text in ("TBD", "{{name}}", "<your name>"):
            with self.subTest(text):
                self.assertIn("placeholder", self.wrong("Start with dependency updates.", text))

    def test_tickets(self):
        self.session.write("ticket-2.md", TICKET.replace("- The tests pass", "<!-- how? -->\n\n- "))
        self.assertIn('ticket-2.md: "Done means" is missing or empty', self.wrong())
        (self.session.dir / "ticket-2.md").unlink()
        self.assertIn("2 tickets: write 3 to 5", self.wrong())
        self.session.write("ticket-2.md", TICKET)
        self.session.write("ticket-4.md", TICKET)
        self.assertIn("doesn't name ticket-4.md", self.wrong())
        (self.session.dir / "ticket-4.md").unlink()
        self.session.write("ticket-2.md", TICKET.replace("Update it.", "They asked for it [Q2]."))
        self.assertIn("ticket-2.md: it cites [Q2]", self.wrong())

    def test_no_report_and_a_broken_record(self):
        (self.session.dir / "report.md").unlink()
        self.assertIn("isn't written yet", self.wrong())
        self.session.write("sources.json", '{"kind": "repo"}')
        self.assertEqual(self.run_it("check", "acme")[0], 2)


if __name__ == "__main__":
    unittest.main()
