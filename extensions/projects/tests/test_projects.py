"""The projects extension: run the loop on a repo cloned under projects/.

The spec is SPEC-004 in https://github.com/SanvioLabs/sanvio-factory-skeleton; the IDs below are its.

Runs in a factory, beside scripts/loop.py, as extensions.py places it. Standard library only, Python 3.9+.
"""
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import loop  # noqa: E402
import projects  # noqa: E402
import test_loop  # noqa: E402  (the core's stand-in gh and agent)
from adapters.repo import github  # noqa: E402  (where the loop's gh is, since the skeleton's SPEC-008)


def git(where, *args):
    subprocess.run(["git", "-C", str(where)] + list(args), check=True, capture_output=True)


class Factory(unittest.TestCase):
    """A temporary factory with one project, app, cloned under projects/ from a bare repo."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.factory = tmp / "my-factory"
        (self.factory / "projects").mkdir(parents=True)
        (self.factory / "AGENTS.md").write_text("# Factory rules\n\nNever push to main.\n", encoding="utf-8")
        self.state = tmp / "state"
        self.state.mkdir()
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        for name, body in (("gh", test_loop.GH), ("agent", test_loop.AGENT)):
            path = bin_dir / name
            path.write_text(body)
            path.chmod(path.stat().st_mode | stat.S_IEXEC)
        origin = tmp / "app.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        self.app = self.factory / "projects" / "app"
        subprocess.run(["git", "clone", "-q", str(origin), str(self.app)], check=True, capture_output=True)
        git(self.app, "config", "user.email", "t@example.test")
        git(self.app, "config", "user.name", "Test")
        (self.app / "README.md").write_text("app")
        git(self.app, "add", "-A")
        git(self.app, "commit", "-q", "-m", "init")
        git(self.app, "push", "-q", "-u", "origin", "main")
        # origin reads as github.com, and git rewrites it to the bare repo, so nothing leaves the machine.
        git(self.app, "config", "remote.origin.url", "https://github.com/you/app.git")
        git(self.app, "config", "url.{}.insteadOf".format(origin), "https://github.com/you/app.git")
        self.agent = '"{}" "{}"'.format(sys.executable, bin_dir / "agent")
        self.own({"test_command": test_loop.exists_command("feature.txt")})
        self.factory_cfg({"agent": self.agent, "reader_agent": self.agent, "max_rounds": 2, "poll_seconds": 0,
                          "worktree_dir": str(tmp / "trees")})
        (self.state / "issues.json").write_text(json.dumps([test_loop.issue(12)]))
        (self.state / "verdict").write_text("PASS")
        os.environ["LOOP_TEST_STATE"] = str(self.state)
        self.gh = mock.patch.object(github, "GH", [sys.executable, str(bin_dir / "gh")])
        self.gh.start()
        self.utf8 = mock.patch.dict(os.environ, {"PYTHONUTF8": "1"})
        self.utf8.start()

    def tearDown(self):
        self.gh.stop()
        self.utf8.stop()
        os.environ.pop("LOOP_TEST_STATE", None)
        self.tmp.cleanup()

    def own(self, settings):
        (self.app / "loop.json").write_text(json.dumps(settings), encoding="utf-8")

    def factory_cfg(self, settings):
        (self.factory / "loop.json").write_text(json.dumps(settings), encoding="utf-8")

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = projects.main(list(argv), root=self.factory)
        return code, out.getvalue(), err.getvalue()


class Refuses(Factory):
    """REQ-004, REQ-006, REQ-013, SEC-002: each refusal is one line, exit 1, nothing written."""

    def assert_refused(self, *argv, says):
        if argv and argv[0] == "run":
            argv = argv + ("--once",)  # a refusal that slips through then fails, rather than loops
        code, _, err = self.cli(*argv)
        self.assertEqual(code, 1, err)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        self.assertIn(says, err)
        self.assertFalse((self.factory / ".loop").exists())

    def test_refuses_a_name_that_is_a_path(self):
        for name in ("../app", "app/..", "a/b", "a\\b", "..", ".", ""):
            self.assert_refused("run", name, says="isn't the name of a folder in projects/")

    def test_refuses_a_folder_that_isnt_there(self):
        self.assert_refused("run", "billing", says="no folder projects/billing")

    def test_refuses_a_folder_that_isnt_a_clone_of_its_own(self):
        (self.factory / "projects" / "notes").mkdir()
        self.assert_refused("run", "notes", says="isn't a git clone of its own")

    def test_refuses_an_origin_that_isnt_on_github(self):
        git(self.app, "config", "remote.origin.url", "https://gitlab.com/you/app.git")
        self.assert_refused("run", "app", says="GitHub repos only")

    def test_refuses_a_project_setting_it_may_not_choose(self):
        self.own({"test_command": "true", "agent": "anything"})
        self.assert_refused("run", "app", says='"agent"')

    def test_refuses_a_project_with_no_test_command(self):
        self.own({"base": "main"})
        self.assert_refused("run", "app", says="test_command")

    def test_refuses_a_project_with_no_loop_json(self):
        (self.app / "loop.json").unlink()
        self.assert_refused("run", "app", says="test_command")

    def test_refuses_a_rules_file_that_is_a_symlink(self):
        secret = Path(self.tmp.name) / "elsewhere.txt"
        secret.write_text("not the project's")
        for name in ("AGENTS.md", "CLAUDE.md"):
            link = self.app / name
            try:
                link.symlink_to(secret)
            except (OSError, NotImplementedError):
                self.skipTest("this machine can't make symlinks")
            self.assert_refused("run", "app", says="is a symlink")
            link.unlink()

    def test_refuses_project_values_the_loop_cant_use(self):
        for bad, says in (({"test_command": 3}, "test_command"),
                          ({"test_command": "", "test_timeout": None}, "test_timeout"),
                          ({"test_command": "", "test_timeout": 0}, "test_timeout"),
                          ({"test_command": "", "test_timeout": float("nan")}, "test_timeout"),
                          ({"test_command": "", "test_timeout": float("inf")}, "test_timeout"),
                          ({"test_command": "", "base": "--upload-pack=x"}, "base"),
                          ({"test_command": "", "base": "a..b"}, "base"),
                          ({"test_command": "", "ready_label": ""}, "ready_label")):
            self.own(bad)
            self.assert_refused("run", "app", says=says)

    def test_refuses_a_factory_with_no_rules_file(self):
        (self.factory / "AGENTS.md").unlink()
        self.assert_refused("run", "app", says="AGENTS.md")

    def test_refuses_a_rules_file_that_isnt_utf8(self):
        (self.app / "AGENTS.md").write_bytes(b"\xff\xfe rules")
        self.assert_refused("run", "app", says="UTF-8")

    def test_refuses_a_loop_without_the_seam(self):
        class Old:
            def __init__(self, root=None, cfg=None):
                pass
        with mock.patch.object(loop, "Loop", Old):
            self.assert_refused("run", "app", says="older than the projects extension needs")


class Settings(Factory):
    """REQ-005, REQ-006, REQ-013: defaults, the factory, its projects block, then the project's five keys."""

    def test_settings_land_in_order(self):
        self.factory_cfg({"agent": "factory-agent", "max_rounds": 4, "base": "factory-base",
                          "projects": {"app": {"max_rounds": 3, "test_timeout": 60}}})
        self.own({"test_command": "make test", "blocked_label": "stuck"})
        cfg = projects.settings(self.factory, "app")
        self.assertEqual(cfg["agent"], "factory-agent")           # the factory's
        self.assertEqual(cfg["max_rounds"], 3)                    # its projects block wins over its own
        self.assertEqual(cfg["test_timeout"], 60)                 # the block may set a project key
        self.assertEqual(cfg["test_command"], "make test")        # the project's own
        self.assertEqual(cfg["blocked_label"], "stuck")
        self.assertEqual(cfg["base"], loop.DEFAULTS["base"])      # the factory's base describes the factory
        self.assertNotIn("projects", cfg)

    def test_an_empty_test_command_is_allowed(self):
        self.own({"test_command": ""})
        self.assertEqual(projects.settings(self.factory, "app")["test_command"], "")

    def test_a_factory_checkout_folder_gets_a_folder_per_project(self):
        """Two projects never share a checkout, whatever the factory's worktree_dir says (REQ-008, REQ-011)."""
        self.factory_cfg({"worktree_dir": "/somewhere/trees"})
        self.assertEqual(Path(projects.settings(self.factory, "app")["worktree_dir"]), Path("/somewhere/trees/app"))

    def test_a_projects_block_checkout_folder_is_taken_as_given(self):
        self.factory_cfg({"worktree_dir": "/somewhere/trees", "projects": {"app": {"worktree_dir": "/exact"}}})
        self.assertEqual(Path(projects.settings(self.factory, "app")["worktree_dir"]), Path("/exact"))

    def test_checkouts_default_to_a_folder_of_the_projects_own(self):
        self.factory_cfg({})
        expected = Path.home() / ".sanvio-loop" / "my-factory" / "app"
        self.assertEqual(Path(projects.settings(self.factory, "app")["worktree_dir"]), expected)


