#!/usr/bin/env python3
"""Keep AWS's code review agents on this factory's rules, and have one scan a change before its pull request (SPEC-015).

    ./factory aws-code-review security --project projects/app [--check]   # .awssecurityagent/filtering.md in the repo
    ./factory aws-code-review devops --project projects/app [--out <folder>] [--check]   # .aws-code-review.yaml
    ./factory aws-code-review pack --out <folder>          # a requirement for each thing to look for
    ./factory aws-code-review except --finding "<what it says>" --reason "<why it's accepted>"
    ./factory aws-code-review due                          # accepted findings it's time to look at again
    ./factory aws-code-review scan projects/app            # one scan, by hand. It calls AWS
    ./factory aws-code-review check                        # the loop's hook runs this. It calls AWS

The rules are steering/review-rules.json, which comes with the extension, and steering/review-exceptions.json, which is
the team's own: except adds to it, and an update never touches it. Everything but scan and check writes files, never calls
AWS, and works without the rest of the factory, so a product repo's CI can run it on its main. scripts/aws_scan.py has the scan.

Exits 0 when done, and 1 when it wasn't, a copy differs, or an exception is due. Standard library only, Python 3.9+.
docs/aws-code-review.md has more.
"""
import argparse
import datetime
import difflib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES, EXCEPTIONS = "steering/review-rules.json", "steering/review-exceptions.json"
KINDS = ("look-for", "ignore", "boundary")
ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
ISSUE_URL = re.compile(r"https://\S+/issues/(\d+)")
SEEN_BY = ["repo", "view", "--json", "visibility", "-q", ".visibility"]
REVIEW_DAYS = 90
GH_TIMEOUT = 120
# AWS's limits
HINT_LIMIT, HINTS_MOST, PATTERNS_MOST = 500, 20, 1000   # a ContextHint is one line
NAME_LIMIT, DESCRIPTION_LIMIT = 80, 500                 # a requirement's
INSTRUCTIONS_LIMIT = 25 * 1024                          # an Agent Space's
FILTERING, CODE_REVIEW = ".awssecurityagent/filtering.md", ".aws-code-review.yaml"
DONE = "## Done means the gate passes"


class Refused(Exception):
    """Why it wasn't done, in words for the person who asked."""


def text(value):
    return isinstance(value, str) and bool(value.strip())


def one_line(value):
    return " ".join(value.split())


def as_date(value):
    try:
        return datetime.date.fromisoformat(value) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else None
    except (TypeError, ValueError):
        return None


# -- the rules -------------------------------------------------------------

def problems(rules):
    """What's wrong with a list of rules, as sentences. Empty when nothing is."""
    if not isinstance(rules, list):
        return ["the rules aren't a list"]
    wrong, seen = [], set()
    for n, rule in enumerate(rules, 1):
        if not isinstance(rule, dict):
            wrong.append("rule {} isn't an object".format(n))
            continue
        name = rule.get("id")
        named = isinstance(name, str) and ID.fullmatch(name)
        where = name if named else "rule {}".format(n)
        say = ["needs an id of lowercase words joined by dashes"] if not named else ["has an id used twice"] if name in seen else []
        seen.add(name if named else None)
        if rule.get("kind") not in KINDS:
            say.append("needs a kind: {}".format(", ".join(KINDS)))
        if not text(rule.get("text")):
            say.append("needs its text")
        source = rule.get("source")
        if "source" in rule and not (isinstance(source, dict) and text(source.get("file")) and text(source.get("heading"))):
            say.append("has a source without a file and a heading")
        projects = rule.get("projects")
        if "projects" in rule and not (isinstance(projects, list) and projects
                                       and all(text(p) and not re.search(r"[/\\]", p) for p in projects)):
            say.append("has projects that aren't a list of folder names")
        if rule.get("kind") == "ignore":
            say += exception_problems(rule)
        elif "skip" in rule:
            say.append("has skip, which is for an ignore rule")
        wrong += ["{} {}".format(where, one) for one in say]
    return wrong


