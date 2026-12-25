#!/usr/bin/env python3
"""Says whether one tool call may run, for a session scripts/agents.py started. The tool asks it before every call.

    agent_guard.py <opencode|copilot|goose|kiro> --in <checkout> --log <file>     # the call comes on stdin

A call may read, search and write inside the checkout, links followed. It may not touch .git or a file that holds
credentials by its name, or write where one of these tools finds its own settings. Its shell runs a few plain commands and
nothing chained, each path in them held the same way. Whatever can't be read is refused, and so is a tool this doesn't know. Standard library only, Python 3.9+.
"""
import argparse
import fnmatch
import json
import os
import re
import sys
import threading
from pathlib import Path

SECONDS = 15  # to answer in. Each tool waits longer than that, and Copilot and Kiro let a call through when a guard is late
SECRET = re.compile(r"^(\.env(\.(?!example$|sample$|template$).*)?|.*\.(pem|key|p12|pfx|tfstate)|id_(rsa|ed25519|ecdsa).*|credentials|"
                    r"\.netrc|\.npmrc|\.pypirc)$", re.I)
# Where OpenCode, Copilot, Goose, Kiro and Claude Code find what an agent may do.
SETTINGS = re.compile(r"(^|/)(\.opencode|opencode\.jsonc?|\.github/(hooks|copilot)|\.copilot|\.agents|\.config/goose|"
                      r"\.kiro/(agents|settings|hooks)|\.claude/(settings[^/]*|hooks)|\.mcp\.json)(/|$)", re.I)
WORD = r"(?:'[^'\n\r]*'|[^\s'\"\\;&|<>`$*?\[\]{}()~!#]+)"  # nothing a shell acts on, or a quoted text it takes as it is
COMMAND = re.compile(r"{0}(?: +{0})*".format(WORD))
# Each command's own options, and those that take a number after them. Any other word is a path, and is checked.
CHANGES = {"mkdir": (r"-p", ""), "git rm": (r"-[rfq]+|--", "")}
READS = {"cat": (r"-n", ""), "head": (r"-\d+", "-n"), "tail": (r"-\d+", "-n"), "wc": (r"-[lwc]+", ""), "nl": (r"-ba", ""),
         "ls": (r"-[la1RhF]+", ""), "sed": (r"-n", ""), "grep": (r"-[inwEFclHho]+|-[ABC]\d+", "-A -B -C")}


class No(Exception):
    """Why a call may not run, in words for the agent."""


def held(path, cwd, top):
    """A path as it really is, from the top of the checkout, or No."""
    if not isinstance(path, str) or not path or "\0" in path:
        raise No("The call has no path that can be checked.")
    top = os.path.realpath(top)
    full = os.path.join(cwd, os.path.expanduser(path))
    # One tool follows a link and then goes up, another goes up first. Where that gives two places, neither is safe to pick.
    if os.path.realpath(full) != os.path.realpath(os.path.normpath(full)):
        raise No("{} goes through a link and back out. Name the file directly.".format(path))
    full = os.path.realpath(full)
    # The disk of a Mac or a Windows machine takes .GIT for .git, so case never decides.
    if full.casefold() != top.casefold() and not full.casefold().startswith(top.casefold().rstrip(os.sep) + os.sep):
        raise No("{} is outside this checkout. Work only inside it.".format(path))
    inside = full[len(top):].replace(os.sep, "/").strip("/")
    for name in (inside, os.path.normpath(path).replace(os.sep, "/")):
        parts = name.split("/")
        if ".git" in [part.casefold() for part in parts]:
            raise No("{} is git's own. Leave it.".format(path))
        if SECRET.match(parts[-1]):
            raise No("{} is a kind of file that holds credentials. Leave it, and say what you needed.".format(path))
    return inside


def may_read(path, cwd, top):
    held(path, cwd, top)


def may_write(path, cwd, top):
    if SETTINGS.search(held(path, cwd, top)) or SETTINGS.search(os.path.normpath(path).replace(os.sep, "/")):
        raise No("{} decides what an agent may do. A person changes that.".format(path))