class OneTrackerForManyRepos(Factory):
    """A tracker that isn't the repo's own, such as one Jira project for every repo: the ready label is all that says
    whose ticket it is, so two loops never watch the same one."""

    def setUp(self):
        super().setUp()
        self.shared({})
        git(self.factory / "projects", "clone", "-q", str(Path(self.tmp.name) / "app.git"), "web")
        (self.factory / "projects" / "web" / "loop.json").write_text(
            json.dumps({"test_command": "", "ready_label": "loop-ready-web"}), encoding="utf-8")
        self.own({"test_command": "", "ready_label": "loop-ready-app"})

    def shared(self, more):
        self.factory_cfg(dict({"tracker": "jira", "jira": {"project": "SHOP"}}, **more))

    def refused(self):
        with self.assertRaises(projects.Refused) as caught:
            projects.check_label(self.factory, "app", projects.settings(self.factory, "app"))
        return str(caught.exception)

    def passes(self):
        projects.check_label(self.factory, "app", projects.settings(self.factory, "app"))

    def test_a_label_each_is_fine(self):
        self.passes()

    def test_refuses_a_label_another_project_watches_however_its_written(self):
        self.own({"test_command": "", "ready_label": "Loop-Ready-Web"})
        said = self.refused()
        self.assertIn("projects/web", said)
        self.assertIn("ready_label", said)

    def test_refuses_the_factorys_own_label_which_is_what_a_project_gets_by_default(self):
        self.own({"test_command": ""})
        self.assertIn("the factory's own loop", self.refused())

    def test_run_refuses_before_anything_starts(self):
        self.own({"test_command": ""})
        code, _, err = self.cli("run", "app", "--once")
        self.assertEqual(code, 1)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        self.assertIn("ready_label", err)
        self.assertFalse((self.factory / ".loop").exists())

    def test_another_tracker_project_isnt_a_clash(self):
        self.shared({"projects": {"app": {"jira": {"project": "OPS"}}}})
        self.own({"test_command": "", "ready_label": "loop-ready-web"})
        self.passes()

    def test_a_project_that_couldnt_run_isnt_a_clash(self):
        (self.factory / "projects" / "web" / "loop.json").write_text("{", encoding="utf-8")
        self.own({"test_command": "", "ready_label": "loop-ready-web"})
        self.passes()

    def test_on_github_each_repo_has_its_own_issues_so_the_same_label_is_fine(self):
        self.factory_cfg({})
        self.own({"test_command": ""})
        self.passes()


