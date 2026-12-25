#!/usr/bin/env python3
"""Keep a discovery session honest: its answers, its sources, and a check that the report cites them.

    ./factory discovery start acme                 # a new session, or where an old one left off
    ./factory discovery repo acme projects/app     # read a repo and add it as a source, S1
    ./factory discovery page acme "Release guide, https://wiki.example/release"   # add a wiki page, S2
    ./factory discovery status acme                # what's answered, what's read, what to ask next
    ./factory discovery check acme                 # exit 1 until the report and tickets hold up

The discovery skill (skills/discovery/SKILL.md) runs the conversation and writes the report; this keeps the record.
A session is a folder, .sanvio/discovery/<name>/, which git ignores: answers.md, sources.json, a facts file for each
repo, then report.md and ticket-1.md onwards.

Reading a repo runs nothing in it and changes nothing. It counts commits and people, and never names a person.
Standard library only, Python 3.9+. docs/discovery.md has more.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# What a person types to run this. A factory from before 2027.01 has no ./factory.
TYPED = "./factory discovery" if (ROOT / "factory").is_file() else "python3 scripts/discovery.py"
SESSIONS = ROOT / ".sanvio" / "discovery"
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_BYTES = 1_000_000

QUESTIONS = [
    "What does your team make or run, and who depends on it?",
    "Which work keeps coming back that a careful newcomer could do from written instructions?",
    "What waits longest to get done, and what is it waiting for?",
    "Think of the last small change you shipped. Who asked, who made it, who checked it, and how long did it take?",
    "How do you know a change is right before it goes out?",
    "What must never change without a person deciding?",
    "What information can't leave your systems, and who approves a new tool?",
    "Who would read the pull requests the factory opens, and how many a week could they manage?",
    "Where are your written standards and how-to pages, if you have them?",
    "Three months from now, what would make this worth it? A number helps, if you have one.",
]
# What was said about the AI model reading their material. It has its own heading above the questions in answers.md.
ALLOWED = "May the AI model read this material?"
SECTIONS = ["In short", "Where the factory fits", "Not a good fit", "What to put in place first", "First tickets",
            "Open questions", "Next step"]
CITED = {"Where the factory fits": 1, "Not a good fit": 1, "What to put in place first": 0}  # section: fewest rows
TICKET = ["What and why", "Done means", "Out of scope"]
FEWEST, MOST = 3, 5  # tickets
CITE = re.compile(r"\[(Q\d+|S\d+(?: [^\]\n]+)?)\](?!\()")
PLACEHOLDER = re.compile(r"\{\{|\b(?:TODO|TBD|FIXME)\b|<[a-z][a-z ]+>")

LANGUAGES = {".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".ts": "TypeScript",
             ".tsx": "TypeScript", ".java": "Java", ".kt": "Kotlin", ".scala": "Scala", ".go": "Go", ".cs": "C#",
             ".rb": "Ruby", ".php": "PHP", ".rs": "Rust", ".c": "C", ".h": "C", ".cpp": "C++", ".cc": "C++",
             ".swift": "Swift", ".sql": "SQL", ".tf": "Terraform", ".sh": "Shell", ".ps1": "PowerShell",
             ".vue": "Vue", ".html": "HTML", ".css": "CSS", ".scss": "CSS"}
SKIP_DIRS = {".git", "node_modules", "vendor", "dist", "build", "target", ".venv", "venv", "__pycache__", ".sanvio",
             "third_party", "site-packages"}
TEST_FILE = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*$|[._-](test|spec)\.[^/]+$|_test\.go$|Tests?\.(java|cs|kt)$")
CI_FILE = re.compile(r"^(\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml|azure-pipelines\.ya?ml|Jenkinsfile|"
                     r"\.circleci/config\.yml|bitbucket-pipelines\.yml|buildspec\.ya?ml)$")
AGENT_FILE = re.compile(r"^(AGENTS|CLAUDE|GEMINI)\.md$|^\.github/copilot-instructions\.md$|^\.cursor/rules/")
MARKER = re.compile(r"(?:#|//|/\*|--|<!--)\s*(TODO|FIXME|HACK)\b")


class Refused(Exception):
    """It can't be done. The message is one line."""


# -- the session -----------------------------------------------------------

