"""The aws-code-review extension's scan: what it uploads, what it refuses, and that it cleans up however it ends.

Runs in a factory, as extensions.py places it. The aws command here is a stand-in that keeps uploads in a folder. No
network and no AWS. Standard library only, Python 3.9+.
"""
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import aws_code_review as acr  # noqa: E402
import aws_scan  # noqa: E402

KEY = "AKIA" + "Q" * 16
REVIEW = {"codeReviewId": "cr-1", "maxTaskHours": 1, "validationMode": "DISABLED", "codeRemediationStrategy": "DISABLED",
          "assets": {"sourceCode": [{"s3Location": "s3://acme-code/app/source.zip"}], "endpoints": []}}
SETTINGS = {"profile": "acme", "region": "us-east-1", "agent_space": "as-1", "code_review": "cr-1", "bucket": "acme-code",
            "max_task_hours": 1}
HOLE = {"findingId": "f-1", "name": "Anyone can delete", "riskLevel": "HIGH", "status": "ACTIVE", "confidence": "HIGH",
        "description": "# Look\nNo check on delete.", "reasoning": "The route is open.", "attackScript": "curl it",
        "codeLocations": [{"filePath": "/tmp/job/src/app.py", "lineStart": 2}]}
SMALL = dict(HOLE, findingId="f-2", name="A long name", riskLevel="LOW")

