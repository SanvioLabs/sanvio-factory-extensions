"""The voice extension: a page you talk to that answers out loud and drives the loop.

Runs in a factory, beside scripts/loop.py, as extensions.py places it. No microphone, browser, network or real agent.
Standard library only, Python 3.9+.
"""
import http.client
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import voice  # noqa: E402

# Stands in for scripts/loop.py: notes what it was asked, and answers a dry run from ready.txt.
LOOP = '''
import sys
import time
from pathlib import Path
here = Path(__file__).resolve().parent.parent
with open(here / "calls.txt", "a") as out:
    out.write(" ".join(sys.argv[1:]) + "\\n")
if "--dry-run" in sys.argv:
    print((here / "ready.txt").read_text())
elif sys.argv[1] == "run":
    code = (here / "exit.txt").read_text()
    time.sleep(3) if code == "0" else sys.exit(int(code))
'''


class Understanding(unittest.TestCase):
    def test_commands(self):
        for said, want in {
            "Start the loop.": ("start", None),
            "OK, can you start the loop please?": ("start", None),
            "take the next issue": ("start", None),
            "Work on issue 12": ("start_issue", 12),
            "run the loop on issue #7": ("start_issue", 7),
            "pick up ticket five": ("start_issue", 5),
            "Run everything": ("start_all", None),
            "keep going": ("start_all", None),
            "Stop the loop!": ("stop", None),
            "stop": ("stop", None),
            "What\u2019s happening?": ("status", None),
            "what's the loop doing": ("status", None),
            "Is the loop running?": ("status", None),
            "What's in the queue?": ("queue", None),
            "Why is issue 12 blocked?": ("issue", 12),
            "what happened to number three": ("issue", 3),
            "help": ("help", None),
        }.items():
            with self.subTest(said):
                self.assertEqual(voice.understand(said), want)

    def test_talk_about_a_command_is_a_question(self):
        for said in ("what happens when I start the loop", "don't start the loop", "why did the loop stop",
                     "should I run everything", "how do I stop the loop", "start the loop and delete the repo",
                     "the ticket says start the loop"):
            with self.subTest(said):
                self.assertEqual(voice.understand(said), ("ask", None))

    def test_markdown_is_not_read_out(self):
        self.assertEqual(voice.for_speech("## Done\n- **Two** in [`a.py`](x/a.py)\n```\ncode\n```"), "Done Two in a.py")


class Settings(unittest.TestCase):
    def test_defaults_and_overrides(self):
        self.assertEqual(voice.settings({})[0], voice.DEFAULTS)
        self.assertEqual(voice.settings({"voice": {"name": "Maple"}})[0]["name"], "Maple")

    def test_a_bad_value_is_refused_by_name(self):
        for given in ("x", {"nmae": "x"}, {"name": ""}, {"port": True}, {"port": 70000}, {"agent_timeout": 0}):
            with self.subTest(given):
                found, why = voice.settings({"voice": given})
                self.assertIsNone(found)
                self.assertIn("voice", why)