class Session:
    def __init__(self, name, must_exist=True):
        if not NAME.match(name):
            raise Refused("{!r} isn't a session name: use lowercase letters, digits and dashes".format(name))
        self.name, self.dir = name, SESSIONS / name
        if must_exist and not (self.dir / "answers.md").exists():
            raise Refused("there's no session called {}. Start it: {} start {}".format(name, TYPED, name))

    def read(self, name):
        try:
            return (self.dir / name).read_text(encoding="utf-8")
        except OSError:
            return None

    def write(self, name, text):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / name).write_text(text, encoding="utf-8")

    def answers(self):
        """{question number: answer}, the answered ones only."""
        parts = re.split(r"^## Q(\d+)\b[^\n]*$", self.read("answers.md") or "", flags=re.M)
        found = {int(n): body.strip() for n, body in zip(parts[1::2], parts[2::2])}
        return {n: body for n, body in found.items() if body}

    def allowed(self):
        """What answers.md says about the AI model reading their material, or ''."""
        found = re.search(r"^## " + re.escape(ALLOWED) + r"[ \t]*$(.*?)(?=^## |\Z)", self.read("answers.md") or "", re.S | re.M)
        return found.group(1).strip() if found else ""

    def sources(self):
        text = self.read("sources.json")
        if text is None:
            return []
        try:
            found = json.loads(text)
            assert isinstance(found, list) and all(s["kind"] in ("repo", "page") and isinstance(s["what"], str) for s in found)
            return found
        except (ValueError, KeyError, TypeError, AssertionError):
            raise Refused("sources.json can't be read. Put it back as it was, or delete it and add the sources again")

    def add(self, kind, what):
        """The source's label, S1 onwards. One added before keeps its label."""
        found = self.sources()
        for n, source in enumerate(found, 1):
            if (source["kind"], source["what"]) == (kind, what):
                source["read"] = date.today().isoformat()
                break
        else:
            found.append({"kind": kind, "what": what, "read": date.today().isoformat()})
            n = len(found)
        self.write("sources.json", json.dumps(found, indent=2) + "\n")
        return "S{}".format(n)


def blank_answers(name):
    out = ["# Discovery answers: {}".format(name), "",
           "Write each answer under its question, in the person's own words. An empty one hasn't been answered yet.",
           "\"We don't know\" is an answer.", "", "## " + ALLOWED, "", ""]
    for n, question in enumerate(QUESTIONS, 1):
        out += ["## Q{}. {}".format(n, question), "", ""]
    return "\n".join(out)


def status(session):
    answers, sources = session.answers(), session.sources()
    left = [n for n in range(1, len(QUESTIONS) + 1) if n not in answers]
    out = ["Session {}: {} of {} questions answered.".format(session.name, len(QUESTIONS) - len(left), len(QUESTIONS))]
    out += ["  S{} {}: {} (read {})".format(n, s["kind"], s["what"], s.get("read", "?")) for n, s in enumerate(sources, 1)]
    if not session.allowed():
        out.append("  Not saved yet: whether the AI model may read their material. Ask, then write the answer in answers.md "
                   "under \"## {}\"".format(ALLOWED))
    if not sources:
        out.append("  Nothing read yet. Add a repo: {} repo {} <folder>".format(TYPED, session.name))
    if left:
        out.append("Ask next: Q{}. {}".format(left[0], QUESTIONS[left[0] - 1]))
    elif session.read("report.md") is None:
        out.append("Every question is answered. Next: the report.")
    else:
        out.append("The report is drafted. Next: {} check {}".format(TYPED, session.name))
    return "\n".join(out)


# -- reading a repo --------------------------------------------------------

