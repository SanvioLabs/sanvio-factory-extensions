#!/usr/bin/env python3
"""From a scanner's report to a checked fix (SPEC-010 in the skeleton).

    ./factory findings read ruff.sarif --in projects/app --kind debt   # save what a SARIF report found
    ./factory findings list                                            # by rule, most serious first
    ./factory findings list --rule F401                                # each one, with its ID
    ./factory findings draft f-0123456789ab [f-...]                    # one ticket for up to 10 of one rule
    ./factory findings verify --issue 12 --checkout <folder>           # scan again: are that ticket's findings gone?

In the loop, verify is a pre:scale hook and is told the issue and the checkout. It scans a clean copy of the commit
the branch started from and one of the branch, with the command loop.json's "findings" names for that repo, and
passes only if the rule's total fell by at least as many as the ticket names. Silencing the scanner fails.

A report is untrusted, and can hold a secret. Only the tool, the rule, the severity, the path and the line number
are kept, each checked against a strict pattern: never the message, the code or the scanner's own fingerprints.
Saved under .sanvio/findings/, which git ignores. Standard library only, Python 3.9+. docs/findings.md has more.
"""
import argparse
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

ROOT = Path(__file__).resolve().parent.parent
TYPED = "./factory findings" if (ROOT / "factory").is_file() else "python3 scripts/findings.py"
GH = ["gh"]
MAX_REPORT = 50 * 1000 * 1000
MAX_FILE = 5 * 1000 * 1000
PER_TICKET = 10
LEVELS = ("error", "warning", "note", "none", "unknown")

TOOL = re.compile(r"[A-Za-z0-9][\w.+ -]{0,39}", re.A)
RULE = re.compile(r"[A-Za-z0-9@][\w.@:/-]{0,149}", re.A)
PLACE = re.compile(r"[^\x00-\x1f\x7f`<>|\"*?\\]{1,400}")
REPO = re.compile(r"[\w.-]+/[\w.-]+", re.A)
NAMED = re.compile(r"^Findings: `([^`\n]+)` `([^`\n]+)`((?: f-[0-9a-f]{12})+)[ \t\r]*$", re.M)

SECRET_TOOLS = re.compile(r"gitleaks|trufflehog|detect-secrets|gitguardian|ggshield", re.I)
SECRET_RULES = re.compile(r"hard.?coded.?(passw|secret|key|token|cred)|(^|[^a-z])secrets?([^a-z]|$)|credential|"
                          r"detected.*(key|token|secret|passw)|private.?key|api.?key", re.I)

# What silences a scanner, in a comment or an annotation.
SILENCES = re.compile(r"\bnoqa\b|\bnosec\b|\bnosemgrep\b|eslint-disable|\bNOSONAR\b|gitleaks:allow|type:\s*ignore|"
                      r"@SuppressWarnings|SuppressMessage|pragma warning disable|\bnolint\b|rubocop:disable|"
                      r"trivy:ignore|checkov:skip|tfsec:ignore|pylint:\s*disable|@ts-(ignore|expect-error|nocheck)|"
                      r"\blgtm\[|\bcodeql\[|@phpstan-ignore|biome-ignore|@Suppress\(", re.I)
# A rule a scanner reports when it can't read a file, and so finds nothing else in it.
UNREAD = re.compile(r"syntax|pars(e|er|ing).?(error|fail)|(^|\W)fatal", re.I)
PROSE = (".md", ".rst", ".txt")
# Files that tell a scanner what to skip. .gitignore is one: Ruff and Semgrep both read it.
SETTINGS = re.compile(r"(^|/)(\.?ruff\.toml|\.semgrepignore|\.semgrep(\.ya?ml|/.*)|\.gitleaks\.toml|\.gitleaksignore|"
                      r"\.eslintrc[^/]*|eslint\.config\.[^/]+|\.eslintignore|sonar-project\.properties|\.bandit|"
                      r"\.trivyignore[^/]*|trivy\.ya?ml|\.checkov\.ya?ml|\.flake8|\.pylintrc|\.rubocop[^/]*|"
                      r"\.golangci\.[^/]+|biome\.jsonc?|\.gitignore|\.ignore|[^/]*baseline[^/]*)$", re.I)
