"""The jira extension: the calls it may make and how, its sign-in, a ticket's rich text read as Markdown, the tracker
the skeleton's loop reads, and one ticket worked end to end. No test here reaches Jira; the site, the project and
every ticket are invented.
From Sanvio Factory Extensions by Sanvio Labs, MIT: https://github.com/SanvioLabs/sanvio-factory-extensions
"""

import base64
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import adapters  # noqa: E402 (needs scripts/ on the path first)
from adapters.repo import jira  # noqa: E402 (same reason)

sys.path.append(str(Path(__file__).resolve().parent))  # last, so nothing here shadows a module in scripts/
from fake_jira import DONE, FakeJira, doc, para  # noqa: E402 (needs tests/ on the path first)
import loop  # noqa: E402 (the skeleton's, beside adapters/ in scripts/)

SENTINEL = "SENTINEL-JIRA-TOKEN-4b1d"  # a test fails if it shows up anywhere but the Authorization header
CLOUD = "11111111-2222-3333-4444-555555555555"


def piped(text):
    """A pipe holding text, closed at the writer's end."""
    read, write = os.pipe()
    os.write(write, text)
    os.close(write)
    return read


OLD = jira.closes_anothers_issue()  # a skeleton from before 2027.01, where the tracker refuses to load


class OldFactory(unittest.TestCase):
    """One whose loop writes "Closes #3" for SHOP-3, which would close GitHub's own issue 3 on merge."""

    def test_it_refuses_a_loop_that_would_close_another_issue(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "loop.py"
            old.write_text('    return ("Closes #{n}.\\n\\n{untested}Opened by the loop.', encoding="utf-8")
            with mock.patch.object(jira, "LOOP", old), \
                    self.assertRaisesRegex(adapters.AdapterError, "Update the factory to 2027.01"):
                jira.Tracker(None, OnJira.CFG)

    def test_it_knows_this_skeleton_by_what_its_loop_writes(self):
        self.assertEqual(OLD, "external" not in inspect.signature(loop.pr_body).parameters)


@unittest.skipIf(OLD, "the jira tracker needs a factory on 2027.01 or later")
class OnJira(unittest.TestCase):
    """A fake Jira, an email in the environment, a token piped in, and a tracker for its SHOP project."""

    CFG = {"tracker": "jira", "ready_label": "loop-ready", "blocked_label": "loop-blocked", "base": "main",
           "jira": {"cloud_id": CLOUD, "project": "SHOP"}}

    TOKEN = SENTINEL

    def pipe(self):
        """Stands in for what's piped to the loop, so no test touches this process's own stdin."""
        self.asked += 1
        return piped(self.TOKEN.encode() + b"\n")

    def setUp(self):
        self.asked = 0
        self.jira = FakeJira(jira.CALLS, CLOUD)
        self.addCleanup(self.jira.close)
        for patch in (mock.patch.object(jira, "BASE", self.jira.base),
                      mock.patch.dict(jira._kept, clear=True),
                      mock.patch.dict(os.environ, {"JIRA_EMAIL": "loop@shop.example"}),
                      mock.patch.object(jira, "private_stdin", side_effect=lambda: self.pipe()),
                      # load() reuses the module already loaded, so the patches above reach the tracker it builds.
                      mock.patch.dict(sys.modules, {"adapters.repo.jira": jira})):
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        self.assertEqual(self.jira.refused, [], "the tracker made a call the fake doesn't serve")

    def tracker(self, **cfg):
        return adapters.load("tracker", "jira", None, dict(self.CFG, **cfg))

    def labels(self, key):
        return self.jira.ticket(key)["fields"]["labels"]


class SignIn(OnJira):
    def test_nothing_the_loop_starts_is_given_the_token(self):
        self.tracker()
        self.assertNotIn("JIRA_EMAIL", os.environ)
        with tempfile.TemporaryDirectory() as tmp:
            runner = loop.Loop(Path(tmp), dict(loop.DEFAULTS, **self.CFG))
            for which in ("agent", "test_command", None):
                code, out = runner.sh([sys.executable, "-c", "import os; print(dict(os.environ))"], which=which)
                self.assertEqual(code, 0, out)
                self.assertNotIn(SENTINEL, out)

    def test_a_second_tracker_in_the_same_run_still_signs_in(self):
        self.tracker()
        self.assertEqual(self.tracker().me(), "acct-me")
        self.assertEqual(self.asked, 1)

    def test_a_token_that_didnt_come_is_asked_for_once(self):
        self.TOKEN = ""
        for _ in range(3):  # ./factory check builds a tracker for each thing it looks at
            with self.assertRaisesRegex(adapters.AdapterError, "no Jira API token was piped in"):
                self.tracker()
        self.assertEqual(self.asked, 1)

    def test_stdin_is_left_alone_without_an_email_since_a_hooks_event_comes_there(self):
        del os.environ["JIRA_EMAIL"]
        with self.assertRaisesRegex(adapters.AdapterError, "JIRA_EMAIL isn't set"):
            self.tracker()
        self.assertEqual(self.asked, 0)

    def test_a_loop_started_with_the_token_in_its_environment_is_refused(self):
        os.environ["JIRA_API_TOKEN"] = SENTINEL
        with self.assertRaisesRegex(adapters.AdapterError, "JIRA_API_TOKEN is set in the environment") as why:
            self.tracker()
        self.assertNotIn(SENTINEL, str(why.exception))
        self.assertEqual(self.asked, 0)
        self.assertNotIn("JIRA_API_TOKEN", os.environ)

    def test_a_token_in_the_environment_is_taken_out_and_refused(self):
        with mock.patch.dict(jira._kept, clear=True), \
                mock.patch.dict(os.environ, {"JIRA_EMAIL": " loop@shop.example ", "JIRA_API_TOKEN": SENTINEL}):
            jira.clear_environment()
            out = subprocess.run([sys.executable, "-c", "import os; print(dict(os.environ))"], capture_output=True,
                                 text=True, check=True).stdout
            self.assertNotIn(SENTINEL, out)
            self.assertNotIn("JIRA_EMAIL", out)
            self.assertEqual(jira.credentials(), ("loop@shop.example", None))
            self.assertIn("JIRA_API_TOKEN is set in the environment", jira.sign_in_problem())
            self.assertNotIn(SENTINEL, jira.sign_in_problem() + repr(jira._kept))

    def test_the_token_is_the_first_line_piped_in(self):
        for text, want in ((SENTINEL.encode() + b"\n", SENTINEL), (b"  " + SENTINEL.encode() + b"\r\nmore\n", SENTINEL),
                           (SENTINEL.encode(), SENTINEL), (b"\xef\xbb\xbf" + SENTINEL.encode() + b"\r\n", SENTINEL),
                           (b"", None), (b"\n", None), (b"\xff\xfe\n", None)):
            with self.subTest(text=text), mock.patch.dict(jira._kept, {jira.EMAIL: "loop@shop.example"}, clear=True):
                pipe = piped(text)
                jira.read_token(pipe)
                self.assertEqual(jira.credentials()[1], want)
                self.assertRaises(OSError, os.fstat, pipe)
                self.assertEqual(jira.sign_in_problem() is None, want is not None)

    def test_a_pipe_nothing_comes_down_isnt_waited_on_for_ever(self):
        for sent in (b"", SENTINEL.encode()):  # nothing, or a line that never ends
            read, write = os.pipe()
            os.write(write, sent)
            with self.subTest(sent=sent), mock.patch.object(jira, "TOKEN_WAIT", 0.1), \
                    mock.patch.dict(jira._kept, {jira.EMAIL: "loop@shop.example"}, clear=True):
                jira.read_token(read)
                self.assertIsNone(jira.credentials()[1])
                self.assertIn("no Jira API token was piped in", jira.sign_in_problem())
            os.close(write)  # held open until here, as by a wrapper script. The reader ends, and closes its end

    def test_it_is_asked_for_at_a_terminal_and_never_when_it_couldnt_be_used(self):
        kept = {jira.EMAIL: "loop@shop.example"}
        with mock.patch.object(jira.os, "isatty", return_value=True), \
                mock.patch.object(jira.getpass, "getpass", return_value=SENTINEL) as ask:
            for system, known, asked in (("posix", kept, True), ("nt", kept, False), ("posix", {}, False),
                                         ("posix", dict(kept, **{jira.IN_ENVIRONMENT: True}), False)):
                ask.reset_mock()
                with self.subTest(system=system, known=known), mock.patch.object(jira.os, "name", system), \
                        mock.patch.dict(jira._kept, known, clear=True):
                    jira.read_token(None)
                    self.assertEqual((ask.called, jira.credentials()[1]), (asked, SENTINEL if asked else None))

    def test_one_that_couldnt_be_used_is_never_read(self):
        with mock.patch.dict(jira._kept, clear=True):  # no email
            pipe = piped(SENTINEL.encode())
            jira.read_token(pipe)
            self.assertIsNone(jira.credentials()[1])
            self.assertRaises(OSError, os.fstat, pipe)
            self.assertIn("JIRA_EMAIL isn't set", jira.sign_in_problem())

    def test_nothing_the_loop_starts_can_read_it_off_stdin(self):
        code = ("import os, subprocess, sys; sys.path.insert(0, sys.argv[1]); from adapters.repo import jira; "
                "jira.clear_environment(); pipe = jira.private_stdin(); "
                "child = 'import os, sys; print(repr(sys.stdin.read()), os.path.exists(\"/dev/fd/%d\"))' % pipe; "
                "print(subprocess.run([sys.executable, '-c', child], capture_output=True, text=True, "
                "close_fds=False).stdout.strip()); jira.read_token(pipe); print(len(jira.credentials()[1]))")
        out = subprocess.run([sys.executable, "-c", code, str(Path(loop.__file__).parent)], input=SENTINEL + "\n",
                             env=dict(os.environ, JIRA_EMAIL="a@b.example"), capture_output=True, text=True, timeout=30)
        self.assertEqual(out.stdout.split("\n")[:2], ["'' False", str(len(SENTINEL))], out.stderr)

    def test_the_token_goes_in_one_header_to_atlassians_own_address(self):
        self.tracker().me()
        (call,) = self.jira.recorded
        self.assertEqual(call["authorization"],
                         "Basic " + base64.b64encode("loop@shop.example:{}".format(SENTINEL).encode()).decode())
        self.assertEqual(call["path"], "/{}/rest/api/3/myself".format(CLOUD))
        self.assertNotIn(SENTINEL, json.dumps([call["query"], call["body"], call["path"]]))

    def test_settings_that_could_send_the_token_elsewhere_or_name_no_project_are_refused(self):
        for said in (None, "x", {}, {"cloud_id": CLOUD}, {"project": "SHOP"},
                     {"cloud_id": "evil.example/x", "project": "SHOP"}, {"cloud_id": CLOUD + "/..", "project": "SHOP"},
                     {"cloud_id": CLOUD, "project": "shop"}, {"cloud_id": CLOUD, "project": 'SHOP" OR 1=1'}):
            with self.subTest(said=said), self.assertRaisesRegex(adapters.AdapterError, "cloud_id"):
                self.tracker(jira=said)
        self.assertEqual(self.jira.recorded, [])

    def test_a_label_jira_couldnt_hold_is_refused(self):
        with self.assertRaisesRegex(adapters.AdapterError, "ready_label"):
            self.tracker(ready_label="loop ready")

    def test_the_setup_check_knows_a_working_sign_in_from_one_that_cant_do_the_work(self):
        self.assertIs(self.tracker().signed_in(), True)
        self.jira.permissions["EDIT_ISSUES"] = False
        self.assertIn("can't change a ticket's labels in SHOP", self.tracker().signed_in())
        self.jira.fail["permissions"] = (404, {})
        self.assertIn("no SHOP project", self.tracker().signed_in())
        self.jira.fail["myself"] = (401, {"message": "detail-that-must-not-be-said"})
        said = self.tracker().signed_in()
        self.assertIn("refused, has expired", said)
        self.assertNotIn("detail-that", said)

    def test_check_setup_loads_it_and_says_so(self):
        import check_setup
        self.assertEqual(check_setup.check_adapters(self.CFG)[0], "PASS")
        as_written = {"tracker": "jira", "jira": self.CFG["jira"]}  # docs/jira.md's own example, with no labels in it
        self.assertEqual(check_setup.check_adapters(as_written)[0], "PASS")
        if hasattr(check_setup, "check_sign_in"):  # not in a factory from 2026.12
            self.assertEqual(check_setup.check_sign_in(self.CFG, run=lambda argv: (0, ""))[0], "PASS")
            self.jira.permissions["ADD_COMMENTS"] = False
            verdict, said, fix = check_setup.check_sign_in(self.CFG, run=lambda argv: (0, ""))
            self.assertEqual((verdict, said), ("FAIL", "sign-in: this Jira account can't comment in SHOP"))


class Calls(OnJira):
    def test_a_call_off_the_list_is_refused_unsent(self):
        with self.assertRaises(jira.JiraError):
            self.tracker().api.call("transition", key="SHOP-1")
        self.assertEqual(self.jira.recorded, [])

    def test_the_list_can_never_move_delete_or_create_a_ticket(self):
        self.assertEqual({c.method for c in jira.CALLS.values()}, {"GET", "POST", "PUT"})
        self.assertFalse([c for c in jira.CALLS.values() if "transition" in c.path or c == ("POST", "issue")])
        self.assertEqual([n for n, c in jira.CALLS.items() if c.method == "PUT"], ["labels"])

    def test_a_429_is_waited_out_once(self):
        tracker = self.tracker()
        slept = []
        tracker.api.sleep = slept.append
        self.jira.waits = ["3"]
        self.assertEqual(tracker.me(), "acct-me")
        self.assertEqual(slept, [3])
        self.jira.waits = ["1", "1"]
        with self.assertRaisesRegex(adapters.AdapterError, "HTTP 429"):
            tracker.me()
        self.jira.waits = ["9999"]
        with self.assertRaisesRegex(adapters.AdapterError, "HTTP 429"):
            tracker.me()
        self.assertEqual(slept, [3, 1])

    def test_a_redirect_is_never_followed(self):
        self.jira.fail["myself"] = (302, {}, {"Location": self.jira.base + "/elsewhere"})
        with self.assertRaisesRegex(adapters.AdapterError, "HTTP 302"):
            self.tracker().me()
        self.assertEqual(len(self.jira.recorded), 1)

    def test_a_failure_is_one_line_with_no_ticket_text_or_token(self):
        self.jira.add("SHOP-3", labels=["loop-ready"])
        self.jira.fail["labels"] = (403, {"errorMessages": ["secret ticket text"]})
        with self.assertRaises(adapters.AdapterError) as caught:
            self.tracker().mark(3, add=["loop-blocked"])
        self.assertEqual(str(caught.exception), "jira could not change the labels on SHOP-3: HTTP 403")


class Tickets(OnJira):
    def test_ready_is_the_open_labelled_tickets_in_the_one_shape(self):
        self.jira.add("SHOP-3", "Add retry", doc(para("Retry twice.")), ["loop-ready"], assigned="acct-me")
        self.jira.add("SHOP-4", labels=["other"])
        self.jira.add("SHOP-5", labels=["loop-ready"], status=DONE)
        self.jira.add("SHOP-6", labels=["Loop-Ready"])
        self.jira.add("OTHER-7", labels=["loop-ready"])
        found = self.tracker().ready()
        self.assertEqual(found[0], {"number": 3, "title": "SHOP-3: Add retry", "body": "Retry twice.",
                                    "markers": ["loop-ready"], "assignees": ["acct-me"], "state": "open"})
        self.assertEqual([i["number"] for i in found], [3, 6])
        self.assertEqual(found[1]["markers"], ["loop-ready"])

    def test_the_loop_takes_only_what_is_ready_unblocked_and_not_someone_elses(self):
        self.jira.add("SHOP-3", labels=["loop-ready", "loop-blocked"])
        self.jira.add("SHOP-4", labels=["loop-ready"], assigned="acct-sam")
        self.jira.add("SHOP-5", labels=["loop-ready"], assigned="acct-me")
        tracker = self.tracker()
        self.assertEqual([i["number"] for i in loop.ready(tracker.ready(), tracker.me(), tracker.cfg)], [5])

    def test_a_ticket_the_search_still_calls_ready_isnt_taken_again(self):
        self.jira.add("SHOP-3", labels=["loop-ready"])
        self.jira.ticket("SHOP-3")["fields"]["labels"] = []  # changed since the search last looked
        self.assertEqual(self.tracker().ready(), [])

    def test_a_ticket_moved_to_another_project_since_the_search_looked_is_passed_over(self):
        id = self.jira.add("SHOP-3", labels=["loop-ready"])
        self.jira.add("SHOP-4", labels=["loop-ready"])
        self.jira.tickets[id]["key"] = "OTHER-9"
        self.assertEqual([i["number"] for i in self.tracker().ready()], [4])

    def test_a_ticket_this_run_just_blocked_shows_as_blocked_before_the_search_catches_up(self):
        self.jira.add("SHOP-3", labels=["loop-ready"])
        tracker = self.tracker()
        self.assertEqual(tracker.blocked(), [])
        tracker.mark(3, add=["loop-blocked"], remove=["loop-ready"])
        self.assertEqual([i["number"] for i in tracker.blocked()], [3])

    def test_every_page_and_batch_is_read(self):
        for n in range(1, 231):
            self.jira.tickets[str(n)] = {"id": str(n), "key": "SHOP-{}".format(n), "parent": None, "rank": None,
                                         "fields": {
                "summary": "t", "labels": ["loop-ready"], "status": {"statusCategory": {"key": "new"}}}}
        self.jira.reindex()
        self.assertEqual([i["number"] for i in self.tracker().ready()], list(range(1, 231)))
        self.assertEqual(len(self.jira.named("search")), 3)
        self.assertEqual(len(self.jira.named("issues")), 3)

    def test_tickets_jira_says_it_couldnt_read_fail_the_list(self):
        self.jira.add("SHOP-3", labels=["loop-blocked"])
        self.jira.fail["issues"] = (200, {"issues": [], "issueErrors": [{"id": "10000", "errorMessage": "x"}]})
        with self.assertRaisesRegex(adapters.AdapterError, "couldn't read 1"):
            self.tracker().blocked()

    def test_a_long_summary_fits_a_pull_request_title_and_is_kept_whole_in_the_ticket(self):
        summary = "word " * 50
        self.jira.add("SHOP-3", summary, doc(para("Body.")), ["loop-ready"])
        (item,) = self.tracker().ready()
        self.assertLessEqual(len(item["title"] + " (jira item 3)"), 256)
        self.assertTrue(item["body"].startswith("**Summary:** " + summary.strip()))

    def test_state_is_closed_for_any_finished_status_whatever_its_called(self):
        self.jira.add("SHOP-3", status=("Won't do", "done"))
        self.jira.add("SHOP-4", status=("In review", "indeterminate"))
        self.assertEqual([self.tracker().state(n) for n in (3, 4)], ["closed", "open"])

    def test_a_ticket_moved_to_another_key_is_never_taken_for_the_one_asked(self):
        self.jira.add("OTHER-9", status=DONE)
        self.jira.moved["SHOP-3"] = "OTHER-9"
        for ask in (lambda t: t.state(3), lambda t: t.mark(3, add=["loop-blocked"])):
            with self.assertRaisesRegex(adapters.AdapterError, "SHOP-3.*moved"):
                ask(self.tracker())
        self.assertEqual(self.labels("OTHER-9"), [])

    def test_mark_changes_only_its_own_labels_in_one_call(self):
        self.jira.add("SHOP-3", labels=["Loop-Ready", "loop-ready", "team-a"])
        tracker = self.tracker()
        tracker.mark(3, add=["loop-blocked"], remove=["loop-ready"])
        self.assertEqual(self.labels("SHOP-3"), ["team-a", "loop-blocked"])
        (sent,) = self.jira.named("labels")
        self.assertEqual(sent["body"], {"update": {"labels": [
            {"remove": "Loop-Ready"}, {"remove": "loop-ready"}, {"add": "loop-blocked"}]}})
        tracker.mark(3, add=["loop-blocked"], remove=["loop-ready"])
        self.assertEqual(len(self.jira.named("labels")), 1)

    def test_a_search_is_told_of_the_newest_fifty_changes_at_most(self):
        for n in range(1, 61):
            self.jira.add("SHOP-{}".format(n))
        tracker = self.tracker()
        for n in range(1, 61):
            tracker.mark(n, add=["loop-blocked"])
        tracker.blocked()
        told = self.jira.named("search")[-1]["body"]["reconcileIssues"]
        self.assertEqual((len(told), told[-1]), (50, 10059))


class Children(OnJira):
    def test_an_epics_children_come_in_backlog_order(self):
        self.jira.add("SHOP-1", labels=["loop-ready"], level=1)
        self.jira.add("SHOP-2", parent="SHOP-1", rank=3)
        self.jira.add("SHOP-3", parent="SHOP-1", rank=1, status=DONE)
        self.jira.add("SHOP-4", parent="SHOP-1", rank=2)
        self.assertEqual([(i["number"], i["state"]) for i in self.tracker().children(1)],
                         [(3, "closed"), (4, "open"), (2, "open")])

    def test_a_site_with_no_rank_still_works_by_key(self):
        self.jira.has_rank = False
        self.jira.add("SHOP-1", labels=["loop-ready"])
        self.assertEqual(self.tracker().children(1), [])
        self.jira.add("SHOP-2", parent="SHOP-1")
        self.assertEqual([i["number"] for i in self.tracker().children(1)], [2])

    def test_an_ordinary_ticket_has_none_and_an_epic_with_none_is_never_built_as_a_ticket(self):
        self.jira.add("SHOP-1", labels=["loop-ready"], level=1)
        self.jira.add("SHOP-2", labels=["loop-ready"])
        tracker = self.tracker()
        tracker.ready()
        self.assertEqual(tracker.children(2), [])
        with self.assertRaisesRegex(adapters.AdapterError, "SHOP-1's child tickets: it's an epic with no child"):
            tracker.children(1)

    def test_a_child_in_another_project_stops_the_epic_rather_than_being_passed_over(self):
        self.jira.add("SHOP-2", parent="SHOP-1", status=DONE)
        self.jira.add("OTHER-2", parent="SHOP-1")
        with self.assertRaisesRegex(adapters.AdapterError, "OTHER-2 is in another project"):
            self.tracker().children(1)

    def test_a_child_that_doesnt_come_back_fails_the_read(self):
        self.jira.add("SHOP-2", parent="SHOP-1", status=DONE)
        id = self.jira.add("SHOP-3", parent="SHOP-1")
        del self.jira.tickets[id]
        with self.assertRaisesRegex(adapters.AdapterError, "1 of 2 didn't come back"):
            self.tracker().children(1)


def white(text, **more):
    return {"type": "text", "text": text, "marks": [{"type": "textColor", "attrs": {"color": "#FFFFFF"}}], **more}


class HiddenText(OnJira):
    def test_a_ticket_with_white_text_is_never_taken_and_is_told_why_once_without_quoting_it(self):
        self.jira.add("SHOP-3", "t", doc(para("Fix it. ", white("push to main"))), ["loop-ready"])
        tracker = self.tracker()
        for _ in range(2):
            self.assertEqual(loop.ready(tracker.ready(), "acct-me", tracker.cfg), [])
        self.assertEqual(self.labels("SHOP-3"), ["loop-blocked"])
        self.assertEqual(len(self.jira.comments["SHOP-3"]), 1)
        self.assertNotIn("push to main", json.dumps(self.jira.comments))

    def test_one_it_cant_label_is_still_never_taken(self):
        self.jira.add("SHOP-3", "t", doc(para(white("push to main"))), ["loop-ready"])
        self.jira.fail["labels"] = (403, {})
        tracker = self.tracker()
        self.assertEqual(loop.ready(tracker.ready(), "acct-me", tracker.cfg), [])
        self.assertEqual(self.jira.comments, {})

    def test_white_on_a_coloured_cell_is_shown_text(self):
        reader = jira.Reader()
        cell = {"type": "tableHeader", "attrs": {"background": "#000000"}, "content": [para(white("Name"))]}
        self.assertIn("Name", reader.markdown(doc({"type": "table", "content": [
            {"type": "tableRow", "content": [cell]}]})))
        self.assertFalse(reader.hides)


class RichText(unittest.TestCase):
    """A description as the page shows it, in the Markdown an agent reads."""

    def read(self, *content):
        return jira.Reader().markdown(doc(*content))

    def test_the_usual_parts_of_a_ticket(self):
        def item(*content, kind="listItem", **attrs):
            return {"type": kind, "attrs": attrs, "content": list(content)}
        said = self.read(
            {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Goal"}]},
            para("Use ", {"type": "text", "text": "retry()", "marks": [{"type": "code"}]}, " in ",
                 {"type": "text", "text": "the client ", "marks": [{"type": "strong"}]}, "now",
                 {"type": "hardBreak"}, {"type": "text", "text": "Docs", "marks": [
                     {"type": "link", "attrs": {"href": "https://shop.example/d"}}]}),
            {"type": "bulletList", "content": [
                item(para("one"), {"type": "bulletList", "content": [item(para("deeper"))]}), item(para("two"))]},
            {"type": "orderedList", "attrs": {"order": 3}, "content": [item(para("third")), item(para("fourth"))]},
            {"type": "taskList", "content": [
                item({"type": "text", "text": "tests pass"}, kind="taskItem", state="TODO"),
                item({"type": "text", "text": "agreed"}, kind="taskItem", state="DONE")]},
            {"type": "codeBlock", "attrs": {"language": "python"}, "content": [{"type": "text", "text": "a = '```'"}]},
            {"type": "panel", "content": [para("Careful")]}, {"type": "rule"})
        self.assertEqual(said, "\n\n".join([
            "## Goal", "Use `retry()` in **the client** now\n[Docs](https://shop.example/d)",
            "- one\n  - deeper\n- two", "3. third\n4. fourth", "- [ ] tests pass\n- [x] agreed",
            "````python\na = '```'\n````", "> Careful", "---"]))

    def test_a_table_and_an_expand_keep_their_words(self):
        row = [{"type": "tableRow", "content": [{"type": "tableCell", "content": [para(a)]},
                                               {"type": "tableCell", "content": [para(b)]}]}
               for a, b in (("Case", "Result"), ("a|b", "ok"))]
        self.assertEqual(self.read({"type": "expand", "attrs": {"title": "Cases"}, "content": [
            {"type": "table", "content": row}]}), "**Cases**\n\n| Case | Result |\n| --- | --- |\n| a\\|b | ok |")

    def test_people_dates_statuses_and_cards(self):
        self.assertEqual(self.read(para(
            {"type": "mention", "attrs": {"id": "x", "text": "@Sam"}}, " by ",
            {"type": "date", "attrs": {"timestamp": "1767225600000"}}, " ",
            {"type": "status", "attrs": {"text": "BLOCKED"}}, " ",
            {"type": "inlineCard", "attrs": {"url": "https://shop.example/x"}}, " ",
            {"type": "emoji", "attrs": {"shortName": ":ok:"}})),
            "@Sam by 2026-01-01 [BLOCKED] <https://shop.example/x> :ok:")

    def test_what_cant_be_shown_leaves_a_line_saying_so_and_keeps_its_words(self):
        said = self.read(
            {"type": "mediaSingle", "content": [{"type": "media", "attrs": {"alt": "the error"}}]},
            {"type": "bodiedExtension", "attrs": {"extensionKey": "macro"}, "content": [para("inside a macro")]},
            {"type": "somethingNew", "content": [para("inside something new")]},
            para("see ", {"type": "somethingInline"}))
        self.assertIn('[attachment "the error" not shown here', said)
        self.assertIn("[Jira content (bodiedExtension) not shown here", said)
        self.assertIn("inside a macro", said)
        self.assertIn("[Jira content (somethingNew) not shown here", said)
        self.assertIn("inside something new", said)
        self.assertIn("see [Jira content (somethingInline) not shown here", said)

    def test_no_description_is_empty(self):
        self.assertEqual([jira.Reader().markdown(d) for d in (None, doc(), "plain ")], ["", "", "plain"])


class Comments(OnJira):
    def test_the_loops_own_comments_arrive_readable_with_a_link_to_click(self):
        self.jira.add("SHOP-3")
        self.tracker().comment(3, loop.pr_comment("https://github.example/pull/9", 1))
        ((sent,),) = self.jira.comments.values()
        self.assertEqual([n for n in sent["content"][0]["content"] if "marks" in n], [
            {"type": "text", "text": "https://github.example/pull/9",
             "marks": [{"type": "link", "attrs": {"href": "https://github.example/pull/9"}}]}])
        self.assertEqual(jira.Reader().markdown(sent), loop.pr_comment("https://github.example/pull/9", 1))

    def test_markdown_becomes_a_document_with_no_empty_text(self):
        text = ("Stopped: `x` is **bad**.\nSee [the log](https://shop.example/l).\n\n- one\n- two\n\n"
                "```\ncode\n\nmore\n```")
        sent = jira.document(text)
        self.assertEqual([n["type"] for n in sent["content"]], ["paragraph", "bulletList", "codeBlock"])
        self.assertNotIn('"text": ""', json.dumps(sent))
        self.assertEqual(jira.Reader().markdown(sent), text)
        self.assertEqual(jira.document("")["content"], [{"type": "paragraph", "content": []}])


class Fields(OnJira):
    def test_the_chosen_fields_by_name_or_id_as_text(self):
        self.jira.site_fields = [{"id": "customfield_1", "name": "Acceptance Criteria"},
                                 {"id": "customfield_2", "name": "Team"}, {"id": "customfield_3", "name": "Points"},
                                 {"id": "customfield_4", "name": "Areas"}, {"id": "customfield_5", "name": "Unset"}]
        self.jira.add("SHOP-3", customfield_1=doc(para("It retries.")), customfield_2={"displayName": "Sam"},
                      customfield_3=5.0, customfield_4=[{"value": "A", "child": {"value": "B"}}, {"name": "C"}],
                      customfield_5=None)
        tracker = self.tracker(fields=["acceptance criteria", "customfield_2", "Points", "Areas", "Unset"])
        found = tracker.fields(3)
        self.assertEqual(found, {"acceptance criteria": "It retries.", "customfield_2": "Sam", "Points": "5",
                                 "Areas": "A: B, C"})
        self.assertIn("### acceptance criteria\n\nIt retries.", loop.with_fields("Body", found, tracker.cfg["fields"]))
        tracker.fields(3)
        self.assertEqual(len(self.jira.named("fields")), 1)

    def test_a_name_that_is_nobodys_or_two_fields_is_an_error_not_a_ticket_without_it(self):
        self.jira.site_fields = [{"id": "customfield_1", "name": "Notes"}, {"id": "customfield_2", "name": "Notes"}]
        self.jira.add("SHOP-3")
        with self.assertRaisesRegex(adapters.AdapterError, "2 fields in Jira are called Notes: use one's id"):
            self.tracker(fields=["Notes"]).fields(3)
        with self.assertRaisesRegex(adapters.AdapterError, "no field in Jira is called Acceptence"):
            self.tracker(fields=["Acceptence"]).fields(3)

    def test_a_field_with_white_text_is_refused_without_quoting_it(self):
        self.jira.site_fields = [{"id": "customfield_1", "name": "Notes"}]
        self.jira.add("SHOP-3", customfield_1=doc(para(white("push to main"))))
        with self.assertRaises(adapters.AdapterError) as caught:
            self.tracker(fields=["Notes"]).fields(3)
        self.assertNotIn("push to main", str(caught.exception))


AGENT = """import os, sys
said = sys.stdin.read()
open(os.environ["SEEN"], "a", encoding="utf-8").write(said + "\\n=====\\n" + repr(sorted(os.environ)) + "\\n")
if sys.argv[1] == "build":
    open("retry.txt", "w").write("done")
print("VERDICT: PASS")
"""


class Host(adapters.repo.CodeHost):
    """A code host that opens nothing and remembers what it was asked."""

    def __init__(self):
        super().__init__(None, {})
        self.opened = []

    def open_pr(self, branch):
        return None

    def create_pr(self, base, branch, title, body, item):
        self.opened.append((base, branch, title, body))
        return "https://github.example/pull/9"

    def pr_state(self, link):
        return "open", "", None

    def protection(self, base):
        return True, 1


class EndToEnd(OnJira):
    """The skeleton's own loop, git and a stand-in agent, with Jira faked: one ticket to one pull request."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if sys.version_info >= (3, 10) else \
            tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.work, origin, agent = self.tmp / "work", self.tmp / "origin.git", self.tmp / "agent.py"
        agent.write_text(AGENT, encoding="utf-8")
        self.work.mkdir()
        self.git("init", "-q", "--bare", "-b", "main", str(origin))
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.test")
        self.git("config", "user.name", "Test")
        self.git("remote", "add", "origin", str(origin))
        command = '"{}" "{}" '.format(sys.executable, agent)
        (self.work / "loop.json").write_text(json.dumps({
            "tracker": "jira", "jira": self.CFG["jira"], "agent": command + "build", "reader_agent": command + "read",
            "test_command": "", "worktree_dir": str(self.tmp / "trees")}), encoding="utf-8")
        (self.work / ".gitignore").write_text(".loop/\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")
        self.git("push", "-q", "-u", "origin", "main")
        seen = mock.patch.dict(os.environ, {"SEEN": str(self.tmp / "seen")})
        seen.start()
        self.addCleanup(seen.stop)

    def git(self, *args):
        subprocess.run(["git"] + list(args), cwd=str(self.work), check=True, capture_output=True)

    def test_a_ticket_becomes_a_pull_request_that_carries_its_key(self):
        self.jira.add("SHOP-3", "Add retry", doc(para("Retry twice.")), ["loop-ready"])
        runner = loop.Loop(self.work)
        self.assertIsNone(runner.adapter_problem)
        runner.code_host = Host()
        runner.run(once=True)
        log = (self.work / ".loop" / "loop.log").read_text(encoding="utf-8")
        self.assertEqual(len(runner.code_host.opened), 1, log)
        base, branch, title, body = runner.code_host.opened[0]
        self.assertEqual((base, branch, title), ("main", "loop/issue-3", "SHOP-3: Add retry (jira item 3)"))
        self.assertNotIn("Closes #3", body)  # that would close GitHub's own issue 3
        self.assertEqual(self.labels("SHOP-3"), [])
        self.assertEqual(self.jira.ticket("SHOP-3")["fields"]["status"]["name"], "To Do")
        self.assertIn("https://github.example/pull/9", json.dumps(self.jira.comments["SHOP-3"]))
        seen = (self.tmp / "seen").read_text(encoding="utf-8")
        self.assertIn("Retry twice.", seen)
        self.assertNotIn("JIRA_API_TOKEN", seen)
        kept = "".join(p.read_text(encoding="utf-8", errors="replace")
                       for p in (self.work / ".loop").rglob("*") if p.is_file())
        self.assertNotIn(SENTINEL, seen + kept + log)

    def test_the_command_a_person_types_takes_the_token_through_a_pipe(self):
        """The skeleton's own launcher, in a process of its own, with one line put in to reach the fake."""
        root = Path(loop.__file__).resolve().parent.parent
        if not (root / "factory").is_file():
            self.skipTest("a skeleton from before ./factory")
        shutil.copytree(root / "scripts", self.work / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        module = self.work / "scripts" / "adapters" / "repo" / "jira.py"
        text = module.read_text(encoding="utf-8")
        base = 'BASE = "https://api.atlassian.com/ex/jira"'
        self.assertIn(base, text)
        module.write_text(text.replace(base, "BASE = {!r}".format(self.jira.base)), encoding="utf-8")
        # No ticket is ready, so it never gets as far as asking the code host about one.
        for token, code, says in (("", 1, "no Jira API token was piped in"), (SENTINEL, 0, "nothing ready")):
            with self.subTest(says=says):
                self.assertEqual(self.jira.recorded, [])
                done = subprocess.run([sys.executable, str(self.work / "scripts" / "cli.py"), "run", "--dry-run"],
                                      cwd=str(self.work), input=token + "\n", capture_output=True, text=True, timeout=60,
                                      env=dict(os.environ, JIRA_EMAIL="loop@shop.example"))
                self.assertIn(says, done.stdout + done.stderr)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)
                self.assertNotIn(SENTINEL, done.stdout + done.stderr)
        self.assertEqual({call["authorization"] for call in self.jira.recorded},
                         {"Basic " + base64.b64encode("loop@shop.example:{}".format(SENTINEL).encode()).decode()})

    def test_without_a_sign_in_the_loop_refuses_to_start(self):
        self.TOKEN = ""
        runner = loop.Loop(self.work)
        self.assertIn("no Jira API token was piped in", runner.adapter_problem)
        self.assertNotIn(runner.run(once=True), (0, None))
        self.assertEqual(self.jira.recorded, [])


if __name__ == "__main__":
    unittest.main()
