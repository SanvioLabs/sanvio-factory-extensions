"""The aws-well-architected-review extension: its record, its report, its check, and what it says to AWS.

Runs in a factory, as extensions.py places it. The aws command here is a stand-in script. No network and no agent.
Standard library only, Python 3.9+.
"""
import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import well_architected as wa  # noqa: E402

DB = 'resource "aws_db_instance" "main" {\n  storage_encrypted = false\n}\n'
TICKET = "<!-- finding: {} -->\n## What and why\n\nEncrypt it.\n\n## Done means\n\n- The plan shows it\n\n## Out of scope\n\n- The rest\n"
ARN = "arn:aws:wellarchitected:us-east-1:111122223333:agent-profile/acme"
SETTINGS = {"profile": "acme", "region": "us-east-1", "agent_profile": ARN, "bucket": "acme-wa"}
REC = "arn:aws:wellarchitected:us-east-1:111122223333:agent-recommendation/00000000-0000-4000-8000-00000000000"

# Answers as AWS would, from answers.json, keeps each call, and holds uploads in a folder.
FAKE = '''import json, os, shutil, sys
top, args = sys.argv[1], sys.argv[2:]
with open(os.path.join(top, "calls"), "a") as log:
    log.write(json.dumps(args) + "\\n")
answers = json.load(open(os.path.join(top, "answers.json")))
what = args[8]
def value(name):
    return args[args.index(name) + 1]
if what == "put-object":
    shutil.copyfile(value("--body"), os.path.join(top, "uploaded.zip"))
found = answers.get(what, {})
if isinstance(found, list):
    done = sum(json.loads(line)[8] == what for line in open(os.path.join(top, "calls")))
    found = found[min(done, len(found)) - 1]
if "error" in found:
    sys.exit(found["error"])
print(json.dumps(found))
'''


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.root = self.top / "factory"
        self.repo = self.root / "projects" / "app"
        self.repo.mkdir(parents=True)
        for name, value in (("ROOT", self.root), ("REVIEWS", self.root / "reviews")):
            patch = mock.patch.object(wa, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.git("init", "-q")
        self.commit(**{"infra/db.tf": DB, "README.md": "hi\n"})

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-C", str(self.repo)] + list(args),
                       check=True, capture_output=True)

    def commit(self, **files):
        for name, text in files.items():
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")

    def run_it(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = wa.main(list(args))
        return code, out.getvalue()

    def ok(self, *args):
        code, said = self.run_it(*args)
        self.assertEqual(code, 0, said)
        return said

    def refused(self, *args):
        code, said = self.run_it(*args)
        self.assertEqual(code, 1, said)
        return said

    def start(self, *args):
        return self.ok("start", "acme", "--project", str(self.repo), *args)

    def file(self, name, text=None):
        path = self.root / "reviews" / "acme" / name
        if text is not None:
            path.write_text(text)
        return path.read_text()

    def good(self):
        """A review that passes its check."""
        self.start()
        self.ok("answer", "acme", "sec08", "doesnt", "--risk", "high", "--at", "infra/db.tf:2", "--practice", "SEC08-BP02",
                "--note", "The database isn't encrypted")
        self.ok("answer", "acme", "REL09", "meets", "--person", "the platform lead", "--note", "Restored in May")
        self.file("summary.md", "The database isn't encrypted. Fix that first.\n")
        self.file("ticket-1.md", TICKET.format("SEC08"))
        self.ok("report", "acme")


class TheRecord(Case):
    def test_the_list_is_the_whole_framework(self):
        self.assertEqual((len(wa.QUESTIONS), sum(q[2] for q in wa.QUESTIONS.values())), (50, 216))
        self.assertEqual(wa.link("SEC08"), "https://docs.aws.amazon.com/wellarchitected/latest/framework/sec08.html")

    def test_start_lists_what_the_code_declares_and_opens_no_secrets(self):
        self.commit(**{"terraform.tfstate": 'resource "aws_secret" "x"\n', "prod.tfvars": 'resource "aws_secret" "x"\n',
                       "stack.yaml": "Resources:\n  B:\n    Type: AWS::S3::Bucket\n", "values.yaml": "a: 1\n",
                       "cdk.json": "{}", "lib/stack.ts": "import { Bucket } from 'aws-cdk-lib/aws-s3'\n",
                       "src/app.ts": "the app itself\n", "infra.py": "from aws_cdk import Stack\n", "package.json": "{}"})
        self.start()
        facts = self.file("facts.md")
        for part in ("| aws_db_instance | 1 | `infra/db.tf:1` |", "| AWS::S3::Bucket | 1 | `stack.yaml:3` |", "AWS CDK"):
            self.assertIn(part, facts)
        self.assertNotIn("aws_secret", facts)
        self.assertEqual(sorted(wa.infrastructure(self.repo)[0]), ["cdk.json", "infra.py", "infra/db.tf", "lib/stack.ts", "stack.yaml"])

    def test_what_looks_like_a_secret_and_what_only_names_one(self):
        for line in ("AKIA" + "Q" * 16, "-----BEGIN RSA " + "PRIVATE KEY-----", 'token = "ghp_' + "a" * 36 + '"',
                     'password = "hunter2hunter2"', '"MasterUserPassword": "hunter2hunter2"', "api_key: 'abcdefgh1234'",
                     "MasterUserPassword: hunter2hunter2"):
            self.assertTrue(wa.holds_secret(line, "a.yaml"), line)
        for line in ("password = var.db_password", 'password = "${random_password.db.result}"', "MasterUserPassword: !Ref DbPassword",
                     'secret_name = "prod/database"', 'password: "{{resolve:secretsmanager:db}}"', "password: props.password",
                     'secret = "arn:aws:secretsmanager:us-east-1:1:secret:x"', "manage_master_user_password = true"):
            self.assertFalse(wa.holds_secret(line, "a.tf"), line)
        self.assertFalse(wa.holds_secret("MasterUserPassword: !Ref DbPassword", "a.yaml"))

    def test_an_answer_needs_a_source_that_is_there(self):
        self.start("--pillars", "security")
        for args, why in ((("SEC08", "meets"), "no source"), (("SEC08", "meets", "--at", "infra/db.tf"), "isn't a file and a line"),
                          (("SEC08", "meets", "--at", "infra/db.tf:40"), "no such line"),
                          (("SEC08", "meets", "--at", "gone.tf:1"), "isn't in the repo"),
                          (("SEC08", "meets", "--at", "../../x:1"), "isn't in the repo"),
                          (("SEC08", "meets", "--at", "prod.tfvars:1"), "holds secrets"),
                          (("SEC08", "doesnt", "--at", "infra/db.tf:1", "--note", "x"), "--risk"),
                          (("SEC08", "doesnt", "--at", "infra/db.tf:1", "--risk", "low"), "--note"),
                          (("SEC08", "meets", "--at", "infra/db.tf:1", "--risk", "low"), "nothing's wrong"),
                          (("SEC08", "meets", "--at", "infra/db.tf:1", "--practice", "SEC08-BP05"), "best practices"),
                          (("SEC99", "unknown"), "isn't a question"), (("REL01", "unknown"), "isn't a question")):
            self.assertIn(why, self.refused("answer", "acme", *args), args)
        key = "AKIA" + "A" * 16
        self.assertNotIn(key, self.refused("answer", "acme", "SEC02", "doesnt", "--risk", "high", "--at", "infra/db.tf:1",
                                           "--note", "it holds " + key))
        self.assertEqual(json.loads(self.file("review.json"))["answers"], {})

    def test_starting_again_keeps_what_was_answered(self):
        self.good()
        said = self.ok("start", "acme")
        self.assertIn("2 of 50 questions answered", said)
        self.assertIn("Next: OPS01", said)
        self.assertIn("isn't a pillar", self.refused("start", "other", "--project", str(self.repo), "--pillars", "speed"))
        self.assertIn("--project", self.refused("start", "other"))
        self.assertIn("no review", self.refused("status", "nobody"))


class TheReport(Case):
    def test_it_says_what_it_is_and_lists_every_unknown(self):
        self.good()
        report = self.file("report.md")
        self.assertIn("isn't a review by AWS", report)
        self.assertIn("48 of 50 questions have no answer yet", report)
        self.assertEqual(report.count("Nobody has looked yet"), 48)
        self.assertRegex(report, r"\| High \| \[SEC08\]\(\S+sec08\.html\).*\(SEC08-BP02\) \| `infra/db\.tf:2` \|")
        self.assertIn("the platform lead, ", report)
        self.assertIn("PASS", self.ok("check", "acme"))

    def test_what_someone_said_cant_break_the_table(self):
        self.start()
        self.ok("answer", "acme", "OPS01", "meets", "--person", "ops", "--note", "a | b\n## Heading [x](http://y) <b>")
        self.ok("report", "acme")
        line = next(line for line in self.file("report.md").splitlines() if "OPS01" in line and "Heading" in line)
        self.assertIn(r"a \| b \#\# Heading \[x\](http://y) \<b\>", line)

    def test_check_names_each_way_it_can_be_wrong(self):
        self.start()
        self.assertIn("no question is answered", self.refused("check", "acme"))
        self.good()

        def fails(why):
            self.assertIn(why, self.refused("check", "acme"))
        self.ok("answer", "acme", "REL09", "unknown")
        fails("report.md isn't what the record says")
        self.ok("answer", "acme", "COST01", "partly", "--risk", "low", "--person", "finance", "--note", "No budget")
        self.file("ticket-1.md", TICKET.format("COST01"))
        fails("SEC08 is a high risk with no ticket")
        self.file("ticket-1.md", TICKET.format("REL09"))
        fails("isn't something this review found wrong")
        self.file("ticket-1.md", "## What and why\n\nx\n")
        fails('"Done means" is missing')
        self.file("ticket-1.md", TICKET.format("SEC08"))
        self.file("summary.md", "TODO\n")
        fails("a placeholder is left")
        self.file("summary.md", "")
        fails("summary.md is missing")
        self.file("summary.md", "Fine.\n")
        for n in range(2, 7):
            self.file("ticket-{}.md".format(n), TICKET.format("SEC08"))
        fails("6 tickets")
        for n in range(2, 7):
            (self.root / "reviews" / "acme" / "ticket-{}.md".format(n)).unlink()
        self.ok("report", "acme")
        self.ok("check", "acme")
        self.commit(**{"infra/db.tf": "\n"})  # the code moved on, and the line it cites is gone
        fails("has no such line")


class AwsReview(Case):
    def setUp(self):
        super().setUp()
        (self.top / "fake.py").write_text(FAKE)
        patch = mock.patch.object(wa, "AWS", [sys.executable, str(self.top / "fake.py"), str(self.top)])
        patch.start()
        self.addCleanup(patch.stop)
        self.settings()
        self.answers()
        self.start()

    def settings(self, **changes):
        (self.root / "loop.json").write_text(json.dumps({"well_architected": {"projects/app": dict(SETTINGS, **changes)}}))

    def answers(self, **changes):
        def rec(n, **more):
            return dict({"recommendationArn": REC + str(n), "type": "ARCHITECTURE", "title": "Encrypt | it", "description": "d",
                         "pillar": "SECURITY", "priority": "HIGH", "effort": "SMALL", "createdAt": "2027-02-01T10:00:00+00:00"},
                        **more)
        (self.top / "answers.json").write_text(json.dumps(dict({
            "get-agent-profile": {"eligibleForArchitectureGeneration": True}, "put-object": {"VersionId": "v1"},
            "start-agent-recommendation-generation": {"id": "g1", "status": "QUEUED", "createdAt": "2027-02-01T09:00:00Z"},
            "get-agent-recommendation-generation": [{"status": "IN_PROGRESS"}, {"status": "COMPLETED"}],
            "list-agent-recommendations": [
                {"items": [rec(1), rec(2, createdAt="2027-01-01T00:00:00+00:00"), rec(3, type="RESOURCE")], "nextToken": "more"},
                {"items": [rec(4, priority="LOW", title="Smaller", createdAt=1801479600.0)]}],
            "get-agent-recommendation": {"remediationSummary": {"recommendation": "Turn it on"}}}, **changes)))

    def calls(self, what=None):
        path = self.top / "calls"
        found = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [call for call in found if what in (None, call[8])]

    def aws(self, *args):
        with mock.patch.object(wa.time, "sleep"), mock.patch.object(wa.aws_review, "__defaults__", (False, 90, lambda s: None)):
            return self.run_it("aws", "acme", *args)

    def test_nothing_is_uploaded_without_a_yes(self):
        code, said = self.aws()
        self.assertEqual(code, 1)
        for part in ("infra/db.tf", "s3://acme-wa", "111122223333", "nothing was uploaded", "--yes"):
            self.assertIn(part, said)
        self.assertNotIn("README", said)
        self.assertEqual([call[8] for call in self.calls()], ["get-agent-profile"])

    def test_a_long_list_is_saved_whole_for_the_person_to_read(self):
        self.commit(**{"infra/f{:02d}.tf".format(n): DB for n in range(20)})
        said = self.aws()[1]
        self.assertIn("and 6 more. The whole list: ", said)
        self.assertEqual(len(self.file("upload.txt").splitlines()), 21)

    def test_a_whole_run_uploads_only_infrastructure_and_cleans_up(self):
        self.commit(**{"terraform.tfstate": "{}", "app.py": "x = 1\n"})
        code, said = self.aws("--yes")
        self.assertEqual(code, 0, said)
        self.assertEqual(zipfile.ZipFile(str(self.top / "uploaded.zip")).namelist(), ["infra/db.tf"])
        start = self.calls("start-agent-recommendation-generation")[0]
        given = json.loads(start[start.index("--additional-context") + 1])
        self.assertRegex(given["s3Uri"], r"^s3://acme-wa/sanvio-well-architected/acme-[0-9a-f]{16}\.zip$")
        self.assertEqual(given["s3VersionId"], "v1")
        self.assertEqual(sorted(json.loads(start[start.index("--scope") + 1])["pillars"]),
                         ["COST_OPTIMIZATION", "PERFORMANCE", "RESILIENCE", "SECURITY"])
        gone = self.calls("delete-object")[0]
        self.assertTrue(given["s3Uri"].endswith(gone[gone.index("--key") + 1]))
        self.assertEqual(gone[gone.index("--version-id") + 1], "v1")
        for call in self.calls("put-object") + [gone]:
            self.assertEqual(call[call.index("--expected-bucket-owner") + 1], "111122223333")
        found = json.loads(self.file("review.json"))["aws"]
        self.assertEqual([one["title"] for one in found["recommendations"]], ["Encrypt | it", "Smaller"])  # this run's own
        self.assertNotIn("job", found)
        self.ok("report", "acme")
        report = self.file("report.md")
        self.assertIn(r"| AWS1 | High | Security | **Encrypt \| it** Turn it on | Small |", report)
        self.assertIn("These are AWS's words", report)

    def test_a_ticket_can_be_for_what_aws_found(self):
        self.aws("--yes")
        self.ok("answer", "acme", "SEC01", "unknown")
        self.file("summary.md", "Fine.\n")
        self.file("ticket-1.md", TICKET.format("AWS1"))
        self.ok("report", "acme")
        self.ok("check", "acme")
        self.file("ticket-1.md", TICKET.format("AWS3"))
        self.assertIn("isn't something", self.refused("check", "acme"))

    def test_a_secret_or_an_uncommitted_edit_stops_the_upload(self):
        (self.repo / "infra" / "db.tf").write_text("edited\n")
        self.assertIn("aren't committed", self.aws("--yes")[1])
        key = "AKIA" + "B" * 16
        self.commit(**{"infra/db.tf": "a\nkey = \"{}\"\n".format(key)})
        code, said = self.aws("--yes")
        self.assertIn("infra/db.tf:2 looks like a secret", said)
        self.assertNotIn(key, said)
        self.git("rm", "-q", "infra/db.tf")
        self.git("commit", "-q", "-m", "x")
        self.assertIn("no Terraform", self.aws("--yes")[1])
        self.assertEqual(self.calls("put-object"), [])

    def test_when_it_doesnt_start_or_fails_the_upload_is_deleted(self):
        self.answers(**{"start-agent-recommendation-generation": {"error": "AccessDenied"}})
        code, said = self.aws("--yes")
        self.assertEqual(code, 1)
        self.assertIn("AccessDenied", said)
        self.assertIn("The upload was deleted", said)
        self.answers(**{"get-agent-recommendation-generation": {"status": "ERROR", "errorDetails": {"code": "X", "message": "bad zip"}},
                        "delete-object": {"error": "no"}})
        code, said = self.aws("--yes")
        self.assertEqual(code, 1)
        self.assertIn("bad zip", said)
        self.assertRegex(said, r"Delete it yourself: s3://acme-wa/sanvio")
        self.assertNotIn("job", json.loads(self.file("review.json"))["aws"])
        self.answers(**{"get-agent-profile": {"eligibleForArchitectureGeneration": False, "fieldErrors": {"pillars": "x"}}})
        self.assertIn("pillars", self.aws("--yes")[1])

    def test_one_that_takes_too_long_is_picked_up_and_not_started_twice(self):
        self.answers(**{"get-agent-recommendation-generation": {"status": "IN_PROGRESS"}})
        code, said = self.aws("--yes", "--wait", "0")
        self.assertEqual(code, 1)
        self.assertIn("hasn't finished", said)
        self.assertIn("not collected", self.ok("status", "acme"))
        self.assertEqual(self.calls("delete-object"), [])
        self.answers(**{"get-agent-recommendation-generation": {"status": "COMPLETED"}})
        code, said = self.aws()
        self.assertEqual(code, 0, said)
        self.assertIn("Picking up", said)
        self.assertEqual(len(self.calls("start-agent-recommendation-generation")), 1)
        self.assertEqual(len(self.calls("delete-object")), 1)

    def test_settings_that_arent_right_reach_no_aws_command(self):
        for changes in ({"profile": "--endpoint-url=x"}, {"region": "eu-west-1"}, {"bucket": "a b"}, {"agent_profile": "arn"},
                        {"profile": None}):
            self.settings(**changes)
            self.assertEqual(self.aws("--yes")[0], 1, changes)
        (self.root / "loop.json").unlink()
        self.assertIn("docs/well-architected.md", self.aws("--yes")[1])
        self.assertEqual(self.calls(), [])


class TheSkill(unittest.TestCase):
    def test_every_command_it_gives_is_one_there_is(self):
        text = (ROOT / "skills" / "well-architected-review" / "SKILL.md").read_text(encoding="utf-8")
        used = set(re.findall(r"scripts/well_architected\.py (\w+)", text))
        self.assertTrue(used and used <= {"start", "questions", "answer", "status", "aws", "report", "check"}, used)


if __name__ == "__main__":
    unittest.main()