SHARED = re.compile(r"(^|/)(pyproject\.toml|setup\.cfg|tox\.ini|package\.json)$")
SECTION = re.compile(r"^\s*\[+\s*(tool\.)?(ruff|bandit|semgrep|flake8|pylint|mypy)\b", re.I)


class Refused(Exception):
    """Why nothing was done, in words for the person who asked."""


# -- the repo --------------------------------------------------------------

def git(folder, *args, check=True):
    """git's output. The repo's own settings can't start a program: no hooks, no filesystem monitor, no diff tool."""
    done = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull, "-C", str(folder)]
                          + list(args), capture_output=True, stdin=subprocess.DEVNULL)
    if check and done.returncode != 0:
        raise Refused("git {} failed in {}".format(args[0], folder))
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else ""


def top_of(folder):
    """folder, when it's the top of a git clone: paths and IDs are counted from there."""
    root = Path(folder).resolve()
    if not root.is_dir():
        raise Refused("{} isn't a folder".format(folder))
    top = git(root, "rev-parse", "--show-toplevel", check=False).strip()
    if not top or Path(top).resolve() != root:
        raise Refused("{} isn't the top folder of a git clone: give that one".format(folder))
    return root


def repo_of(root):
    """owner/repo from origin, or the folder's name. Never the URL, which can hold a token."""
    url = git(root, "config", "--get", "remote.origin.url", check=False).strip()
    found = re.search(r"[:/]([\w.-]+/[\w.-]+?)(\.git)?/?$", url, re.A)
    return found.group(1) if found else Path(root).name