def matches(name, pattern):
    """Whether a search for files like pattern could take in one by this name. Yes, when it isn't plain."""
    braces = re.fullmatch(r"([^{}]*)\{([^{}]*)\}([^{}]*)", pattern)
    each = [braces.group(1) + one + braces.group(3) for one in braces.group(2).split(",")] if braces else [pattern]
    return any(re.search(r"[{}!,]", one) or fnmatch.fnmatch(name.casefold(), re.split(r"[/\\]", one)[-1].casefold()) for one in each)


def may_grep(path, pattern, cwd, top):
    """A search inside files gives back what they say, so it can't take in one that holds credentials."""
    may_search(path, pattern, cwd, top)
    for folder, folders, files in os.walk(os.path.join(cwd, path or ".")):
        folders[:] = [name for name in folders if name != ".git"]
        for name in files:
            if SECRET.match(name) and (not pattern or matches(name, pattern)):
                raise No("That search would open {}, a kind of file that holds credentials. Search a folder without it, or only "
                         "files of one kind, such as *.py.".format(os.path.relpath(os.path.join(folder, name), top)))


def may_search(path, pattern, cwd, top):
    held(path or cwd, cwd, top)
    if pattern:
        if re.match(r"[/\\~]|[A-Za-z]:", pattern) or ".." in re.split(r"[/\\]", pattern):
            raise No("{} reaches outside this checkout. Work only inside it.".format(pattern))
        if SECRET.match(re.split(r"[/\\]", pattern)[-1]):
            raise No("{} is a kind of file that holds credentials.".format(pattern))


def may_run(command, cwd, top, allowed):
    """A shell command that is one plain command from allowed, with every path in it held."""
    can = "This shell runs only {}, one at a time, on plain paths in this checkout.".format(", ".join(allowed) or "nothing")
    if not isinstance(command, str) or not COMMAND.fullmatch(command.strip()):
        raise No(can)
    words = [word[1:-1] if word[0] == "'" else word for word in re.findall(WORD, command.strip())]
    name = " ".join(words[:2]) if " ".join(words[:2]) in allowed else words[0]
    if name not in allowed:
        raise No(can)
    rest = words[len(name.split()):]
    options, numbered = allowed[name][0], allowed[name][1].split()
    if name == "sed":  # print some lines, and nothing else: a script can also write files and run commands
        if rest[:1] != ["-n"] or not re.fullmatch(r"\d+(,\d+)?p", "".join(rest[1:2])):
            raise No(can)
        rest = rest[2:]
    text = name == "grep"  # its first word that isn't an option is what it looks for, not a path
    before = None
    for word in rest:
        if before in numbered:
            if not word.isdigit():
                raise No("{} {} takes a number.".format(name, before))
            word = None
        elif word.startswith("-"):
            if word not in numbered and not re.fullmatch(options, word):
                raise No("{} may not take {}. {}".format(name, word, can))
        elif text:
            text = False
        elif name in CHANGES:
            if re.search(r"[*?\[:\\]", word):  # git has its own wildcards, and its own use for a backslash
                raise No(can)
            may_write(word, cwd, top)
            under = Path(cwd, word)
            if name == "git rm" and any(SETTINGS.search(path.relative_to(under.parent).as_posix()) for path in under.rglob("*")):
                raise No("{} holds files that decide what an agent may do. A person removes those.".format(word))
        else:
            may_read(word, cwd, top)
        before = word


# -- each tool's own words for a call -------------------------------------

def string(data, *keys):
    for key in keys:
        if isinstance(data.get(key), str) and data[key]:
            return data[key]
    return None


