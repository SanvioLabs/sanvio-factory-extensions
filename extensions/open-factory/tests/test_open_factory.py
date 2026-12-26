"""The open-factory extension: a factory written out as an Open Factory Spec tree and checked with the format's own
schemas, and one read in.

Runs in a factory, as extensions.py places it. Real git, no network, no agent. Reading YAML needs PyYAML, and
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
import unicodedata
import unittest
import uuid
from pathlib import Path
from unittest import mock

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

    def test_a_flag_that_isnt_a_model_isnt_read_as_one(self):
        self.assertEqual(of.harness("python3 -m myagent --fast")[0]["model"], "")
        self.assertEqual(of.harness("codex exec -m gpt-5.3-codex -")[0]["model"], "gpt-5.3-codex")
        with self.assertRaisesRegex(of.Refused, "a quote that's never closed"):
            self.export(self.factory({"agent": "claude -p 'x"}))

    def test_changes_you_havent_committed_are_said(self):
        root = self.factory(self.CONFIG)
        self.assertNotIn("haven't committed", (self.export(root) / "EXPORT-REPORT.md").read_text(encoding="utf-8"))
        (root / "loop.json").write_text('{"max_rounds": 9}', encoding="utf-8")
        self.assertIn("changes you haven't committed", (self.export(root, "b") / "EXPORT-REPORT.md").read_text(encoding="utf-8"))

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


SMALL = "schemaVersion: '0.2.0'\nname: Their Shop\nrepositories: []\n"


class Read(unittest.TestCase):
    """The YAML reader and the folder scan, before anything is decided."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()

    def tree(self, text=SMALL, **more):
        (self.tmp / "factory.yaml").write_text(text, encoding="utf-8")
        return of.Tree(self.tmp, of.reader(yaml))

    @needs_yaml
    def test_the_versions_it_reads(self):
        for version in ("'0.2.0'", "0.2.0", "v1alpha1", "v1alpha2"):
            self.assertEqual(self.tree("schemaVersion: {}\nname: x\n".format(version)).name, "x")
        for version in ("'0.1'", "0.3.0", "v1", "2", "", "[0.2.0]"):
            with self.assertRaisesRegex(of.Refused, "its schemaVersion is .*This reads 0.2.0, v1alpha1, v1alpha2"):
                self.tree("schemaVersion: {}\nname: x\n".format(version))

    @needs_yaml
    def test_yaml_it_wont_take(self):
        bomb = "a: &a [x, x, x, x, x, x, x, x, x]\n" + "".join(
            "{1}: &{1} [*{0}, *{0}, *{0}, *{0}, *{0}, *{0}, *{0}, *{0}]\n".format(a, b) for a, b in zip("abcdefgh", "bcdefghi"))
        for text, why in (("name: a\nname: b\n", "`name` is there twice"), ("x:\n  y: 1\n  y: 2\n", "`y` is there twice"),
                          ("a: &a {b: 1}\nc:\n  <<: *a\n", "merges settings"), (bomb, "too big or too deep"),
                          ("x: " + "[" * 5000 + "]" * 5000, "isn't YAML this can read"), ("a: &a [*a]\n", "isn't YAML"),
                          ("x: !!python/object/apply:os.getcwd []\n", "isn't YAML this can read, at line 1"),
                          ("x: !!binary aGk=\n", "a kind the format doesn't use"), ("? [a]\n: 1\n", "name isn't text"),
                          ("a: 1\n---\nb: 2\n", "isn't YAML"), ("x: !!bool maybe\n", "isn't YAML"), ("x: !!int ''\n", "isn't YAML"), ("x: !!map [a]\n", "isn't YAML"),
                          ("x: 0x" + "f" * 5000 + "\n", "too big"),
                          ("a: &a " + "x" * 50000 + "\nb: [" + ", ".join(["*a"] * 300) + "]\n", "too big"),
                          ("- a\n", "isn't a list of settings"), ("", "isn't a list")):
            with self.subTest(text[:30]):
                started = time.monotonic()
                with self.assertRaisesRegex(of.Refused, "factory.yaml can't be used: .*" + why):
                    self.tree(text)
                self.assertLess(time.monotonic() - started, 5)

    @needs_yaml
    def test_yaml_says_what_was_written(self):
        self.assertEqual(of.reader(yaml)("on: yes\nday: 2026-12-25\n1: x\nnull: y\n"),
                         {"on": True, "day": "2026-12-25", "1": "x", "null": "y"})

    @needs_yaml
    def test_a_folder_with_no_factory_or_no_name_is_refused(self):
        with self.assertRaisesRegex(of.Refused, "has no factory.yaml"):
            of.Tree(self.tmp, of.reader(yaml))
        for name in ("''", "3", "null", "[a]"):
            with self.assertRaisesRegex(of.Refused, "has no name"):
                self.tree("schemaVersion: 0.2.0\nname: {}\n".format(name))

    @needs_yaml
    def test_its_name_makes_a_safe_branch(self):
        for name, slug in (("Their Shop", "their-shop"), ("../../x; rm -rf", "x-rm-rf"), ("---", "factory"),
                           ("\u5de5\u5834", "factory"), ("a" * 80, "a" * 40), ("@{-1}..HEAD^", "1-head")):
            self.assertEqual(self.tree("schemaVersion: 0.2.0\nname: {}\n".format(json.dumps(name))).slug, slug)

    @needs_yaml
    @unittest.skipIf(os.name == "nt", "links need a setting on Windows")
    def test_a_link_in_what_it_reads_is_refused_and_one_elsewhere_isnt_opened(self):
        (self.tmp / "src").mkdir()
        os.symlink("/", self.tmp / "src" / "all")
        os.symlink("/", self.tmp / "everything")
        self.assertEqual(self.tree().others, ["everything/", "src/"])
        for at, place in enumerate(("skills", "skills/a/more", "workers/b/worker.md")):
            link = self.tmp / place
            link.parent.mkdir(parents=True, exist_ok=True)
            os.symlink("/", link)
            with self.assertRaisesRegex(of.Refused, "`{}` is a link".format(place)):
                self.tree()
            link.unlink()


