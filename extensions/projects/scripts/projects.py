#!/usr/bin/env python3
"""Run the loop on a code repo cloned under projects/, with the factory's rules.

    ./factory projects run <name> [--once] [--issue N] [--dry-run]
    ./factory projects stop <name>
    ./factory projects list

`run` works projects/<name>'s GitHub repo: its ready issues, its pull requests and its own tests. Every prompt
starts with the factory's AGENTS.md, then the project's own AGENTS.md (or CLAUDE.md). The loop's state stays in
the factory, in .loop/projects/<name>/, and the project gets only the loop's branches and pull requests. Each
project is a loop of its own, with its own lock, beside the factory's.

Settings, in order: the loop's defaults, the factory's loop.json (its five project keys and its "projects"
block left out), the factory's "projects": {"<name>": {...}} block, then the project's own loop.json. That one
must set test_command ("" skips the tests) and may set only test_timeout, base, ready_label and blocked_label
besides, so a project can't choose the agent, the budget, the rounds or where checkouts go. It does choose its
own test_command, which runs on this machine as the user running the loop: treat it as code from that repo.

Where loop.json's "tracker" isn't GitHub, several repos can share one queue, so `run` refuses a project whose ready
label another of this factory's loops watches too.

Anything wrong is refused in one line on stderr, with exit 1, before anything runs. Standard library only,
Python 3.9+. From the projects extension, https://github.com/SanvioLabs/sanvio-factory-extensions, MIT; the
spec is SPEC-004 in https://github.com/SanvioLabs/sanvio-factory-skeleton.
"""
import argparse
import inspect
import json
import math
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import loop  # noqa: E402 (needs scripts/ on the path)

PROJECT_KEYS = ("test_command", "test_timeout", "base", "ready_label", "blocked_label")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
JOIN = ("\n\nThe rules above are the factory's. The project's own rules below add to the factory's and never "
        "loosen them.\n\n")


class Refused(Exception):
    pass


def read_json(path, what):
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return None
    except ValueError as err:
        raise Refused("{} isn't valid JSON ({}): fix it and run again".format(what, err))
    if not isinstance(found, dict):
        raise Refused("{} must hold one JSON object, {{...}}: fix it and run again".format(what))
    return found