def git(root, *args):
    """git's output for a read, or None. The repo's own settings mustn't start a program: a filesystem monitor or a
    signature checker can, so both are off."""
    try:
        done = subprocess.run(["git", "--no-pager", "-c", "core.fsmonitor=false", "-c", "log.showSignature=false",
                               "-C", str(root)] + list(args), capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


def files_in(root):
    out = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard") if (root / ".git").exists() else None
    if out is not None:
        names = {n for n in out.split("\0") if n}
    else:
        names = set()
        for folder, folders, files in os.walk(str(root)):
            folders[:] = [f for f in folders if f not in SKIP_DIRS]
            names.update((Path(folder) / f).relative_to(root).as_posix() for f in files)
    return sorted(n for n in names if not SKIP_DIRS & set(n.split("/")[:-1]))


def text_of(path):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    return None if b"\0" in data[:8000] else data.decode("utf-8", "replace")


def test_command(root, names):
    """(the command that seems to run the tests, the file that says so), or (None, None)."""
    if "package.json" in names:
        try:
            script = json.loads(text_of(root / "package.json") or "{}").get("scripts", {}).get("test", "")
        except (ValueError, AttributeError):
            script = ""
        if script and "no test specified" not in script:
            return "npm test", "package.json"
    if "Makefile" in names and re.search(r"^test:", text_of(root / "Makefile") or "", re.M):
        return "make test", "Makefile"
    for name, command in (("go.mod", "go test ./..."), ("Cargo.toml", "cargo test"), ("pom.xml", "mvn test"),
                          ("build.gradle", "gradle test"), ("build.gradle.kts", "gradle test"), ("tox.ini", "tox"),
                          ("pytest.ini", "pytest")):
        if name in names:
            return command, name
    if "pyproject.toml" in names and "pytest" in (text_of(root / "pyproject.toml") or ""):
        return "pytest", "pyproject.toml"
    return None, None


def facts(root):
    """What a repo shows about how ready it is for the loop. Every place is (file, line or None)."""
    names, lines, markers = files_in(root), Counter(), []
    for name in names:
        language = LANGUAGES.get(Path(name).suffix.lower())
        text = text_of(root / name) if language else None
        if text is None:
            continue
        lines[language] += text.count("\n") + 1
        markers += [(name, n) for n, line in enumerate(text.split("\n"), 1) if MARKER.search(line)]
    command, said_by = test_command(root, set(names))
    found = {
        "files": len(names), "lines": dict(lines.most_common(6)),
        "tests": [n for n in names if TEST_FILE.search(n) and Path(n).suffix.lower() in LANGUAGES
                  and not n.endswith("__init__.py")],
        "test_command": command, "test_command_from": said_by,
        "ci": [n for n in names if CI_FILE.match(n)],
        "readme": next((n for n in names if n.lower() in ("readme.md", "readme.rst", "readme.txt", "readme")), None),
        "docs": len([n for n in names if n.lower().endswith((".md", ".rst", ".adoc")) and "/" in n]),
        "agent_rules": [n for n in names if AGENT_FILE.search(n)],
        "markers": markers, "commits": None, "people": None, "small": None, "busiest": []}
    log = git(root, "log", "--since=90 days ago", "--no-merges", "--no-show-signature", "--name-only", "--format=%x01%ae")
    if log is not None:
        commits = [c.strip("\n").split("\n") for c in log.split("\x01")[1:]]
        touched = [[f for f in c[1:] if f] for c in commits]
        found["commits"], found["people"] = len(commits), len({c[0].lower() for c in commits})
        found["small"] = len([t for t in touched if 0 < len(t) <= 3])
        have = set(names)
        found["busiest"] = [(f, n) for f, n in Counter(f for t in touched for f in t if f in have).most_common(8) if n > 2]
    return found


def facts_page(label, what, found):
    def count(n, one, many):
        return "{} {}".format(n, one if n == 1 else many)

    def cite(name, line=None):
        return "[{} {}{}]".format(label, name, ":{}".format(line) if line else "")

    def row(topic, value, places):
        return "| {} | {} | {} |".format(topic, value, " ".join(places) or "[{}]".format(label))

    out = ["# What {} shows".format(what), "",
           "Read by a script, which ran nothing in it. Copy a citation as it is into the report.", "",
           "| What | Found | Where |", "|---|---|---|",
           row("Size", "{} files; lines: {}".format(found["files"], ", ".join(
               "{} {}".format(k, v) for k, v in found["lines"].items()) or "none in a language it knows"), []),
           row("Tests", "{} test files".format(len(found["tests"])), [cite(n) for n in found["tests"][:3]]),
           row("Test command", found["test_command"] or "None found. The loop needs one, or its work goes out untested",
               [cite(found["test_command_from"])] if found["test_command"] else []),
           row("CI", "{} files".format(len(found["ci"])) if found["ci"] else "None found", [cite(n) for n in found["ci"][:3]]),
           row("README", "Yes" if found["readme"] else "None found", [cite(found["readme"])] if found["readme"] else []),
           row("Other docs", "{} pages".format(found["docs"]), []),
           row("Rules for agents", "Yes" if found["agent_rules"] else "None found", [cite(n) for n in found["agent_rules"][:3]]),
           row("TODO, FIXME and HACK notes", len(found["markers"]), [cite(*m) for m in found["markers"][:8]])]
    if found["commits"] is None:
        out.append(row("Last 90 days", "No git history to read", []))
    else:
        out.append(row("Last 90 days", "{} by {}; {} touched three files or fewer".format(
            count(found["commits"], "commit", "commits"), count(found["people"], "person", "people"), found["small"]), []))
    out += [row("Changes often", "{} commits in 90 days".format(n), [cite(f)]) for f, n in found["busiest"]]
    return "\n".join(out + ["", "A count is a place to start asking, not a finding. Read the code before you cite it.", ""])


# -- the check -------------------------------------------------------------

def sections(text):
    """{heading: body} for a page's ## headings."""
    parts = re.split(r"^## +(.+?) *$", text, flags=re.M)
    return dict(zip(parts[1::2], (p.strip() for p in parts[2::2])))


def rows(body):
    """A table's rows, without its heading."""
    lines = [line.strip() for line in body.split("\n") if line.strip().startswith("|")]
    return lines[2:]


def cite_problem(cite, answers, sources):
    """Why a citation doesn't hold up, or None."""
    if cite.startswith("Q"):
        n = int(cite[1:])
        return None if n in answers else "[{}] isn't an answered question".format(cite)
    label, _, place = cite.partition(" ")
    n = int(label[1:])
    if not 1 <= n <= len(sources):
        return "[{}] isn't a source in this session".format(cite)
    if not place or sources[n - 1]["kind"] == "page":
        return None
    found = re.match(r"^(.+?)(?::(\d+)(?:-\d+)?)?$", place)
    root = Path(sources[n - 1]["what"])
    root = (root if root.is_absolute() else ROOT / root).resolve()
    path = (root / found.group(1)).resolve()
    if root not in path.parents or not path.exists():
        return "[{}]: that file isn't in {}".format(cite, sources[n - 1]["what"])
    if found.group(2):
        text = text_of(path)
        if text is None or not 1 <= int(found.group(2)) <= text.count("\n") + 1:
            return "[{}]: the file has no such line".format(cite)
    return None


def check(session):
    """Everything wrong with the report and its tickets, one line each."""
    answers, sources, out = session.answers(), session.sources(), []
    report = session.read("report.md")
    if report is None:
        return ["report.md isn't written yet"]
    if not sources:
        out.append("no source was read: add a repo or a page first")
    if not session.allowed():
        out.append("answers.md: nothing under \"## {}\": ask, and write down what they said, by role and with the "
                   "date".format(ALLOWED))
    found = sections(report)
    for name in SECTIONS:
        if not found.get(name):
            out.append("report.md: the section \"{}\" is {}".format(name, "empty" if name in found else "missing"))
    for name, fewest in CITED.items():
        table = rows(found.get(name, ""))
        if len(table) < fewest and found.get(name):
            out.append("report.md: \"{}\" needs a table with at least {} row".format(name, fewest))
        for row in table:
            if not CITE.search(row):
                out.append("report.md: \"{}\" has a row that cites nothing: {}".format(name, row[:80]))
    tickets = sorted(session.dir.glob("ticket-*.md"))
    if not FEWEST <= len(tickets) <= MOST:
        out.append("{} tickets: write {} to {}".format(len(tickets), FEWEST, MOST))
    pages = [("report.md", report)]
    for path in tickets:
        text = path.read_text(encoding="utf-8")
        pages.append((path.name, text))
        parts = sections(text)
        for name in TICKET:
            if not re.sub(r"<!--.*?-->", "", parts.get(name, ""), flags=re.S).strip(" -\n"):
                out.append("{}: \"{}\" is missing or empty".format(path.name, name))
        if CITE.search(text):
            out.append("{}: it cites {}, which means nothing outside this session: say it in words".format(
                path.name, CITE.search(text).group(0)))
        if path.name not in found.get("First tickets", ""):
            out.append("report.md: \"First tickets\" doesn't name {}".format(path.name))
    for name, text in pages:
        for match in PLACEHOLDER.finditer(re.sub(r"`[^`\n]*`|<!--.*?-->", "", text, flags=re.S)):
            out.append("{}: a placeholder is left in: {}".format(name, match.group(0)))
        for cite in sorted(set(CITE.findall(text))):
            why = cite_problem(cite, answers, sources)
            if why:
                out.append("{}: {}".format(name, why))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, about, extra in (("start", "begin a session, or say where it left off", None),
                               ("repo", "read a repo and add it as a source", "folder"),
                               ("page", "add a wiki page or document as a source", "what"),
                               ("status", "what's answered and what to ask next", None),
                               ("check", "exit 1 until the report and tickets hold up", None)):
        one = sub.add_parser(name, help=about)
        one.add_argument("session")
        if extra:
            one.add_argument(extra)
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        session = Session(args.session, must_exist=args.command != "start")
        if args.command == "start" and session.read("answers.md") is None:
            session.write("answers.md", blank_answers(session.name))
        if args.command == "repo":
            root = Path(args.folder).resolve()
            if not root.is_dir():
                raise Refused("{} isn't a folder".format(args.folder))
            what = root.relative_to(ROOT).as_posix() if ROOT in root.parents else str(root)
            label = session.add("repo", what)
            session.write("facts-{}.md".format(label), facts_page(label, what, facts(root)))
            print("{} is {}. What it shows: {}".format(label, what, session.dir / "facts-{}.md".format(label)))
        elif args.command == "page":
            what = " ".join(args.what.split())
            if not what:
                raise Refused("say which page: its title, and its address if it has one")
            print("{} is {}".format(session.add("page", what), what))
        elif args.command == "check":
            wrong = check(session)
            print("\n".join("FAIL " + line for line in wrong) or "PASS every claim in the report has a source")
            return 1 if wrong else 0
        else:
            print(status(session))
    except Refused as err:
        print("ERROR {}".format(err), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
