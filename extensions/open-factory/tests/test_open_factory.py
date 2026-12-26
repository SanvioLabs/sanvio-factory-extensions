"""The open-factory extension: a factory written out as an Open Factory Spec tree, and checked with the format's own
schemas.

Runs in a factory, as extensions.py places it. Real git, no network, no agent. Reading YAML back needs PyYAML, and
checking a schema needs jsonschema: a test that needs one skips without it, since a factory's own CI has neither. The
extensions repo's CI sets OPEN_FACTORY_TESTS=all, which makes a missing one a failure. Any token here is made up when
the test runs. Python 3.9+.
"""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "open-factory"
sys.path.insert(0, str(ROOT / "scripts"))
import loop  # noqa: E402
import open_factory as of  # noqa: E402

try:
    import yaml
except ImportError:
    yaml = None
try:
    import jsonschema
    import referencing
except ImportError:
    jsonschema = None
ALL = os.environ.get("OPEN_FACTORY_TESTS") == "all"
needs_yaml = unittest.skipIf(yaml is None and not ALL, "PyYAML isn't installed")
needs_schemas = unittest.skipIf((yaml is None or jsonschema is None) and not ALL, "PyYAML or jsonschema isn't installed")

SKILL = "---\nname: {0}\ndescription: Does {0}. Use when asked.\n---\nDo {0}.\n"


def git(where, *args):
    return subprocess.run(["git", "-C", str(where), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                           "-c", "core.autocrlf=false", "-c", "gc.auto=0"] + list(args),
                          check=True, capture_output=True).stdout.decode("utf-8")


def quiet(*_):
    pass


def files_in(folder):
    """{path: bytes} of every file under folder, but git's own."""
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in sorted(Path(folder).rglob("*"))
            if path.is_file() and ".git" not in path.relative_to(folder).parts}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()

    def factory(self, config=None, remote="https://github.com/acme-example/shop-factory.git", more=None, name="factory"):
        """A small factory in a git repo, with one commit."""
        root = self.tmp / name
        root.mkdir()
        git(root, "init", "-q", "-b", "main")
        found = {"AGENTS.md": "# Rules\n", "steering/tone.md": "Be brief.\n", "skills/README.md": "# Skills\n",
                 "skills/learn/SKILL.md": SKILL.format("learn"), "skills/count/SKILL.md": SKILL.format("count"),
                 "skills/count/scripts/count.py": "print(1)\n"}
        if config is not None:
            found["loop.json"] = json.dumps(config, indent=4)
        found.update(more or {})
        for path, text in found.items():
            to = root / path
            to.parent.mkdir(parents=True, exist_ok=True)
            to.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "start")
        if remote:
            git(root, "remote", "add", "origin", remote)
        return root

    def export(self, root, name="out"):
        return of.export(root, self.tmp / name, say=quiet)


def read_yaml(path):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def front(path):
    return yaml.safe_load(re.match(r"---\n(.*?)^---\n", Path(path).read_text(encoding="utf-8"), re.S | re.M).group(1)) or {}


KINDS = (("factory.yaml", "factory"), ("workers/*/worker.md", "worker"), ("automations/*/automation.md", "automation"),
         ("scorers/*/scorer.md", "scorer"), ("runners/*.yaml", "runner"), ("webhooks/*.yaml", "webhook"),
         ("imports/*.yaml", "import"), ("benchmarks/*/suite.yaml", "benchmark-suite"),
         ("benchmarks/*/tasks/*.yaml", "benchmark-task"))


def schema_problems(folder):
    """What the format's own schemas say is wrong with a tree, and how many files they looked at."""
    schemas = {path.name: json.loads(path.read_text(encoding="utf-8")) for path in (FIXTURES / "schemas").glob("*.json")}
    # They name each other by file, and have no $id, so each is registered under its file's name.
    registry = referencing.Registry().with_resources(
        [(name, referencing.Resource.from_contents(schema)) for name, schema in schemas.items()])
    wrong, looked = [], 0
    for pattern, kind in KINDS:
        check = jsonschema.Draft202012Validator(schemas[kind + ".schema.json"], registry=registry)
        for path in sorted(Path(folder).glob(pattern)):
            looked += 1
            found = front(path) if path.suffix == ".md" else read_yaml(path)
            wrong += ["{}: {}: {}".format(path.name, "/".join(map(str, e.path)), e.message) for e in check.iter_errors(found)]
    return wrong, looked