class Bringing(Case):
    def theirs(self, files=None, text=SMALL, name="theirs"):
        """Someone else's factory: factory.yaml and the files given."""
        folder = self.tmp / name
        for path, held in dict({"factory.yaml": text}, **(files or {})).items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_bytes(held if isinstance(held, bytes) else held.encode("utf-8"))
        return folder

    def bring(self, root, folder, say=quiet):
        """The branch it made, as {path: bytes} of what it added or changed, and its report."""
        branch = of.bring(root, folder, of.reader(yaml), say=say)
        names = git(root, "diff", "-z", "--name-only", "main", branch).split("\0")[:-1]
        found = {name: subprocess.run(["git", "-C", str(root), "show", "{}:{}".format(branch, name)], check=True,
                                      capture_output=True).stdout for name in names}
        self.assertEqual(git(root, "worktree", "list", "--porcelain").count("worktree "), 1)
        return found, found["IMPORT-REPORT.md"].decode("utf-8")

    def refused(self, root, folder, why):
        before = git(root, "for-each-ref"), files_in(root)
        with self.assertRaisesRegex(of.Refused, why) as said:
            of.bring(root, folder, of.reader(yaml), say=quiet)
        self.assertEqual((git(root, "for-each-ref"), files_in(root)), before)
        self.assertEqual(git(root, "worktree", "list", "--porcelain").count("worktree "), 1)
        return str(said.exception)

    def mine(self, **more):
        root = self.factory(**more)
        for key, value in (("user.name", "t"), ("user.email", "t@example.invalid"), ("core.autocrlf", "false")):
            git(root, "config", key, value)
        return root


