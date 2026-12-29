#!/usr/bin/env python3
"""Write this factory out in the Open Factory Spec's format (SPEC-002 in the skeleton).

    ./factory open-factory export ../acme-factory   # a new folder outside this factory

The Open Factory Spec is a public file format for a software factory (github.com/warpdotdev/open-factory-spec, MIT).
Export writes version 0.2.0: factory.yaml, workers/, stages/ and skills/, with this factory's loop.json settings under
x-sanvio, which other tools ignore. EXPORT-REPORT.md says what each of those means here and what was left out.

It reads only files git tracks, never company/ or projects/, and changes nothing in this factory. Standard library
only, Python 3.9+. docs/open-factory.md has more.
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import loop  # noqa: E402 (this factory's own: its default settings and its prompts, so an export says what runs)

VERSION = "0.2.0"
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

PLAIN_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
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
            name = key if PLAIN_KEY.match(key) and key.lower() not in NOT_PLAIN else quoted(key)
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


def shown(text):
    """text with each character a reader couldn't see spelled out, so a report can't hide or reorder anything."""
    return UNSEEN.sub(lambda m: "\\u{:04x}".format(ord(m.group())), str(text))


def code(text, most=160):
    """text as inline code that fits a table cell and can't end early."""
    text = shown(text).replace("`", "'").replace("|", "\\|")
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
    words = loop.split_command(command) if isinstance(command, str) else []
    program = loop.program_name(words) if words else ""
    model = ""
    for at, word in enumerate(words):
        if word in ("--model", "-m") and at + 1 < len(words):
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
    if "loop.json" not in tracked(root, "loop.json"):
        return {}, "`loop.json` isn't tracked by git, so its settings weren't written: commit it, and export again" \
            if path.exists() else None
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as why:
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
    tested = bool(cfg["test_command"])
    for name, text in prompts(tested).items():
        files["stages/{}.md".format(name)] = text.encode("utf-8")
    files["EXPORT-REPORT.md"] = export_report(root, mine, tested, notes).encode("utf-8")
    return files, runnable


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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    what = parser.add_subparsers(dest="what", required=True, metavar="export")
    one = what.add_parser("export", help="Write this factory out as an Open Factory Spec folder")
    one.add_argument("folder", help="A new folder, outside this factory")
    args = parser.parse_args(argv)
    try:
        export(ROOT, args.folder)
    except (Refused, OSError) as why:
        print("open-factory: {}".format(why), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