class Preamble(Factory):
    """REQ-007, AC-005."""

    def test_the_factory_rules_come_first_then_the_projects_own(self):
        (self.app / "AGENTS.md").write_text("App rule: run make lint.\n", encoding="utf-8")
        text = projects.preamble(self.factory, self.app)
        self.assertTrue(text.startswith("# Factory rules"))
        self.assertLess(text.index("Never push to main."), text.index("App rule"))
        self.assertIn("add to the factory's and never loosen them", text)

    def test_claude_md_stands_in_when_the_project_has_no_agents_md(self):
        (self.app / "CLAUDE.md").write_text("Claude rule.\n", encoding="utf-8")
        self.assertIn("Claude rule.", projects.preamble(self.factory, self.app))

    def test_every_prompt_starts_with_the_factory_rules(self):
        (self.state / "record-prompts").write_text("")
        self.assertEqual(self.cli("run", "app", "--once")[0], 0)
        seen = [p for p in (self.state / "prompts").read_text().split("\n=====\n") if p.strip()]
        self.assertGreaterEqual(len(seen), 3)
        for prompt in seen:
            self.assertTrue(prompt.startswith("# Factory rules"), prompt[:60])


class Run(Factory):
    """REQ-003, REQ-008, REQ-011, AC-002."""

    def test_run_takes_the_projects_issue_to_a_pull_request_with_its_state_in_the_factory(self):
        code, _, err = self.cli("run", "app", "--once")
        self.assertEqual(code, 0, err)
        state = self.factory / ".loop" / "projects" / "app"
        # The step follows the issue. A skeleton from 2026-12-24 on has a level before both, an older one doesn't.
        steps = [line.split("#12 ")[1].split()[0] for line in (state / "loop.log").read_text().splitlines()]
        self.assertEqual(steps, ["DISCOVER", "SHAPE", "BUILD", "VALIDATE", "SCALE"])
        self.assertFalse((self.app / ".loop").exists())
        self.assertFalse((self.factory / ".loop" / "loop.log").exists())
        self.assertIn("pr create", (self.state / "gh-calls").read_text())

    def test_dry_run_names_the_issue_and_builds_nothing(self):
        code, out, _ = self.cli("run", "app", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("would pick", out)
        self.assertNotIn("pr create", (self.state / "gh-calls").read_text() if (self.state / "gh-calls").exists()
                         else "")


class StopAndList(Factory):
    """REQ-009, REQ-010."""

    def test_stop_asks_only_that_projects_loop_to_stop(self):
        self.assertEqual(self.cli("stop", "app")[0], 0)
        self.assertTrue((self.factory / ".loop" / "projects" / "app" / "STOP").exists())
        self.assertFalse((self.factory / ".loop" / "STOP").exists())

    def test_list_says_each_project_and_what_its_loop_is_doing(self):
        (self.factory / "projects" / "README.md").write_text("not a project")
        state = self.factory / ".loop" / "projects" / "app"
        state.mkdir(parents=True)
        (state / "status.json").write_text(json.dumps({
            "running": False, "queue": [{"number": 12}, {"number": 14}, {"number": 15}],
            "issues": [{"number": 12, "state": "working"}]}))
        for found, line in ((True, "app: running, on issue #12, 2 waiting"),
                            (False, "app: stopped, on no issue, 3 waiting"),
                            (None, "app: can't tell if it's running, last on issue #12, 2 waiting")):
            with self.subTest(found=found), mock.patch.object(loop, "running", return_value=found, create=True) as ask:
                code, out, _ = self.cli("list")
                self.assertEqual((code, out.strip().splitlines()), (0, [line]))
                self.assertEqual(ask.call_args[0][0].resolve(), state.resolve())

    @unittest.skipUnless(hasattr(loop, "running"), "a core from before 2027.01")
    def test_list_says_a_loop_whose_pid_another_program_has_now_is_stopped(self):
        state = self.factory / ".loop" / "projects" / "app"
        runner = loop.Loop(self.factory / "projects" / "app", dict(loop.DEFAULTS), state=state)
        self.assertTrue(runner.take_lock())
        (state / "status.json").write_text(json.dumps({"running": True, "queue": [], "issues": []}))
        self.assertIn("app: running", self.cli("list")[1])
        runner.guard.close()  # as a power cut leaves it: both files there, and nobody holding them
        self.assertIn("app: stopped", self.cli("list")[1])

    def test_with_an_older_core_list_goes_by_the_locks_pid(self):
        """status.json still says running after a kill or a reboot; the lock's pid says whether it is."""
        old = mock.patch.object(loop, "running", None, create=True)
        old.start()
        self.addCleanup(old.stop)
        state = self.factory / ".loop" / "projects" / "app"
        state.mkdir(parents=True)
        (state / "status.json").write_text(json.dumps({"running": True, "pid": 999999, "queue": [], "issues": []}))
        (state / "lock").write_text("999999")
        with mock.patch.object(loop, "pid_alive", lambda pid: False):
            self.assertIn("app: stopped", self.cli("list")[1])
        with mock.patch.object(loop, "pid_alive", lambda pid: True):
            self.assertIn("app: running", self.cli("list")[1])

    def test_list_carries_on_past_an_unreadable_status(self):
        state = self.factory / ".loop" / "projects" / "app"
        state.mkdir(parents=True)
        (state / "status.json").write_text("{not json")
        code, out, _ = self.cli("list")
        self.assertEqual(code, 0)
        self.assertIn("app: its status file can't be read", out)

    def test_list_says_a_project_not_run_yet(self):
        self.assertEqual(self.cli("list")[1].strip(), "app: not run yet")

    def test_list_with_no_projects_says_so(self):
        self.app.rename(Path(self.tmp.name) / "app-moved")  # git's read-only objects can't be deleted on Windows
        code, out, _ = self.cli("list")
        self.assertEqual(code, 0)
        self.assertIn("No projects yet", out)


if __name__ == "__main__":
    unittest.main()