def project_dir(root, name):
    """projects/<name> when it's a clone of its own with origin on github.com, else Refused."""
    if not NAME.match(name or "") or ".." in name:
        raise Refused("{!r} isn't the name of a folder in projects/: give just the folder's name, letters, "
                      "digits, dots, dashes and underscores".format(name))
    folder = Path(root) / "projects" / name
    if not folder.is_dir() or folder.is_symlink():
        raise Refused("no folder projects/{0}: clone the repo there first, git clone <url> projects/{0}".format(
            name))
    if folder.resolve().parent != (Path(root) / "projects").resolve():
        raise Refused("{!r} isn't the name of a folder in projects/".format(name))
    top = subprocess.run(["git", "-C", str(folder), "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                         stdin=subprocess.DEVNULL)  # here and below: a tracker's token can be on this script's stdin
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != folder.resolve():
        raise Refused("projects/{} isn't a git clone of its own: remove it and git clone the repo into "
                      "projects/{} instead".format(name, name))
    url = subprocess.run(["git", "-C", str(folder), "config", "--get", "remote.origin.url"], capture_output=True,
                         text=True, stdin=subprocess.DEVNULL).stdout.strip()
    if not re.match(r"^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)", url):
        raise Refused("projects/{}'s origin is {}, and the loop works GitHub repos only: point origin at the "
                      "repo on github.com".format(name, url or "not set"))
    return folder


def check_values(cfg, name):
    """The five project keys hold what the loop expects, whoever set them."""
    where = "projects/{}/loop.json or the factory's \"projects\" block".format(name)
    if not isinstance(cfg["test_command"], str):
        raise Refused('test_command in {} must be a command in quotes, or "" to skip the tests'.format(where))
    timeout = cfg["test_timeout"]
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) \
            or timeout <= 0:
        raise Refused("test_timeout in {} must be a number of seconds above 0".format(where))
    if not isinstance(cfg["base"], str) or not BRANCH.match(cfg["base"]) or ".." in cfg["base"]:
        raise Refused("base in {} must be a branch name, such as main".format(where))
    for key in ("ready_label", "blocked_label"):
        if not isinstance(cfg[key], str) or not cfg[key].strip():
            raise Refused("{} in {} must be a label's name".format(key, where))


def settings(root, name):
    """The loop settings for one project, in the order the docstring gives."""
    root = Path(root)
    factory = read_json(root / "loop.json", "loop.json") or {}
    block = factory.get("projects", {})
    block = block.get(name, {}) if isinstance(block, dict) else {}
    if not isinstance(block, dict):
        raise Refused('loop.json\'s "projects" entry for {} must be a JSON object, {{...}}'.format(name))
    own = read_json(root / "projects" / name / "loop.json", "projects/{}/loop.json".format(name))
    if own is None or "test_command" not in own:
        raise Refused('projects/{0}/loop.json must set "test_command", the command that runs its tests, or "" '
                      'to skip them: {{"test_command": "npm test"}}'.format(name))
    for key in own:
        if key not in PROJECT_KEYS:
            raise Refused('projects/{}/loop.json may not set "{}": only {}; set it in the factory\'s loop.json '
                          'under "projects"'.format(name, key, ", ".join(PROJECT_KEYS)))
    cfg = dict(loop.DEFAULTS)
    cfg.update({k: v for k, v in factory.items() if k != "projects" and k not in PROJECT_KEYS})
    cfg.update(block)
    cfg.update(own)
    check_values(cfg, name)
    # Each project checks out in a folder of its own: a projects block's worktree_dir is taken as given, the
    # factory's gets the project's name added, and with neither it's ~/.sanvio-loop/<factory>/<name>.
    if not block.get("worktree_dir"):
        trees = factory.get("worktree_dir")
        cfg["worktree_dir"] = str(Path(trees).expanduser() / name if trees
                                  else Path.home() / ".sanvio-loop" / root.resolve().name / name)
    return cfg


def watches(cfg):
    """The queue a loop takes its work from, on a tracker several repos can share: the tracker, the project in it
    that loop.json names, and the ready label. A label's case is ignored, since a tracker may ignore it."""
    name = cfg.get("tracker")
    return name, json.dumps(cfg.get(name), sort_keys=True), str(cfg.get("ready_label")).casefold()


def check_label(root, name, cfg):
    """No other loop of this factory watches the queue this project's does. On GitHub each repo has its own issues.
    On another tracker, such as one Jira project for every repo, the ready label is all that says which repo a
    ticket is for: with one label for two repos, both would build it."""
    if cfg.get("tracker", "github") == "github":
        return
    root = Path(root)
    others = [("the factory's own loop", dict(loop.DEFAULTS, **(read_json(root / "loop.json", "loop.json") or {})))]
    for folder in sorted((root / "projects").iterdir()):
        if folder.name != name and (folder / "loop.json").is_file():
            try:
                others.append(("projects/" + folder.name, settings(root, folder.name)))
            except Refused:
                continue  # its settings stop its own loop from starting
    for who, theirs in others:
        if watches(theirs) == watches(cfg):
            raise Refused('projects/{0} and {1} would both take {2} tickets labelled "{3}": set a "ready_label" of its '
                          'own in projects/{0}/loop.json, such as "loop-ready-{0}"'.format(
                              name, who, cfg["tracker"], cfg["ready_label"]))


def read_rules(path, what):
    try:
        return path.read_text(encoding="utf-8").rstrip()
    except UnicodeDecodeError:
        raise Refused("{} isn't UTF-8 text: save it as UTF-8 and run again".format(what))
    except OSError:
        raise Refused("{} can't be read: the factory's rules go in every prompt, so the loop won't start "
                      "without them".format(what))


def preamble(root, folder):
    """The factory's AGENTS.md, then the line that says the project adds to it, then the project's own rules.
    A project's rules file that is a symlink is refused: it could read any file on this machine into a prompt."""
    text = read_rules(Path(root) / "AGENTS.md", "the factory's AGENTS.md")
    for own in ("AGENTS.md", "CLAUDE.md"):
        path = Path(folder) / own
        what = "projects/{}/{}".format(Path(folder).name, own)
        if path.is_symlink():
            raise Refused("{} is a symlink: the loop reads a project's rules only from a plain file in "
                          "it".format(what))
        if path.is_file():
            return text + JOIN + read_rules(path, what) + "\n\n"
    return text + "\n\n"


def state_dir(root, name):
    return Path(root) / ".loop" / "projects" / name


def check_core():
    if "state" not in inspect.signature(loop.Loop).parameters:
        raise Refused("this factory's scripts/loop.py is older than the projects extension needs: merge the "
                      "skeleton's latest main into your factory, then run again")


def run(root, name, once=False, only=None, dry_run=False):
    folder = project_dir(root, name)
    check_core()
    cfg = settings(root, name)
    check_label(root, name, cfg)
    text = preamble(root, folder)
    return loop.Loop(folder, cfg, state=state_dir(root, name), preamble=text).run(
        once=once, only=only, dry_run=dry_run)


def stop(root, name):
    project_dir(root, name)
    folder = state_dir(root, name)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "STOP").write_text("")
    print("Stop requested for {}. If its loop is running, it ends at its next step; if not, the next run "
          "starts as usual.".format(name))
    return 0