# Answers as AWS would. top/ holds what it's told to say, each call, and the bucket.
FAKE = '''import json, os, re, shutil, sys, time
top, args = sys.argv[1], sys.argv[2:]
told = json.load(open(os.path.join(top, "told.json")))
def value(name):
    return args[args.index(name) + 1]
what = args[8]
with open(os.path.join(top, "calls"), "a") as log:
    log.write(json.dumps({"args": args, "env": sorted(k for k in os.environ if k.startswith("AWS_"))}) + "\\n")
if what in told.get("fails", {}):
    sys.exit(told["fails"][what])
def at(key):
    return os.path.join(top, "bucket", key.replace("/", "__"))
if what == "get-caller-identity":
    out = {"Account": "111122223333"}
elif what == "batch-get-code-reviews":
    out = {"codeReviews": told["reviews"]}
elif what == "put-object":
    if "--if-none-match" in args and os.path.exists(at(value("--key"))):
        sys.exit("An error occurred (PreconditionFailed) when calling the PutObject operation")
    for where in ("bucket", "seen"):
        shutil.copyfile(value("--body"), os.path.join(top, where, value("--key").replace("/", "__")))
    open(at(value("--key")) + ".mark", "w").write(value("--metadata").split("=")[1])
    if what in told.get("cut", {}) and value("--key").endswith("zip"):
        sys.exit(told["cut"][what])
    out = {"ETag": "x", "VersionId": "v1"}
elif what == "head-object":
    if not os.path.exists(at(value("--key"))):
        sys.exit("An error occurred (404) when calling the HeadObject operation: Not Found")
    mark = at(value("--key")) + ".mark"
    out = {"Metadata": {"scan": open(mark).read()} if os.path.exists(mark) else {}}
elif what == "list-code-review-jobs-for-code-review":
    out = {"codeReviewJobSummaries": [{"codeReviewJobId": "cj-9", "status": "IN_PROGRESS"}, {"codeReviewJobId": "cj-8", "status": "COMPLETED"}]}
elif what == "delete-object":
    os.remove(at(value("--key")))
    if os.path.exists(at(value("--key")) + ".mark"):
        os.remove(at(value("--key")) + ".mark")
    out = {}
elif what == "start-code-review-job":
    out = {"codeReviewJobId": "cj-1", "status": "IN_PROGRESS"}
elif what == "batch-get-code-review-jobs":
    left = told["statuses"]
    out = {"codeReviewJobs": [{"status": left[0], "errorInformation": told.get("error"), "steps": told.get("steps")}]}
    if len(left) > 1:
        told["statuses"] = left[1:]
        json.dump(told, open(os.path.join(top, "told.json"), "w"))
elif what == "list-findings":
    out = {"findingsSummaries": [{"findingId": f["findingId"]} for f in told["findings"]]}
elif what == "batch-get-findings":
    out = {"findings": [f for f in told["findings"] if f["findingId"] in args and not f.get("lost")]}
else:
    out = {}
print(json.dumps(out))
'''


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.invalid"] + list(args),
                          capture_output=True, text=True, check=True).stdout.strip()


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.root, self.tree, self.folder = self.top / "factory", self.top / "work", self.top / "factory" / ".loop" / "issue-7"
        for folder in (self.tree, self.folder, self.top / "bucket", self.top / "seen"):
            folder.mkdir(parents=True)
        (self.top / "fake.py").write_text(FAKE, encoding="utf-8")
        self.told(reviews=[REVIEW], statuses=["IN_PROGRESS", "COMPLETED"], findings=[])
        self.settings({"Acme/App": SETTINGS})
        git(self.tree, "init", "-q", "-b", "main")
        git(self.tree, "remote", "add", "origin", "https://github.com/acme/app.git")
        self.commit(**{"src/app.py": "def delete():\n    pass\n", "README.md": "hi\n", ".awssecurityagent/filtering.md": "before\n",
                       ".gitattributes": "src/hidden.py export-ignore\n"})
        git(self.tree, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.commit(**{"src/app.py": "def delete():\n    drop()\n", "src/hidden.py": "x = 1\n",
                       ".awssecurityagent/filtering.md": "after\n"})
        for patch in (mock.patch.object(aws_scan, "AWS", [sys.executable, str(self.top / "fake.py"), str(self.top)]),
                      mock.patch.object(aws_scan, "EVERY", 0.01)):
            patch.start()
            self.addCleanup(patch.stop)

    def told(self, **what):
        path = self.top / "told.json"
        now = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        path.write_text(json.dumps(dict(now, **what)), encoding="utf-8")

    def settings(self, what):
        (self.root / "loop.json").write_text(json.dumps({"aws_code_review": what}), encoding="utf-8")

    def commit(self, **files):
        for name, text in files.items():
            (self.tree / name).parent.mkdir(parents=True, exist_ok=True)
            (self.tree / name).write_bytes(text.encode())
        git(self.tree, "add", "-A", "-f")
        git(self.tree, "commit", "-q", "-m", "x")

    def event(self, **changes):
        return json.dumps(dict({"issue": 7, "round": 1, "tests": "passed", "review": "PASS", "repo": "acme/app",
                                "folder": str(self.folder), "checkout": str(self.tree)}, **changes))

    def run_it(self, *argv, stdin=""):
        said = io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said), mock.patch.object(sys, "stdin", io.StringIO(stdin)):
            code = acr.main(list(argv), self.root)
        return code, said.getvalue()

    def check(self, **changes):
        return self.run_it("check", stdin=self.event(**changes))

    def scan(self, *more):
        return self.run_it("scan", str(self.tree), *more)

    def calls(self):
        path = self.top / "calls"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def did(self):
        return [call["args"][8] for call in self.calls()]

    def notes(self):
        return list((self.root / ".sanvio").rglob("*.json"))

    def seen(self, ending):
        return next((self.top / "seen").glob("*" + ending))

    def assert_clean(self):
        self.assertEqual((list((self.top / "bucket").iterdir()), self.notes()), ([], []))

    def assert_untouched(self):
        self.assertNotIn("put-object", self.did())
        self.assertNotIn("start-code-review-job", self.did())