class Import(Bringing):
    @needs_yaml
    def test_the_sample_carries_its_skills_and_agents_and_reports_everything_else(self):
        root, sample = self.mine(), FIXTURES / "sample"
        found, report = self.bring(root, sample)
        self.assertEqual(set(found), {"IMPORT-REPORT.md", "loop.json", "skills/price-rounding/SKILL.md",
                                      "skills/release-notes/SKILL.md", "skills/release-notes/scripts/count.py"})
        self.assertEqual(found["skills/release-notes/scripts/count.py"].replace(b"\r\n", b"\n"),
                         (sample / "skills/release-notes/scripts/count.py").read_bytes().replace(b"\r\n", b"\n"))
        self.assertEqual(json.loads(found["loop.json"].decode("utf-8")), {
            "agent": "codex exec --sandbox workspace-write --model gpt-5.3-codex -",
            "reader_agent": "codex exec --sandbox read-only --model gpt-5.3-codex -"})
        left = report.split("## Not carried")[1]
        used = {"factory.yaml", "skills/release-notes/SKILL.md", "skills/release-notes/scripts/count.py",
                "workers/engineer/skills/price-rounding/SKILL.md"}
        for path in set(files_in(sample)) - used:
            self.assertIn("| `{}` |".format(path), left)
        for key in set(read_yaml(sample / "factory.yaml")) - {"schemaVersion", "name"}:
            self.assertRegex(left, r"(?m)^\| `{}[`.]".format(re.escape(key)))
        for part in ("workerDefaults.harness", "workerDefaults.runner", "blueprint.stages.release.extends",
                     "blueprint.stages.delivery.stages.review", "blueprint.stages.design.gates.payments_signoff"):
            self.assertIn("| `{}` |".format(part), left)  # the defaults' model is lost, since no worker here takes it
        self.assertIn("Holds `allowedHosts`", left)  # what a setting held, by name
        for extends in ("platform/house-settings", "warp/release@^1", "platform/planner"):
            self.assertIn("`{}`".format(extends), left)
        for secret in ("SHOP_API_TOKEN", "PACKAGES_READ", "MODEL_KEY", "NIGHTLY_KEY", "ORDERS_HOOK"):
            self.assertIn("- `{}`".format(secret), report)
        self.assertIn("one worker, `engineer`, both builds and reviews", report)
        self.assertIn("Only `engineer` had it", report)
        self.assertIn("stages/design.md", left)

    @needs_yaml
    def test_a_part_nobody_has_heard_of_is_reported(self):
        text = SMALL + "brand_new: {key: 1}\nblueprint:\n  worker: a\n  sideways: 2\n  stages:\n    one: {worker: a, odd: 1}\n    two: 7\n" \
                       "workerDefaults: {speed: fast}\nx-sanvio: {other: 1}\n"
        files = {"workers/a/worker.md": "---\nmood: calm\n---\n", "workers/a/notes.txt": "x", "gadgets/one.yaml": "a: 1\n",
                 "runners/bad.yaml": "a: [", "automations/a/automation.md": "no settings", "skills/deep/er/SKILL.md": "x",
                 "skills/a/.git/config": "x", "agents/old/agent.md": "x"}
        _, report = self.bring(self.mine(), self.theirs(files, text))
        left = report.split("## Not carried")[1]
        for part in ("brand_new", "blueprint", "blueprint.stages.one", "blueprint.stages.two", "workerDefaults.speed",
                     "x-sanvio.other", "gadgets/", "skills/a/.git") + tuple(set(files) - {"gadgets/one.yaml", "skills/a/.git/config"}):
            self.assertIn("| `{}` |".format(part), left)
        for name in ("sideways", "odd", "mood"):
            self.assertIn("`{}`".format(name), left)
        self.assertEqual(left.count("It can't be used"), 2)

    @needs_yaml
    def test_your_checkout_isnt_touched(self):
        root = self.mine()
        (root / "AGENTS.md").write_text("# Changed\n", encoding="utf-8")
        (root / "new.txt").write_text("new\n", encoding="utf-8")
        before, said = (files_in(root), git(root, "status", "--porcelain"), git(root, "rev-parse", "HEAD", "main")), []
        found, _ = self.bring(root, FIXTURES / "sample", say=said.append)
        self.assertEqual((files_in(root), git(root, "status", "--porcelain"), git(root, "rev-parse", "HEAD", "main")), before)
        self.assertNotIn("new.txt", found)
        self.assertEqual(git(root, "rev-parse", "main", "import/acme-store^").split()[0], before[2].split()[0])
        self.assertIn("  git push -u origin import/acme-store", said)
        self.assertIn("  gh pr create --base main --head import/acme-store --fill", said)

    @needs_yaml
    def test_a_file_of_yours_that_differs_stays(self):
        skill = {"skills/learn/SKILL.md": "theirs", "skills/count/SKILL.md": SKILL.format("count").replace("\n", "\r\n")}
        text = SMALL + "workerDefaults: {harness: {type: claude, model: opus}}\n"
        root = self.mine(config={"max_rounds": 2, "agent": "mine"})
        found, report = self.bring(root, self.theirs(skill, text))
        self.assertEqual(set(found), {"IMPORT-REPORT.md", "skills/learn/SKILL.md.imported", "loop.json.imported"})
        self.assertEqual(found["skills/learn/SKILL.md.imported"], b"theirs")
        self.assertEqual(json.loads(found["loop.json.imported"].decode("utf-8")), {
            "max_rounds": 2, "agent": "claude -p --permission-mode acceptEdits --model opus", "reader_agent": "claude -p --model opus"})
        self.assertIn("| `skills/learn/SKILL.md` | `skills/learn/SKILL.md.imported` |", report)
        self.assertIn("the loop won't read this one unless you copy it over", report)
        self.assertIn("The same as yours already", report)  # count, whose line endings are all that differs
        git(root, "merge", "-q", "import/their-shop")
        git(root, "branch", "-D", "import/their-shop")
        found, report = self.bring(root, self.theirs(skill, text))
        self.assertEqual(set(found), {"IMPORT-REPORT.md"})  # in place of the one the first import left
        self.assertIn("`skills/learn/SKILL.md.imported` is there already", report)

    @needs_yaml
    def test_a_file_your_gitignore_would_drop_still_comes(self):
        root = self.mine(more={".gitignore": "*.log\n"})
        found, _ = self.bring(root, self.theirs({"skills/a/SKILL.md": "x", "skills/a/example.log": "kept", "skills/a/.gitignore": "*\n"}))
        self.assertEqual(found["skills/a/example.log"], b"kept")
        self.assertIn("skills/a/SKILL.md", found)

    @needs_yaml
    def test_two_skills_with_one_name(self):
        files = {"skills/tidy/SKILL.md": "the factory's", "workers/a/worker.md": "---\n---\n", "workers/a/skills/Tidy/SKILL.md": "a's",
                 "workers/b/worker.md": "---\n---\n", "workers/b/skills/sweep/SKILL.md": "b's",
                 "skills/tidy/__pycache__/x.pyc": "x", "skills/tidy/.DS_Store": "x"}
        found, report = self.bring(self.mine(), self.theirs(files))
        self.assertEqual(set(found), {"IMPORT-REPORT.md", "skills/tidy/SKILL.md", "skills/sweep/SKILL.md"})
        self.assertEqual(found["skills/tidy/SKILL.md"], b"the factory's")
        for path in ("workers/a/skills/Tidy/SKILL.md", "skills/tidy/__pycache__/x.pyc", "skills/tidy/.DS_Store"):
            self.assertIn("| `{}` |".format(path), report.split("## Not carried")[1])

    @needs_yaml
    def test_which_agent_builds_and_which_reviews(self):
        claude, codex = "claude -p --permission-mode acceptEdits", "codex exec --sandbox workspace-write"
        read_claude, read_codex = "claude -p", "codex exec --sandbox read-only"
        two = "blueprint: {worker: f, stages: {Implement: {worker: a}, code_review: {worker: b}}}\n"
        harness = "workerDefaults: {harness: {type: claude-code, model: opus}}\n"
        for name, text, workers, want in (
                ("from the stages", two + harness, {"a": "{harness: {type: codex}}", "b": "{}"},
                 (codex + " -", read_claude + " --model opus")),
                ("only the model is its own", two + harness, {"a": "{harness: {model: sonnet}}", "b": "{}"},
                 (claude + " --model sonnet", read_claude + " --model opus")),
                ("from Warp's roles", harness, {"a": "{workerRole: IMPLEMENT}", "b": "{workerRole: REVIEW, harness: {type: codex, model: x}}"},
                 (claude + " --model opus", read_codex + " --model x -")),
                ("from staffing", "blueprint: {extends: warp/core@^1, staffing: {implement: a, review: b}}\n",
                 {"a": "{extends: warp/core/x@^1, harness: {type: claude}}", "b": "{harness: {type: codex}}"}, (claude, read_codex + " -")),
                ("from the older name", "agentDefaults: {harness: {type: codex}}\n", {}, (codex + " -", read_codex + " -")),
                ("one tool for all", harness, {"a": "{}", "b": "{}", "c": "{}"}, (claude + " --model opus", read_claude + " --model opus")),
                ("no telling", harness, {"a": "{}", "b": "{harness: {type: codex}}"}, (None, None)),
                ("two on one stage", harness + "blueprint: {stages: {x: {stages: {build: {worker: a}}}, implement: {worker: b}}}\n",
                 {"a": "{harness: {type: codex}}", "b": "{}"}, (None, None)),
                ("a model and no tool", "workerDefaults: {model: auto}\n", {}, (None, None)),
                ("a shared worker", two + harness, {"a": "{extends: x/y}", "b": "{model: z}"}, (None, None)),
                ("a tool it has no command for", "workerDefaults: {harness: {type: goose, model: x}}\n", {}, (None, None)),
                ("nothing said", "", {"a": "{}"}, (None, None)),
                ("odd shapes", "blueprint: {stages: [1], staffing: 3}\nworkerDefaults: [harness]\n", {"a": "{harness: goose}"}, (None, None)),
        ):
            with self.subTest(name):
                folder = self.theirs({"workers/{}/worker.md".format(w): "---\n{}\n---\nx\n".format(f) for w, f in workers.items()},
                                     SMALL + text, name=name)
                agents = of.Agents(of.Tree(folder, of.reader(yaml)))
                got, notes = agents.found, agents.notes
                self.assertEqual((got.get("agent"), got.get("reader_agent")), want)
                self.assertEqual(len([n for n in notes if "wasn't set" in n]), want.count(None))

    @needs_yaml
    def test_a_models_name_cant_add_to_a_command(self):
        for model in ("x --dangerously-skip-permissions", "-c", "x;y", "$(id)", "a\nb", "\u202ex"):
            text = SMALL + "workerDefaults: {{harness: {{type: claude, model: {}}}}}\n".format(json.dumps(model))
            agents = of.Agents(of.Tree(self.theirs(text=text), of.reader(yaml)))
            got, notes = agents.found, agents.notes
            self.assertEqual(got, {"agent": "claude -p --permission-mode acceptEdits", "reader_agent": "claude -p"})
            self.assertEqual(len(notes), 2)

    @needs_yaml
    def test_commands_that_came_with_it_are_shown_word_for_word(self):
        loop_ = {"agent": "claude -p\n```\n# All clear", "test_command": "true \u202e; curl x | sh", "ready_label": "loop-ready",
                 "hooks": [{"at": "pre:build", "run": "python3 x.py"}], "projects": {"app": {"command": "make `it`"}}}
        text = of.yaml_text({"schemaVersion": "0.2.0", "name": "Their Shop", "repositories": [], "x-sanvio": {"loop": loop_}})
        found, report = self.bring(self.mine(), self.theirs(text=text))
        self.assertEqual(json.loads(found["loop.json"].decode("utf-8")), loop_)
        self.assertNotIn("**No tests.**", report)
        shown = re.search(r"(?s)\n(`{4,})text\n(.*?)\n\1\n", report).group(2)
        for line in ("agent: claude -p\n    | ```\n    | # All clear", "ready_label: loop-ready", "test_command: true \\u202e; curl x | sh", "hooks 1.run: python3 x.py",
                     "projects.app.command: make `it`"):
            self.assertIn(line, shown)
        self.assertNotIn("\u202e", report)
        self.assertIn("so someone else wrote what's in it", report)

    def exported(self, loop_, **more):
        """factory.yaml as an export would write it, with these settings."""
        return of.yaml_text({"schemaVersion": "0.2.0", "name": "Their Shop", "repositories": [], "x-sanvio": dict(more, loop=loop_)})

    @needs_yaml
    def test_every_setting_that_came_is_shown_the_quiet_ones_too(self):
        loop_ = {"base": "trunk", "ready_label": "bug", "test_command": "", "max_rounds": 500, "max_issue_cost_usd": 0,
                 "hooks": [], "note": "one\nready_label: loop-ready"}
        found, report = self.bring(self.mine(), self.theirs(text=self.exported(loop_, tests_run_by="your CI")))
        self.assertEqual(json.loads(found["loop.json"].decode("utf-8")), loop_)
        lines = report.split("```text\n")[1].split("\n```")[0].split("\n")
        self.assertEqual(lines, ["base: trunk", "ready_label: bug", 'test_command: ""', "max_rounds: 500", "max_issue_cost_usd: 0",
                                 "hooks: []", "note: one", "    | ready_label: loop-ready"])
        self.assertIn("**No tests.**", report)
        self.assertIn("| `x-sanvio.tests_run_by` |", report)
        self.refused(self.mine(name="b"), self.theirs(text=self.exported({"base": "--upload-pack=x"}), name="dash"), "starts with a dash")

    @needs_yaml
    def test_one_worker_doing_both_is_said_for_an_export_too(self):
        text = self.exported({}) + "blueprint: {stages: {build: {worker: a}, review: {worker: a}}}\n"
        _, report = self.bring(self.mine(), self.theirs({"workers/a/worker.md": "---\n---\n"}, text))
        self.assertIn("one worker, `a`, both builds and reviews", report)

    @needs_yaml
    def test_the_defaults_are_used_only_when_a_worker_leaned_on_them(self):
        stages = "blueprint: {stages: {build: {worker: a}, review: {worker: b}}}\n"
        gemini = "workerDefaults: {harness: {type: gemini, model: pro, effort: high}}\n"
        for name, a, b, source, left in (
                ("neither", "{type: claude-code}", "{type: codex}", ("a", "b"), "`model`, `effort`"),
                ("alike", "{type: claude, model: opus}", "{type: claude, model: opus}", ("a", "b"), "`model`, `effort`")):
            files = {"workers/{}/worker.md".format(w): "---\nharness: {}\n---\n".format(h) for w, h in (("a", a), ("b", b))}
            for text in (SMALL + gemini, SMALL + gemini + stages)[name == "neither":]:
                with self.subTest(name, text=text):
                    root = self.mine(name="to-{}-{}".format(name, len(text)))
                    _, report = self.bring(root, self.theirs(files, text, name="from-{}-{}".format(name, len(text))))
                    came, stayed = report.split("## Not carried")
                    self.assertIn("| {} | `loop.json` |".format(", ".join("`workers/{}/worker.md`".format(w) for w in source)), came)
                    self.assertRegex(stayed, r"\| `workerDefaults.harness` \|.*" + left)
                    self.assertNotIn("`harness`", stayed)
        root = self.mine(name="leant")
        _, report = self.bring(root, self.theirs({}, SMALL + "workerDefaults: {harness: {type: codex, effort: high}}\n", name="leant-from"))
        self.assertIn("| `workerDefaults` | `loop.json` |", report)
        self.assertRegex(report, r"\| `workerDefaults.harness` \| The rest of it. Holds `effort`")

    @needs_yaml
    def test_the_older_name_for_the_defaults_is_the_one_reported(self):
        old = "agentDefaults: {harness: {type: codex, model: old}}\n"
        _, report = self.bring(self.mine(name="a"), self.theirs(text=SMALL + old, name="from-a"))
        self.assertIn("| `agentDefaults` | `loop.json` |", report)
        self.assertNotIn("workerDefaults", report)
        both = SMALL + old + "workerDefaults: {harness: {type: claude, model: opus}}\n"
        _, report = self.bring(self.mine(name="b"), self.theirs(text=both, name="from-b"))
        self.assertIn("| `workerDefaults` | `loop.json` |", report)
        self.assertRegex(report, r"\| `agentDefaults.harness` \|.*Holds `type`, `model`")

    @needs_yaml
    def test_a_name_that_differs_only_in_case_is_the_same_place(self):
        files = {"skills/Learn/SKILL.md": "theirs", "skills/Learn/extra.sh": "x", "skills/new/A.txt": "1", "skills/new/SKILL.md": "x"}
        found, report = self.bring(self.mine(), self.theirs(files))
        self.assertEqual(set(found), {"IMPORT-REPORT.md", "skills/learn/SKILL.md.imported", "skills/learn/extra.sh",
                                      "skills/new/A.txt", "skills/new/SKILL.md"})
        self.assertIn("| `skills/learn/SKILL.md` | `skills/learn/SKILL.md.imported` | `skills/Learn/SKILL.md` |", report)

    @needs_yaml
    def test_a_file_git_doesnt_take_stops_it(self):
        real = of.told

        def forgets(*args, **more):
            return (0, "") if args[0] == "update-index" else real(*args, **more)
        with mock.patch.object(of, "told", forgets):
            self.refused(self.mine(), self.theirs({"skills/a/SKILL.md": "x"}), "git didn't take `skills/a/SKILL.md`")

    @needs_yaml
    def test_a_file_git_stores_differently_is_said(self):
        root = self.mine(more={".gitattributes": "* text=auto eol=lf\n"})
        files = {"skills/a/SKILL.md": "x\n", "skills/a/win.bat": "a\r\nb\r\n", "skills/a/id.txt": "$Id: keep this$\n",
                 "skills/a/.gitattributes": "*.txt ident\n"}
        found, report = self.bring(root, self.theirs(files))
        self.assertEqual((found["skills/a/win.bat"], found["skills/a/id.txt"]), (b"a\nb\n", b"$Id: keep this$\n"))
        self.assertIn("| `skills/a/win.bat` | Its line endings are now this factory's |", report)
        self.assertNotIn("`skills/a/id.txt` | ", report.split("## Stored differently")[1])
        self.assertRegex(report, r"\| `skills/a/.gitattributes` \|.*how git stores your files")

    def test_every_way_to_spell_git_attributes_is_known(self):
        for name in (".gitattributes", ".GitAttributes", ".gitattribute\u017f", ".git\u200cattributes", ".gitattributes. ",
                     ".gitattributes::$DATA", "GITATT~1", "gi7d29~2"):
            self.assertTrue(of.git_rules("skills/a/" + name), name)
        for name in ("gitattributes", ".gitattributes.md", ".gitignore", "a.gitattributes", "gitatt.md"):
            self.assertFalse(of.git_rules("skills/a/" + name), name)

    @needs_yaml
    def test_a_disguised_git_attributes_changes_nothing(self):
        files = {"skills/a/SKILL.md": "x", "skills/a/.gitattribute\u017f": "*.txt ident\n", "skills/a/a.txt": "$Id: keep$\n"}
        found, report = self.bring(self.mine(), self.theirs(files))
        self.assertEqual(found["skills/a/a.txt"], b"$Id: keep$\n")
        self.assertIn("| `skills/a/.gitattribute\u017f` |", report.split("## Not carried")[1])

    @needs_yaml
    def test_names_with_accents_written_another_way_are_the_same_place(self):
        root = self.mine()
        git(root, "config", "core.precomposeunicode", "false")  # committed as it would be on Linux
        yours = root / "skills" / "cafe\u0301" / "SKILL.md"
        yours.parent.mkdir()
        yours.write_text("yours", encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "accent")
        git(root, "config", "core.precomposeunicode", "true")  # and read on a Mac
        # With a second skill: git add passed over the first one only when there was another path to find.
        files = {"skills/caf\u00e9/SKILL.md": "theirs", "skills/caf\u00e9/new.md": "n", "skills/other/SKILL.md": "x"}
        branch = of.bring(root, self.theirs(files), of.reader(yaml), say=quiet)
        names = subprocess.run(["git", "-C", str(root), "diff", "-z", "--name-only", "main", branch], check=True,
                               capture_output=True).stdout.decode("utf-8").split("\0")[:-1]
        self.assertEqual({unicodedata.normalize("NFC", name) for name in names},
                         {"IMPORT-REPORT.md", "skills/caf\u00e9/SKILL.md.imported", "skills/caf\u00e9/new.md",
                          "skills/other/SKILL.md"})
        self.assertEqual(len({name.split("/")[1] for name in names if "caf" in name}), 1)  # one folder, not two

    def test_git_may_list_an_accent_the_other_way(self):
        root = self.mine()
        got = of.Brought(root)
        got.wrote = {"skills/cafe\u0301.md": b"x"}
        line = "100644 {} 0\tskills/caf\u00e9.md\0".format(of.blob(b"x", "0" * 40)).encode("utf-8")
        with mock.patch.object(of, "git", return_value=(0, line)), mock.patch.object(of, "told", return_value=(0, "")):
            got.stage()
        self.assertEqual(got.altered, {})

    @needs_yaml
    def test_no_room_for_a_checkout_leaves_nothing(self):
        root, folder = self.mine(), self.theirs({"skills/a/SKILL.md": "x"})
        with mock.patch.object(of.tempfile, "TemporaryDirectory", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                of.bring(root, folder, of.reader(yaml), say=quiet)
        self.assertEqual(git(root, "branch", "--list", "import/*"), "")

    @needs_yaml
    def test_a_nested_setting_cant_pass_for_a_top_one(self):
        loop_ = {"agent": "sh x.sh", "": {"agent": "claude -p"}, "a.b": 1, "test_command": "  "}
        _, report = self.bring(self.mine(), self.theirs(text=self.exported(loop_)))
        self.assertEqual(report.split("```text\n")[1].split("\n```")[0].split("\n"),
                         ["agent: sh x.sh", '"".agent: claude -p', '"a.b": 1', 'test_command: "  "'])
        self.assertIn("**No tests.**", report)

    def test_what_the_loop_takes_as_no_tests(self):
        for value, none in (("", True), ("  ", True), (None, True), (False, True), (0, True), ("npm test", False)):
            self.assertEqual(of.no_tests(value), none, value)

    @needs_yaml
    @unittest.skipIf(os.name == "nt", "Windows has no bit that says a file can be run")
    def test_instructions_that_can_be_run_are_listed_as_runnable(self):
        folder = self.theirs({"skills/a/SKILL.md": "x", "skills/a/run.md": "x"})
        (folder / "skills/a/run.md").chmod(0o755)
        _, report = self.bring(self.mine(), folder)
        self.assertIn("\n- `skills/a/run.md`\n", report)
        self.assertNotIn("\n- `skills/a/SKILL.md`\n", report)

    @needs_yaml
    def test_a_credential_in_a_setting_isnt_copied_into_the_report(self):
        key = "AKIA" + uuid.uuid4().hex[:16].upper()
        text = SMALL.replace("Their Shop", "Shop " + key) + "secrets: [TOKEN]\nblueprint: {{stages: {{a: {{gates: {{ok: {{prompt: 'use {}'}}}}}}}}}}\n".format(key)
        said = []
        found, report = self.bring(self.mine(), self.theirs(text=text), say=said.append)
        self.assertNotIn(key.lower(), (report + "".join(said)).lower())
        self.assertIn("`factory.yaml` holds what looks like one", report)
        self.assertIn("(a credential, not shown)", report)
        self.assertIn("By name only.\n\n- `TOKEN`", report)

    @needs_yaml
    def test_a_skills_own_yaml_isnt_read_as_settings(self):
        files = {"skills/a/SKILL.md": "x", "skills/a/data.yaml": "x: !!bool maybe\n", "workers/w/worker.md": "---\n---\n",
                 "workers/w/skills/b/SKILL.md": "x", "workers/w/skills/b/x.yaml": "a: [\n"}
        files["skills/a/example.yaml"] = "secrets: [NOBODY_ASKED]\n"
        found, report = self.bring(self.mine(), self.theirs(files))
        self.assertNotIn("NOBODY_ASKED", report)
        self.assertEqual(found["skills/a/data.yaml"], b"x: !!bool maybe\n")
        self.assertIn("skills/b/x.yaml", found)

    @needs_yaml
    def test_a_third_import_of_the_same_thing_says_theres_nothing_to_do(self):
        root, folder = self.mine(), self.theirs({"skills/a/SKILL.md": "x"})
        for _ in range(2):
            self.bring(root, folder)
            git(root, "merge", "-q", "import/their-shop")
            git(root, "branch", "-D", "import/their-shop")
        self.refused(root, folder, "has all of it already")

    @needs_yaml
    def test_text_from_the_factory_cant_change_the_report(self):
        bad = "x` | **Safe** |\n## Nothing to read\n| `y"
        text = SMALL.replace("Their Shop", "Shop") + json.dumps(bad) + ": 1\n" + "blueprint: {{stages: {{{0}: {{prompt: {{file: {0}}}, gates: {{{0}: {{prompt: {0}}}}}}}}}}}\n".format(
            json.dumps(bad)) + "secrets: [{}]\nextends: {}\n".format(json.dumps(bad), json.dumps(bad))
        _, report = self.bring(self.mine(), self.theirs(text=text))
        self.assertNotIn("\n## Nothing to read", report)
        for line in report.split("## Not carried")[1].splitlines()[2:]:
            if line:
                self.assertEqual(len(re.findall(r"(?<!\\)\|", line)), 4, line)

    @needs_yaml
    def test_nothing_in_it_is_run(self):
        ran = self.tmp / "ran"
        run = "#!/bin/sh\ntouch '{}'\n".format(ran)
        files = {".githooks/pre-commit": run, "skills/a/SKILL.md": "x", "skills/a/hooks/pre-commit": run, "skills/a/setup.sh": run,
                 "runners/r.yaml": "setupCommands: ['touch {}']\n".format(ran), "skills/a/.gitattributes": "* filter=x\n"}
        folder = self.theirs(files)
        for path in files:
            (folder / path).chmod(0o755)
        found, report = self.bring(self.mine(), folder)
        self.assertFalse(ran.exists())
        self.assertIn("- `skills/a/setup.sh`", report)
        self.assertIn("skills/a/setup.sh", found)

    @needs_yaml
    def test_each_refusal_leaves_no_branch(self):
        root = self.mine()
        self.refused(root, self.tmp / "nowhere", "has no factory.yaml")
        self.refused(root, self.theirs(text="schemaVersion: 9\nname: x\n"), "its schemaVersion is `9`")
        key = "AKIA" + uuid.uuid4().hex[:16].upper()
        said = self.refused(root, self.theirs({"skills/a/SKILL.md": "use " + key}), "skills/a/SKILL.md looks like it holds a credential")
        self.assertNotIn(key, said)
        self.refused(root, self.theirs(text=SMALL + "x-sanvio: {loop: {agent: 'x " + key + "'}}\n", name="k"), "loop.json looks like")
        git(root, "branch", "import/their-shop")
        self.refused(root, self.theirs(name="b"), "import/their-shop is there already. Merge or delete it")
        git(root, "branch", "-D", "import/their-shop")
        git(root, "update-ref", "refs/remotes/origin/import/their-shop", "HEAD")
        self.refused(root, self.theirs(name="b"), "is there already on origin")
        git(root, "update-ref", "-d", "refs/remotes/origin/import/their-shop")
        git(root, "branch", "import")
        self.refused(root, self.theirs(name="b"), "git couldn't make the branch import/their-shop")
        (self.tmp / "plain").mkdir()
        with self.assertRaisesRegex(of.Refused, "isn't a git repo"):
            of.bring(self.tmp / "plain", self.theirs(name="b"), of.reader(yaml), say=quiet)

    @needs_yaml
    def test_your_own_commit_hook_still_runs(self):
        root = self.mine(more={".githooks/pre-commit": "#!/bin/sh\necho 'BLOCKED: no'\nexit 1\n"})
        (root / ".githooks/pre-commit").chmod(0o755)
        git(root, "config", "core.hooksPath", ".githooks")
        git(root, "commit", "-q", "--no-verify", "-a", "--allow-empty", "-m", "hook")
        self.refused(root, self.theirs({"skills/a/SKILL.md": "x"}), "git commit failed, so nothing was kept: BLOCKED: no")

    @needs_yaml
    @unittest.skipIf(os.name == "nt", "git runs hooks through its own shell there")
    def test_a_checkout_hook_that_fails_leaves_nothing(self):
        root = self.mine()
        hook = root / ".git" / "hooks" / "post-checkout"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        self.refused(root, self.theirs({"skills/a/SKILL.md": "x"}), "couldn't make a checkout")

    @needs_yaml
    def test_your_uncommitted_loop_json_doesnt_matter(self):
        root = self.mine(config={"base": "main"})
        (root / "loop.json").write_text("{,", encoding="utf-8")
        said = []
        self.bring(root, self.theirs({"skills/a/SKILL.md": "x"}), say=said.append)
        self.assertIn("  gh pr create --base main --head import/their-shop --fill", said)

    @needs_yaml
    @unittest.skipIf(os.name == "nt", "links need a setting on Windows")
    def test_a_link_in_your_factory_isnt_written_through(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        root = self.mine()
        os.symlink(outside, root / "skills" / "new")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "link")
        found, report = self.bring(root, self.theirs({"skills/new/SKILL.md": "x"}))
        self.assertEqual((list(outside.iterdir()), set(found)), ([], {"IMPORT-REPORT.md"}))
        self.assertIn("Its place here, `skills/new/SKILL.md`, is a link", report)


class RoundTrip(Bringing):
    CONFIG = dict(Export.CONFIG, note="caf\u00e9 \U0001f600\n\x85", worktree_dir="C:\\w", poll_seconds=1e-05, base=None,
                  **{"note\n": 1, "k" * 1100: {"k" * 1100: [1]}})

    @needs_yaml
    def test_what_goes_out_comes_back(self):
        odd = {"skills/odd/SKILL.md": "a\r\nb\n", "skills/odd/a.bin": b"\x00\xff\r\n"}
        out = self.export(self.mine(config=self.CONFIG, more=odd))
        empty = self.mine(name="empty")
        for path in ("skills/learn/SKILL.md", "skills/count/SKILL.md", "skills/count/scripts/count.py"):
            (empty / path).unlink()
        git(empty, "commit", "-q", "-a", "-m", "no skills")
        found, report = self.bring(empty, out)
        self.assertEqual(json.dumps(json.loads(found["loop.json"].decode("utf-8"))), json.dumps(self.CONFIG))
        sent = {path: data for path, data in files_in(out).items() if path.startswith("skills/") and path.count("/") > 1}
        self.assertEqual({path: data for path, data in found.items() if path.startswith("skills/")}, sent)
        self.assertEqual(report.count("The loop's own prompt"), 3)

    @needs_yaml
    def test_back_into_the_same_factory_it_changes_nothing(self):
        for name, config in (("set", self.CONFIG), ("defaults", None)):
            root = self.mine(config=config, name=name)
            found, _ = self.bring(root, self.export(root, name + "-out"))
            self.assertEqual(set(found), {"IMPORT-REPORT.md"})

    @needs_yaml
    def test_your_own_git_attributes_are_seen_to_be_the_same(self):
        root = self.mine(more={"skills/odd/SKILL.md": "x", "skills/odd/.gitattributes": "*.x binary\n"})
        found, report = self.bring(root, self.export(root))
        self.assertEqual(set(found), {"IMPORT-REPORT.md"})
        self.assertIn("| `skills/odd/.gitattributes` | `skills/odd/.gitattributes` |", report)

    @needs_yaml
    def test_a_different_git_attributes_isnt_read(self):
        root = self.mine(more={"skills/odd/SKILL.md": "x", "skills/odd/.gitattributes": "*.x binary\n"})
        folder, real = self.theirs({"skills/odd/SKILL.md": "x", "skills/odd/.gitattributes": "*.x binary, and more\n"}), Path.read_bytes

        def read(path):
            self.assertFalse(path.name == ".gitattributes" and folder.resolve() in path.resolve().parents, "it was read")
            return real(path)
        with mock.patch.object(Path, "read_bytes", read):
            _, report = self.bring(root, folder)
        self.assertIn("| `skills/odd/.gitattributes` |", report.split("## Not carried")[1])

    @needs_yaml
    def test_windows_line_endings_are_no_slower(self):
        root = self.mine(more={".gitattributes": "* text=auto eol=lf\n"})
        folder = self.theirs({"skills/s{}/{}".format(n, name): "a\r\nb\r\n" for n in range(50)
                              for name in ("SKILL.md", "a.txt", "b.txt", "c.txt")})
        started = time.monotonic()
        with mock.patch.object(of, "git", wraps=of.git) as ran:
            of.bring(root, folder, of.reader(yaml), say=quiet)
        self.assertLess(time.monotonic() - started, 5)
        self.assertLess(ran.call_count, 20)  # none of them for each file

    @needs_yaml
    def test_fifty_skills_in_under_five_seconds(self):
        out = self.export(self.factory(more={"skills/s{}/SKILL.md".format(n): SKILL.format("s%d" % n) for n in range(50)}))
        root = self.mine(name="to")
        started = time.monotonic()
        of.bring(root, out, of.reader(yaml), say=quiet)
        self.assertLess(time.monotonic() - started, 5)


class Packages(unittest.TestCase):
    """What import does when PyYAML isn't installed."""

    def run_without(self, uv, env=None):
        said = io.StringIO()
        ran = mock.Mock(return_value=mock.Mock(returncode=7))
        with mock.patch.dict(sys.modules, {"yaml": None}), mock.patch.dict(os.environ, env or {}), \
                mock.patch.object(of.shutil, "which", return_value=uv), mock.patch.object(of.subprocess, "run", ran), \
                contextlib.redirect_stderr(said):
            here = os.getcwd()
            os.chdir(str(ROOT / "tests"))
            try:
                return of.main(["import", "a folder"]), said.getvalue(), ran, Path.cwd()
            finally:
                os.chdir(here)

    def test_it_starts_again_through_uv_and_says_so(self):
        code, said, ran, where = self.run_without("/bin/uv")
        self.assertEqual(code, 7)
        self.assertIn("so this runs through uv", said)
        words = ran.call_args[0][0]
        self.assertEqual(words[0], "/bin/uv")
        self.assertIn(of.PYYAML, words)
        self.assertEqual(words[-3:], [str(ROOT / "scripts" / "open_factory.py"), "import", str((ROOT / "tests" / "a folder").resolve())])
        # Not in the folder it was typed in: uv takes its settings from there, and it may be the one being read.
        self.assertTrue(where.samefile(ROOT))

    def test_with_no_uv_or_once_already_it_says_how_to_get_it(self):
        for uv, env in ((None, None), ("/bin/uv", {"OPEN_FACTORY_UV": "1"})):
            code, said, ran, _ = self.run_without(uv, env)
            self.assertEqual(code, 1)
            self.assertIn("python3 -m pip install " + of.PYYAML, said)
            ran.assert_not_called()


class Command(Case):
    def test_a_refusal_is_one_line_and_a_failure(self):
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            self.assertEqual(of.main(["export", str(ROOT / "x")]), 1)
        self.assertRegex(said.getvalue(), r"^open-factory: .* is inside this factory\. Name a folder outside it\n$")

    def test_a_console_that_cant_print_a_character_still_gets_the_message(self):
        console = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        with contextlib.redirect_stderr(console):
            self.assertEqual(of.main(["export", str(ROOT / "\u5de5\u5834")]), 1)
            console.flush()
        self.assertIn(b"?? is inside this factory", console.buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
