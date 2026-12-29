#!/usr/bin/env python3
"""Write this factory out in the Open Factory Spec's format, or read one in (SPEC-002 in the skeleton).

    ./factory open-factory export ../acme-factory    # a new folder outside this factory
    ./factory open-factory import ../their-factory   # onto a branch of its own, import/<its name>

The Open Factory Spec is a public file format for a software factory (github.com/warpdotdev/open-factory-spec, MIT).
Export writes version 0.2.0: factory.yaml, workers/, stages/ and skills/, with this factory's loop.json settings under
x-sanvio, which other tools ignore. EXPORT-REPORT.md says what each of those means here and what was left out.

Import reads 0.2.0, and the v1alpha1 that Warp Factories writes. It carries the skills, and which agent and model
build and review. IMPORT-REPORT.md lists everything else by taking away what was used, so a part of the format this
script has never heard of is listed too. A factory being read is someone else's: nothing in it is run.

Neither changes your checkout, pushes, or opens a pull request. Python 3.9+. Export is standard library only; import
needs PyYAML, and fetches it through uv when it isn't installed. docs/open-factory.md has more.
"""
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import loop  # noqa: E402 (this factory's own: its default settings and its prompts, so an export says what runs)

VERSION = "0.2.0"
READS = {VERSION: "the open format", "v1alpha1": "Warp Factories' own version", "v1alpha2": "Warp Factories' own version"}
PYYAML = "pyyaml==6.0.3"
MOST_FILES = 20000  # past this, the folder named is probably not a factory's
MOST_BYTES = 5 * 1000 * 1000  # one file of a skill
MOST_YAML = 1000 * 1000
MOST_TOTAL = 100 * 1000 * 1000  # every skill together
MOST_VALUES = 50000  # in one YAML file, repeats counted, so a small file can't unfold into a huge one
MOST_TEXT = 2 * MOST_YAML  # the same, for the text in it
# What the format calls the agents this factory's guides cover. gemini is one other factories use.
HARNESSES = {"claude": "claude-code", "codex": "codex", "gemini": "gemini"}

# The same two checks as .githooks/pre-commit, so nothing leaves that a commit would refuse.
SECRET_NAME = re.compile(r"(^|/)(\.env(\.[^/]*)?|[^/]*\.pem|[^/]*\.key|id_rsa[^/]*)$")
SECRET_TEXT = re.compile(rb"AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----")

# What each of the loop's settings means, for someone whose tool has never seen one.
MEANS = {
    "agent": "The command that builds",
    "reader_agent": "The command that plans and reviews, in a new session each time",
    "test_command": "The tests. The loop runs them itself, so an agent can't grade its own work",
    "base": "The branch each issue is built from and its pull request goes to",
    "tracker": "Where issues come from",
    "code_host": "Where pull requests go",
    "fields": "Custom fields from the tracker that go into the ticket",
    "ready_label": "The label that puts an issue on the loop",
    "blocked_label": "The label the loop puts on an issue it gave up on",
    "max_rounds": "How many times it builds and reviews before it gives up",
    "max_issue_cost_usd": "Dollars one issue may spend before the loop stops it. 0 is no limit",
    "stop_on_unknown_cost": "Whether an issue with a limit stops when an agent's cost can't be known",
    "cost": "What estimates the cost of an agent that reports none",
    "modes": "How much each extension may do without a person",
    "guarded": "More files that a person has to look at when they change",
    "agent_timeout": "Seconds one agent session may take",
    "test_timeout": "Seconds the tests may take",
    "poll_seconds": "Seconds between looks for a new issue",
    "log_level": "How much the log holds",
    "log_sessions": "Whether sessions a person holds are logged too",
    "stop_on_block": "Whether one blocked issue stops the loop taking others",
    "hooks": "Your own commands, run before, during and after the loop's steps",
    "worktree_dir": "The folder the builds happen in",
    "egress_allow": "Hosts the loop's container may reach",
    "pre_commit": "Whether the setup check asks for the pre-commit hook",
}
# What's at the top of a factory and has no place in the format, by its first folder or its name.
LEFT_OUT = {
    "AGENTS.md": "The rules every session reads. Another tool may read it from the repo itself",
    "CLAUDE.md": "Points Claude Code at AGENTS.md",
    "steering": "Your standing rules. Copy what matters into a worker's prompt",
    "agents": "Agents a person hands work to. The loop's own reviewer is workers/reviewer",
    "gates": "Checks on finished work",
    ".githooks": "The check before each commit. The format's hooks are the agent's, not git's",
    ".github": "The checks on GitHub",
    ".devcontainer": "The container the loop can run in. A runner is the nearest thing",
    "scripts": "The loop and its tools. The other tool brings its own",
    "factory.json": "Which extensions are on",
    "extensions": "Where extensions come from",
    "company": "Never read",
    "projects": "Never read",
}


class Refused(Exception):
    """Why nothing was written, in words for the person who ran it."""