class Fixtures(Case):
    def test_the_packages_are_there_when_all_tests_are_asked_for(self):
        if ALL:
            self.assertIsNotNone(yaml, "OPEN_FACTORY_TESTS=all, and PyYAML isn't installed")
            self.assertIsNotNone(jsonschema, "OPEN_FACTORY_TESTS=all, and jsonschema isn't installed")

    @needs_schemas
    def test_the_sample_passes_the_formats_schemas_and_has_every_kind_of_file(self):
        wrong, looked = schema_problems(FIXTURES / "sample")
        self.assertEqual(wrong, [])
        self.assertEqual(looked, 12)
        for pattern, _ in KINDS:
            self.assertTrue(list((FIXTURES / "sample").glob(pattern)), pattern)

    @needs_schemas
    def test_the_sample_uses_every_top_level_setting(self):
        schema = json.loads((FIXTURES / "schemas" / "factory.schema.json").read_text(encoding="utf-8"))
        # agentDefaults is an older name for workerDefaults, and a factory can't have both.
        self.assertEqual(set(schema["properties"]) - set(read_yaml(FIXTURES / "sample" / "factory.yaml")), {"agentDefaults"})

    @needs_schemas
    def test_the_schemas_do_refuse_a_wrong_tree(self):
        (self.tmp / "factory.yaml").write_text("schemaVersion: '0.2.0'\nname: x\nrepositories: []\nnew: 1\n", encoding="utf-8")
        self.assertEqual(len(schema_problems(self.tmp)[0]), 2)


class Writer(unittest.TestCase):
    HARD = {"on": "yes", "null": None, "a b": "", "n": "~", "true": True, "plain-key": [], "empty": {}, "": "x",
            "numbers": [0, -3, 2.5, 1e-05, 1e16, 1.5e300, 12345678901234567890], "text": [
                "two\nlines\r\n", " tab\t", "# not a comment", "a: b", "'", '"', "\\", "\x00\x07\x1b", "\x7f\x85\u2028\ufeff",
                "\U0001f600 \u00e9", "0.2.0", "1e3", "2026-12-25", "<<", "*a", "!!x", "- x", "%", "@", "`"],
            "nested": [{"a": [[1, [2]], {}], "b": {"c": [{"d": "e"}]}}, [], [{"f": 1}]], "<<": {"k": "v"}}

    @needs_yaml
    def test_what_it_writes_reads_back_the_same(self):
        read = yaml.safe_load(of.yaml_text(self.HARD))
        self.assertEqual(read, self.HARD)
        self.assertEqual(json.dumps(read), json.dumps(self.HARD))  # the order, and true apart from 1, as well

    @needs_yaml
    def test_not_a_number_and_infinity(self):
        read = yaml.safe_load(of.yaml_text({"x": [float("nan"), float("inf"), float("-inf")]}))["x"]
        self.assertTrue(read[0] != read[0])
        self.assertEqual(read[1:], [float("inf"), float("-inf")])


class Remote(unittest.TestCase):
    def test_each_form_of_address(self):
        for address, want in (
                ("https://github.com/acme/shop.git", ("acme", "shop")),
                ("https://github.com/acme/shop/", ("acme", "shop")),
                ("https://{}@github.com/acme/shop".format(uuid.uuid4().hex), ("acme", "shop")),
                ("git@github.com:acme/shop.git", ("acme", "shop")),
                ("github-work:acme/shop.git", ("acme", "shop")),
                ("ssh://git@git.example.com:2222/acme/shop.git", ("acme", "shop")),
                ("https://gitlab.com/acme/web/shop.git", ("acme/web", "shop")),
                ("git@ssh.dev.azure.com:v3/acme/My%20Shop/shop", ("acme/My Shop", "shop")),
                ("https://acme@dev.azure.com/acme/My%20Shop/_git/shop", ("acme/My Shop", "shop")),
                ("https://acme.visualstudio.com/DefaultCollection/Shop/_git/shop", ("acme/Shop", "shop")),
                ("", None), ("/srv/git/shop.git", None), ("C:\\git\\shop", None), ("file:///srv/git/acme/shop", None),
                ("https://github.com/shop", None)):
            self.assertEqual(of.repository(address), want, address)