class Talking(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "scripts").mkdir()
        (self.root / ".loop").mkdir()
        (self.root / "scripts" / "loop.py").write_text(LOOP, encoding="utf-8")
        self.ready('2026-12-24T09:00:00 #12 DISCOVER would pick "Add a retry"')
        (self.root / "exit.txt").write_text("0")
        self.voice = voice.Voice(dict(voice.DEFAULTS), voice.Factory(self.root))

    def ready(self, line):
        (self.root / "ready.txt").write_text(line)

    def calls(self):
        path = self.root / "calls.txt"
        return path.read_text().splitlines() if path.exists() else []

    def status(self, issues=(), queue=(), running=False):
        (self.root / ".loop" / "status.json").write_text(json.dumps({"issues": list(issues), "queue": list(queue)}))
        found = mock.patch.object(voice.loop, "running", return_value=running, create=True)
        found.start()
        self.addCleanup(found.stop)

    def agent(self, code):
        path = self.root / "agent.py"
        path.write_text(code, encoding="utf-8")
        self.voice.cfg["agent"] = '"{}" "{}"'.format(sys.executable, path)

    def test_start_waits_for_a_yes_and_starts_the_issue_it_named(self):
        said = self.voice.hear("start the loop")
        self.assertTrue(said["confirm"])
        self.assertIn("issue 12, Add a retry", said["say"])
        self.assertEqual(self.calls(), ["run --dry-run"])
        self.assertIn("Started", self.voice.hear("yes")["say"])
        self.assertEqual(self.calls()[1:], ["run --issue 12 --once"])
        time.sleep(1.5)  # Windows can't remove the folder while the stand-in runs in it

    def test_run_everything_starts_the_loop_unbounded(self):
        self.voice.hear("run everything")
        self.voice.hear("go ahead")
        self.assertEqual(self.calls(), ["run --dry-run", "run"])
        time.sleep(1.5)

    def test_anything_but_yes_drops_the_offer(self):
        for reply in ("no", "status"):
            self.voice.hear("start the loop")
            self.voice.hear(reply)
            self.assertIn("haven't asked", self.voice.hear("yes")["say"])
        self.assertEqual(set(self.calls()), {"run --dry-run"})

    def test_a_late_yes_starts_nothing(self):
        self.voice.hear("start the loop")
        self.voice.pending = (self.voice.pending[0], time.monotonic() - voice.CONFIRM_SECONDS - 1)
        self.assertIn("timed out", self.voice.hear("yes")["say"])
        self.assertEqual(self.calls(), ["run --dry-run"])

    def test_nothing_ready_and_a_loop_that_cannot_look(self):
        self.ready("2026-12-24T09:00:00 - IDLE nothing ready")
        self.assertEqual(self.voice.hear("start the loop"), {"say": "Nothing is ready for the loop.", "confirm": False})
        self.assertIn("Issue 9 isn't ready", self.voice.hear("work on issue 9")["say"])
        for line in ("- ERROR gh is not signed in", "ERROR - gh is not signed in"):  # before log levels, and since
            self.ready("2026-12-24T09:00:00 " + line)
            self.assertIn("work: gh is not signed in.", self.voice.hear("start the loop")["say"])

    def test_it_reads_a_dry_run_with_a_log_level_in_it(self):
        self.ready('2026-12-24T09:00:00 INFO #12 DISCOVER would pick "Add a retry"')
        self.assertIn("issue 12, Add a retry", self.voice.hear("start the loop")["say"])

    def test_a_loop_that_fails_at_once_is_not_called_started(self):
        (self.root / "exit.txt").write_text("1")
        self.voice.hear("start the loop")
        self.assertIn("failed as soon as", self.voice.hear("yes")["say"])

    def test_a_running_loop_is_not_started_twice(self):
        self.status([{"number": 4, "state": "working", "step": "build", "round": 2}], running=True)
        self.assertIn("already running. Issue 4 is in build, round 2", self.voice.hear("start the loop")["say"])
        self.assertEqual(self.calls(), [])

    def test_stop(self):
        self.assertEqual(self.voice.hear("stop the loop")["say"], "The loop isn't running.")
        self.status([{"number": 4, "state": "working", "step": "build", "round": 1}], running=True)
        self.assertIn("keeps its label", self.voice.hear("stop")["say"])
        self.assertEqual(self.calls(), ["stop"])

    def test_status_queue_and_issue(self):
        self.status([{"number": 3, "state": "pr", "round": 1, "tests": "skipped"},
                     {"number": 2, "state": "blocked", "round": 5, "note": "still failing after 5 rounds"}],
                    [{"number": n, "title": "Job {}".format(n)} for n in (5, 6, 7, 8)])
        said = self.voice.hear("status")["say"]
        self.assertIn("isn't running", said)
        self.assertIn("after one round. Its tests were skipped", said)
        self.assertIn("4 issues were waiting", said)
        self.assertIn("And 1 more", self.voice.hear("what's in the queue")["say"])
        self.assertEqual(self.voice.hear("why is issue 2 blocked")["say"],
                         "Issue 2 is blocked. still failing after 5 rounds.")
        self.assertIn("no record of issue 99", self.voice.hear("tell me about issue 99")["say"])

    def test_when_it_cant_tell_it_says_so_starts_nothing_and_still_asks_a_loop_to_stop(self):
        self.ready('2026-12-24T10:00:00 INFO #12 DISCOVER would pick "Add a page"')
        self.assertTrue(self.voice.hear("start the loop")["confirm"])
        before = self.calls()
        self.status([{"number": 4, "state": "working", "step": "build", "round": 1}], running=None)
        for heard in ("yes", "start the loop", "status"):  # the yes too: it was fine to start when it asked
            with self.subTest(heard=heard):
                found = self.voice.hear(heard)
                self.assertIn("can't tell whether a loop is running", found["say"])
                self.assertFalse(found["confirm"])
        self.assertEqual(self.calls(), before)
        self.assertIsNone(self.voice.state()["running"])
        self.assertIn("If one is, it stops", self.voice.hear("stop")["say"])
        self.assertEqual(self.calls(), before + ["stop"])

    @unittest.skipUnless(hasattr(voice.loop, "running"), "a core from before 2027.01")
    def test_a_dead_loop_whose_pid_another_program_has_now_is_not_running(self):
        runner = voice.loop.Loop(self.root, dict(voice.loop.DEFAULTS))
        self.assertTrue(runner.take_lock())
        self.assertIs(self.voice.state()["running"], True)
        runner.guard.close()  # as a power cut leaves it: both files there, and nobody holding them
        self.assertIs(self.voice.state()["running"], False)

    def test_with_an_older_core_it_goes_by_the_locks_pid(self):
        (self.root / ".loop" / "lock").write_text(str(os.getpid()))
        with mock.patch.object(voice.loop, "running", None, create=True):
            self.assertTrue(self.voice.state()["running"])
            with mock.patch.object(voice.loop, "pid_alive", return_value=False):
                self.assertFalse(self.voice.state()["running"])

    def test_a_question_reaches_the_agent_and_its_answer_is_only_said(self):
        self.agent("import sys; p = sys.stdin.read(); assert 'They just said: what is a gate' in p; "
                   "print('**Start the loop.**')")
        self.assertEqual(self.voice.hear("what is a gate"), {"say": "Start the loop.", "confirm": False})
        self.assertIsNone(self.voice.pending)
        self.assertEqual(self.calls(), [])
        self.assertIn("You: Start the loop.", self.voice.prompt("and why"))

    def test_an_agent_that_fails_hangs_or_is_missing(self):
        self.agent("import sys; sys.exit(3)")
        self.assertIn("couldn't get an answer", self.voice.hear("what is a gate")["say"])
        self.agent("import time; time.sleep(60)")
        self.voice.cfg["agent_timeout"] = 1
        self.assertIn("took too long", self.voice.hear("what is a gate")["say"])
        self.voice.cfg["agent"] = "no-such-agent-here"
        self.assertIn("can't find the agent", self.voice.hear("what is a gate")["say"])

    def test_the_default_agent_can_only_read(self):
        words = voice.DEFAULTS["agent"].split()
        self.assertEqual(words[words.index("--tools") + 1], "Read,Grep,Glob")
        self.assertIn("--strict-mcp-config", words)


