"""The monitor extension: a page that shows what the loop is doing, and changes nothing.

The spec is SPEC-019 in https://github.com/SanvioLabs/sanvio-factory-skeleton; the IDs below are its.

Runs in a factory, beside scripts/loop.py, as extensions.py places it. No browser, network, gh or real agent.
Standard library only, Python 3.9+.
"""
import contextlib
import http.client
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import adapters  # noqa: E402
import loop  # noqa: E402
import monitor  # noqa: E402

PR = "https://github.com/o/r/pull/9"
OLD = monitor.too_old()
needs_core = unittest.skipIf(OLD, "this skeleton is older than monitor needs")


def ago(minutes):
    """A time as the loop writes it, that many minutes back."""
    return (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")


def row(number, state, step="SHAPE", **more):
    return dict({"number": number, "title": "Issue {}".format(number), "state": state, "step": step, "round": 1,
                 "updated": ago(10), "started": ago(30)}, **more)


def status(*rows, queue=()):
    return {"updated": ago(5), "queue": [{"number": n, "title": "Issue {}".format(n)} for n in queue], "issues": list(rows)}


def seen(ready=None, blocked=None, at=None, **more):
    """What the tracker said, asked just now unless told otherwise."""
    found, at = monitor.Seen(), time.time() if at is None else at
    if ready is not None:
        found.ready, found.ready_at = {n: "Issue {}".format(n) for n in ready}, at
    if blocked is not None:
        found.blocked, found.blocked_at = {n: "Issue {}".format(n) for n in blocked}, at
    for name, value in more.items():
        setattr(found, name, value)
    return found


def cards(found, running=True, said=None):
    said = said or monitor.Seen()
    return {n: monitor.card(n, title, r, running, found, said, time.time())
            for n, title, r in monitor.to_place(found, running, said)}


class Columns(unittest.TestCase):
    """AC-001: one function puts each issue in one column."""

    def column(self, found, number, running=True, said=None):
        one = cards(found, running, said)[number]
        self.assertIn(one["column"], monitor.COLUMNS)
        return one["column"], one["kind"]

    def test_column_for_each_step_while_the_loop_runs(self):
        for step, column in (("SHAPE", "planning"), ("BUILD", "building"), ("VALIDATE", "checking"), ("SCALE", "checking")):
            with self.subTest(step):
                # The issue being worked on is still in the queue, and still ready on the tracker.
                found = status(row(4, "working", step), queue=[4, 5])
                self.assertEqual(self.column(found, 4, said=seen(ready=[4, 5])), (column, "now"))
                self.assertEqual(self.column(found, 5), ("waiting", ""))

    def test_column_for_a_dead_loops_issue_is_waiting(self):
        found = status(row(4, "working", "BUILD"), queue=[4])
        self.assertEqual(self.column(found, 4, running=False), ("waiting", ""))
        self.assertEqual(self.column(status(row(4, "working", "BUILD")), 4, running=False), ("waiting", ""))
        self.assertIn("ended part way", cards(found, False)[4]["why"])

    def test_column_when_it_cant_tell_is_the_last_step_and_says_so(self):
        one = cards(status(row(4, "working", "BUILD"), queue=[4]), None)[4]
        self.assertEqual((one["column"], one["kind"], one["tag"]), ("building", "unsure", "May have stopped"))

    def test_column_for_a_stopped_or_interrupted_issue_is_waiting(self):
        for state in ("stopped", "interrupted"):
            with self.subTest(state):
                self.assertEqual(self.column(status(row(4, state), queue=[4]), 4), ("waiting", ""))
                self.assertEqual(self.column(status(row(4, state)), 4), ("waiting", ""))

    def test_column_for_a_pull_request_follows_the_code_host(self):
        found = status(row(4, "pr", "SCALE", pr=PR))
        self.assertEqual(self.column(found, 4), ("you", "pr"))
        for state, want in (("open", ("you", "pr")), ("merged", ("done", "merged")), ("closed", ("done", "closed"))):
            with self.subTest(state):
                self.assertEqual(self.column(found, 4, said=seen([], [], prs={PR: state})), want)
        self.assertEqual(cards(found)[4]["pr"], PR)

    def test_column_for_a_merge_the_loop_saw_but_kept_the_checkout_of(self):
        self.assertEqual(self.column(status(row(4, "pr", pr=PR, recorded=[PR, "merged"])), 4), ("done", "merged"))
        # Recorded for an earlier pull request, so it says nothing of this one.
        self.assertEqual(self.column(status(row(4, "pr", pr=PR, recorded=[PR + "1", "merged"])), 4), ("you", "pr"))

    def test_column_for_what_the_loop_finished_with(self):
        for state in ("merged", "closed", "skipped"):
            with self.subTest(state):
                self.assertEqual(self.column(status(row(4, state)), 4, said=seen([], [])), ("done", state))

    def test_column_for_a_blocked_issue_gives_the_loops_reason(self):
        found = status(row(4, "blocked", note="still failing after 3 rounds"))
        for said in (None, seen([], [4])):
            one = cards(found, said=said)[4]
            self.assertEqual((one["column"], one["kind"], one["why"]), ("you", "blocked", "still failing after 3 rounds"))

    def test_column_for_a_blocked_issue_the_loop_has_forgotten(self):
        one = cards(status(), said=seen([], [31]))[31]
        self.assertEqual((one["column"], one["title"]), ("you", "Issue 31"))
        self.assertIn("isn't on this machine", one["why"])

    def test_column_for_an_issue_back_in_the_queue_is_waiting_whatever_its_row_says(self):
        for state in ("blocked", "pr", "merged", "skipped"):
            with self.subTest(state):
                self.assertEqual(self.column(status(row(4, state, pr=PR), queue=[4]), 4), ("waiting", ""))
                one = cards(status(row(4, state, pr=PR)), said=seen([4], []))[4]
                self.assertEqual((one["column"], one["pr"], one["facts"]), ("waiting", None, ""))

    def test_column_ignores_a_tracker_answer_older_than_the_loops_word(self):
        """Asked before the issue ended, so it would send the card back for up to a minute."""
        before = time.time() - 3600
        self.assertEqual(self.column(status(row(4, "blocked", note="x")), 4, said=seen([4], [], at=before)), ("you", "blocked"))
        self.assertEqual(self.column(status(row(4, "pr", pr=PR)), 4, said=seen([4], [], at=before)), ("you", "pr"))

    def test_column_for_an_issue_someone_closed_or_took_off_the_loop(self):
        for state in ("blocked", "stopped"):
            found, now = status(row(4, state, note="why it stopped")), time.time()
            with self.subTest(state):
                self.assertEqual(self.column(found, 4, said=seen([], [], states={4: ("closed", now)})), ("done", "skipped"))
                one = cards(found, said=seen([], [], states={4: ("open", now)}))[4]
                self.assertEqual((one["column"], one["kind"]), ("you", "off"))
                self.assertNotIn("why it stopped", one["why"])

    def test_the_trackers_newer_list_replaces_the_queue(self):
        found = status(queue=[4, 5])
        self.assertEqual(set(cards(found)), {4, 5})
        self.assertEqual(set(cards(found, said=seen([5, 6], []))), {5, 6})
        self.assertEqual(set(cards(found, said=seen([6], [], at=time.time() - 3600))), {4, 5, 6})

    def test_a_malformed_status_loses_no_other_card(self):
        for bad in (None, 3, "x", {}, {"number": "4"}, {"number": True}, {"number": -1}):
            found = status(row(7, "blocked", note=None, round="x", minutes="y", cost_usd={}, updated=3, started=[], pr=4))
            found["issues"].insert(0, bad)
            found["queue"] = [bad, {"number": 8, "title": None}]
            with self.subTest(bad=bad):
                self.assertEqual({n: c["column"] for n, c in cards(found).items()}, {7: "you", 8: "waiting"})
        self.assertEqual(cards({"queue": 3, "issues": "x"}), {})

    def test_a_card_says_its_round_time_and_cost(self):
        now = cards(status(row(4, "working", "BUILD", round=2, max_rounds=3, cost_usd=1.4)))[4]
        self.assertEqual(now["facts"], "round 2 of 3, 30 minutes so far, $1.40")
        you = cards(status(row(4, "pr", minutes=61, updated=ago(180), pr=PR)))[4]
        self.assertEqual(you["facts"], "round 1, worked on for 1 hour, waiting for you 3 hours")
        self.assertIn("untested", cards(status(row(4, "pr", pr=PR, tests="skipped")))[4]["why"])

    def test_only_an_https_address_becomes_a_link(self):
        self.assertEqual(monitor.web_link(PR), PR)
        for bad in ("javascript:alert(1)", "http://github.com/x", "https:///x", " https://x.test", "https://x.test/\n", "data:,x",
                    "HTTPS", "https://[x", "https:\\\\x.test", None, 4, ["https://x.test"]):
            with self.subTest(bad=bad):
                self.assertIsNone(monitor.web_link(bad))
                self.assertIsNone(cards(status(row(4, "pr", pr=bad if not isinstance(bad, list) else None)))[4]["pr"])


class Tracker:
    """Stands in for an adapter: answers from what a test sets, and fails while told to."""

    def __init__(self):
        self.asked, self.down = [], False
        self.waiting, self.stuck, self.states, self.prs, self.text = [], [], {}, {}, "Try once more."

    def answer(self, what, found):
        self.asked.append(what)
        if self.down:
            raise adapters.AdapterError("list ready issues", "github", "HTTP 502")
        return found

    @staticmethod
    def items(numbers):
        return [{"number": n, "title": "Issue {}".format(n), "body": "", "markers": ["loop-ready"], "assignees": [],
                 "state": "open"} for n in numbers]

    def me(self):
        return self.answer("me", "pat")

    def ready(self):
        return self.answer("ready", self.items(self.waiting))

    def blocked(self):
        return self.answer("blocked", self.items(self.stuck))

    def state(self, number):
        return self.answer("state {}".format(number), self.states.get(number, "open"))

    def pr_state(self, link):
        return self.answer("pr " + link, (self.prs.get(link, "open"), "abc", None))

    def item(self, number):
        return self.answer("item {}".format(number), {"number": number, "title": "x", "body": self.text, "url": "https://x.test/1",
                                                      "comments": [{"author": "kim", "at": "2026-12-26T09:00:00Z", "body": "Yes."}]})


class Files(unittest.TestCase):
    """A temporary factory: its state folder, and a stand-in for the tracker and the code host."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "shop-factory"
        self.dir = self.root / ".loop"
        self.dir.mkdir(parents=True)
        self.tracker = Tracker()
        load = mock.patch.object(adapters, "load", lambda *args: self.tracker)
        load.start()
        self.addCleanup(load.stop)

    def write(self, found, folder=None):
        (folder or self.dir).mkdir(parents=True, exist_ok=True)
        ((folder or self.dir) / "status.json").write_text(json.dumps(found), encoding="utf-8")

    def issue_file(self, number, name, text):
        folder = self.dir / "issue-{}".format(number)
        folder.mkdir(exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
        return folder / name

    def repo(self):
        return monitor.Repo(".", "shop-factory", self.root, self.dir, dict(loop.DEFAULTS), "{}")

    def look(self, repo):
        """One look at the page, with the asking done before it returns."""
        with mock.patch.object(threading.Thread, "start", lambda thread: thread.run()):
            repo.view()
        return repo.view()


@needs_core
class Unread(Files):
    """AC-002: what can't be read keeps the last cards, and says so with the time of the last good read."""

    def test_unread_tracker_keeps_the_cards_and_recovers(self):
        self.write(status(queue=[]))
        self.tracker.waiting, self.tracker.stuck = [5], [6]
        repo = self.repo()
        about, found = self.look(repo)
        self.assertEqual({c["number"]: c["column"] for c in found}, {5: "waiting", 6: "you"})
        self.assertEqual(about["problems"], [])
        self.tracker.down, repo.asked = True, None
        about, found = self.look(repo)
        self.assertEqual({c["number"]: c["column"] for c in found}, {5: "waiting", 6: "you"})
        self.assertEqual(about["problems"], ["github could not list ready issues: HTTP 502. Last read less than a minute ago."])
        self.tracker.down, repo.asked = False, None
        self.assertEqual(self.look(repo)[0]["problems"], [])

    def test_unread_from_the_start_says_never(self):
        self.write(status(row(4, "pr", pr=PR)))
        self.tracker.down = True
        about, found = self.look(self.repo())
        self.assertEqual(found[0]["column"], "you")
        self.assertEqual(len(about["problems"]), 2)
        self.assertTrue(all("Never read since this page started." in p for p in about["problems"]))
        self.assertEqual(self.tracker.asked, ["me", "pr " + PR])  # each side stops at its first failure

    def test_unread_when_an_adapter_breaks_in_its_own_way(self):
        self.write(status())
        repo = self.repo()
        self.tracker.blocked = lambda: [{}]
        self.assertIn("tracker failed (KeyError)", self.look(repo)[0]["problems"][0])
        self.assertFalse(repo.asking)

    def test_unread_status_keeps_the_last_cards(self):
        self.write(status(row(4, "blocked", note="x")))
        repo = self.repo()
        self.look(repo)
        for spoil, why in ((lambda: (self.dir / "status.json").write_text('{"queue": ['), "can't be read"),
                           (lambda: (self.dir / "status.json").write_text("[]"), "can't be read"),
                           (lambda: (self.dir / "status.json").unlink(), "is gone")):
            spoil()
            about, found = repo.view()
            with self.subTest(why):
                self.assertEqual([c["number"] for c in found], [4])
                self.assertIn(why, about["problems"][0])
                self.assertIn("Last read less than a minute ago", about["problems"][0])
        self.write(status(row(4, "blocked", note="x")))
        self.assertEqual(repo.view()[0]["problems"], [])

    def test_a_loop_never_run_is_not_a_problem(self):
        about, found = self.look(self.repo())
        self.assertEqual((about["says"], about["problems"], found), ("not run yet", [], []))
        self.assertEqual(about["command"], "To start it: ./factory run")


@needs_core
class Asking(Files):
    def test_the_tracker_is_asked_once_a_minute_however_many_pages_look(self):
        self.write(status(row(4, "pr", pr=PR)))
        repo = self.repo()
        for _ in range(5):
            self.look(repo)
        self.assertEqual(self.tracker.asked, ["me", "ready", "blocked", "pr " + PR])
        repo.asked -= monitor.ASK_EVERY + 1
        self.look(repo)
        self.assertEqual(self.tracker.asked[4:], ["ready", "blocked", "pr " + PR])  # who it is doesn't change

    def test_a_look_never_waits_for_the_tracker(self):
        self.write(status(queue=[4]))
        gate = threading.Event()
        self.tracker.ready = lambda: gate.wait(20) and []
        repo, began = self.repo(), time.monotonic()
        self.assertEqual(len(repo.view()[1]), 1)
        repo.view()
        self.assertLess(time.monotonic() - began, 5)
        gate.set()
        for _ in range(200):
            if not repo.asking:
                break
            time.sleep(0.05)
        self.assertFalse(repo.asking)

    def test_a_finished_pull_request_is_not_asked_about_again(self):
        self.write(status(row(4, "pr", pr=PR), row(5, "merged", pr=PR + "1"), row(6, "pr", pr="javascript:x")))
        self.tracker.prs[PR] = "merged"
        repo = self.repo()
        self.assertEqual({c["number"]: c["column"] for c in self.look(repo)[1]}, {4: "done", 5: "done", 6: "you"})
        repo.asked = None
        self.look(repo)
        self.assertEqual([q for q in self.tracker.asked if q.startswith("pr")], ["pr " + PR])

    def test_a_blocked_issue_someone_closed_is_done(self):
        self.write(status(row(4, "blocked", note="x")))
        self.tracker.states[4] = "closed"
        self.assertEqual(self.look(self.repo())[1][0]["column"], "done")

    def test_the_page_never_asks_to_change_anything(self):
        """SEC-003, while it only looks: no adapter method that writes is named in the script."""
        text = (ROOT / "scripts" / "monitor.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"\.(mark|comment|create_pr)\(|do_POST|do_PUT|do_DELETE", text))

    def test_an_adapter_that_changes_an_item_as_it_lists_them_cant(self):
        """Azure Boards' does: it marks an item that hides text as blocked, and carries on when it can't."""
        self.write(status())
        changed, tracker = [], self.tracker
        tracker.mark = tracker.comment = lambda *args, **kwargs: changed.append(args)

        def ready():
            for change in (lambda: tracker.mark(5, add=["loop-blocked"]), lambda: tracker.comment(5, "why")):
                with contextlib.suppress(adapters.AdapterError):
                    change()
            return tracker.items([5])
        tracker.ready = ready
        about, found = self.look(self.repo())
        self.assertEqual((changed, about["problems"], [c["number"] for c in found]), ([], [], [5]))

    def test_a_command_that_fails_is_a_code_and_a_line(self):
        run = monitor.asker(self.root)
        self.assertEqual(run([sys.executable, "-c", "print('hi')"])[0], 0)
        self.assertEqual(run([sys.executable, "-c", "import os; print(os.getcwd())"])[1].strip(), str(self.root))
        code, said = run([sys.executable, "-c", "import sys; print('out'); sys.exit('why')"])
        self.assertEqual((code, said.split()), (1, ["out", "why"]))
        self.assertEqual(run(["no-such-command-here"]), (127, "command not found: no-such-command-here"))
        with mock.patch.object(monitor, "ASK_SECONDS", 0.2):
            self.assertEqual(run([sys.executable, "-c", "import time; time.sleep(20)"])[0], 124)


@needs_core
class Loops(Files):
    """REQ-004 and REQ-012: whether the loop runs comes from the core, never from status.json."""

    def says(self, running, found=None):
        self.tracker.waiting = [4]
        self.write(found or status(row(4, "working", "BUILD"), queue=[4]))
        with mock.patch.object(loop, "running", lambda folder: running):
            return self.look(self.repo())

    def test_a_running_loop_says_what_its_on_and_how_to_stop_it(self):
        about, _ = self.says(True)
        self.assertEqual((about["says"], about["command"]), ("working on #4", "To stop it at its next step: ./factory stop"))
        self.assertEqual(self.says(True, status())[0]["says"], "looking for work")
        (self.dir / "STOP").write_text("")
        self.assertEqual(self.says(True)[0]["says"], "stopping at its next step")

    def test_a_dead_loop_shows_no_card_as_worked_on(self):
        about, found = self.says(False)
        self.assertEqual((about["says"], [c["kind"] for c in found]), ("not running", [""]))

    def test_when_it_cant_tell_it_says_so_and_when_it_last_wrote(self):
        about, found = self.says(None)
        self.assertIn("can't tell if it's running", about["says"])
        self.assertIn("It last wrote less than a minute ago.", about["says"])
        self.assertIn("Only if you're sure", about["command"])
        self.assertEqual(found[0]["kind"], "unsure")

    def test_a_real_lock_from_here_and_from_elsewhere(self):
        self.write(status(row(4, "working", "BUILD"), queue=[4]))
        (self.dir / "lock").write_text("999999")
        for guard, running in ((loop.guard_text("999999"), False), (b"999999 another-machine", None)):
            (self.dir / "lock.guard").write_bytes(guard)
            with self.subTest(guard):
                self.assertIs(self.look(self.repo())[0]["running"], running)

    def test_a_container_on_another_clock_isnt_hours_out(self):
        there = datetime.now() + timedelta(hours=8)
        self.write({"updated": there.isoformat(timespec="seconds"), "queue": [], "issues": [
            row(4, "pr", pr=PR, updated=(there - timedelta(minutes=20)).isoformat(timespec="seconds"))]})
        self.assertIn("waiting for you 20 minutes", self.look(self.repo())[1][0]["facts"])


@needs_core
class Details(Files):
    """SEC-004: a card opens files from a fixed list, in the issue's own folder, and never through a link."""

    def test_the_files_the_loop_kept_and_nothing_else(self):
        self.write(status(row(4, "pr", pr=PR)))
        for name in ("plan.md", "review.md", "test-output.txt", "diff.patch", "ticket.md", "agent.stderr.txt", "hooks.txt"):
            self.issue_file(4, name, "words of " + name)
        repo = self.repo()
        self.look(repo)
        self.assertEqual([(f["title"], f["text"]) for f in repo.files(4)], [
            ("Plan", "words of plan.md"), ("Tests", "words of test-output.txt"), ("Review", "words of review.md"),
            ("Changes", "words of diff.patch"), ("The issue, as the loop read it", "words of ticket.md")])
        self.assertEqual(repo.files(5), [])

    def test_a_file_from_the_issues_last_run_says_so(self):
        self.write(status(row(4, "working", "SHAPE", started=ago(5))))
        os.utime(self.issue_file(4, "review.md", "old"), (time.time() - 3600,) * 2)
        self.issue_file(4, "plan.md", "new")
        repo = self.repo()
        self.look(repo)
        self.assertEqual([f["title"] for f in repo.files(4)], ["Plan", "Review, from an earlier run"])

    def test_a_link_is_never_followed(self):
        secret = self.root / "secret.txt"
        secret.write_text("a password")
        outside = self.root / "elsewhere"
        outside.mkdir()
        (outside / "plan.md").write_text("a password")
        self.issue_file(4, "review.md", "fine")
        try:
            os.symlink(str(secret), str(self.dir / "issue-4" / "plan.md"))
            os.symlink(str(outside), str(self.dir / "issue-5"), target_is_directory=True)
        except OSError:
            self.skipTest("this account can't make a link")  # Windows, without developer mode
        self.assertEqual([f["text"] for f in self.repo().files(4)], ["fine"])
        self.assertEqual(self.repo().files(5), [])

    def test_only_an_ordinary_file_is_opened(self):
        (self.dir / "issue-4" / "plan.md").mkdir(parents=True)
        if hasattr(os, "mkfifo"):
            os.mkfifo(str(self.dir / "issue-4" / "review.md"))  # opening one waits for ever
        self.assertEqual(self.repo().files(4), [])

    def test_a_huge_file_is_cut_and_says_so(self):
        self.issue_file(4, "plan.md", "a" + "x" * monitor.SHOWN + "z")
        self.issue_file(4, "test-output.txt", "a" + "x" * monitor.SHOWN + "z")
        plan, tests = self.repo().files(4)
        self.assertTrue(plan["text"].startswith("a") and plan["text"].endswith("(only the first part is shown)"))
        self.assertTrue(tests["text"].startswith("(only the last part") and tests["text"].endswith("z"))

    def test_the_issue_as_it_is_now_with_its_comments(self):
        repo = self.repo()
        self.assertEqual(repo.issue(4), {"text": "Try once more.\n\n---\n\nkim on 2026-12-26:\nYes.", "url": "https://x.test/1"})
        repo.issue(4)
        self.assertEqual(self.tracker.asked, ["item 4"])
        self.tracker.down = True
        self.assertIn("HTTP 502", repo.issue(5)["problem"])
        self.tracker.item = lambda number: None
        self.assertIn("can't give one issue's text", repo.issue(6)["problem"])


@needs_core
class Projects(Files):
    """AC-004: the factory and its projects on one page. The projects extension is stood in for, or it's the real one's
    settings that a factory's own tests cover."""

    def setUp(self):
        super().setUp()
        self.tracker.waiting = [4]
        self.write(status(queue=[4]))
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "projects.py").write_text("")
        for name in ("shop", "shop-api", "broken", ".hidden"):
            (self.root / "projects" / name / ".git").mkdir(parents=True)
        (self.root / "projects" / "not-a-clone").mkdir()

        class Refused(Exception):
            pass

        def settings(root, name):
            if name == "broken":
                raise Refused("projects/broken/loop.json must set \"test_command\"")
            return dict(loop.DEFAULTS)
        stand_in = types.ModuleType("projects")
        stand_in.Refused, stand_in.settings, stand_in.NAME = Refused, settings, re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
        stand_in.state_dir = lambda root, name: Path(root) / ".loop" / "projects" / name
        patched = mock.patch.dict(sys.modules, projects=stand_in)
        patched.start()
        self.addCleanup(patched.stop)
        self.write(status(row(9, "pr", pr=PR)), self.dir / "projects" / "shop")
        self.page = monitor.Monitor(self.root)

    def test_every_projects_loop_is_on_the_page(self):
        with mock.patch.object(threading.Thread, "start", lambda thread: thread.run()):
            self.page.state()
        found = self.page.state()
        self.assertEqual([(r["key"], r["name"], r["says"]) for r in found["repos"]], [
            (".", "shop-factory", "not running"), ("broken", "broken", "not run yet"), ("shop", "shop", "not running"),
            ("shop-api", "shop-api", "not run yet")])
        self.assertEqual({(c["repo"], c["number"]): c["column"] for c in found["cards"]},
                         {(".", 4): "waiting", ("shop", 4): "waiting", ("shop-api", 4): "waiting", ("shop", 9): "you"})
        self.assertEqual(found["repos"][2]["command"], "To start it: ./factory projects run shop")

    def test_a_projects_bad_settings_are_said_on_it_alone(self):
        problems = {r["key"]: r["problems"] for r in self.page.state()["repos"]}
        self.assertEqual(problems["broken"], ["projects/broken/loop.json must set \"test_command\""])
        self.assertEqual((problems["."], problems["shop"]), ([], []))

    def test_a_repo_cloned_while_the_page_is_open_appears(self):
        kept = self.page.current()[0]
        self.assertIs(self.page.current()[0], kept)
        (self.root / "projects" / "blog" / ".git").mkdir(parents=True)
        self.assertIn("blog", [r["key"] for r in self.page.state()["repos"]])

    def test_a_projects_module_that_breaks_leaves_the_factorys_own(self):
        with mock.patch.dict(sys.modules, projects=None), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual([r["key"] for r in self.page.state()["repos"]], ["."])


@needs_core
class Serving(Files):
    """SEC-001, with the voice extension's checks and tests."""

    def setUp(self):
        super().setUp()
        self.tracker.waiting, self.tracker.stuck = [5], [4]
        self.write(status(row(4, "blocked", note="<b>x</b>"), queue=[5]))
        self.issue_file(4, "plan.md", "<script>x</script>")
        self.server = monitor.Server(monitor.Monitor(self.root), 0)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def ask(self, path, method="GET", **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        self.addCleanup(conn.close)
        conn.request(method, path, None, {k.replace("_", "-"): v for k, v in headers.items()})
        res = conn.getresponse()
        return res, res.read().decode("utf-8")

    def test_serve_only_on_this_machine(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_serve_the_page_with_a_fresh_nonce_and_never_the_key(self):
        res, page = self.ask("/")
        self.assertEqual(res.status, 200)
        self.assertNotIn("__NONCE__", page)
        self.assertNotIn(self.server.key, page)
        self.assertIn("default-src 'none'", res.getheader("Content-Security-Policy"))
        self.assertNotIn("unsafe", res.getheader("Content-Security-Policy"))
        self.assertNotEqual(page, self.ask("/")[1])

    def test_serve_nothing_without_the_key_or_to_another_host(self):
        for path in ("/api/state", "/api/files?repo=.&number=4", "/api/issue?repo=.&number=4"):
            for headers in ({}, {"X_Monitor_Key": "wrong"}, {"X_Monitor_Key": self.server.key, "Host": "evil.example"}):
                with self.subTest(path=path, headers=headers):
                    self.assertEqual(self.ask(path, **headers)[0].status, 403)
        self.assertEqual(self.ask("/", Host="evil.example")[0].status, 404)

    def test_serve_the_state_and_a_cards_files(self):
        found = json.loads(self.ask("/api/state", X_Monitor_Key=self.server.key)[1])
        self.assertEqual([c["number"] for c in found["cards"]], [4, 5])
        found = json.loads(self.ask("/api/files?repo=.&number=4", X_Monitor_Key=self.server.key)[1])
        self.assertEqual(found, [{"title": "Plan, from an earlier run" if "earlier" in found[0]["title"] else "Plan",
                                  "text": "<script>x</script>"}])

    def test_serve_refuses_a_repo_or_number_that_isnt_one(self):
        for query in ("", "repo=.", "repo=nope&number=4", "repo=.&number=0", "repo=.&number=../4", "repo=.&number=4%0A",
                      "repo=..&number=4", "repo=.&number=-4", "repo=.&number=99999999999"):
            for path in ("/api/files?", "/api/issue?"):
                with self.subTest(path + query):
                    self.assertEqual(self.ask(path + query, X_Monitor_Key=self.server.key)[0].status, 400)

    def test_serve_no_way_to_change_anything(self):
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            with self.subTest(method):
                self.assertEqual(self.ask("/api/state", method, X_Monitor_Key=self.server.key)[0].status, 501)


class Page(unittest.TestCase):
    """SEC-002 and FS-003, as far as reading the page can show. A person opens it on hostile text as well."""

    def setUp(self):
        self.page = monitor.PAGE.read_text(encoding="utf-8")

    def test_page_builds_everything_as_text(self):
        for way in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "DOMParser", "eval(", "srcdoc",
                    "createContextualFragment", "new Function"):
            self.assertNotIn(way, self.page)

    def test_page_loads_nothing_from_anywhere_else(self):
        self.assertIsNone(re.search(r"https?://|//cdn|@import|url\(|<link|<img|<iframe|\bsrc=", self.page))
        self.assertEqual(len(re.findall(r"<(?:script|style) nonce=\"__NONCE__\">", self.page)), 2)
        self.assertEqual(len(re.findall(r"<(?:script|style)\b", self.page)), 2)
        self.assertIsNone(re.search(r"<[^>]+\s(?:style|on[a-z]+)=", self.page))  # the policy would drop them unseen

    def test_page_has_a_lane_for_every_column(self):
        lanes = re.search(r"const LANES = (.*?);\n", self.page, re.S).group(1)
        self.assertEqual(tuple(re.findall(r'\["(\w+)", "', lanes)), monitor.COLUMNS)


class Starting(unittest.TestCase):
    def test_an_older_core_is_refused_in_one_line(self):
        said = io.StringIO()
        with mock.patch.object(loop, "running", None, create=True), contextlib.redirect_stderr(said):
            self.assertEqual(monitor.main(["--no-open"]), 1)
        self.assertRegex(said.getvalue(), r"^REFUSED .*2027\.01.*\n\Z")


if __name__ == "__main__":
    unittest.main()