def exception_problems(rule):
    say, made, again = [], as_date(rule.get("date")), as_date(rule.get("review_by"))
    if not text(rule.get("reason")):
        say.append("needs a reason")
    if not made or not again:
        say.append("needs a date and a review_by date, as YYYY-MM-DD")
    elif again < made:
        say.append("has a review_by before its date")
    issue = rule.get("issue")
    if issue == "none":
        if not text(rule.get("issue_reason")):
            say.append('has "none" for its issue, and no issue_reason')
    elif isinstance(issue, bool) or not isinstance(issue, int) or issue < 1:
        say.append('needs an issue\'s number, or "none" with an issue_reason')
    if "path" in rule and not text(rule["path"]):
        say.append("has an empty path")
    skip = rule.get("skip")
    if "skip" in rule and not (isinstance(skip, list) and skip and all(text(g) and not re.search(r"[\r\n]", g) for g in skip)):
        say.append("has a skip that isn't a list of one-line globs")
    return say


def read_list(path):
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except OSError as why:
        raise Refused("can't read {}: {}".format(path, why.strerror or why))
    except ValueError as why:
        raise Refused("{} isn't JSON: {}".format(path, why))
    if not isinstance(found, list):
        raise Refused("{} doesn't hold a list".format(path))
    return found


def load(root):
    """Every rule, the team's exceptions after those that came with the extension."""
    rules = read_list(root / RULES)
    if (root / EXCEPTIONS).exists():
        rules = rules + read_list(root / EXCEPTIONS)
    wrong = problems(rules)
    if wrong:
        raise Refused("the rules can't be used:\n  " + "\n  ".join(wrong))
    return rules


# -- the files AWS reads ---------------------------------------------------

def write(path, content):
    """Replace a file in one step, so a write that fails leaves the old one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".aws-code-review.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
            out.write(content)
        os.chmod(tmp, 0o644)  # mkstemp's own is for the owner alone
        os.replace(tmp, str(path))
    except BaseException:
        os.unlink(tmp)
        raise


def settle(path, content, check):
    """Write a file, or with check, say how it differs. 1 when it does."""
    if not check:
        write(path, content)
        print("Wrote {}".format(path))
        return 0
    if not path.exists():
        print("{} is missing".format(path))
        return 1
    now = path.read_text(encoding="utf-8")
    if now == content:
        print("{} matches the rules".format(path))
        return 0
    sys.stdout.writelines(difflib.unified_diff(now.splitlines(True), content.splitlines(True), str(path), "from the rules"))
    return 1


def filtering(rules, project):
    """filtering.md: the paths to skip, and each accepted finding as one hint. AWS uses a hint only to drop a finding,
    so nothing to look for ever goes here."""
    patterns, hints = [], []
    for rule in rules:
        if rule["kind"] != "ignore" or project not in rule.get("projects", [project]):
            continue
        patterns += [glob for glob in rule.get("skip", []) if glob not in patterns]
        hints.append("- {}{} Reason: {} ({})".format(
            one_line(rule["text"]), " Applies to {}.".format(one_line(rule["path"])) if "path" in rule else "",
            one_line(rule["reason"]), rule["date"]))
        for size, most, what in ((len(patterns), PATTERNS_MOST, "IgnorePatterns"), (len(hints), HINTS_MOST, "ContextHints"),
                                 (len(hints[-1]), HINT_LIMIT, "characters in one ContextHint")):
            if size > most:
                raise Refused("nothing was written. {} makes it {:,} {}, and AWS's limit is {:,}".format(
                    rule["id"], size, what, most))
    return "\n".join(["# filtering.md", "", "<!-- Written by the factory's aws-code-review from its rules. Change those, not this. -->",
                      "", "## Code Review", "", "### IgnorePatterns", ""] + [line for glob in patterns for line in (glob, "")]
                     + ["### ContextHints", ""] + hints).rstrip("\n") + "\n"


def base_of(root, clone):
    """The branch the repo's pull requests go into, as the loop reads it."""
    for path, keys in ((clone / "loop.json", ()), (root / "loop.json", ("projects", clone.name))):
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for key in keys:
            found = found.get(key) if isinstance(found, dict) else None
        if isinstance(found, dict) and text(found.get("base")):
            return found["base"].strip()
    return "main"