def calls(tool, name, data):
    """What one call does, as [(read, search, write or run, its arguments)], or No for a tool this doesn't know."""
    path = string(data, "path", "filePath", "file_path")
    name = {"copilot": {"Read": "read", "Write": "write", "Edit": "write", "Bash": "run", "Grep": "grep", "Glob": "glob"},
            "goose": {"write": "write", "edit": "write", "shell": "run", "tree": "tree"},
            "opencode": {"read": "read", "write": "write", "edit": "write", "shell": "run", "bash": "run", "grep": "grep", "glob": "glob"},
            "kiro": {"read": "kiro read", "write": "write", "shell": "run", "grep": "grep", "glob": "glob"}}[tool].get(name)
    if name == "kiro read":
        some = data.get("operations", [data])
        if not isinstance(some, list) or not some:
            raise No("The call has no path that can be checked.")
        out = []
        for one in some:
            paths = ([one["path"]] if one.get("path") else []) + list(one.get("image_paths") or [])
            # Its older search reads what's in the files too.
            out += [("grep", (each, None)) if str(one.get("mode")).lower() == "search" else ("read", (each,)) for each in paths or [None]]
        return out
    if name in ("read", "write"):
        return [(name, (path,))]
    if name == "run":
        return [("run", (string(data, "command"), string(data, "workdir", "working_dir")))]
    if name == "tree":
        return [("search", (path, None))]
    if name == "glob":
        return [("search", (path, string(data, "pattern") or "/"))]  # none is refused
    if name == "grep":
        return [("grep", (path, string(data, "include", "glob")))]
    raise No("This isn't one of the tools you were given.")


def decide(tool, event, top):
    """None when a call may run, or raises No."""
    name, data = event.get("tool_name"), event.get("tool_input")
    cwd = event.get("working_dir") or event.get("cwd") or top
    if not isinstance(name, str) or not isinstance(data, dict) or not isinstance(cwd, str):
        raise No("The guard can't read this call.")
    held(cwd, top, top)
    for what, args in calls(tool, name, data):
        if what == "read":
            may_read(args[0], cwd, top)
        elif what == "write":
            may_write(args[0], cwd, top)
        elif what in ("search", "grep"):
            (may_grep if what == "grep" else may_search)(args[0], args[1], cwd, top)
        else:
            where = args[1] or cwd
            held(where, cwd, top)
            # Goose has no other way to read a file.
            may_run(args[0], os.path.join(cwd, where), top, dict(READS if tool == "goose" else {}, **CHANGES))


def answer(tool, why, out):
    """Tell the tool, the way it listens, and give the exit code."""
    if tool == "copilot":
        said = {"hookEventName": "PreToolUse", "permissionDecision": "deny" if why else "allow"}
        if why:
            said["permissionDecisionReason"] = why
        out.write(json.dumps({"hookSpecificOutput": said}) + "\n")
    elif tool == "goose":
        out.write(json.dumps({"decision": "block", "reason": why} if why else {"decision": "allow"}) + "\n")
    elif why:
        print(why, file=sys.stderr)
        return 2
    out.flush()
    return 0


def main(argv=None):
    out, sys.stdout = sys.stdout, sys.stderr  # Copilot and Goose read stdout, so only the answer goes there
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("tool", choices=("opencode", "copilot", "goose", "kiro"))
    parser.add_argument("--in", dest="top", required=True)
    parser.add_argument("--log", required=True)
    args = parser.parse_args(argv)

    def late(*_):
        code = answer(args.tool, "The guard took too long to check this call, so it's refused.", out)
        os._exit(code)
    timer = threading.Timer(SECONDS, late)
    timer.daemon = True
    timer.start()
    why, event = None, None
    try:
        event = json.loads(sys.stdin.read())
        decide(args.tool, event, args.top)
    except No as no:
        why = str(no)
    except Exception:  # whatever went wrong, the call wasn't checked
        why = "The guard can't read this call, so it's refused."
    timer.cancel()
    try:
        with open(args.log, "a", encoding="utf-8") as log:
            log.write(json.dumps({"tool": event.get("tool_name") if isinstance(event, dict) else None, "refused": why}) + "\n")
    except OSError:
        why = why or "The guard can't write its log, so it's refused."
    return answer(args.tool, why, out)


if __name__ == "__main__":
    sys.exit(main())
