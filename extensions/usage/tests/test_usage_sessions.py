"""usage_sessions.py on made-up session files, in the shapes Claude Code and Codex keep (SPEC-018)."""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import usage  # noqa: E402
import usage_sessions  # noqa: E402

NOW = datetime.now(timezone.utc)
if NOW.hour < 2:  # so every time below is on one day, whenever this runs
    NOW -= timedelta(hours=NOW.hour, minutes=NOW.minute, seconds=NOW.second + 1)
SAID = "SECRET words somebody typed"


def ago(minutes):
    return (NOW - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.123Z")


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(os.path.realpath(tmp.name))
        self.root = self.home / "work" / "my.factory"
        (self.root / "projects" / "shop").mkdir(parents=True)
        for patch in (mock.patch.dict(os.environ), mock.patch.object(Path, "home", return_value=self.home)):
            patch.start()
            self.addCleanup(patch.stop)
        for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME"):
            os.environ.pop(name, None)
        usage_sessions.turn(self.root, True, NOW - timedelta(minutes=60))

    def own(self, taken=()):
        found, self.skipped = usage_sessions.own(self.root, set(taken))
        return found

    def claude(self, session, messages, cwd=None, helper=None, folder=None, how="cli"):
        cwd = str(cwd or self.root)
        place = self.home / ".claude" / "projects" / (folder or re.sub(r"[^A-Za-z0-9]", "-", cwd))
        path = place / session / "subagents" / (helper + ".jsonl") if helper else place / (session + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [{"type": "summary", "summary": SAID}, {"type": "user", "cwd": cwd, "entrypoint": how, "message": {"content": SAID}}]
        for ident, minutes, counts, more in messages:
            fresh, read, written, out = counts
            lines.append(dict({"type": "assistant", "cwd": cwd, "sessionId": session, "timestamp": ago(minutes), "message": {
                "id": ident, "model": more.get("model", "claude-x"), "content": [{"text": SAID}], "usage": {
                    "input_tokens": fresh, "cache_read_input_tokens": read, "cache_creation_input_tokens": written,
                    "output_tokens": out, "cache_creation": {"ephemeral_1h_input_tokens": more.get("hour", 0)}}}}))
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        return path

    def codex(self, session, totals, cwd=None, **about):
        path = self.home / ".codex" / "sessions" / "2026" / "12" / "25" / "rollout-x-{}.jsonl".format(session)
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [{"type": "session_meta", "timestamp": ago(50), "payload": dict(
            {"id": session, "session_id": session, "cwd": str(cwd or self.root), "base_instructions": SAID}, **about)}]
        for model, minutes, (fresh, cached, written, out) in totals:
            lines += [{"type": "turn_context", "timestamp": ago(minutes), "payload": {"model": model}},
                      {"type": "event_msg", "timestamp": ago(minutes), "payload": {"type": "token_count", "info": {
                          "total_token_usage": {"input_tokens": fresh, "cached_input_tokens": cached,
                                                "cache_write_input_tokens": written, "output_tokens": out}}}},
                      {"type": "event_msg", "timestamp": ago(minutes), "payload": {"type": "token_count", "info": None}}]
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        return path

    def counts(self, record):
        return tuple(record[name] for name in usage_sessions.COUNTS)


class Claude(Case):
    def test_claude_counts_each_message_once_however_often_it_is_written(self):
        once, more = ("m1", 30, (5, 10, 20, 7), {"hour": 15}), ("m2", 29, (1, 0, 0, 2), {})
        self.claude("one", [("m1", 30, (5, 10, 20, 3), {"hour": 15}), once, once, more])
        self.claude("two", [once, more, ("m3", 5, (100, 0, 0, 1), {})])  # carries on from the first
        found = {record["session"]: record for record in self.own()}
        self.assertEqual({name: self.counts(record) for name, record in found.items()},
                         {"one": (6, 10, 20, 9), "two": (100, 0, 0, 1)})
        self.assertEqual(found["one"]["cache_write_1h"], 15)
        self.assertEqual({record["who"] for record in found.values()}, {"me"})

    def test_claude_helpers_are_part_of_their_session(self):
        self.claude("one", [("m1", 30, (5, 0, 0, 7), {})])
        helper = self.claude("one", [("m2", 29, (1, 0, 4, 2), {})], cwd=self.home, helper="agent-a",
                             folder=re.sub(r"[^A-Za-z0-9]", "-", str(self.root)))
        os.utime(helper, (NOW.timestamp() - 60,) * 2)  # it ended first, so it's read first
        found = self.own()
        self.assertEqual([(record["session"], self.counts(record)) for record in found], [("one", (6, 0, 4, 9))])

    def test_claude_sessions_from_elsewhere_are_never_opened(self):
        self.claude("theirs", [("m1", 30, (5, 0, 0, 7), {})], cwd=self.home / "other")
        with mock.patch.object(usage_sessions, "rows", side_effect=AssertionError("opened it")):
            self.assertEqual(self.own(), [])
        # A folder beside this one whose name starts the same way is told apart by where the session began.
        self.claude("beside", [("m2", 30, (5, 0, 0, 7), {})], cwd=str(self.root) + "-old")
        self.assertEqual(self.own(), [])
        self.claude("shop", [("m3", 30, (5, 0, 0, 7), {})], cwd=self.root / "projects" / "shop")
        self.assertEqual([record["session"] for record in self.own()], ["shop"])

    def test_claude_messages_from_before_it_was_on_are_left_out(self):
        old = self.claude("old", [("m0", 90, (9, 9, 9, 9), {})])
        os.utime(old, (NOW.timestamp() - 5400,) * 2)
        self.claude("across", [("m1", 61, (5, 0, 0, 7), {}), ("m2", 59, (1, 0, 0, 2), {})])
        self.assertEqual([(record["session"], self.counts(record)) for record in self.own()], [("across", (1, 0, 0, 2))])

    def test_claude_code_talking_for_itself_isnt_a_model(self):
        self.claude("one", [("m1", 30, (0, 0, 0, 0), {"model": "<synthetic>"})])
        self.assertEqual((self.own(), self.skipped), ([], 0))

    def test_claude_sessions_nobody_was_sitting_at_are_left_out(self):
        self.claude("cut-short", [("m1", 30, (5, 0, 0, 7), {})], how="sdk-cli")  # the loop's, and it never said its id
        self.assertEqual((self.own(), self.skipped), ([], 0))
        # A person's session that carries on from the loop's copies what it said. That part is still the loop's.
        self.claude("mine", [("m1", 30, (5, 0, 0, 7), {}), ("m2", 9, (1, 0, 0, 2), {})])
        self.assertEqual([(record["session"], self.counts(record)) for record in self.own()], [("mine", (1, 0, 0, 2))])

    def test_claude_a_part_that_cant_be_read_is_said_and_the_rest_counts(self):
        path = self.claude("one", [("m1", 30, (5, 0, 0, 7), {}), ("m2", 9, (1, 0, 0, -2), {})])
        with path.open("a", encoding="utf-8") as lines:
            lines.write('{"assistant": ' + "[" * 100000 + "\n")
        self.assertEqual(([self.counts(record) for record in self.own()], self.skipped), ([(5, 0, 0, 7)], 1))

    def test_claude_sessions_the_loop_ran_are_left_out(self):
        self.claude("LOOP-1", [("m1", 30, (5, 0, 0, 7), {})])
        self.assertEqual(self.own(["loop-1"]), [])
        # One that ended before it said its id is known by where the loop builds.
        (self.root / "loop.json").write_text(json.dumps({"worktree_dir": str(self.root / "trees")}), encoding="utf-8")
        self.claude("lost", [("m2", 30, (5, 0, 0, 7), {})], cwd=self.root / "trees" / "issue-3")
        self.assertEqual([record["session"] for record in self.own()], ["LOOP-1"])


class Codex(Case):
    def test_codex_steps_go_to_the_model_in_use(self):
        self.codex("aa", [("big", 40, (100, 60, 10, 5)), ("big", 39, (300, 160, 10, 9)), ("small", 38, (350, 160, 10, 19))])
        self.assertEqual({record["model"]: self.counts(record) for record in self.own()},
                         {"big": (130, 160, 10, 9), "small": (50, 0, 0, 10)})

    def test_codex_counts_only_what_came_after_it_was_on(self):
        self.codex("aa", [("big", 70, (100, 60, 0, 5)), ("big", 39, (300, 160, 0, 9))])
        self.assertEqual([self.counts(record) for record in self.own()], [(100, 100, 0, 4)])

    def test_codex_sessions_from_elsewhere_and_the_loops_are_left_out(self):
        self.codex("aa", [("big", 40, (100, 0, 0, 5))], cwd=self.home / "other")
        self.codex("bb", [("big", 40, (100, 0, 0, 5))])
        self.codex("cc", [("big", 40, (100, 0, 0, 5))], session_id="bb")  # a helper of the loop's
        (self.root / "loop.json").write_text(json.dumps({"worktree_dir": str(self.root / "trees")}), encoding="utf-8")
        self.codex("ff", [("big", 40, (100, 0, 0, 5))], cwd=self.root / "trees" / "issue-3")
        self.codex("dd", [("big", 40, (100, 0, 0, 5))], source="exec")  # the loop's, cut short before it said its id
        self.codex("ee", [("big", 40, (100, 0, 0, 5))], source={"subagent": "x"}, originator="codex_exec")
        self.assertEqual((self.own(["BB"]), self.skipped), ([], 0))


    def test_codex_a_changed_format_is_said_and_never_counted_as_nothing(self):
        path = self.codex("aa", [("big", 40, (100, 0, 0, 5)), ("big", 39, (200, 0, 0, 9))])
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        for name in ("input_tokens", "cached_input_tokens", "output_tokens", "total_token_usage"):
            with self.subTest(name=name):
                changed = lines[:4] + [line.replace('"' + name + '"', '"new"') for line in lines[4:]]
                path.write_text("".join(changed), encoding="utf-8")
                self.assertEqual((self.own(), self.skipped), ([], 1))


class Told(Case):
    def say(self, *args, code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            self.assertEqual(usage.main(list(args), self.root), code, out.getvalue())
        return out.getvalue()

    def loops(self, session):
        (self.root / ".loop" / "usage.jsonl").write_text(json.dumps(
            {"v": 1, "time": ago(20)[:19] + "Z", "who": "loop", "session": session, "repo": "you/shop", "issue": 12,
             "round": 1, "step": "build", "agent": "codex", "model": "big", "input": 1000, "cache_read": 0,
             "cache_write": 0, "output": 50, "reported_usd": 2.0, "credits": None, "seconds": 9, "ok": True}) + "\n",
            encoding="utf-8")

    def test_a_file_that_cant_be_read_is_counted_and_never_stops_the_report(self):
        self.codex("aa", [("big", 40, (100, 0, 0, 5))]).write_text("not json\n", encoding="utf-8")
        changed = self.claude("one", [("m1", 30, (5, 0, 0, 7), {})])
        changed.write_text(changed.read_text(encoding="utf-8").replace("output_tokens", "out"), encoding="utf-8")
        self.codex("bb", [("big", 40, (100, 0, 0, 5))])
        self.assertEqual(([record["session"] for record in self.own()], self.skipped), (["bb"], 2))
        self.assertIn("2 of your own session files couldn't be read in full", self.say())

    def test_yours_and_the_loops_are_shown_apart_then_added_up(self):
        self.loops("bb")
        self.codex("aa", [("big", 40, (700, 0, 0, 5))])
        self.codex("bb", [("big", 40, (1000, 0, 0, 50))])
        said = self.say()
        self.assertRegex(said, r"(?m)^the loop +codex +big +1 +1\.0k")
        self.assertRegex(said, r"(?m)^you +codex +big +1 +700")
        self.assertIn("Total: 2 sessions", said)
        self.assertNotIn("the loop", self.say("--who", "me"))
        self.assertIn("Total: 1 session,", self.say("--who", "loop"))
        self.assertIn("Total: 1 session,", self.say("--issue", "12"))
        self.assertRegex(self.say("--by", "day"), r"(?m)^you +20")

    def test_nothing_that_was_said_reaches_a_record(self):
        self.claude("one", [("m1", 30, (5, 0, 0, 7), {}), ("m2", 30, (5, 0, 0, 7), {"model": SAID})])
        self.codex("aa", [(SAID, 40, (100, 0, 0, 5))])
        self.assertEqual(len(self.own()), 2)
        self.assertNotIn("SECRET", json.dumps(self.own()))

    def test_turned_off_nothing_is_read_and_on_again_starts_afresh(self):
        self.claude("one", [("m1", 30, (5, 0, 0, 7), {})])
        self.assertIn("Your own sessions here count from", self.say("sessions"))
        self.assertIn("aren't counted", self.say("sessions", "off"))
        with mock.patch.object(usage_sessions, "claude", side_effect=AssertionError("read them")):
            self.assertEqual(self.own(), [])
            self.assertIn("aren't counted", self.say("sessions"))
            self.say("sessions", "off")
        self.say("sessions", "on")
        self.assertEqual(self.own(), [])

    def test_turned_on_twice_keeps_the_first_time_in_this_clone_alone(self):
        first = usage_sessions.turned_on(self.root)
        self.say("sessions", "on")
        self.assertEqual(usage_sessions.turned_on(self.root), first)
        self.assertEqual([path.name for path in (self.root / ".loop").iterdir()], ["usage-sessions.json"])
        self.assertIn("go with sessions", self.say("prices", "on", code=1))


if __name__ == "__main__":
    unittest.main()