def instructions(root, rules):
    """What the DevOps Agent may do, and what done means here."""
    try:
        after = (root / "AGENTS.md").read_text(encoding="utf-8").split("\n" + DONE + "\n", 1)[1]
    except (OSError, IndexError):
        after = ""
    done = after.strip("\n").split("\n\n")[0]
    if not done.strip() or done.startswith("#"):
        raise Refused('nothing was written. AGENTS.md has no "{}" section with text in it'.format(DONE[3:]))
    limits = ["- " + one_line(rule["text"]) for rule in rules if rule["kind"] == "boundary"] or ["- None set."]
    content = "\n".join(["# Instructions", "", "## Boundaries", ""] + limits + ["", "## Done", "", done, ""])
    if len(content.encode("utf-8")) > INSTRUCTIONS_LIMIT:
        raise Refused("nothing was written. The instructions are over AWS's limit of 25 KB")
    return content


def devops(root, rules, clone, out, check):
    told = instructions(root, rules) if out else None
    code = settle(clone / CODE_REVIEW, "\n".join([
        "# Written by the factory's aws-code-review. Change the repo's base in loop.json, not this.",
        "version: 1", "reviews:", "  default:", "    review_depth: static-analysis", "  overrides:", "    - when:",
        "        target_branch: " + json.dumps(base_of(root, clone)), "      review_depth: verification-testing", ""]), check)
    return max(code, settle(Path(out) / "instructions.md", told, check)) if out else code


def pack(rules, out):
    wanted = [rule for rule in rules if rule["kind"] == "look-for"]
    for rule in wanted:
        for what, size, most in (("id", len(rule["id"]), NAME_LIMIT), ("text", len(rule["text"]), DESCRIPTION_LIMIT)):
            if size > most:
                raise Refused("nothing was written. {}'s {} is {} characters, and AWS's limit is {}".format(
                    rule["id"], what, size, most))
    for rule in wanted:
        settle(Path(out) / (rule["id"] + ".json"), json.dumps(
            {"name": rule["id"], "description": rule["text"], "id": rule["id"]}, indent=2, ensure_ascii=False) + "\n", False)
    return 0


# -- accepted findings -----------------------------------------------------

def gh(root, args):
    try:
        done = subprocess.run(["gh"] + args, cwd=str(root), capture_output=True, stdin=subprocess.DEVNULL, timeout=GH_TIMEOUT)
    except FileNotFoundError:
        raise Refused("nothing was written: gh isn't installed")
    except subprocess.TimeoutExpired:
        raise Refused("nothing was written: gh didn't answer in {} seconds".format(GH_TIMEOUT))
    out, err = (part.decode("utf-8", "replace").strip() for part in (done.stdout, done.stderr))
    if done.returncode != 0:
        raise Refused("nothing was written. gh {} {} failed: {}".format(args[0], args[1], one_line(err or out)[:200]))
    return out


def accept(root, finding, reason, path, projects, public_ok, dry_run, today):
    """Open the issue, then add the exception, so there's never one without the other."""
    rules, finding, reason = load(root), finding.strip(), reason.strip()
    base = "ignore-" + re.sub(r"[^a-z0-9]+", "-", finding.lower()).strip("-")[:40].rstrip("-")
    taken, name, n = {rule["id"] for rule in rules}, base, 1
    while name in taken:
        n += 1
        name = "{}-{}".format(base, n)
    rule = {"id": name, "kind": "ignore", "text": finding, "reason": reason, "date": today.isoformat(),
            "review_by": (today + datetime.timedelta(days=REVIEW_DAYS)).isoformat()}
    if path is not None:
        rule["path"] = path
    if projects:
        rule["projects"] = projects
    wrong = problems([dict(rule, issue=1)])
    if not wrong:
        for project in projects or [""]:
            filtering(rules + [dict(rule, issue=1)], project)  # AWS's limits, before an issue is opened
    else:
        raise Refused("nothing was written:\n  " + "\n  ".join(wrong))
    call = ["issue", "create", "--title=Exception: " + one_line(finding)[:60], "--body=" + "\n".join([
        "The team accepted a review finding instead of fixing it.", "", "Finding: " + finding, "Reason: " + reason,
        "Path: " + (path or "(any)"), "Rule: {} in {}".format(name, EXCEPTIONS), "Look at it again by: " + rule["review_by"]])]
    if dry_run:
        print(json.dumps(rule, indent=2, ensure_ascii=False))
        print("Would run: gh " + " ".join(map(shlex.quote, SEEN_BY)) + ("" if public_ok else ", and stop if it's public"))
        print("Would run: gh " + " ".join(map(shlex.quote, call)))
        print("Nothing was written, and no issue was opened.")
        return 0
    seen = gh(root, SEEN_BY)
    if seen not in ("PRIVATE", "INTERNAL") and not (seen == "PUBLIC" and public_ok):
        raise Refused("nothing was written. " + (
            "This repo is public, so the issue would publish a weakness you've chosen not to fix. If that's all right, add "
            "--public-ok" if seen == "PUBLIC" else "gh didn't say whether this repo is public"))
    url = ISSUE_URL.search(gh(root, call))
    if not url:
        raise Refused("nothing was written: gh gave no issue number. Look for an issue it may have opened")
    rule["issue"] = int(url.group(1))
    try:
        kept = read_list(root / EXCEPTIONS) if (root / EXCEPTIONS).exists() else []
        write(root / EXCEPTIONS, json.dumps(kept + [rule], indent=2, ensure_ascii=False) + "\n")
    except (Refused, OSError) as why:
        raise Refused("{} was opened, and the exception wasn't written: {}".format(url.group(0), why))
    print("Added {} to {}, with {}. Look at it again by {}.".format(name, EXCEPTIONS, url.group(0), rule["review_by"]))
    return 0