def git(*args, cwd=None):
    """(exit code, stdout as bytes). What git says on stderr can hold the remote's address, so it isn't kept."""
    done = subprocess.run(["git"] + list(args), cwd=str(cwd) if cwd else None, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    return done.returncode, done.stdout


def tracked(root, *paths):
    """{path: its git mode} for every file git tracks under paths, or everywhere."""
    code, out = git("ls-files", "-s", "-z", "--", *paths, cwd=root)
    if code != 0:
        raise Refused("{} isn't a git repo, or git isn't installed".format(root))
    found = {}
    for line in out.split(b"\0"):
        if line:
            about, path = line.split(b"\t", 1)
            found[os.fsdecode(path)] = about.split()[0].decode("ascii")
    return found


def check_secrets(files):
    """Refuse when a file in {path: bytes} is one the pre-commit hook would stop."""
    found = sorted(path for path, data in files.items() if SECRET_NAME.search(path) or SECRET_TEXT.search(data))
    if found:
        raise Refused("{} looks like it holds a credential. Take it out, and run this again".format(", ".join(found)))


# -- YAML and Markdown, written -----------------------------------------------

PLAIN_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
NOT_PLAIN = {"y", "n", "yes", "no", "on", "off", "true", "false", "null"}  # YAML reads these as something else
HARD = re.compile("[\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff\ud800-\udfff]")  # legal in JSON's quotes, not in YAML's


def quoted(text):
    return HARD.sub(lambda m: "\\u{:04x}".format(ord(m.group())), json.dumps(text, ensure_ascii=False))


def scalar(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return ".nan" if value != value else ".inf" if value > 0 else "-.inf"
        text = repr(value)
        return text if "." in text or "e" not in text else text.replace("e", ".0e")
    return quoted(value)


def to_yaml(value, indent=0):
    """value, made of dicts, lists, strings, numbers, booleans and None, as YAML lines. Every string is quoted."""
    pad = "  " * indent
    lines = []
    if isinstance(value, dict):
        for key, inner in value.items():
            name = key if PLAIN_KEY.fullmatch(key) and key.lower() not in NOT_PLAIN else quoted(key)
            if len(name) > 1000:  # YAML looks no further than 1024 characters for a key's colon, unless it's marked
                name = "? {}\n{}".format(name, pad)
            if isinstance(inner, (dict, list)) and inner:
                lines += ["{}{}:".format(pad, name)] + to_yaml(inner, indent + 1)
            else:
                lines.append("{}{}: {}".format(pad, name, flat(inner)))
        return lines
    for inner in value:
        if isinstance(inner, (dict, list)) and inner:
            under = to_yaml(inner, indent + 1)
            lines += [pad + "- " + under[0].lstrip(" ")] + under[1:]
        else:
            lines.append("{}- {}".format(pad, flat(inner)))
    return lines


def flat(value):
    return "{}" if isinstance(value, dict) else "[]" if isinstance(value, list) else scalar(value)


def yaml_text(value):
    return "\n".join(to_yaml(value)) + "\n"


UNSEEN = re.compile("[\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff\ufff9-\ufffb\ud800-\udfff]"
                    "|[\U000e0000-\U000e007f]")


SECRET_SHOWN = re.compile(r"AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)


def shown(text):
    """text with each character a reader couldn't see spelled out, so a report can't hide or reorder anything, and
    with no credential in it."""
    text = SECRET_SHOWN.sub("(a credential, not shown)", str(text))
    return UNSEEN.sub(lambda m: "\\u{:04x}".format(ord(m.group())), text)


def code(text, most=160):
    """text as inline code that fits a table cell and can't end early."""
    # A backslash before a pipe would undo the pipe's own, and split the cell.
    text = shown(text).replace("`", "'").replace("\\|", "\\u005c|").replace("|", "\\|")
    return "`{}`".format(text if len(text) <= most else text[:most].rstrip("\\") + "...") if text.strip() else "(empty)"


def table(heads, rows):
    return ["| {} |".format(" | ".join(heads)), "|{}|".format("---|" * len(heads))[:-1]] + [
        "| {} |".format(" | ".join(row)) for row in rows]


# -- export -------------------------------------------------------------------

def repository(address):
    """(owner, name) from a git remote's address, or None. Never the address: it can hold a token."""
    address = address.strip().rstrip("/")
    azure = (re.match(r"^[^/@]+@ssh\.dev\.azure\.com:v3/([^/]+)/([^/]+)/([^/]+)$", address)
             or re.match(r"^https://(?:[^/@]*@)?dev\.azure\.com/([^/]+)/([^/]+)/_git/([^/?#]+)$", address, re.I)
             or re.match(r"^https://(?:[^/@]*@)?([a-z0-9-]+)\.visualstudio\.com/(?:DefaultCollection/)?([^/]+)/_git/"
                         r"([^/?#]+)$", address, re.I))
    if azure:
        organisation, project, name = (unquote(part) for part in azure.groups())
        return "{}/{}".format(organisation, project), name
    usual = (re.match(r"^(?:https?|ssh|git)://(?:[^/@]*@)?[^/@:]+(?::\d+)?/([^@?#]+)/([^/@?#]+)$", address)
             or re.match(r"^(?:[^/@:]+@)?[A-Za-z0-9.-]{2,}:(?!/)([^@?#]+)/([^/@?#]+)$", address))
    if not usual:
        return None
    owner, name = usual.groups()
    name = name[:-len(".git")] if name.endswith(".git") else name
    return (owner, name) if name and all(part.strip() for part in owner.split("/")) else None


def harness(command):
    """(the harness entry for an agent command, whether the format has a name for it)."""
    try:
        words = loop.split_command(command) if isinstance(command, str) else []
    except ValueError:
        raise Refused("loop.json has an agent command with a quote that's never closed")
    program = loop.program_name(words) if words else ""
    model = ""
    for at, word in enumerate(words):
        if (word == "--model" or word == "-m" and program in ("codex", "gemini")) and at + 1 < len(words):
            model = words[at + 1]
        elif word.startswith("--model="):
            model = word[len("--model="):]
    known = program in HARNESSES
    if not known and not re.match(r"^[a-z0-9][a-z0-9._-]{0,39}$", program):
        program = "custom"
    return {"type": HARNESSES.get(program, program), "model": model}, known


def settings(root):
    """(what loop.json sets, None) when git tracks one. ({}, a note) when there's none, or it isn't tracked."""
    path = Path(root) / "loop.json"
    mode = tracked(root, "loop.json").get("loop.json")
    if mode is None:
        return {}, "`loop.json` isn't tracked by git, so its settings weren't written: commit it, and export again" \
            if path.exists() else None
    if mode not in ("100644", "100755") or path.is_symlink():
        raise Refused("loop.json is a link. Replace it with the file, then run this again")
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as why:
        raise Refused("loop.json can't be read: {}".format(why))
    if not isinstance(found, dict):
        raise Refused("loop.json isn't an object of settings")
    return found, None


def worker(about, role, body, runs):
    front = {"description": about, "workerRole": role, "harness": runs}
    return "---\n{}---\n{}\n".format(yaml_text(front), body).encode("utf-8")


def blueprint():
    """The loop's own steps, as stages. Its prompts are in stages/, as the loop sends them."""
    def stage(about, who, inputs, outputs, to, **more):
        return dict({"description": about, "worker": who, "inputs": inputs, "outputs": outputs}, **dict(more, to=to))

    return {
        "worker": "foreman", "start": {"to": "shape"},
        "stages": {
            "shape": stage("Write the smallest plan that would count as done", "planner",
                           "The ticket: its number, title and body", "The plan, as Markdown", "build",
                           prompt={"file": "stages/shape.md"}),
            "build": stage("Make the change in a checkout of its own", "builder",
                           "The issue's number, the plan, and the last round's review and test output if there was one",
                           "The change, and two lines saying what it is", "review",
                           prompt={"file": "stages/build.md"}),
            "review": stage("Read the change in a new session that edits nothing", "reviewer",
                            "The plan, the diff, and the tests' output and exit code",
                            "What's wrong, most important first, and a last line of VERDICT: PASS or VERDICT: FIX",
                            [{"stage": "build", "when": "The last line is VERDICT: FIX, or the tests failed"},
                             {"stage": "end", "when": "The last line is VERDICT: PASS, the tests passed, and a person "
                                                      "merged or closed the pull request"}],
                            prompt={"file": "stages/review.md"},
                            gates={"handoff": {
                                "when": "The last line is VERDICT: PASS and the tests passed",
                                "prompt": "The pull request is open. Read it, then merge it or close it. "
                                          "No agent merges.",
                                "outputs": "merged or closed"}}),
        }}


def prompts(tested):
    """{stage: the loop's prompt}, with a {name} where the loop puts each input."""
    return {
        "shape": loop.shape_prompt({"number": "{number}", "title": "{title}", "body": "{body}"}),
        "build": loop.build_prompt("{number}", "{plan}", "{review}", "{tests}"),
        "review": loop.review_prompt("{plan}", "{diff}", "{tests}", "{exit code}" if tested else None),
    }


def tree(root):
    """({path: bytes} for the whole export, the paths that keep their execute bit). Nothing is written."""
    root = Path(root)
    mine, untracked = settings(root)
    cfg = dict(loop.DEFAULTS, **mine)
    notes = [untracked] if untracked else []
    if git("diff", "--quiet", "HEAD", "--", "skills", "loop.json", cwd=root)[0] != 0:
        notes.append("Your skills or `loop.json` have changes you haven't committed. This holds them as they are now")
    files, runnable = {}, set()
    for path, mode in tracked(root, "skills").items():
        if mode not in ("100644", "100755"):
            notes.append("{} is a link, so it wasn't written".format(code(path)))
            continue
        try:
            files[path] = (root / path).read_bytes()
        except OSError:
            notes.append("{} is tracked but isn't in this checkout, so it wasn't written".format(code(path)))
            continue
        if mode == "100755":
            runnable.add(path)
    if runnable and os.name == "nt":
        notes.append("{} of your scripts could be run directly, and Windows can't mark them so".format(len(runnable)))
    check_secrets(dict(files, **{"loop.json": json.dumps(mine, ensure_ascii=False).encode("utf-8", "replace")}))

    found = repository(os.fsdecode(git("config", "--get", "remote.origin.url", cwd=root)[1]))
    if not found:
        notes.append("This factory's repo couldn't be read from its git remote, so `repositories` is empty: add its "
                     "owner and name")
    builds, known_builder = harness(cfg["agent"])
    reads, known_reader = harness(cfg["reader_agent"])
    for key, runs, known in (("agent", builds, known_builder), ("reader_agent", reads, known_reader)):
        if not known:
            notes.append("`{}` runs {}, which the format has no usual name for, so another tool may not know it".format(
                key, code(runs["type"])))
    host = cfg["code_host"] if isinstance(cfg["code_host"], str) and cfg["code_host"].strip() else "github"
    files["factory.yaml"] = ("# Written by Sanvio Factory's open-factory extension. EXPORT-REPORT.md says what didn't "
                             "fit.\n" + yaml_text({
                                 "schemaVersion": VERSION, "name": found[1] if found else root.resolve().name or "factory",
                                 "codeForges": [host],
                                 "repositories": [{"owner": found[0], "name": found[1]}] if found else [],
                                 "workerDefaults": {"harness": builds}, "blueprint": blueprint(),
                                 "x-sanvio": {"tests_run_by": "loop", "loop": mine}})).encode("utf-8")
    for name, about, role, runs, body in (
            ("foreman", "Takes one issue at a time through the stages", "foreman", builds,
             "Take the lowest-numbered open issue labelled {} through the stages in order. Never merge.".format(
                 cfg["ready_label"])),
            ("planner", "Plans, and edits nothing", "spec", reads, "Plan the change. Don't edit any file."),
            ("builder", "Makes the change", "implement", builds, "Make the change the plan asks for, and no more."),
            ("reviewer", "Reviews in a new session, and edits nothing", "review", reads,
             "Review the change against its plan. You didn't write it. Don't edit any file.")):
        files["workers/{}/worker.md".format(name)] = worker(about, role, body, runs)
    tested = not no_tests(cfg["test_command"])
    for name, text in prompts(tested).items():
        files["stages/{}.md".format(name)] = text.encode("utf-8")
    files["EXPORT-REPORT.md"] = export_report(root, mine, tested, notes).encode("utf-8")
    return files, runnable


def no_tests(command):
    """Whether the loop would take this test_command as none at all."""
    return not str(command or "").strip()


def export_report(root, mine, tested, notes):
    out = ["# What this export holds", "",
           "Written by Sanvio Factory's `open-factory` extension, as Open Factory Spec {}. Read it before you share or "
           "run the export.".format(VERSION), ""]
    if notes:
        out += ["## Look at these first", ""] + ["- " + note + "." for note in notes] + [""]
    out += ["## What changes in another tool", "",
            "- **" + ("The loop runs the tests here, not an agent.** Another tool has no such step, so there an agent "
                      "would run them, or nobody. Add it to that tool's own checks." if tested else
                      "No tests run here.** `test_command` is empty, so the reviewer is the only check."),
            "- **A person merges.** That's the `handoff` gate on the `review` stage.",
            "- **The reviewer starts from nothing each time.** Keep it a different worker from the builder.",
            "- **The prompts have blanks**, such as `{plan}`, that the loop fills in. Another tool may not.", "",
            "## Settings only Sanvio reads", "",
            "In `factory.yaml` under `x-sanvio`. Other tools ignore them, and importing this back restores them. A "
            "command there can hold a password or a key: check before you share it.", ""]
    if mine:
        out += table(("Setting", "What it means"), [
            (code(key), MEANS.get(key, "Not one of the loop's own settings. An extension's, or yours")) for key in mine])
    else:
        out += ["None: this factory uses the defaults."]
    out += ["", "The rest are at their defaults:", ""]
    out += table(("Setting", "Default", "What it means"), [
        (code(key), code(json.dumps(value)), MEANS.get(key, "One of the loop's own settings"))
        for key, value in loop.DEFAULTS.items() if key not in mine])
    left = sorted({path.split("/")[0] for path in tracked(root)} - {"skills", "loop.json"})
    out += ["", "## Left out", ""] + table(("Part", "Why"), [
        (code(name), LEFT_OUT.get(name, "The format has no place for it")) for name in left])
    return "\n".join(out) + "\n"


def export(root, folder, say=print):
    """Write the export to folder, a new or empty one outside the factory. Everything is made before anything is
    written, so a refusal leaves nothing."""
    root, folder = Path(root).resolve(), Path(folder).expanduser().resolve()
    if folder == root or root in folder.parents:
        raise Refused("{} is inside this factory. Name a folder outside it".format(folder))
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise Refused("{} is there already and isn't an empty folder, so nothing was written".format(folder))
    files, runnable = tree(root)
    for path, data in sorted(files.items()):
        to = folder / path
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes(data)
        if path in runnable:
            to.chmod(to.stat().st_mode | 0o111)
    skills = len({path.split("/")[1] for path in files if re.match(r"^skills/[^/]+/SKILL\.md$", path)})
    say("Wrote {}: {} skill{}, 4 workers and 3 stages, as Open Factory Spec {}.".format(
        folder, skills, "" if skills == 1 else "s", VERSION))
    say("Read {} next: it says what another tool won't do the same way.".format(folder / "EXPORT-REPORT.md"))
    return folder


# -- reading someone else's factory --------------------------------------------

def reader(yaml):
    """A function from YAML text to plain values: dicts with text keys, lists, text, numbers, booleans and None. It
    refuses a repeated key, as the format asks, and anything that would build another kind of object."""
    class Strict(yaml.SafeLoader):
        pass

    def mapping(self, node):
        found = {}
        for key_node, value_node in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                raise Refused("it merges settings with <<, which this can't read")
            if not isinstance(key_node, yaml.ScalarNode):
                raise Refused("a setting's name isn't text")
            if key_node.value in found:  # the name as written, so on: stays "on"
                raise Refused("{} is there twice".format(code(key_node.value)))
            found[key_node.value] = self.construct_object(value_node, deep=True)
        return found

    def no(self, node):
        raise Refused("it holds a value of a kind the format doesn't use")

    Strict.add_constructor("tag:yaml.org,2002:map", mapping)
    Strict.add_constructor("tag:yaml.org,2002:timestamp", lambda self, node: node.value)
    for kind in ("binary", "omap", "pairs", "set"):
        Strict.add_constructor("tag:yaml.org,2002:" + kind, no)

    def count(value, left, depth=0):
        """left, as [values, characters], less what value holds."""
        left[0] -= 1
        if isinstance(value, dict):
            left[1] -= sum(map(len, value))
        elif isinstance(value, str):
            left[1] -= len(value)
        if min(left) < 0 or depth > 100 or isinstance(value, int) and value.bit_length() > 256:
            raise Refused("it's too big or too deep to be a factory's")
        for inner in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
            count(inner, left, depth + 1)

    def read(text):
        try:
            found = yaml.load(text, Loader=Strict)  # a SafeLoader, above
            count(found, [MOST_VALUES, MOST_TEXT])
            return found
        except yaml.YAMLError as why:
            mark = getattr(why, "problem_mark", None)
            raise Refused("it isn't YAML this can read{}".format(", at line {}".format(mark.line + 1) if mark else ""))
        except Refused:
            raise
        except Exception:  # PyYAML lets several kinds through on a value that isn't what its tag says
            raise Refused("it isn't YAML this can read")
    return read


def scan(folder):
    """(every file in the format's own folders, as sorted paths with forward slashes, the .git entries among them, and
    what else is at the top). The last two are never opened: a factory.yaml is often at the root of a whole code repo.
    A link in what's read refuses it all, since the format says not to follow one."""
    files, gits, others = [], [], []

    def failed(why):
        raise Refused("{} can't be read".format(code(os.path.relpath(why.filename, str(folder)))))

    for at, folders, names in os.walk(str(folder), followlinks=False, onerror=failed):
        for name in list(folders) + names:
            path = os.path.join(at, name)
            rel = Path(path).relative_to(folder).as_posix()
            if name.lower() == ".git":
                if name in folders:
                    folders.remove(name)
                if rel.lower() != ".git":
                    gits.append(rel)
                continue
            if at == str(folder) and kind_of(name) is None:
                if name in folders:
                    folders.remove(name)
                    name += "/"
                others.append(name)
                continue
            about = os.lstat(path)
            junction = getattr(about, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)
            if stat.S_ISLNK(about.st_mode) or junction:
                raise Refused("{} is a link. Replace it with what it points to, then run this again".format(code(rel)))
            if name in folders:
                continue
            if not stat.S_ISREG(about.st_mode):
                raise Refused("{} isn't an ordinary file".format(code(rel)))
            files.append(rel)
            if len(files) > MOST_FILES:
                raise Refused("{} holds more than {} files, too many for a factory".format(folder, MOST_FILES))
    return sorted(files), gits, sorted(others)


def text_of(path):
    """A text file, with every line ending as \\n."""
    if path.stat().st_size > MOST_YAML:
        raise Refused("it's over {} bytes".format(MOST_YAML))
    try:
        return path.read_bytes().decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        raise Refused("it isn't UTF-8 text")


def split_front(text):
    """(the YAML between a Markdown file's --- lines, what follows it)."""
    found = re.match(r"---[ \t]*\n(.*?)^---[ \t]*(?:\n|\Z)(.*)\Z", text, re.S | re.M)
    if not found:
        raise Refused("it doesn't start with settings between two --- lines")
    return found.groups()


def a_dict(value):
    return value if isinstance(value, dict) else {}


class Tree:
    """An Open Factory Spec folder, read and checked, with nothing decided about it yet."""

    def __init__(self, folder, read):
        self.folder = Path(folder).expanduser().resolve()
        if not (self.folder / "factory.yaml").is_file():
            raise Refused("{} has no factory.yaml. Name the folder that does".format(self.folder))
        self.files, self.gits, self.others = scan(self.folder)
        self.docs, self.unread, self.bodies, self.secretive = {}, {}, {}, []
        for path in self.files:
            kind = kind_of(path)
            if kind is None or not (path.endswith((".yaml", ".yml")) or path.endswith(kind.markdown)):
                continue
            if path.startswith("skills/") or path.startswith("workers/") and path.count("/") > 2:
                continue  # a skill's own files are carried or listed, never read as settings
            try:
                text = text_of(self.folder / path)
                if SECRET_SHOWN.search(text):
                    self.secretive.append(path)
                if path.endswith(".md"):
                    text, self.bodies[path] = split_front(text)
                found = read(text)
                if not isinstance(found, dict) and not (found is None and path.endswith(".md")):
                    raise Refused("it isn't a list of settings")
                self.docs[path] = found or {}
            except Refused as why:
                if path == "factory.yaml":
                    raise Refused("factory.yaml can't be used: {}".format(why))
                self.unread[path] = str(why)
        self.root = self.docs["factory.yaml"]
        self.version = self.root.get("schemaVersion")
        if not isinstance(self.version, str) or self.version not in READS:
            raise Refused("its schemaVersion is {}. This reads {}".format(
                code(self.version) if self.version is not None else "missing", ", ".join(READS)))
        self.name = self.root.get("name")
        if not isinstance(self.name, str) or not self.name.strip():
            raise Refused("factory.yaml has no name")
        self.slug = re.sub(r"[^a-z0-9]+", "-", SECRET_SHOWN.sub("", self.name).lower()).strip("-")[:40].strip("-") or "factory"
        self.workers = {path.split("/")[1]: self.docs[path] for path in self.docs
                        if re.match(r"^workers/[^/]+/worker\.md$", path)}
        self.stages = []  # (its place in factory.yaml, its name, itself), nested ones included
        self.collect("blueprint", a_dict(self.root.get("blueprint")))

    def collect(self, place, scope):
        for name, stage in a_dict(scope.get("stages")).items():
            here = "{}.stages.{}".format(place, name)
            self.stages.append((here, name, stage))
            self.collect(here, a_dict(stage))


class Kind:
    """What a file in a factory's folder is, and what a Sanvio factory has instead."""

    def __init__(self, what, instead, markdown=()):
        self.what, self.instead, self.markdown = what, instead, markdown


EVALS = "The `evals` extension tests the loop's reviewer"
KINDS = {
    "factory.yaml": Kind("The factory itself", ""),
    "workers": Kind("A worker", "The loop has a builder and a reviewer. Put lasting guidance in `steering/`", ("worker.md",)),
    "agents": Kind("A worker, in Warp's older layout", "Move it to `workers/` there, then import again"),
    "automations": Kind("Starts work by itself", "Label an issue `loop-ready`, and the loop takes it", ("automation.md",)),
    "runners": Kind("The machine work runs on", "The loop runs where you start it, or in `.devcontainer/`"),
    "scorers": Kind("Grades finished work", EVALS, ("scorer.md",)),
    "benchmarks": Kind("Measures the factory on set tasks", EVALS),
    "webhooks": Kind("Lets another service start work", "Nothing here listens for one"),
    "routers": Kind("Picks a model for each request", "Name one model in `agent`"),
    "imports": Kind("Parts shared from another repo", "Get that repo's files, and import those"),
    "settings": Kind("Settings shared with other factories", "Set what you need in `loop.json`"),
    "stages": Kind("A stage's prompt", "The loop's prompts are its own. Put what should last in `steering/`"),
    "skills": Kind("In `skills/`, and not part of a skill", "Copy it by hand if a skill needs it"),
    "warp-factory-component-exports.yaml": Kind("What this repo shares with other factories", "Nothing"),
    "EXPORT-REPORT.md": Kind("The report that came with an export", "Nothing"),
}


def kind_of(path):
    return KINDS.get(path.split("/")[0])


SETTINGS = {  # factory.yaml's own settings: what each is, and what a Sanvio factory has instead
    "description": ("What the factory is for", "Say it in your README"),
    "codeForges": ("Where the code is", "`code_host` in `loop.json`"),
    "repositories": ("The repos it works on", "The loop works the repo it's in. The `projects` extension adds others"),
    "secrets": ("The secrets it uses, by name", "Set them where the loop runs"),
    "mcpServers": ("Tools its agents can reach", "Add them to your agent's own settings"),
    "hooks": ("Checks its agents run as they work", "Your agent's own hooks. `hooks` in `loop.json` are the loop's"),
    "networkPolicy": ("What it may reach", "`egress_allow` in `loop.json`, for the container"),
    "cloudProviders": ("How it signs in to a cloud", "Sign in where the loop runs"),
    "integrations": ("Other services it works with", "The loop takes work from its tracker only"),
    "extends": ("Settings it shares from elsewhere", "Get that repo's files, and set what you need in `loop.json`"),
    "scorerDefaults": ("Defaults for its scorers", EVALS),
    "alias": ("A short name Warp shows", "Nothing"),
    "github": ("Warp's GitHub settings", "Nothing"),
    "credentialStrategy": ("Whose sign-in Warp uses", "The loop uses yours"),
}
DEFAULTS_KEYS = ("workerDefaults", "agentDefaults")


# -- which agent builds, and which reviews ---------------------------------------

BUILDS, REVIEWS = ("build", "implement", "implementation"), ("review", "code-review")
MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./:@\[\]-]{0,99}$")  # so a model's name can't add a flag to a command


def staffed(tree, names, role):
    """The worker on the stage with one of names, else the only one with that role, else None. A blueprint built on
    a shared one says who takes its stages in staffing."""
    on = [(name, a_dict(stage).get("worker")) for _, name, stage in tree.stages]
    for scope in [tree.root.get("blueprint")] + [stage for _, _, stage in tree.stages]:
        on += a_dict(a_dict(scope).get("staffing")).items()
    on = {who for name, who in on if name.lower().replace("_", "-") in names and isinstance(who, str)}
    if on:
        return on.pop() if len(on) == 1 else None
    having = [name for name, front in tree.workers.items() if str(front.get("workerRole")).lower() == role]
    return having[0] if len(having) == 1 else None


def defaults_key(tree):
    """The one setting read for every worker's defaults: the newer name, when a tree has both."""
    return next((key for key in DEFAULTS_KEYS if key in tree.root), DEFAULTS_KEYS[0])


def runs_on(tree, worker):
    """((the tool's name in the format, its model), None, what came from the factory's defaults) for a worker, or
    (None, why it can't be told, nothing). With no worker, the factory's defaults."""
    defaults = a_dict(tree.root.get(defaults_key(tree)))
    front = {} if worker is None else tree.workers.get(worker)
    if front is None:
        return None, "its worker, {}, isn't in the folder".format(code(worker)), ()
    base, own = a_dict(defaults.get("harness")), a_dict(front.get("harness"))
    if front.get("model"):
        return None, "it names a model, {}, and not the tool that runs it".format(code(front["model"])), ()
    if front.get("extends") and not own.get("type"):
        return None, "it builds on {}, whose settings aren't in the folder".format(shared(front["extends"])), ()
    tool = own.get("type") or base.get("type")
    if not isinstance(tool, str):
        return None, "it names a model, {}, and not the tool that runs it".format(code(defaults["model"])) \
            if defaults.get("model") else "it names no tool", ()
    leant = () if own.get("type") else ("type",)
    model = own.get("model")
    if model is None and tool == base.get("type") and "model" in base:
        model, leant = base["model"], leant + ("model",)
    return (tool, str(model) if isinstance(model, (str, int, float)) else ""), None, leant


def command(tool, model, reads):
    """(this skeleton's own command for a tool, a note or None), so an import never widens what an agent may do.
    (None, why) for a tool it has no command for."""
    name = {"claude-code": "claude", "claude": "claude", "codex": "codex"}.get(tool.lower())
    if name is None:
        return None, "it runs {}, which this has no command for".format(code(tool))
    note = None
    if model and not (isinstance(model, str) and MODEL.match(model)):
        model, note = "", "Its model's name, {}, can't go in a command, so none was set".format(code(model))
    model = "--model {}".format(model) if model else ""
    if name == "codex":
        words = ["codex exec --sandbox", "read-only" if reads else "workspace-write", model, "-"]
    else:
        words = [loop.DEFAULTS["reader_agent" if reads else "agent"], model]
    return " ".join(word for word in words if word), note


class Agents:
    """Which commands a tree's workers become."""

    def __init__(self, tree):
        self.found, self.notes = {}, []  # {loop.json key: command}, and why one wasn't set
        self.used = {}  # {worker: the parts of its own harness that were used}
        self.leant = set()  # the same, for the factory's defaults
        self.defaults = defaults_key(tree)
        everyone = {name: runs_on(tree, name) for name in tree.workers or [None]}
        alike = {runs for runs, _, _ in everyone.values()}
        for key, names, role, does in (("agent", BUILDS, "implement", "builds"), ("reader_agent", REVIEWS, "review", "reviews")):
            who = staffed(tree, names, role)
            if who is None and tree.workers and (len(alike) != 1 or None in alike):
                self.notes.append("`{}` wasn't set: no one worker clearly {}".format(key, does))
                continue
            sources = everyone if who is None else {who: runs_on(tree, who)}
            runs, why, _ = next(iter(sources.values()))
            if runs:
                line, note = command(runs[0], runs[1], key == "reader_agent")
                if line is None:
                    why = note
                else:
                    self.found[key] = line
                    self.notes += [note] if note else []
                    for name, (_, _, leant) in sources.items():
                        self.leant |= set(leant)
                        own = {"type", "model"} & set(a_dict(a_dict(tree.workers.get(name)).get("harness")))
                        if own - set(leant):
                            self.used.setdefault(name, set()).update(own - set(leant))
            if why:
                self.notes.append("`{}` wasn't set: {}".format(key, why))

    def sources(self):
        return ["workers/{}/worker.md".format(name) for name in self.used] + ([self.defaults] if self.leant else [])


def self_reviewer(tree):
    """The worker that both builds and reviews, or None."""
    builder = staffed(tree, BUILDS, "implement")
    return builder if builder is not None and builder == staffed(tree, REVIEWS, "review") else None


def shared(value):
    """What an extends names, as inline code."""
    if isinstance(value, dict):
        return code("{} from {}".format(value.get("name"), value["source"] if isinstance(value.get("source"), str)
                                        else "another repo"))
    return ", ".join(shared(one) for one in value) if isinstance(value, list) else code(value)


# -- import ---------------------------------------------------------------------

def fold(name):
    """name as a disk that ignores case, and how an accent is written, would compare it."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def blob(data, like):
    """git's name for data, the length of the one it's compared with. It isn't a safeguard."""
    return (hashlib.sha256 if len(like) == 64 else hashlib.sha1)(b"blob %d\0" % len(data) + data).hexdigest()


class Brought:
    """What an import wrote and what it didn't: rows for the report, and the paths to commit."""

    def __init__(self, where):
        self.where, self.wrote, self.runs, self.altered = where, {}, set(), {}
        self.names = {}  # {a folder: {a folded name: the names there that fold to it}}, each folder listed once
        self.paths, self.carried, self.changed, self.same, self.beside, self.left = [], [], [], [], [], []

    def home(self, path):
        """path, spelled as this factory already has it. learn/ and Learn/ are one folder on most Macs and Windows PCs,
        so they are here too, whatever this machine does."""
        at = ""
        for part in unicodedata.normalize("NFC", path).split("/"):
            if at not in self.names:
                self.names[at] = {}
                here = self.where / at
                for one in sorted(os.listdir(str(here))) if here.is_dir() and not here.is_symlink() else []:
                    self.names[at].setdefault(fold(one), []).append(one)
            have = self.names[at].get(fold(part), [part])
            at = "/".join(([at] if at else []) + [part if part in have else have[0]])
        return at

    def put(self, path, data, source, changed=None, run=False, same=None):
        """Write path unless a different file is there, which stays, with this one beside it. source is one path, or a
        list of them."""
        path = self.home(path)
        source = ", ".join(code(one) for one in ([source] if isinstance(source, str) else source))
        to = self.where / path
        if any(part.is_symlink() for part in [to] + [p for p in to.parents if self.where in p.parents]):
            self.left.append((source, "Its place here, {}, is a link".format(code(path)), "Copy it by hand"))
            return
        if path in self.wrote:
            self.left.append((source, "Another file that came has its name, {}".format(code(path)), "Copy it by hand"))
            return
        if to.exists():
            if to.is_file() and (same(to.read_bytes()) if same else
                                 to.read_bytes().replace(b"\r\n", b"\n") == data.replace(b"\r\n", b"\n")):
                self.same.append((source, code(path)))
                return
            path = self.home(path + ".imported")
            to = self.where / path
            if to.exists() or to.is_symlink():
                self.left.append((source, "Yours is different, and {} is there already".format(code(path)),
                                  "Copy it by hand"))
                return
            self.beside.append((code(path[:-len(".imported")]), code(path), source))
        elif changed:
            self.changed.append((source, code(path), changed))
        else:
            self.carried.append((source, code(path)))
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes(data)
        if run:
            to.chmod(to.stat().st_mode | 0o111)
            self.runs.add(path)
        self.paths.append(path)
        self.wrote[path] = data
        parts = path.split("/")
        for depth, part in enumerate(parts):
            have = self.names.setdefault("/".join(parts[:depth]), {}).setdefault(fold(part), [])
            if part not in have:
                have.append(part)

    def stage(self):
        """Give git what was written. Refuse if it didn't take a file, and say where it stored one differently, as a
        factory's own line-ending rules ask it to."""
        # Not git add: it matches patterns, and on a Mac it can pass over a folder whose accents are written another way.
        code_, said = told("update-index", "--add", "-z", "--stdin", cwd=self.where,
                           given=b"".join(os.fsencode(path) + b"\0" for path in self.paths))
        if code_ != 0:
            raise Refused("git couldn't take the files, so nothing was kept: {}".format(said))
        held = {}
        for line in git("ls-files", "-s", "-z", cwd=self.where)[1].split(b"\0"):
            if line:
                about, path = line.split(b"\t", 1)
                path, name = os.fsdecode(path), about.split()[1].decode("ascii")
                held[path] = name
                held.setdefault(unicodedata.normalize("NFC", path), name)  # a Mac's git writes accents this way
        for path, data in self.wrote.items():
            name = held.get(path) or held.get(unicodedata.normalize("NFC", path))
            if name is None:
                raise Refused("git didn't take {}, so nothing was kept".format(code(path)))
            if blob(data, name) != name:
                self.altered[path] = "Its line endings are now this factory's" if blob(
                    data.replace(b"\r\n", b"\n"), name) == name else "This factory's git settings changed what's in it"


SKIP = re.compile(r"(^|/)(__pycache__/.*|\.DS_Store|[^/]*\.pyc)$")  # never someone's work, and a .pyc runs unread


GIT_RULES = "It would change how git stores your files"


def git_rules(path):
    """Whether some disk would let git read this as a .gitattributes: by case, by a character that doesn't show, or by
    the short name Windows gives a long one."""
    name = "".join(c for c in fold(path.split("/")[-1]) if unicodedata.category(c) != "Cf").split(":")[0].rstrip(" .")
    return name == ".gitattributes" or bool(re.match(r"(gitatt|gi7d29)~[0-9]+$", name))


def skill_files(tree):
    """[(where it goes, where it came from, the worker it was for or None)], and {path: why} for what stays."""
    out, stays, taken = [], {}, {}
    homes = [(r"^skills/([^/]+)/SKILL\.md$", None)] + [
        (r"^workers/{}/skills/([^/]+)/SKILL\.md$".format(re.escape(name)), name)
        for name in sorted({p.split("/")[1] for p in tree.files if re.match(r"^workers/[^/]+/skills/", p)})]
    for pattern, who in homes:
        for name in [m.group(1) for m in (re.match(pattern, path) for path in tree.files) if m]:
            home = "skills/{}/".format(name) if who is None else "workers/{}/skills/{}/".format(who, name)
            other = taken.setdefault(fold(name), home)
            for path in tree.files:
                if not path.startswith(home):
                    continue
                if other != home:
                    stays[path] = "Another skill here has that name, {}".format(code(other))
                elif git_rules(path):
                    stays[path] = GIT_RULES
                elif SKIP.search(path):
                    stays[path] = "Made by a computer, not written"
                elif (tree.folder / path).stat().st_size > MOST_BYTES:
                    stays[path] = "Over {} MB".format(MOST_BYTES // 1000000)
                else:
                    out.append(("skills/{}/{}".format(name, path[len(home):]), path, who))
    return out, stays


def names_in(value):
    """What a setting holds, by name only: a value could be a token."""
    if isinstance(value, dict):
        return "Holds " + ", ".join(code(key, 60) for key in value) if value else "Empty"
    if isinstance(value, list):
        return "{} of them".format(len(value))
    return ""


def joined(*parts):
    return ". ".join(part for part in parts if part)


def setting_rows(tree, used, leant):
    """A row for every setting in factory.yaml that wasn't used, the ones nobody has heard of among them. leant is what
    of the default harness was."""
    rows = []

    def row(place, what, instead, value=None):
        rows.append((code(place), joined(what, names_in(value)), instead))

    for key, value in tree.root.items():
        if key in used:
            continue
        what, instead = SETTINGS.get(key, ("Not a setting this knows", "Nothing here reads it"))
        if key in DEFAULTS_KEYS and isinstance(value, dict):
            for inner, held in value.items():
                if inner == "harness" and leant and key == defaults_key(tree) and isinstance(held, dict):
                    held = {part: one for part, one in held.items() if part not in leant}
                    if held:
                        row(key + ".harness", "The rest of it", "The loop has no place for it", held)
                else:
                    row("{}.{}".format(key, inner), "A default for every worker", "The loop has no place for it", held)
        elif key == "blueprint" and isinstance(value, dict):
            stage_rows(tree, value, row)
        elif key == "x-sanvio" and isinstance(value, dict):
            for inner, held in value.items():
                if "x-sanvio." + inner not in used:
                    row("x-sanvio." + inner, "Who runs the tests there" if inner == "tests_run_by" else
                        "Not something an export here writes", "Nothing here reads it", held)
        elif key == "extends":
            row(key, joined(what, shared(value)), instead)
        elif key == "secrets":
            row(key, what, instead)  # each is named in a section of its own
        else:
            row(key, what, instead, value)
    return rows


def stage_rows(tree, blueprint, row):
    steps = "The loop always plans, builds and reviews, in that order"
    scopes = [("blueprint", None, blueprint)] + tree.stages
    for place, name, scope in scopes:
        if not isinstance(scope, dict):
            row(place, "Not a stage this can read", steps)
            continue
        rest = [key for key in scope if key not in ("stages", "gates", "extends")]
        prompt = scope.get("prompt")
        held = a_dict(prompt).get("file")
        said = "Its prompt is in {}".format(code(held if isinstance(held, str) else "factory.yaml")) if prompt else ""
        if isinstance(held, str) and held not in tree.files and held.split("/")[0] + "/" not in tree.others:
            said += ", which isn't in the folder"
        if rest or name is not None:
            row(place, joined("How work starts" if name is None else "A stage",
                              "Has " + ", ".join(code(key, 60) for key in rest) if rest else "", said), steps)
        if "extends" in scope:
            row(place + ".extends", "Built on {}".format(shared(scope["extends"])), "Get those files, and import them")
        gates = scope.get("gates")
        for gate, asks in a_dict(gates).items():
            row("{}.gates.{}".format(place, gate),
                joined("A person decides here", "It asks: {}".format(code(a_dict(asks).get("prompt", "")))),
                "A person merges each pull request. To stop sooner, split the work into two issues")
        if gates is not None and not isinstance(gates, dict):
            row(place + ".gates", "Not something this can read", "")
        if "stages" in scope and not isinstance(scope["stages"], dict):
            row(place + ".stages", "Not something this can read", steps)


def worker_row(tree, path, became):
    """What wasn't used of a worker's file, or None when all of it was."""
    name, front = path.split("/")[1], tree.docs[path]
    left = []
    for key, value in front.items():
        if key == "harness" and name in became and isinstance(value, dict):
            left += ["harness." + inner for inner in value if inner not in became[name]]
        else:
            left.append(key)
    parts = [", ".join(code(key, 60) for key in left)] if left else []
    if tree.bodies.get(path, "").strip():
        parts.append("its prompt")
    if not parts:
        return None
    return (code(path), joined("A worker. Not used: " + " and ".join(parts),
                               "Built on " + shared(front["extends"]) if "extends" in front else ""),
            KINDS["workers"].instead)


def file_rows(tree, done, became, stays):
    """A row for every file that wasn't used, and one for each thing at the top that the format doesn't have."""
    rows = []
    for path in tree.files:
        if path in done or path == "factory.yaml":
            continue
        kind = kind_of(path)
        if path in stays:
            rows.append((code(path), stays[path], "Copy it by hand if you want it"))
        elif path in tree.unread:
            rows.append((code(path), joined(kind.what, "It can't be used: {}".format(tree.unread[path])), kind.instead))
        elif re.match(r"^workers/[^/]+/worker\.md$", path):
            rows += [row for row in [worker_row(tree, path, became)] if row]
        elif path.startswith("workers/"):
            rows.append((code(path), "Beside a worker, and not part of a skill", "Copy it by hand if you want it"))
        else:
            builds_on = tree.docs.get(path, {}).get("extends")
            rows.append((code(path), joined(kind.what, "Built on " + shared(builds_on) if builds_on else ""), kind.instead))
    rows += [(code(name), "Not part of the format, so it wasn't opened", "Copy what you need by hand")
             for name in tree.others]
    rows += [(code(path), "Git's own files", "Nothing") for path in tree.gits]
    return rows


def secrets_in(value):
    """The name of every secret a file asks for."""
    found = set()
    for key, inner in value.items() if isinstance(value, dict) else ():
        if key == "secrets" and isinstance(inner, list):
            found |= {name for name in inner if isinstance(name, str)}
        elif key == "secretName" and isinstance(inner, str):
            found.add(inner)
    for inner in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        found |= secrets_in(inner)
    return found


def leaves(value, place=None):
    """(its place, itself) for every single value in loop.json's settings, an empty list or object among them. A name
    that isn't a plain word is in quotes, so it can't pass for another setting."""
    if isinstance(value, dict) and value:
        found = []
        for key, inner in value.items():
            key = key if PLAIN_KEY.fullmatch(key) else json.dumps(key, ensure_ascii=False)
            found += leaves(inner, key if place is None else "{}.{}".format(place, key))
        return found
    if isinstance(value, list) and value:
        return [one for at, inner in enumerate(value, 1) for one in leaves(inner, "{} {}".format(place, at))]
    return [(place, value)]


def block(settings_):
    """Each (place, value) on a line, word for word, in a code block they can't close early. A line that carries on is
    marked, so text can't pass for another setting."""
    lines = []
    for place, value in settings_:
        text = value if isinstance(value, str) and value.strip() else json.dumps(value)
        lines.append("{}: {}".format(shown(place), "\n    | ".join(shown(line) for line in text.split("\n"))))
    fence = "`" * max([3] + [len(run) + 1 for run in re.findall("`+", "\n".join(lines))])
    return [fence + "text"] + lines + [fence]


REPORT = "# What this import brought"


def import_report(tree, got, set_, exported, notes, selfreview):
    out = [REPORT, "",
           "From {}, version {}: {}.".format(code(tree.name), code(tree.version), READS[tree.version]), "",
           "## Before you merge", ""]
    if tree.secretive:
        out += ["**A credential.** {} hold{} what looks like one. It isn't copied here. Tell whoever owns that "
                "factory.".format(", ".join(code(path) for path in tree.secretive), "" if len(tree.secretive) > 1 else "s"), ""]
    aside = [path for path in got.paths if path.lower() == "loop.json.imported"]
    if set_ and (aside or "loop.json" in got.wrote):
        out += ["**Settings and commands.** `{}` {}. {}:".format(
            "loop.json.imported" if aside else "loop.json",
            "came from an export, so someone else wrote what's in it" if exported else "was made from this factory's agents",
            "You have a `loop.json`, so the loop won't read this one unless you copy it over. It sets"
            if aside else "Once you merge, the loop runs with these"), ""]
        out += block(leaves(set_)) + [""]
        if "test_command" in set_ and no_tests(set_["test_command"]):
            out += ["**No tests.** `test_command` is empty, so the loop would run none, and only the reviewer would check "
                    "a change.", ""]
    skills = sorted({path.split("/")[1] for path in got.paths if path.startswith("skills/")})
    more = [path for path in got.paths if path.startswith("skills/")
            and (path in got.runs or not path.endswith((".md", ".md.imported")))]
    if skills:
        out += ["**Skills.** Read every one. Each is an instruction to your agents that someone else wrote: {}.".format(
            ", ".join(code(name) for name in skills)), ""]
    if more:
        out += ["These come with a skill, and an agent could run them:", ""] + [
            "- " + code(path) for path in more] + [""]
    if got.beside:
        out += ["**Yours is different.** Your file stayed, and the one that came is beside it. Take what you want, then "
                "delete the `.imported` file:", ""] + table(("Yours", "Theirs", "From"), got.beside) + [""]
    if selfreview:
        out += ["**Self-review.** In that factory one worker, {}, both builds and reviews. Here the reviewer is always a "
                "new session that didn't write the change.".format(code(selfreview)), ""]
    if notes:
        out += ["**Agents.**", ""] + ["- " + note + "." for note in notes] + [""]
    if skills:
        out += ["Then give each skill you keep a row in `AGENTS.md`, saying when to use it, and one in "
                "`skills/README.md`.", ""]
    for title, heads, rows in (("Carried", ("From", "To"), got.carried),
                               ("Changed on the way", ("From", "To", "What changed"), got.changed),
                               ("Stored differently", ("File", "How"), [(code(p), why) for p, why in got.altered.items()]),
                               ("The same as yours already", ("From", "Yours"), got.same)):
        if rows:
            out += ["## " + title, ""] + table(heads, rows) + [""]
    asked = sorted(set().union(*(secrets_in(doc) for doc in tree.docs.values())))
    if asked:
        out += ["## Secrets it asks for", "", "By name only.", ""] + [
            "- " + code(name) for name in asked] + [""]
    out += ["## Not carried", ""]
    out += table(("Part", "What it is", "What to do here"), got.left) if got.left else ["Nothing: everything was used."]
    return "\n".join(out) + "\n"


def told(*args, cwd, given=b""):
    """(exit code, what git said) for a step that never touches the remote. given is its input."""
    done = subprocess.run(["git"] + list(args), cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          input=given, env=dict(os.environ, GIT_LITERAL_PATHSPECS="1"))
    return done.returncode, shown(done.stdout.decode("utf-8", "replace").strip()[-600:]).replace("\\u000a", "\n")


def bring(root, folder, read, say=print):
    """Read folder and commit what carries to a new branch, in a checkout of its own that's gone afterwards."""
    root, tree = Path(root).resolve(), Tree(folder, read)
    tracked(root, "loop.json")  # refuses when this isn't a git repo
    branch = "import/" + tree.slug
    for ref in ("refs/heads/", "refs/remotes/origin/"):
        if git("show-ref", "--verify", "--quiet", ref + branch, cwd=root)[0] == 0:
            raise Refused("the branch {} is there already{}. Merge or delete it, then run this again".format(
                branch, "" if ref == "refs/heads/" else " on origin"))
    if git("rev-parse", "--verify", "--quiet", "HEAD^{commit}", cwd=root)[0] != 0:
        raise Refused("this factory has no commit yet. Make one, then run this again")
    skills, stays = skill_files(tree)
    if sum((tree.folder / path).stat().st_size for _, path, _ in skills) > MOST_TOTAL:
        raise Refused("its skills are over {} MB together".format(MOST_TOTAL // 1000000))
    files = {to: (tree.folder / path).read_bytes() for to, path, _ in skills}
    check_secrets(files)
    kept = False
    with tempfile.TemporaryDirectory(prefix="sanvio-import-") as tmp:
        where = Path(tmp).resolve() / "checkout"
        code_, said = told("branch", "--no-track", branch, "HEAD", cwd=root)
        if code_ != 0:
            raise Refused("git couldn't make the branch {}: {}".format(branch, said))
        try:
            code_, said = told("worktree", "add", "-q", str(where), branch, cwd=root)
            if code_ != 0:
                raise Refused("git couldn't make a checkout for the branch: {}".format(said))
            got, have = write_import(tree, where, skills, stays, files)
            if git("diff", "--cached", "--quiet", cwd=where)[0] == 0:
                raise Refused("this factory has all of it already, so there's nothing to bring in")
            code_, said = told("commit", "-q", "-m", "Import {}, from the Open Factory Spec".format(tree.slug), cwd=where)
            if code_ != 0:
                raise Refused("git commit failed, so nothing was kept: {}".format(said))
            kept = True
        finally:
            told("worktree", "remove", "--force", str(where), cwd=root)
            if not kept:
                told("branch", "-D", branch, cwd=root)
    tell(branch, tree, got, have, say)
    return branch


def write_import(tree, where, skills, stays, files):
    """(what was brought, staged and ready to commit, and the settings this factory's loop.json has)."""
    got, done = Brought(where), set()
    for to, path, who in skills:
        run = os.name != "nt" and bool((tree.folder / path).stat().st_mode & 0o100)
        got.put(to, files[to], path, changed="Only {} had it. Here every session does".format(code(who)) if who else None,
                run=run)
        done.add(path)
    for path in [path for path, why in stays.items() if why == GIT_RULES]:
        yours, theirs = got.home(re.sub(r"^workers/[^/]+/", "", path)), tree.folder / path
        if (where / yours).is_file() and (where / yours).stat().st_size == theirs.stat().st_size <= MOST_BYTES and \
                (where / yours).read_bytes() == theirs.read_bytes():
            got.same.append((code(path), code(yours)))
            done.add(path)
    used = {"schemaVersion", "name"}
    ours = a_dict(tree.root.get("x-sanvio"))
    exported, found = isinstance(ours.get("loop"), dict), None
    have = {}
    if (where / "loop.json").is_file():
        try:
            have = a_dict(json.loads((where / "loop.json").read_text(encoding="utf-8")))
        except (ValueError, RecursionError):
            raise Refused("your loop.json can't be read, so it can't be compared")
    if exported:
        set_ = wanted = ours["loop"]
        used |= {"x-sanvio.loop"} | ({"x-sanvio.tests_run_by"} if ours.get("tests_run_by") == "loop" else set())
        if isinstance(wanted.get("base"), str) and wanted["base"].startswith("-"):
            raise Refused("its loop.json names a branch that starts with a dash, which git would take as an option")
        if not wanted:
            got.carried.append((code("x-sanvio.loop"), "Nothing: that factory used the defaults"))
    else:
        found = Agents(tree)
        set_ = found.found
        wanted = dict(have, **set_) if set_ else {}
    if wanted:
        try:
            data = (json.dumps(wanted, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        except UnicodeEncodeError:
            raise Refused("its loop.json settings hold text that can't be written")
        check_secrets({"loop.json": data})
        got.put("loop.json", data, "x-sanvio.loop" if exported else found.sources(),
                same=lambda mine: json.dumps(have) == json.dumps(wanted),
                changed=None if exported else "The tool and model, in the skeleton's own command")
    for path, own in own_prompts().items():
        if exported and path in tree.files and (tree.folder / path).read_bytes() in own:
            got.same.append((code(path), "The loop's own prompt"))
            done.add(path)
    got.left += setting_rows(tree, used, found.leant if found else ())
    got.left += file_rows(tree, done, found.used if found else {}, stays)
    if got.paths:
        got.stage()
    report = import_report(tree, got, set_, exported, found.notes if found else [], self_reviewer(tree))
    old = where / got.home("IMPORT-REPORT.md")
    if old.is_file() and not old.is_symlink() and old.read_bytes().startswith(REPORT.encode("utf-8")):
        old.unlink()  # an earlier import's, merged with it and still in git's history
    before = len(got.paths)
    got.put("IMPORT-REPORT.md", report.encode("utf-8", "replace"), "This import")
    if len(got.paths) == before:
        raise Refused("IMPORT-REPORT.md has no place to go here: move yours, then run this again")
    got.stage()
    return got, have


def own_prompts():
    """{stages/<name>.md: the loop's prompt with tests and without}, so an export's own aren't called lost."""
    ways = [prompts(True), prompts(False)]
    return {"stages/{}.md".format(name): [way[name].encode("utf-8") for way in ways] for name in ways[0]}


def tell(branch, tree, got, have, say):
    say("Read {}, version {}. {} file{} written to the branch {}, and {} part{} not carried.".format(
        shown(tree.name), tree.version, len(got.paths), "" if len(got.paths) == 1 else "s", branch,
        len(got.left), "" if len(got.left) == 1 else "s"))
    say("Your checkout hasn't changed. Read the report first:")
    say("  git show {}:{}".format(branch, got.paths[-1]))
    say("Then, if you want it:")
    say("  git push -u origin {}".format(branch))
    if have.get("code_host", "github") == "github":
        say("  gh pr create --base {} --head {} --fill".format(have.get("base") or loop.DEFAULTS["base"], branch))
    else:
        say("  and open its pull request where your code is")


def with_yaml(argv):
    """(PyYAML, None), or (None, the exit code) after running this again through uv, which fetches it."""
    try:
        import yaml
        return yaml, None
    except ImportError:
        pass
    line = "uv run --no-project --with {} python {} {}".format(PYYAML, Path(__file__).name, " ".join(argv))
    uv = shutil.which("uv")
    if not uv or os.environ.get("OPEN_FACTORY_UV"):
        raise Refused("import needs PyYAML, which reads the format, and it isn't installed. Install uv "
                      "(https://docs.astral.sh/uv) and run this again, or: python3 -m pip install {}".format(PYYAML))
    print("Reading YAML needs PyYAML, which isn't installed here, so this runs through uv: {}".format(line),
          file=sys.stderr)
    return None, subprocess.run([uv, "run", "-q", "--no-project", "--python", sys.executable, "--with", PYYAML, "python",
                                 str(Path(__file__).resolve())] + argv, env=dict(os.environ, OPEN_FACTORY_UV="1")).returncode


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    what = parser.add_subparsers(dest="what", required=True, metavar="export|import")
    one = what.add_parser("export", help="Write this factory out as an Open Factory Spec folder")
    one.add_argument("folder", help="A new folder, outside this factory")
    one = what.add_parser("import", help="Read an Open Factory Spec folder onto a branch of its own")
    one.add_argument("folder", help="The folder that holds its factory.yaml")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a console that can't print a character shows a ? and carries on
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        if args.what == "export":
            export(ROOT, args.folder)
            return 0
        folder = Path(args.folder).expanduser().resolve()
        # From here on, not from the folder this was typed in, which may be the one being read: uv takes settings from
        # the folder it starts in, and Windows looks for git and uv there first.
        os.chdir(str(ROOT))
        yaml, code_ = with_yaml(["import", str(folder)])
        if yaml is None:
            return code_
        bring(ROOT, folder, reader(yaml))
    except (Refused, OSError) as why:
        print("open-factory: {}".format(why), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