class Export(Case):
    CONFIG = {"max_rounds": 3, "agent": "claude -p --model opus --permission-mode acceptEdits",
              "reader_agent": "codex exec --sandbox read-only -m gpt-5.3-codex -", "test_command": "npm test",
              "hooks": [{"at": "post:issue", "run": "python3 scripts/export.py --file metrics.jsonl"}], "mine": {"on": [1.5]}}

    @needs_schemas
    def test_the_export_passes_the_formats_schemas(self):
        for name, config, remote in (
                ("defaults", None, "git@github.com:acme-example/shop.git"), ("set", self.CONFIG, "https://github.com/a/b"),
                ("azure", {"code_host": "azure-devops"}, "https://dev.azure.com/acme/Shop/_git/shop"),
                ("own", {"agent": "{python} scripts/agents.py goose x", "reader_agent": ""}, None),
                ("untested", {"test_command": ""}, "https://github.com/a/b")):
            with self.subTest(name):
                out = self.export(self.factory(config, remote, name=name), name + "-out")
                self.assertEqual(schema_problems(out), ([], 5))

    @needs_yaml
    def test_the_graph_holds_together(self):
        out = self.export(self.factory(self.CONFIG))
        found = read_yaml(out / "factory.yaml")["blueprint"]
        workers = {path.parent.name: front(path) for path in out.glob("workers/*/worker.md")}
        self.assertEqual([name for name, w in workers.items() if w["workerRole"] == "foreman"], [found["worker"]])
        ends = {found["start"]["to"]}
        for name, stage in found["stages"].items():
            self.assertIn(stage["worker"], workers)
            self.assertTrue((out / stage["prompt"]["file"]).is_file())
            ends |= {stage["to"]} if isinstance(stage["to"], str) else {edge["stage"] for edge in stage["to"]}
        self.assertEqual(ends, set(found["stages"]) | {"end"})
        self.assertNotEqual(found["stages"]["build"]["worker"], found["stages"]["review"]["worker"])

    @needs_yaml
    def test_it_carries_the_agents_the_repo_and_every_setting(self):
        out = self.export(self.factory(self.CONFIG))
        found = read_yaml(out / "factory.yaml")
        self.assertEqual((found["schemaVersion"], found["name"], found["codeForges"]), ("0.2.0", "shop-factory", ["github"]))
        self.assertEqual(found["repositories"], [{"owner": "acme-example", "name": "shop-factory"}])
        self.assertEqual(found["workerDefaults"], {"harness": {"type": "claude-code", "model": "opus"}})
        self.assertEqual(front(out / "workers/reviewer/worker.md")["harness"], {"type": "codex", "model": "gpt-5.3-codex"})
        self.assertEqual(front(out / "workers/builder/worker.md")["harness"], {"type": "claude-code", "model": "opus"})
        self.assertEqual(json.dumps(found["x-sanvio"]["loop"]), json.dumps(self.CONFIG))

    def test_the_prompts_are_the_loops_own(self):
        out = self.export(self.factory({"test_command": ""}))
        sent = loop.review_prompt("{plan}", "{diff}", "{tests}", None)
        self.assertEqual((out / "stages/review.md").read_bytes().decode("utf-8"), sent)
        self.assertIn("{plan}", (out / "stages/build.md").read_text(encoding="utf-8"))

    def test_skills_are_copied_as_they_are(self):
        odd = {"skills/odd/SKILL.md": SKILL.format("odd").replace("\n", "\r\n").encode("utf-8"), "skills/odd/a.bin": b"\x00\xff\r\n"}
        root = self.factory(more=odd)
        self.assertEqual({p: d for p, d in files_in(self.export(root)).items() if p.startswith("skills/")},
                         {p: d for p, d in files_in(root).items() if p.startswith("skills/")})

    def test_the_report_says_what_each_setting_means_and_what_was_left_out(self):
        text = (self.export(self.factory(self.CONFIG)) / "EXPORT-REPORT.md").read_text(encoding="utf-8")
        for key in list(self.CONFIG) + list(loop.DEFAULTS):
            self.assertRegex(text, r"(?m)^\| `{}` \|".format(key))
        for part in ("AGENTS.md", "steering"):
            self.assertRegex(text, r"(?m)^\| `{}` \|".format(re.escape(part)))
        self.assertIn("The loop runs the tests here, not an agent.", text)
        self.assertNotIn("One of the loop's own settings", text)  # each default has a meaning of its own

    def test_with_no_tests_the_report_says_so(self):
        text = (self.export(self.factory({"test_command": ""})) / "EXPORT-REPORT.md").read_text(encoding="utf-8")
        self.assertIn("No tests run here.", text)
        self.assertNotIn("The loop runs the tests here", text)

    def test_only_tracked_files_leave(self):
        root = self.factory(more={".gitignore": "company/*\nprojects/*\n"})
        for path in ("company/COMPANY.md", "projects/app/notes.md", "skills/draft/SKILL.md", "loop.json"):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text('{"agent": "PRIVATE"}', encoding="utf-8")
        found = files_in(self.export(root))
        self.assertFalse([path for path, data in found.items() if b"PRIVATE" in data])
        self.assertIn(b"`loop.json` isn't tracked by git", found["EXPORT-REPORT.md"])

    def test_the_remotes_address_is_never_written_or_said(self):
        token = uuid.uuid4().hex
        for at, remote in enumerate(("https://{}@github.com/acme/shop.git", "https://{}@example.com/shop",
                                     "https://github.com/acme/shop?token={}")):
            said = []
            out = of.export(self.factory(remote=remote.format(token), name="f%d" % at), self.tmp / ("out%d" % at),
                            say=said.append)
            self.assertFalse([path for path, data in files_in(out).items() if token.encode("ascii") in data], remote)
            self.assertNotIn(token, "".join(said))

    def test_a_credential_stops_it(self):
        key = "AKIA" + uuid.uuid4().hex[:16].upper()
        for at, (config, more) in enumerate((({"test_command": "run " + key}, {}), (None, {"skills/learn/notes.md": key}),
                                             (None, {"skills/learn/.env": "x"}))):
            with self.assertRaisesRegex(of.Refused, "looks like it holds a credential") as why:
                self.export(self.factory(config, more=more, name="f%d" % at), "out%d" % at)
            self.assertNotIn(key, str(why.exception))
            self.assertFalse((self.tmp / ("out%d" % at)).exists())

    def test_each_refusal_writes_nothing(self):
        root = self.factory()
        full = self.tmp / "full"
        full.mkdir()
        (full / "mine.txt").write_text("mine", encoding="utf-8")
        for folder, why in ((full, "isn't an empty folder"), (full / "mine.txt", "isn't an empty folder"),
                            (root / "out", "inside this factory"), (root, "inside this factory")):
            with self.assertRaisesRegex(of.Refused, why):
                of.export(root, folder, say=quiet)
        self.assertEqual(files_in(full), {"mine.txt": b"mine"})
        self.assertEqual(git(root, "status", "--porcelain"), "")
        for at, text in enumerate(("{", "[1]")):
            with self.assertRaisesRegex(of.Refused, "loop.json"):
                self.export(self.factory(more={"loop.json": text}, name="bad%d" % at), "bad-out")
        self.assertFalse((self.tmp / "bad-out").exists())
        (self.tmp / "plain").mkdir()
        with self.assertRaisesRegex(of.Refused, "isn't a git repo"):
            self.export(self.tmp / "plain")

    def test_the_checkout_is_left_as_it_was(self):
        root = self.factory(self.CONFIG)
        (root / "AGENTS.md").write_text("# Changed\n", encoding="utf-8")
        before = files_in(root), git(root, "status", "--porcelain"), git(root, "for-each-ref")
        self.export(root)
        self.assertEqual((files_in(root), git(root, "status", "--porcelain"), git(root, "for-each-ref")), before)

    @unittest.skipIf(os.name == "nt", "links need a setting on Windows")
    def test_a_link_isnt_followed(self):
        (self.tmp / "elsewhere.txt").write_text("PRIVATE", encoding="utf-8")
        root = self.factory()
        os.symlink(self.tmp / "elsewhere.txt", root / "skills" / "learn" / "more.md")
        git(root, "add", "-A")
        found = files_in(self.export(root))
        self.assertNotIn("skills/learn/more.md", found)
        self.assertIn(b"`skills/learn/more.md` is a link", found["EXPORT-REPORT.md"])

    @unittest.skipIf(os.name == "nt", "Windows has no execute bit")
    def test_a_script_can_still_be_run(self):
        root = self.factory()
        (root / "skills/count/scripts/count.py").chmod(0o755)
        git(root, "add", "-A")
        out = self.export(root)
        self.assertTrue(os.access(out / "skills/count/scripts/count.py", os.X_OK))
        self.assertFalse(os.access(out / "skills/count/SKILL.md", os.X_OK))

    def test_fifty_skills_in_under_five_seconds(self):
        root = self.factory(more={"skills/s{}/SKILL.md".format(n): SKILL.format("s%d" % n) for n in range(50)})
        started = time.monotonic()
        self.export(root)
        self.assertLess(time.monotonic() - started, 5)


class Command(Case):
    def test_a_refusal_is_one_line_and_a_failure(self):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            self.assertEqual(of.main(["export", str(ROOT / "x")]), 1)
        self.assertRegex(said.getvalue(), r"^open-factory: .* is inside this factory\. Name a folder outside it\n$")


if __name__ == "__main__":
    unittest.main()