def gh(*args):
    """gh's output, or None when it failed or isn't there."""
    try:
        done = subprocess.run(GH + list(args), capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


# -- reading a report ------------------------------------------------------

def load(path):
    path = Path(path)
    try:
        if path.stat().st_size > MAX_REPORT:
            raise Refused("{} is over 50 MB".format(path.name))
        found = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError:
        raise Refused("{} can't be read".format(path))
    except (ValueError, RecursionError):
        raise Refused("{} isn't JSON. Ask the scanner for SARIF".format(path.name))
    if not isinstance(found, dict) or found.get("version") != "2.1.0" or not isinstance(found.get("runs"), list):
        raise Refused("{} isn't SARIF 2.1.0. Ask the scanner for SARIF".format(path.name))
    return found


def rule_of(result, run):
    """(the rule's ID, what the report says about it)."""
    driver = run["tool"]["driver"]
    rules = driver.get("rules") or []
    name = result.get("ruleId") or (result.get("rule") or {}).get("id")
    index = result.get("ruleIndex", (result.get("rule") or {}).get("index", -1))
    about = rules[index] if isinstance(index, int) and 0 <= index < len(rules) else None
    if about is None or (name and about.get("id") != name):
        about = next((rule for rule in rules if rule.get("id") == name), {})
    return name or about.get("id"), about


def file_of(place, run, root):
    """The file a result points at, as a path from root, or None when it's outside or isn't there."""
    where = place["artifactLocation"]
    uri = where.get("uri")
    if uri is None:
        uri = run["artifacts"][where["index"]]["location"]["uri"]
    base = ((run.get("originalUriBaseIds") or {}).get(where.get("uriBaseId")) or {}).get("uri") or ""
    if "://" not in uri and base.startswith("file:"):
        uri = base.rstrip("/") + "/" + uri
    if uri.startswith("file:"):
        tries = [Path(url2pathname(urlparse(uri).path))]
    else:
        # A scanner writes paths from the folder it ran in: the repo's, or the one a person is in now.
        path = unquote(uri).replace("\\", "/")
        tries = [root / path, Path.cwd() / path]
    for path in tries:
        try:
            path = path.resolve()
            if path.is_file():
                return path.relative_to(root).as_posix()
        except (OSError, ValueError):
            continue
    return None


def is_secret(tool, rule, about):
    words = [rule, about.get("name")] + [(about.get("properties") or {}).get("name")]
    words += (about.get("properties") or {}).get("tags") or []
    return bool(SECRET_TOOLS.search(tool)) or any(SECRET_RULES.search(w) for w in words if isinstance(w, str))


class Lines:
    """The text of a line, each file read once."""

    def __init__(self, root):
        self.root, self.files = root, {}

    def at(self, path, line):
        if path not in self.files:
            whole = self.root / path
            try:
                big = whole.stat().st_size > MAX_FILE
                self.files[path] = [] if big else whole.read_text(encoding="utf-8", errors="replace").split("\n")
            except OSError:
                self.files[path] = []
        lines = self.files[path]
        return lines[line - 1].strip() if 0 < line <= len(lines) else ""


def parse(report, root):
    """({tool: {id: finding}}, {tool: Counter of silenced results by rule}, how many were left out, how many times the
    scanner said it couldn't read something). Every tool the report names is in the first two, one that found nothing
    included."""
    found, silenced, left, unread, lines = defaultdict(list), {}, 0, 0, Lines(root)
    try:
        for run in report["runs"]:
            tool = run["tool"]["driver"]["name"]
            if not TOOL.fullmatch(tool):
                raise Refused("the report's tool has a name that can't be used")
            if any(one.get("executionSuccessful") is False for one in run.get("invocations") or []):
                raise Refused("{} says its own scan failed".format(tool))
            unread += sum(len(one.get("toolExecutionNotifications") or []) for one in run.get("invocations") or [])
            found[tool], silent = found[tool], silenced.setdefault(tool, Counter())
            for result in run.get("results") or []:
                if result.get("kind", "fail") != "fail" or result.get("baselineState") == "absent":
                    continue
                rule, about = rule_of(result, run)
                unread += rule is None or bool(UNREAD.search(str(rule)))
                try:
                    place = result["locations"][0]["physicalLocation"]
                    path = file_of(place, run, root)
                except (KeyError, IndexError, TypeError):
                    place, path = {}, None
                if not isinstance(rule, str) or not RULE.fullmatch(rule) or not path or not PLACE.fullmatch(path):
                    left += 1
                    continue
                if any(one.get("status", "accepted") == "accepted" for one in result.get("suppressions") or []):
                    silent[rule] += 1
                    continue
                line = (place.get("region") or {}).get("startLine")
                line = line if type(line) is int and line > 0 else 1
                level = result.get("level") or (about.get("defaultConfiguration") or {}).get("level")
                secret = is_secret(tool, rule, about)
                found[tool].append((path, line, rule, level if level in LEVELS else "unknown", secret))
    except (KeyError, IndexError, TypeError, AttributeError):
        raise Refused("the report isn't put together as SARIF 2.1.0 says")
    return {tool: with_ids(tool, items, lines) for tool, items in found.items()}, silenced, left, unread


def with_ids(tool, items, lines):
    """{id: finding}. The ID holds the line's text and not its number, so it survives lines added above. A secret's
    leaves the text out: a hash of a short one could be guessed back. "text" is for judge(), and never saved."""
    out, seen = {}, Counter()
    for path, line, rule, level, secret in sorted(items):
        same = (rule, path, "" if secret else lines.at(path, line))
        seen[same] += 1
        text = json.dumps([tool, *same, seen[same]])
        out["f-" + hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]] = {
            "rule": rule, "path": path, "line": line, "level": level, "secret": secret, "text": same[2]}
    return out


# -- what's saved ----------------------------------------------------------

def home(root):
    return Path(root) / ".sanvio" / "findings"


def saved(root):
    """Every repo's saved findings, as a list."""
    out = []
    for path in sorted(home(root).glob("*.json")):
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            raise Refused("{} can't be read. Delete it and read the report again".format(path))
    return out