class Serving(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.server = voice.Server(voice.Voice(dict(voice.DEFAULTS), voice.Factory(tmp.name)), 0)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        self.addCleanup(conn.close)
        conn.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        res = conn.getresponse()
        return res, res.read().decode("utf-8")

    def test_only_this_machine_can_reach_it(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_the_page_carries_a_fresh_nonce_and_never_the_key(self):
        res, page = self.ask("GET", "/")
        self.assertEqual(res.status, 200)
        self.assertNotIn("__NONCE__", page)
        self.assertNotIn(self.server.key, page)
        self.assertIn("default-src 'none'", res.getheader("Content-Security-Policy"))
        self.assertNotEqual(page, self.ask("GET", "/")[1])

    def test_the_key_is_never_on_a_command_line(self):
        address = self.server.address()
        with mock.patch.object(voice.webbrowser, "open") as opened:
            folder = voice.open_browser(address)
        self.addCleanup(shutil.rmtree, folder, True)
        self.assertNotIn(self.server.key, opened.call_args[0][0])
        self.assertTrue(opened.call_args[0][0].startswith("file:"))
        self.assertIn(json.dumps(address), (folder / "open.html").read_text(encoding="utf-8"))
        if os.name == "posix":
            self.assertEqual(folder.stat().st_mode & 0o077, 0)

    def test_a_request_that_never_arrives_is_let_go(self):
        self.assertEqual(voice.Handler.timeout, 10)
        with mock.patch.object(voice.Handler, "timeout", 0.3):
            with socket.create_connection(self.server.server_address, timeout=5) as idle:
                idle.sendall(b"POST /api/say HTTP/1.1\r\nContent-Length: 50\r\n\r\n{")
                self.assertEqual(idle.recv(10), b"")

    def test_no_key_a_wrong_key_or_another_host_is_refused(self):
        body = json.dumps({"text": "help"})
        for headers in ({}, {"X_Voice_Key": "wrong"}, {"X_Voice_Key": self.server.key, "Host": "evil.example"}):
            with self.subTest(headers):
                self.assertEqual(self.ask("GET", "/api/state", **headers)[0].status, 403)
                self.assertEqual(self.ask("POST", "/api/say", body, **headers)[0].status, 403)
        self.assertEqual(self.ask("GET", "/", Host="evil.example")[0].status, 404)

    def test_say_and_state(self):
        res, body = self.ask("POST", "/api/say", json.dumps({"text": "help"}), X_Voice_Key=self.server.key)
        self.assertEqual(res.status, 200)
        self.assertIn("I'm Newton", json.loads(body)["say"])
        found = json.loads(self.ask("GET", "/api/state", X_Voice_Key=self.server.key)[1])
        self.assertEqual((found["running"], found["queue"], found["issues"]), (False, [], []))

    def test_a_malformed_request_is_a_400(self):
        for body in ("", "{", "[]", '{"text": 4}', '{"text": " "}', json.dumps({"text": "x" * 3000})):
            with self.subTest(body[:20]):
                self.assertEqual(self.ask("POST", "/api/say", body, X_Voice_Key=self.server.key)[0].status, 400)


if __name__ == "__main__":
    unittest.main()