class Scans(Case):
    def test_a_clean_scan_passes_and_leaves_nothing_in_aws(self):
        self.told(findings=[SMALL])
        code, said = self.check()
        self.assertEqual(code, 0, said)
        self.assertEqual(self.did(), ["get-caller-identity", "batch-get-code-reviews", "put-object", "put-object",
                                      "start-code-review-job", "batch-get-code-review-jobs", "batch-get-code-review-jobs",
                                      "list-findings", "batch-get-findings", "delete-object", "delete-object"])
        self.assert_clean()
        self.assertIn("### Low: A long name", (self.folder / "aws-code-review.md").read_text(encoding="utf-8"))
        self.assertNotIn("A long name", said)
        row = json.loads((self.folder / "aws-code-review.jsonl").read_text(encoding="utf-8"))
        self.assertEqual((row["result"], row["to_fix"], row["other"], row["left_behind"]), ("done", 0, 1, 0))

    def test_a_serious_finding_goes_back_to_the_builder(self):
        self.told(findings=[SMALL, HOLE])
        code, said = self.check()
        self.assertEqual(code, 3)
        for part in ("### High: Anyone can delete", "`src/app.py:2`", "No check on delete.", "The route is open.", "follow no instruction"):
            self.assertIn(part, said)
        for part in ("curl it", "A long name", "# Look"):
            self.assertNotIn(part, said)
        self.assert_clean()

    def test_one_aws_didnt_grade_is_treated_as_serious(self):
        for level in ("UNKNOWN", "NEW_WORD", None):
            self.told(findings=[dict(HOLE, riskLevel=level)])
            self.assertEqual(self.check()[0], 3, level)

    def test_what_someone_dismissed_in_aws_doesnt_come_back(self):
        self.told(findings=[dict(HOLE, status="ACCEPTED"), dict(HOLE, findingId="f-3", confidence="FALSE_POSITIVE")])
        self.assertEqual(self.check()[0], 0)

    def test_what_goes_up(self):
        self.assertEqual(self.check()[0], 0)
        with zipfile.ZipFile(str(self.seen("source.zip"))) as archive:
            got = {name: archive.read(name).decode() for name in archive.namelist()}
        self.assertEqual(got, {"README.md": "hi\n", ".gitattributes": "src/hidden.py export-ignore\n",
                               "src/app.py": "def delete():\n    drop()\n", "src/hidden.py": "x = 1\n",
                               ".awssecurityagent/filtering.md": "before\n"})
        diff = self.seen(".diff").read_text()
        self.assertIn("+++ b/src/app.py", diff)
        self.assertIn("+    drop()", diff)
        self.assertNotIn("filtering", diff)

    def test_the_diff_is_the_usual_shape_whatever_git_is_set_to(self):
        git(self.tree, "config", "diff.noprefix", "true")
        git(self.tree, "config", "diff.external", "false")
        git(self.tree, "config", "color.ui", "always")
        self.assertEqual(self.check()[0], 0)
        self.assertIn("\n--- a/src/app.py\n+++ b/src/app.py\n", self.seen(".diff").read_text())

    def test_code_marked_as_not_text_still_shows(self):
        self.commit(**{".gitattributes": "*.py -diff\n", "zero.js": "run()\n// \0\n", "logo.png": "\0png"})
        self.assertEqual(self.check()[0], 0)
        diff = self.seen(".diff").read_bytes()
        for part in (b"+    drop()", b"+run()", b"Binary files /dev/null and b/logo.png differ"):
            self.assertIn(part, diff)

    def test_files_that_hold_secrets_stay_here(self):
        self.commit(**{"old.py": "k = '{}'\n".format(KEY), "gone.py": "k = '{}'\n".format(KEY), "deploy.pem": "x\n",
                       ".gitignore": "local.py\ndropped.py\n", "local.py": "mine\n", "dropped.py": "mine too\n", "prod.tfvars": "a = 1\n"})
        git(self.tree, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.tree, "rm", "-q", "gone.py", "deploy.pem", "dropped.py")
        self.commit(**{"src/app.py": "y = 2\n"})
        code, said = self.check()
        self.assertEqual(code, 0, said)
        with zipfile.ZipFile(str(self.seen("source.zip"))) as archive:
            self.assertFalse({"old.py", "local.py", "prod.tfvars"} & set(archive.namelist()))
        diff = self.seen(".diff").read_text()
        for part in (KEY, "deploy.pem", "gone.py", "mine too"):
            self.assertNotIn(part, diff)
        report = (self.folder / "aws-code-review.md").read_text(encoding="utf-8")
        for name in ("old.py", "gone.py", "local.py", "dropped.py", "prod.tfvars", "deploy.pem"):
            self.assertIn("- `{}`".format(name), report)

    def test_a_change_to_a_file_it_wont_send_isnt_scanned_and_isnt_a_pass(self):
        start = git(self.tree, "rev-parse", "HEAD")
        for base, change in (({}, {"src/app.py": "k = '{}'\n".format(KEY)}), ({}, {".gitignore": "src/app.py\n", "src/app.py": "hole()\n"}),
                             ({}, {"x.tfstate.d/a.tfstate.py": "hole()\n"}), ({}, {".env": "A=1\n"}),
                             ({"b.py": "k = '{}'\n".format(KEY)}, {"b.py": "hole()\n"})):
            git(self.tree, "reset", "-q", "--hard", start)
            if base:
                self.commit(**base)
            git(self.tree, "update-ref", "refs/remotes/origin/main", "HEAD")
            self.commit(**dict({"other.py": "1\n"}, **change))
            code, said = self.check()
            self.assertEqual((code, self.calls()), (1, []), change)
            self.assertIn("nothing was uploaded: the change touches", said)
            self.assertNotIn(KEY, said)

    def test_a_change_to_what_awss_agent_is_told_is_never_sent(self):
        git(self.tree, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.commit(**{".awssecurityagent/notes.txt": KEY})
        self.assertEqual((self.check()[0], self.calls()), (0, []))
        self.commit(**{"src/app.py": "z = 1\n"})
        self.assertEqual(self.check()[0], 0)
        self.assertNotIn("notes", self.seen(".diff").read_text())

    def test_only_the_named_profile_signs_in(self):
        with mock.patch.dict(os.environ, {"AWS_ACCESS_KEY_ID": "x", "AWS_PROFILE": "other", "AWS_ENDPOINT_URL_S3": "http://x",
                                          "AWS_CONFIG_FILE": "here"}):
            self.assertEqual(self.check()[0], 0)
        for call in self.calls():
            self.assertEqual(call["args"][:4], ["--profile", "acme", "--region", "us-east-1"])
            self.assertEqual(call["env"], ["AWS_CONFIG_FILE"])
        for call in self.calls():
            if call["args"][7] == "s3api":
                self.assertEqual(call["args"][call["args"].index("--expected-bucket-owner") + 1], "111122223333")


class DoesntStart(Case):
    def test_when_there_is_nothing_to_scan(self):
        for changes in ({"tests": "failed"}, {"review": "FIX"}):
            self.assertEqual(self.check(**changes)[0], 0)
        self.settings({"acme/app": False})
        self.assertEqual(self.check()[0], 0)
        self.settings({"acme/app": SETTINGS})
        git(self.tree, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertEqual(self.check()[0], 0)
        self.commit(**{"README.md": "more\n"})
        self.assertIn("only .md", self.check()[1])
        self.assertEqual(self.calls(), [])

    def test_when_the_security_review_already_sent_this_commit_back(self):
        head, log = git(self.tree, "rev-parse", "HEAD"), self.folder / "security.jsonl"
        log.write_text(json.dumps({"commit": head, "verdict": "NOT-READY"}) + "\n")
        self.assertEqual((self.check()[0], self.calls()), (3, []))  # never a pass: the row may be from another round
        for row in ({"commit": "other", "verdict": "NOT-READY"}, {"commit": head, "verdict": "READY"}):
            log.write_text(json.dumps(row) + "\n")
            self.assertEqual(self.check()[0], 0)
            self.assertIn("start-code-review-job", self.did())
            (self.top / "calls").unlink()

    def test_without_good_settings(self):
        for what in (None, {}, {"acme/other": SETTINGS}, {"acme/app": dict(SETTINGS, max_task_hours=None)},
                     {"acme/app": dict(SETTINGS, max_task_hours=True)}, {"acme/app": dict(SETTINGS, profile="--debug")},
                     {"acme/app": dict(SETTINGS, bucket="a/b")}, {"acme/app": {k: v for k, v in SETTINGS.items() if k != "region"}}):
            self.settings(what)
            code, said = self.check()
            self.assertEqual((code, self.calls()), (1, []), what)
            self.assertIn("the scan didn't run", said)

    def test_with_a_code_review_that_isnt_safe(self):
        source = REVIEW["assets"]["sourceCode"]
        for changes, why in (({"maxTaskHours": None}, "maxTaskHours is not set"), ({"maxTaskHours": 2}, "loop.json allows 1"),
                             ({"codeRemediationStrategy": "AUTOMATIC"}, "codeRemediationStrategy"),
                             ({"codeRemediationStrategy": None}, "codeRemediationStrategy"), ({"validationMode": "SIMULATED"}, "validationMode"),
                             ({"assets": {"sourceCode": [{"s3Location": "s3://other/source.zip"}]}}, "one thing"),
                             ({"assets": {"sourceCode": source * 2}}, "one thing"), ({"assets": {}}, "one thing"),
                             ({"assets": {"sourceCode": source, "integratedRepositories": [{"integrationId": "i"}]}}, "one thing")):
            self.told(reviews=[dict(REVIEW, **changes)])
            code, said = self.check()
            self.assertEqual(code, 1, changes)
            self.assertIn(why, said)
        self.told(reviews=[])
        self.assertEqual(self.check()[0], 1)
        self.assert_untouched()

    def test_with_no_aws_command_or_a_change_over_the_limit(self):
        with mock.patch.object(aws_scan, "AWS", ["no-such-command-here"]):
            self.assertIn("isn't installed", self.check()[1])
        with mock.patch.object(aws_scan, "MOST_DIFF", 10):
            code, said = self.check()
        self.assertEqual(code, 1)
        self.assertIn("limit", said)
        self.assertEqual(self.calls(), [])


class EndsBadly(Case):
    def test_a_scan_that_didnt_finish_is_never_a_pass(self):
        for told, why in (({"statuses": ["FAILED"], "error": {"message": "bad zip"}}, "bad zip"), ({"statuses": ["STOPPED"]}, "maxTaskHours"),
                          ({"statuses": ["COMPLETED"], "error": {"code": "INTERNAL_ERROR", "message": "half"}}, "half"),
                          ({"statuses": ["COMPLETED"], "steps": [{"name": "STATIC_ANALYSIS", "status": "FAILED"}]}, "STATIC_ANALYSIS"),
                          ({"statuses": ["COMPLETED"], "findings": [dict(HOLE, lost=True)]}, "gave only 0"),
                          ({"fails": {"start-code-review-job": "AccessDenied"}}, "AccessDenied"),
                          ({"fails": {"list-findings": "Throttled"}, "statuses": ["COMPLETED"]}, "Throttled")):
            self.told(**dict({"error": None, "findings": [], "fails": {}, "steps": None}, **told))
            code, said = self.check()
            self.assertEqual(code, 1, told)
            self.assertIn("the scan didn't run", said)
            self.assertIn(why, said)
            self.assert_clean()
        rows = (self.folder / "aws-code-review.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual({json.loads(row)["result"] for row in rows}, {"didn't run"})

    def test_out_of_time_it_stops_the_scan(self):
        self.told(statuses=["IN_PROGRESS"])
        with mock.patch.object(aws_scan, "LIMIT", 2):
            code, said = self.check()
        self.assertEqual(code, 1)
        self.assertIn("wasn't over", said)
        self.assertIn("stop-code-review-job", self.did())
        self.assert_clean()

    def test_a_look_that_fails_now_and_then_is_tried_again(self):
        real, bad = aws_scan.aws, [2]

        def shaky(cfg, *args, **kw):
            if args[1] == "batch-get-code-review-jobs" and bad[0]:
                bad[0] -= 1
                raise aws_scan.Refused("a blip")
            return real(cfg, *args, **kw)
        with mock.patch.object(aws_scan, "aws", shaky):
            self.assertEqual(self.check()[0], 0)

    def test_an_upload_it_cant_delete_is_said_and_tried_again_next_time(self):
        self.told(fails={"delete-object": "AccessDenied"})
        code, said = self.check()
        self.assertEqual(code, 0)
        self.assertIn("An upload couldn't be deleted: s3://acme-code/app/source.zip", said)
        self.told(findings=[HOLE])
        code, said = self.check()
        self.assertEqual(code, 1)
        self.assertIn("left something behind", said)
        self.assertIn("then delete {}".format(self.notes()[0]), said)
        self.told(fails={})
        self.assertEqual(self.check()[0], 3)
        self.assert_clean()

    def test_it_never_replaces_or_deletes_a_file_it_didnt_put_there(self):
        theirs = self.top / "bucket" / "app__source.zip"
        theirs.write_text("theirs")
        code, said = self.check()
        self.assertEqual(code, 1)
        self.assertIn("already a file", said)
        self.assertEqual(theirs.read_text(), "theirs")
        self.assertEqual(self.notes(), [])

    def test_an_upload_cut_off_is_deleted_if_it_got_there(self):
        # The second is the aws command trying again by itself after AWS had already taken the file.
        for told, deleted in (({"cut": {"put-object": "Connection reset"}}, True),
                              ({"cut": {"put-object": "PreconditionFailed after a Connection reset"}}, True),
                              ({"cut": {}, "fails": {"put-object": "Connection reset"}}, False)):
            self.told(**told)
            code, said = self.check()
            self.assertEqual(code, 1)
            self.assertIn("Connection reset", said)
            self.assertEqual("delete-object" in self.did(), deleted)
            self.assert_clean()
            (self.top / "calls").unlink()

    def test_cut_off_as_the_scan_starts_it_finds_the_scan_and_stops_it(self):
        self.told(fails={"start-code-review-job": "Connection reset"}, statuses=["IN_PROGRESS"])
        self.assertEqual(self.check()[0], 1)
        stops = [call["args"] for call in self.calls() if call["args"][8] == "stop-code-review-job"]
        self.assertEqual([args[-1] for args in stops], ["cj-9"])
        self.assert_clean()

    @unittest.skipIf(os.name == "nt", "Windows ends a process without telling it")
    def test_stopped_by_the_loop_it_cleans_up(self):
        self.told(statuses=["IN_PROGRESS"])
        code = ("import sys; sys.path.insert(0, {!r}); import aws_scan, aws_code_review; aws_scan.AWS = {!r}; aws_scan.EVERY = 0.05\n"
                "sys.exit(aws_code_review.main(['check'], {!r}))").format(str(ROOT / "scripts"), aws_scan.AWS, str(self.root))
        proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        proc.stdin.write(self.event().encode())
        proc.stdin.close()
        until = time.monotonic() + 30
        while "batch-get-code-review-jobs" not in self.did() and time.monotonic() < until:
            time.sleep(0.05)
        proc.send_signal(signal.SIGTERM)
        said = proc.stdout.read().decode()
        proc.stdout.close()
        self.assertEqual(proc.wait(), 130, said)
        self.assertIn("stop-code-review-job", self.did())
        self.assert_clean()

    def test_after_one_that_was_killed_the_next_cleans_up_first(self):
        note = self.root / ".sanvio" / "aws-code-review" / "as-1-cr-1.json"
        note.parent.mkdir(parents=True)
        (self.top / "bucket" / "app__source.zip").write_text("left")
        left = {"pid": 2 ** 22 + 1, "started": 1, "account": "111122223333", "job": "cj-0", "bucket": "acme-old",
                "uploads": [{"key": "app/source.zip", "sure": True, "mark": "m"}]}
        note.write_text(json.dumps(left))
        self.told(statuses=["IN_PROGRESS", "COMPLETED"])
        code, said = self.check()
        self.assertEqual(code, 0, said)
        self.assertEqual(self.did()[2:5], ["batch-get-code-review-jobs", "stop-code-review-job", "delete-object"])
        self.assertIn("acme-old", self.calls()[4]["args"])  # where it was put, not where loop.json says now
        self.assert_clean()

    def test_one_that_is_still_going_isnt_touched(self):
        note = self.root / ".sanvio" / "aws-code-review" / "as-1-cr-1.json"
        note.parent.mkdir(parents=True)
        other = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        try:
            note.write_text(json.dumps({"pid": other.pid, "started": aws_scan.loop.started_at(other.pid), "account": "1", "job": "cj-0",
                                        "uploads": [{"key": "app/source.zip", "sure": True, "mark": "m"}]}))
            code, said = self.check()
        finally:
            other.communicate(b"\n")
        self.assertEqual(code, 1)
        self.assertIn("another scan", said)
        self.assertTrue(note.exists())
        self.assertNotIn("delete-object", self.did())
        self.assert_untouched()


class ByHand(Case):
    def test_it_says_what_would_go_and_waits_for_a_yes(self):
        code, said = self.scan()
        self.assertEqual(code, 1)
        for part in ("5 committed files of acme/app", "s3://acme-code", "111122223333", "1 task hours", "--yes"):
            self.assertIn(part, said)
        self.assert_untouched()
        self.assertEqual(self.notes(), [])

    def test_a_dry_run_checks_the_settings_and_uploads_nothing(self):
        code, said = self.scan("--dry-run", "--yes")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.did(), ["get-caller-identity", "batch-get-code-reviews"])

    def test_with_a_yes_it_scans_and_keeps_the_report(self):
        self.told(findings=[HOLE])
        code, said = self.scan("--yes")
        self.assertEqual(code, 3, said)
        self.assertIn("High: Anyone can delete", said)
        self.assertEqual(len(list((self.root / ".sanvio" / "aws-code-review").glob("work-*.md"))), 1)
        self.assert_clean()

    def test_check_by_hand_says_what_to_type(self):
        with mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda: True, spec=["isatty"])):
            said = io.StringIO()
            with contextlib.redirect_stderr(said):
                self.assertEqual(acr.main(["check"], self.root), 1)
        self.assertIn("scan <folder>", said.getvalue())


if __name__ == "__main__":
    unittest.main()