def read(report, folder, kind, root=ROOT, out=print):
    repo_root = top_of(folder)
    found, silenced, left, _ = parse(load(report), repo_root)
    repo = repo_of(repo_root)
    path = home(root) / (re.sub(r"[^\w.-]", "--", repo) + ".json")
    mine = next((one for one in saved(root) if one["repo"] == repo), {"repo": repo, "tools": {}})
    mine["folder"] = str(repo_root)
    for tool, items in found.items():
        before = mine["tools"].get(tool)
        mine["tools"][tool] = {"kind": kind, "findings": {
            key: {name: item[name] for name in ("rule", "path", "line", "level", "secret")} for key, item in items.items()}}
        out("{}: {} finding{} in {}".format(tool, len(items), "" if len(items) == 1 else "s", repo))
        if before is not None:
            was = set(before["findings"])
            out("  since the last report: {} new, {} gone, {} still there".format(
                len(set(items) - was), len(was - set(items)), len(was & set(items))))
        for rule, n in Counter(i["rule"] for i in items.values()).most_common(10):
            out("  {:>5}  {}".format(n, rule))
        if sum(silenced[tool].values()):
            out("  {} more are silenced in the code, and left out".format(sum(silenced[tool].values())))
    if left:
        out("Left out: {}, because the file isn't in {} or its name can't be used safely".format(left, repo_root.name))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(mine, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    if any(i["secret"] for items in found.values() for i in items.values()):
        out("Secrets are among them. Replace each one where it was issued first: taking it out of the code leaves it "
            "in the history. Then delete the report, which may hold them.")


def show(folder=None, rule=None, root=ROOT, out=print):
    only = repo_of(top_of(folder)) if folder else None
    shown = False
    for one in saved(root):
        if only and one["repo"] != only:
            continue
        groups = defaultdict(list)
        for tool, held in one["tools"].items():
            for key, item in held["findings"].items():
                if rule in (None, item["rule"]):
                    groups[(item["secret"], LEVELS.index(item["level"]), tool, item["rule"])].append((item, key))
        if not groups:
            continue
        shown = True
        out(one["repo"])
        for (secret, level, tool, name), items in sorted(groups.items(), key=lambda g: (g[0][:2], -len(g[1]), g[0])):
            note = "  a secret: replace it, no ticket" if secret else ""
            out("  {:<8} {:>5}  {} {}{}".format(LEVELS[level], len(items), tool, name, note))
            if rule:
                for item, key in sorted(items, key=lambda i: (i[0]["path"], i[0]["line"])):
                    out("    {}  {}:{}".format(key, item["path"], item["line"]))
    if not shown:
        out("Nothing saved{}. Start with: {} read <report.sarif> --in <folder>".format(
            " for that" if folder or rule else "", TYPED))


# -- drafting --------------------------------------------------------------

TICKET = """Fix {n} {rule} finding{s} in {where}

## What and why

TO WRITE: what {tool}'s rule `{rule}` means here and why it matters, in a sentence or two.

## Done means

- A new {tool} scan no longer reports the finding{s} below, and the number for `{rule}` in the whole repo is at
  least {n} lower.
- The code is fixed. Nothing silences the scanner: no ignore comment, no change to its settings or a baseline.
- The tests pass.

## Out of scope

- Other findings of the same rule, and any other rule.

## Pointers

{places}

Findings: `{tool}` `{rule}` {ids}
"""


def said_yes(question):
    if not sys.stdin or not sys.stdin.isatty():
        return False
    try:
        return input(question + " Type yes to go on: ").strip().lower() == "yes"
    except EOFError:
        return False


def draft(ids, public_ok=False, root=ROOT, out=print):
    ids = list(dict.fromkeys(ids))
    picked = [(one["repo"], tool, held["kind"], key, held["findings"][key]) for one in saved(root)
              for tool, held in one["tools"].items() for key in ids if key in held["findings"]]
    missing = [key for key in ids if key not in {p[3] for p in picked}]
    if missing:
        raise Refused("nothing saved has the ID {}. {} list --rule <rule> shows them".format(missing[0], TYPED))
    if len(ids) > PER_TICKET:
        raise Refused("{} findings is too many for one ticket: {} at most".format(len(ids), PER_TICKET))
    if len({(repo, tool, item["rule"]) for repo, tool, _, _, item in picked}) > 1:
        raise Refused("one ticket is for one rule in one repo")
    if any(item["secret"] for *_, item in picked):
        raise Refused("a secret in the code doesn't go to the loop: replace it where it was issued first, because "
                      "taking it out of the code leaves it in the history")
    repo, tool, kind, _, first = picked[0]
    if kind == "security" and not public_ok:
        seen = (gh("repo", "view", repo, "--json", "visibility", "-q", ".visibility") or "").strip().upper()
        if seen not in ("PRIVATE", "INTERNAL"):
            why = "{} is public".format(repo) if seen == "PUBLIC" else "can't tell whether {} is private".format(repo)
            warning = ("{}, and a ticket there would show an unfixed security problem to anyone. GitHub's private "
                       "vulnerability reporting keeps it hidden until it's fixed.".format(why))
            if not said_yes(warning + "\nDraft it anyway?"):
                raise Refused(warning + " To draft it anyway, once a person has said yes: add --public-ok")
    picked.sort(key=lambda p: (p[4]["path"], p[4]["line"]))
    files = sorted({item["path"] for *_, item in picked})
    n = len(picked)
    text = TICKET.format(
        n=n, s="" if n == 1 else "s", rule=first["rule"], tool=tool,
        where=files[0] if len(files) == 1 else "{} files".format(len(files)),
        places="\n".join("- `{}`, line {}".format(item["path"], item["line"]) for *_, item in picked),
        ids=" ".join(key for *_, key, _ in picked))
    folder = home(root) / "tickets"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "{}-{}.md".format(re.sub(r"[^\w.-]", "--", repo), picked[0][3])
    path.write_text(text, encoding="utf-8")
    out("{}\nIts first line is the title and the rest is the body. Write the part marked TO WRITE before anyone opens "
        "it, and keep the last line: verify reads it.".format(path))
    return path


# -- checking a fix --------------------------------------------------------

def settings(root):
    try:
        found = json.loads((Path(root) / "loop.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise Refused("loop.json can't be read")
    return found if isinstance(found, dict) else {}


def scan_for(cfg, repo, tool):
    """The command that scans repo with tool, from the factory's own loop.json and nowhere else."""
    block = cfg.get("findings")
    scans = block.get("scans") if isinstance(block, dict) else None
    named = next((v for k, v in scans.items() if k.lower() == repo.lower()), None) if isinstance(scans, dict) else None
    command = next((v for k, v in named.items() if k.lower() == tool.lower()), None) if isinstance(named, dict) else None
    if command is None:
        raise Refused("loop.json's \"findings\" names no {} scan for {}, so the fix wasn't checked".format(tool, repo))
    if not isinstance(command, str) or "{report}" not in command:
        raise Refused("the {} scan for {} in loop.json needs {{report}} where its report goes, so the fix wasn't "
                      "checked".format(tool, repo))
    return command


def base_of(checkout, cfg, root):
    """The branch a repo's work starts from, as the loop reads it: the repo's own loop.json, else the factory's
    "projects" entry for it, else main."""
    common = Path(git(checkout, "rev-parse", "--git-common-dir").strip())
    clone = (common if common.is_absolute() else Path(checkout) / common).resolve().parent
    if clone == Path(root).resolve():
        return cfg.get("base") or "main"
    block = cfg.get("projects")
    block = block.get(clone.name) if isinstance(block, dict) else None
    return settings(clone).get("base") or (block.get("base") if isinstance(block, dict) else None) or "main"


def copy_of(checkout, commit, where):
    """A clean copy of one commit, so nothing a scan writes, and no file that isn't committed, changes the answer."""
    git(checkout, "clone", "-q", "--shared", "--no-checkout", str(checkout), str(where))
    git(where, "checkout", "-q", "--detach", commit)
    return Path(where).resolve()


def scan(command, copy, tool, report):
    """(findings, silenced by rule, how much it couldn't read) from running command in copy. A scanner exits with an error when it finds
    something, so what it wrote decides and not its exit code."""
    path = '"{}"'.format(report) if os.name == "nt" else shlex.quote(str(report))
    # nosec B602: the factory's owner wrote this command in loop.json, and it runs through the shell on purpose
    done = subprocess.run(command.replace("{report}", path), cwd=str(copy), shell=True,  # nosec B602
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if not report.is_file():
        raise Refused("the {} scan wrote no report (exit {}), so the fix wasn't checked".format(tool, done.returncode))
    found, silenced, left, unread = parse(load(report), copy)
    name = next((one for one in found if one.lower() == tool.lower()), None)
    if name is None:
        raise Refused("the scan's report isn't from {}, so the fix wasn't checked".format(tool))
    return found[name], silenced[name], left + unread


def scanner_part(path, text):
    """The part of a shared settings file that a scanner reads."""
    if path.endswith("package.json"):
        try:
            found = json.loads(text or "{}")
            return [found.get(key) for key in ("eslintConfig", "eslintIgnore", "biome")]
        except (ValueError, AttributeError):
            return text
    part, inside = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("["):
            inside = bool(SECTION.match(line))
        if inside:
            part.append(line)
    return part


def silencers(checkout, base, head, commands):
    """What the change did to quiet a scanner, as sentences."""
    out, counts, shown, path = [], Counter(), {}, ""
    diff = git(checkout, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "-U0", base, head)
    in_hunk = False
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            in_hunk, path = False, ""
        elif line.startswith("@@"):
            in_hunk = True
        elif not in_hunk and line.startswith(("--- a/", "+++ b/")):
            path = line[6:].strip().strip('"')
        elif in_hunk and line[:1] in "+-" and not path.lower().endswith(PROSE):
            mark = SILENCES.search(line[1:])
            if mark:
                # To the end of the line and in this file: "noqa: E402" that became "noqa: E402, F401" is new.
                key = (path, " ".join(line[1:][mark.start():].split()))
                counts[key], shown[key] = counts[key] + (1 if line[0] == "+" else -1), mark.group(0)
    out += sorted({"it adds or changes {} in {}".format(shown[key], key[0] or "a file") for key, n in counts.items() if n > 0})
    words = {w.strip("\"'").split("=")[-1].replace("\\", "/") for command in commands for w in command.split()}
    words = {w[2:] if w.startswith("./") else w for w in words}
    for path in git(checkout, "diff", "--name-only", "-z", "--no-renames", base, head).split("\0"):
        if not path:
            continue
        if SETTINGS.search(path) or path in words:
            out.append("it changes {}, which tells a scanner what to report".format(path))
        elif SHARED.search(path):
            before, after = (scanner_part(path, git(checkout, "show", "{}:{}".format(c, path), check=False))
                             for c in (base, head))
            if before != after:
                out.append("it changes a scanner's settings in {}".format(path))
    return out


def judge(tool, rule, ids, before, after):
    """(whether the fix holds, what to say). before and after are each what scan() gave. Three things must be so,
    because each alone can be true of a change that isn't the fix: those very findings are gone, the rule's number fell
    in each of their files, and it fell in the whole repo."""
    there = [key for key in ids if key in before[0] and before[0][key]["rule"] == rule]
    if not there:
        return False, ("none of the ticket's findings are in a scan of the commit the work started from, so there's "
                       "nothing to check the fix against. Is it the same scan the report came from?")
    if after[2] > before[2]:
        return False, "{} couldn't read something it could before, so the fix wasn't checked. Is there a syntax " \
                      "error?".format(tool)

    def fell(part):
        """Whether each part of the repo that part() names has as many fewer as the ticket names there."""
        was, now = (Counter(part(i) for i in side[0].values() if i["rule"] == rule) for side in (before, after))
        return all(was[key] - now[key] >= n for key, n in Counter(part(before[0][key]) for key in there).items())

    was, now = (sum(1 for item in side[0].values() if item["rule"] == rule) for side in (before, after))
    counts = "{} {}: {} before, {} after".format(tool, rule, was, now)
    if after[1][rule] > before[1][rule]:
        return False, "{}, but {} more are silenced".format(counts, after[1][rule] - before[1][rule])
    # By the line's text and not by ID: with one of two identical lines fixed, the other takes the first one's ID.
    if not fell(lambda item: (item["path"], item["text"])):
        return False, "{}. At least one the ticket names is still there".format(counts)
    if not fell(lambda item: item["path"]) or not fell(lambda item: None):
        return False, "{}. The ticket's lines changed, but the problem is still there or came back elsewhere".format(counts)
    gone = "" if len(there) == len(ids) else " ({} of the ticket's {} were already gone)".format(
        len(ids) - len(there), len(ids))
    return True, "{}. The ticket's {} no longer reported{}".format(
        counts, "one is" if len(there) == 1 else "{} are".format(len(there)), gone)


def verify(repo, issue, checkout, base=None, root=ROOT, out=print):
    """0 when the ticket's findings are gone or it names none, else 1."""
    cfg = settings(root)
    if cfg.get("tracker", "github") != "github":
        raise Refused("findings can read tickets on GitHub only, so this one wasn't checked. Take the verify hook out "
                      "of loop.json")
    checkout = top_of(checkout)
    repo = repo or repo_of(checkout)
    if not REPO.fullmatch(repo):
        raise Refused("{} has no GitHub repo as its origin, so the ticket can't be read".format(checkout))
    body = gh("issue", "view", str(issue), "-R", repo, "--json", "body", "-q", ".body")
    if body is None:
        raise Refused("couldn't read #{} in {}, so the fix wasn't checked".format(issue, repo))
    named = [(tool, rule, ids.split()) for tool, rule, ids in NAMED.findall(body)
             if TOOL.fullmatch(tool) and RULE.fullmatch(rule)]
    if not named:
        if re.search(r"\bf-[0-9a-f]{12}\b", body):
            raise Refused("#{} holds finding IDs, but its Findings: line was changed, so the fix wasn't "
                          "checked".format(issue))
        out("#{} names no findings, so nothing was checked".format(issue))
        return 0
    commands = {tool: scan_for(cfg, repo, tool) for tool, _, _ in named}
    head = git(checkout, "rev-parse", "HEAD").strip()
    branch = base or base_of(checkout, cfg, root)
    start = git(checkout, "merge-base", "origin/" + branch, head).strip()
    good = True
    with tempfile.TemporaryDirectory(prefix="sanvio-findings-", ignore_cleanup_errors=True) if sys.version_info >= (
            3, 10) else tempfile.TemporaryDirectory(prefix="sanvio-findings-") as tmp:
        tmp = Path(tmp).resolve()
        copies = [copy_of(checkout, commit, tmp / name) for name, commit in (("before", start), ("after", head))]
        for why in silencers(checkout, start, head, commands.values()):
            good = False
            out("FAIL  {}. A person decides whether that's right".format(why))
        for number, (tool, command) in enumerate(sorted(commands.items())):
            sides = [scan(command, copy, tool, tmp / "{}-{}.sarif".format(copy.name, number)) for copy in copies]
            for one, rule, ids in named:
                if one == tool:
                    held, why = judge(tool, rule, ids, *sides)
                    good = good and held
                    out("{}  {}".format("PASS" if held else "FAIL", why))
    out("The fix holds." if good else "The fix wasn't accepted.")
    return 0 if good else 1


def told():
    """(repo, issue, checkout) from the loop's event on stdin."""
    try:
        event = json.loads(sys.stdin.read())
        repo, issue, checkout = event["repo"], event["issue"], event["checkout"]
    except (ValueError, KeyError, TypeError):
        raise Refused("stdin isn't one of the loop's events. By hand: {} verify --issue <N> --checkout "
                      "<folder>".format(TYPED))
    if type(issue) is not int or not isinstance(repo, str) or not isinstance(checkout, str):
        raise Refused("the event names no issue with a checkout: run verify at pre:scale")
    return repo, issue, checkout


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("read", help="save what a scanner's SARIF report found")
    p.add_argument("report")
    p.add_argument("--in", dest="folder", required=True, metavar="FOLDER", help="the repo it's about, such as projects/app")
    p.add_argument("--kind", choices=("debt", "security"), default="security",
                   help="security, the default, asks before a ticket goes in a public repo")
    p = sub.add_parser("list", help="what's saved, by rule, most serious first")
    p.add_argument("--in", dest="folder", metavar="FOLDER", help="one repo only")
    p.add_argument("--rule", help="one rule only, each finding with its ID")
    p = sub.add_parser("draft", help="write one ticket for up to {} findings of one rule".format(PER_TICKET))
    p.add_argument("ids", nargs="+", metavar="ID")
    p.add_argument("--public-ok", action="store_true",
                   help="a person has said yes to a security ticket in a public repo")
    p = sub.add_parser("verify", help="scan again and say whether a ticket's findings are gone")
    p.add_argument("--issue", type=int, help="the ticket. Without it, the loop's event is read from stdin")
    p.add_argument("--checkout", help="the folder with the fix, committed")
    p.add_argument("--repo", help="owner/name, when it isn't the checkout's origin")
    p.add_argument("--base", help="the branch the work started from, when it isn't the loop's")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        if args.command == "read":
            read(args.report, args.folder, args.kind, root)
        elif args.command == "list":
            show(args.folder, args.rule, root)
        elif args.command == "draft":
            draft(args.ids, args.public_ok, root)
        else:
            if (args.issue is None) != (args.checkout is None):
                raise Refused("by hand, verify needs both --issue and --checkout")
            # The loop ends a hook that takes too long with SIGTERM: leave no copy behind then either.
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
            repo, issue, checkout = (args.repo, args.issue, args.checkout) if args.issue is not None else told()
            return verify(repo, issue, checkout, args.base, root)
    except Refused as why:
        print("FAIL  {}".format(why) if args.command == "verify" else "Refused: {}".format(why), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