def due(rules, today):
    late = [rule for rule in rules if rule["kind"] == "ignore" and as_date(rule["review_by"]) < today]
    for rule in late:
        print("{}  {}  issue {}".format(rule["id"], rule["review_by"], rule["issue"]))
    if not late:
        print("No accepted finding is past its date.")
    return 1 if late else 0


def main(argv=None, root=ROOT, today=None):
    parser = argparse.ArgumentParser(prog="aws-code-review", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, about in (("security", "write a repo's " + FILTERING), ("devops", "write a repo's " + CODE_REVIEW)):
        p = sub.add_parser(name, help=about)
        p.add_argument("--project", required=True, help="the repo's folder, such as projects/app")
        p.add_argument("--check", action="store_true", help="write nothing, and exit 1 when the repo's copy differs")
    p.add_argument("--out", help="also write the DevOps Agent's instructions.md in this folder")
    p = sub.add_parser("pack", help="write a requirement for each thing to look for")
    p.add_argument("--out", required=True, help="the folder to write them in")
    p = sub.add_parser("except", help="accept a finding instead of fixing it, with an issue that says why")
    p.add_argument("--finding", required=True, help="what the review said")
    p.add_argument("--reason", required=True, help="why you accept it")
    p.add_argument("--path", help="a glob, when it's accepted only there")
    p.add_argument("--project", action="append", default=[], help="a folder name in projects/, when it's only for that repo")
    p.add_argument("--public-ok", action="store_true", help="open the issue even though the repo is public")
    p.add_argument("--dry-run", action="store_true", help="show what it would do")
    sub.add_parser("due", help="list the accepted findings it's time to look at again")
    p = sub.add_parser("scan", help="have AWS scan what a branch changes, now. It uploads the repo, and AWS may charge for it")
    p.add_argument("folder", nargs="?", default=".", help="the repo, such as projects/app (default: this one)")
    p.add_argument("--base", help="the branch to compare with, when it isn't the loop's own")
    p.add_argument("--dry-run", action="store_true", help="check the settings with AWS and say what would go. Uploads nothing")
    p.add_argument("--yes", action="store_true", help="a person has agreed to the upload and the cost")
    sub.add_parser("check", help="what the loop's hook runs: it reads the loop's event on stdin")
    args, today = parser.parse_args(argv), today or datetime.date.today()
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    root = Path(root)
    if args.command in ("scan", "check"):
        import aws_scan  # here, so the commands that only write files never load what calls AWS
        return aws_scan.main(args, root)
    try:
        rules = load(root)
        if args.command in ("security", "devops"):
            clone = Path(args.project).resolve()
            if not clone.is_dir():
                raise Refused("{} isn't a folder".format(args.project))
            if args.command == "security":
                return settle(clone / FILTERING, filtering(rules, clone.name), args.check)
            return devops(root, rules, clone, args.out, args.check)
        if args.command == "pack":
            return pack(rules, args.out)
        if args.command == "except":
            return accept(root, args.finding, args.reason, args.path, args.project, args.public_ok, args.dry_run, today)
        return due(rules, today)
    except (Refused, OSError) as why:
        print("Refused: {}".format(why), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