def alive(folder):
    """Whether a loop is running on this state folder, or None when the core can't tell. A core from before 2027.01
    has no answer, so there it's the PID in the lock, which another program can have after a power cut."""
    if getattr(loop, "running", None):
        return loop.running(folder)
    try:
        return loop.pid_alive(int((folder / "lock").read_text()))
    except (OSError, ValueError):
        return False


def describe(root, name):
    """One line about a project's loop, in words."""
    try:
        status = read_json(state_dir(root, name) / "status.json", "status.json")
    except Refused:
        return "{}: its status file can't be read; it's rewritten on the next run".format(name)
    if status is None:
        return "{}: not run yet".format(name)
    running = alive(state_dir(root, name))
    working = [] if running is False else [row for row in status.get("issues", []) if row.get("state") == "working"]
    on = {row.get("number") for row in working}
    waiting = [q for q in status.get("queue", []) if q.get("number") not in on]
    return "{}: {}, {}, {} waiting".format(
        name, {True: "running", False: "stopped", None: "can't tell if it's running"}[running],
        ("on issue #{}" if running else "last on issue #{}").format(working[0]["number"]) if working
        else "on no issue", len(waiting))


def listing(root):
    """One line per clone in projects/."""
    found = sorted(p for p in (Path(root) / "projects").iterdir() if p.is_dir() and (p / ".git").exists()) \
        if (Path(root) / "projects").is_dir() else []
    if not found:
        print("No projects yet: clone a repo into projects/ first.")
        return 0
    for folder in found:
        print(describe(root, folder.name))
    return 0


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    go = sub.add_parser("run", help="take a project's ready issues until none are left, or stopped")
    go.add_argument("name")
    go.add_argument("--once", action="store_true", help="one issue, then exit")
    go.add_argument("--issue", type=int, help="only this issue number")
    go.add_argument("--dry-run", action="store_true", help="say which issue it would take, then exit")
    halt = sub.add_parser("stop", help="ask a project's loop to stop after its current step")
    halt.add_argument("name")
    sub.add_parser("list", help="each project and what its loop is doing")
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return run(root, args.name, args.once, args.issue, args.dry_run)
        if args.command == "stop":
            return stop(root, args.name)
        return listing(root)
    except Refused as err:
        print("REFUSED " + str(err), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
