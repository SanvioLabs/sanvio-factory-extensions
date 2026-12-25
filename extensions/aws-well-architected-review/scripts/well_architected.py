#!/usr/bin/env python3
"""Review a system against the AWS Well-Architected Framework, with a source for every answer (SPEC-016 in the skeleton).

    ./factory well-architected start acme --project projects/app      # a new review, or where an old one left off
    ./factory well-architected questions acme security                # what to look for, with links to AWS's pages
    ./factory well-architected answer acme SEC08 partly --risk high --at infra/db.tf:12 --note "The backups aren't encrypted"
    ./factory well-architected answer acme REL13 meets --person "the platform lead" --note "Restored in May"
    ./factory well-architected status acme
    ./factory well-architected aws acme                               # AWS's own automated review, if you've set it up
    ./factory well-architected report acme                            # write report.md from the answers
    ./factory well-architected check acme                             # exit 1 until it all holds up

The well-architected-review skill runs the conversation; this keeps the record. A review is a folder,
.sanvio/well-architected/<name>/, which git ignores: review.json, facts.md, summary.md, ticket-1.md onwards, report.md.

Reading a repo runs nothing in it and changes nothing. Only the aws command reaches AWS, with your own sign-in, after
a yes: it uploads the committed infrastructure code to your bucket, and deletes it when the review is over. Not made or
endorsed by AWS. Standard library only, Python 3.9+. docs/well-architected.md has more.
"""
import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TYPED = "./factory well-architected" if (ROOT / "factory").is_file() else "python3 scripts/well_architected.py"
REVIEWS = ROOT / ".sanvio" / "well-architected"
AWS = ["aws"]  # tests put a stand-in here
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")

# The framework's questions by AWS's own IDs, as they were on LISTED, each with a few words of ours on what it's about
# and how many best practices AWS lists under it. AWS's words are on AWS's pages: link() has the address.
LISTED = "2026-11-16"
FRAMEWORK = "https://docs.aws.amazon.com/wellarchitected/latest/framework/"
PILLARS = {
    "operational-excellence": ("OPS", "Operational excellence", [
        ("Can you see what the system is doing, from more than one side?", 4),
        ("Do the metrics and logs tell you something you can act on?", 6),
        ("Does every change go through a pipeline with checks in it?", 5),
        ("Can a release go wrong without hurting everyone, and be undone?", 3),
        ("Could someone new run and support this in production?", 4),
        ("Do alerts reach the right person, and is it clear what to do?", 3),
        ("Do you learn from incidents, and change something?", 3)]),
    "security": ("SEC", "Security", [
        ("Are accounts kept apart, and is the baseline looked after?", 7),
        ("How do people and machines sign in, and how long do credentials last?", 5),
        ("Does each person and machine have only the access it needs?", 5),
        ("Would you notice something wrong, from logs and alerts?", 2),
        ("Is the network split up, and is traffic filtered?", 4),
        ("Are servers, containers and functions patched and locked down?", 5),
        ("Do you know which data is sensitive, and treat it that way?", 4),
        ("Is stored data encrypted, and who can use the keys?", 4),
        ("Is traffic encrypted, and are certificates looked after?", 3),
        ("Is there a plan for a break-in, and has it been practised?", 5),
        ("Is security checked while the software is being built?", 8)]),
    "reliability": ("REL", "Reliability", [
        ("Do you know your AWS limits, and how close you are?", 6),
        ("Does the network have more than one way through?", 2),
        ("Is the system split so that one part can fail alone?", 3),
        ("Do calls between services avoid causing failures?", 4),
        ("Does it cope when something it calls is slow or down?", 7),
        ("Is each part watched, with alarms that matter?", 7),
        ("Does capacity follow demand by itself?", 4),
        ("Are changes tested and rolled out safely?", 5),
        ("Is data backed up, and has a restore been tried?", 5),
        ("Does a failure stay in one place?", 3),
        ("Does it recover from a failed part by itself?", 7),
        ("Do you practise failures, and look into real ones?", 5),
        ("Could you recover from losing a whole region, and how fast?", 5)]),
    "performance-efficiency": ("PERF", "Performance efficiency", [
        ("Is there a target for how fast it has to be, and is it measured?", 4),
        ("Is the compute the right kind and size?", 5),
        ("Does each data store suit how it's used?", 5),
        ("Is the network path short, with content near its users?", 7),
        ("Is performance measured and improved over time?", 5)]),
    "cost-optimization": ("COST", "Cost optimization", [
        ("Is there a budget, and does someone follow it?", 4),
        ("Can you say what each part costs, and whose it is?", 3),
        ("Do unused resources and old data get removed?", 3),
        ("Do you know what moving data costs?", 3),
        ("Were the choices compared on their whole cost?", 6),
        ("Is everything the right size and number?", 4),
        ("Do you pay the right way: on demand, committed or spot?", 3),
        ("Does what you pay for follow demand?", 3),
        ("Is cost looked at again on a schedule?", 2),
        ("Is routine work automated where that saves money?", 2)]),
    "sustainability": ("SUS", "Sustainability", [
        ("Do you track energy use or carbon?", 3),
        ("Is only what's needed running?", 4),
        ("Does the software do its work with less compute?", 4),
        ("Is needless data and processing cut?", 3)]),
}
QUESTIONS = {"{}{:02d}".format(prefix, n): (pillar, words, practices)
             for pillar, (prefix, _, rows) in PILLARS.items() for n, (words, practices) in enumerate(rows, 1)}
RESULTS = {"meets": "Good shape", "partly": "Partly", "doesnt": "At risk", "unknown": "Not known"}
RISKS = ("high", "medium", "low")
AWS_PILLARS = {"cost-optimization": "COST_OPTIMIZATION", "security": "SECURITY", "reliability": "RESILIENCE",
               "performance-efficiency": "PERFORMANCE"}  # the four AWS's own review covers
MOST_TICKETS = 5
TICKET = ["What and why", "Done means", "Out of scope"]
FINDING = re.compile(r"<!--\s*finding:\s*([A-Z]+\d+)\s*-->")
PLACEHOLDER = re.compile(r"\{\{|\b(?:TODO|TBD|FIXME)\b|<[a-z][a-z ]+>")

MAX_FILE, MAX_ZIP = 1_000_000, 25_000_000  # AWS's own limits
SKIP_DIRS = {".git", "node_modules", "vendor", ".terraform", "cdk.out", ".venv", "venv", "__pycache__", ".sanvio"}
# Files that hold secrets, or often do. Never opened, uploaded or quoted.
SECRET_FILE = re.compile(r"(^|/)(.*\.tfstate(\..*)?|.*\.tfvars(\.json)?|\.env(\..*)?|.*\.(pem|key|p12|pfx)|id_rsa.*|"
                         r"credentials|cdk\.context\.json)$", re.I)
SECRET_TEXT = re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
                         r"\b(gh[pousr]_[A-Za-z0-9]{36}|github_pat_\w{40}|xox[abprs]-[\w-]{10}|[sr]k_live_\w{16}|AIza[\w-]{35})")
# A password, secret or key written out: quoted, or bare in YAML. A name for one, a reference or an ARN isn't.
SECRET_KEY = r"(?:password|passwd|secret|secret_?access_?key|api_?key|auth_?token|private_?key)[\"']?\s*"
SECRET_QUOTED = re.compile(SECRET_KEY + r"[=:]\s*[\"'](?!arn:|\{\{|/)([^\"'$\s]{8,})[\"']", re.I)
SECRET_YAML = re.compile(SECRET_KEY + r":\s+(?!arn:|\{\{|/)([^\"'$\s!{}\[\]&*#]{8,})\s*(#.*)?$", re.I)
TF_RESOURCE = re.compile(r'^\s*resource\s+"(aws_\w+)"')
CF_RESOURCE = re.compile(r"""["']?Type["']?\s*:\s*["']?(AWS::[A-Za-z0-9]+::[A-Za-z0-9:]+)""")
CDK_CODE = {".ts", ".js", ".py", ".java", ".cs", ".go"}
CDK_IMPORT = re.compile(r"aws-cdk-lib|@aws-cdk/|\baws_cdk\b|software\.amazon\.awscdk|\bAmazon\.CDK\b|github\.com/aws/aws-cdk-go")


class Refused(Exception):
    """It can't be done. The message is one line."""


def holds_secret(line, name=""):
    return bool(SECRET_TEXT.search(line) or SECRET_QUOTED.search(line)
                or name.lower().endswith((".yaml", ".yml")) and SECRET_YAML.search(line))


def link(question):
    return "{}{}.html".format(FRAMEWORK, question.lower())


# -- the repo --------------------------------------------------------------

def git(root, *args):
    """git's output, or None. The repo's own settings can't start a program."""
    try:
        done = subprocess.run(["git", "--no-pager", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull,
                               "-C", str(root)] + list(args), capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


def files_in(root):
    """The files git tracks, without those that hold secrets."""
    names = (git(root, "ls-files", "-z") or "").split("\0")
    return sorted(n for n in names if n and not SKIP_DIRS & set(n.split("/")[:-1]) and not SECRET_FILE.search(n))


def text_of(path):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_FILE:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    return None if b"\0" in data[:8000] else data.decode("utf-8", "replace")


def infrastructure(root):
    """({file: text} of its infrastructure code, {kind of resource: [(file, line)]}, the tools it's written with)."""
    names, found, kinds, tools = files_in(root), {}, {}, set()
    cdk = any(Path(name).name == "cdk.json" for name in names)
    for name in names:
        end = Path(name).suffix.lower()
        if not (end in (".tf", ".yaml", ".yml", ".json", ".template") or cdk and end in CDK_CODE):
            continue
        text = text_of(Path(root) / name)
        if text is None:
            continue
        pattern = TF_RESOURCE if end == ".tf" else CF_RESOURCE
        places = [(match.group(1), n) for n, line in enumerate(text.split("\n"), 1) for match in [pattern.search(line)] if match]
        if end == ".tf" or name.lower().endswith(".tf.json"):
            tool = "Terraform"
        elif Path(name).name == "cdk.json" or end in CDK_CODE and CDK_IMPORT.search(text):
            tool = "AWS CDK"  # only code that uses the CDK: with cdk.json at the root, the rest is the app itself
        elif end in CDK_CODE:
            continue
        elif places or "AWSTemplateFormatVersion" in text:
            tool = "CloudFormation"
        else:
            continue
        tools.add(tool)
        found[name] = text
        for kind, line in places:
            kinds.setdefault(kind, []).append((name, line))
    return found, kinds, sorted(tools)


def facts_page(what, root):
    files, kinds, tools = infrastructure(root)
    out = ["# What {} declares".format(what), "",
           "Read by a script, which ran nothing in it. A count is a place to start, not a finding: open the code before "
           "you answer from it. Files that hold secrets, such as Terraform state and variables, weren't opened.", "",
           "{} files of infrastructure code{}.".format(len(files), ", in " + " and ".join(tools) if tools else ""), ""]
    if "AWS CDK" in tools:
        out += ["What CDK code creates isn't listed here: read the stacks.", ""]
    if kinds:
        out += ["| Resource | How many | First places |", "|---|---|---|"]
        out += ["| {} | {} | {} |".format(kind, len(at), " ".join("`{}:{}`".format(*one) for one in at[:3]))
                for kind, at in sorted(kinds.items(), key=lambda item: (-len(item[1]), item[0]))]
    return "\n".join(out) + "\n"


# -- the record ------------------------------------------------------------

class Review:
    def __init__(self, name, must_exist=True):
        if not NAME.fullmatch(name):
            raise Refused("{!r} isn't a review's name: use lowercase letters, digits and dashes".format(name))
        self.name, self.dir = name, REVIEWS / name
        self.data = None
        text = self.read("review.json")
        if text is not None:
            try:
                self.data = json.loads(text)
                assert isinstance(self.data["answers"], dict) and isinstance(self.data["project"], str)
                assert self.data["pillars"] and all(p in PILLARS for p in self.data["pillars"])
            except (ValueError, KeyError, TypeError, AssertionError):
                raise Refused("review.json can't be read. Put it back as it was, or start again under another name")
        elif must_exist:
            raise Refused("there's no review called {0}. Start it: {1} start {0} --project <folder>".format(name, TYPED))

    def read(self, name):
        try:
            return (self.dir / name).read_text(encoding="utf-8")
        except OSError:
            return None

    def write(self, name, text):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / name).write_text(text, encoding="utf-8")

    def save(self):
        self.write("review.json", json.dumps(self.data, indent=1, sort_keys=True) + "\n")

    def root(self):
        where = Path(self.data["project"])
        return (where if where.is_absolute() else ROOT / where).resolve()

    def questions(self):
        return [q for q, (pillar, _, _) in QUESTIONS.items() if pillar in self.data["pillars"]]

    def answer(self, question):
        return self.data["answers"].get(question) or {"result": "unknown", "at": [], "note": ""}

    def recommendations(self):
        return (self.data.get("aws") or {}).get("recommendations") or []


def pillars_from(text):
    chosen = [p.strip().lower() for p in text.split(",") if p.strip()] if text else list(PILLARS)
    for pillar in chosen:
        if pillar not in PILLARS:
            raise Refused("{!r} isn't a pillar. They are: {}".format(pillar, ", ".join(PILLARS)))
    return [p for p in PILLARS if p in chosen]


def start(review, project, pillars):
    if review.data is None:
        if not project:
            raise Refused("say which repo: --project projects/<name>")
        root = Path(project).resolve()
        if git(root, "rev-parse", "--show-toplevel") is None:
            raise Refused("{} isn't in a git clone".format(project))
        review.data = {"project": root.relative_to(ROOT).as_posix() if ROOT in root.parents else str(root),
                       "started": date.today().isoformat(), "listed": LISTED, "pillars": pillars_from(pillars), "answers": {}}
        review.save()
        review.write("facts.md", facts_page(review.data["project"], root))
    elif project or pillars:
        print("{} is already under way, so what it covers stays as it was.".format(review.name))
    print("What the code declares: {}".format(review.dir / "facts.md"))
    print(status(review))


def place_problem(root, place):
    """Why a file and line isn't somewhere a reader could look, or None."""
    found = re.fullmatch(r"(.+?):(\d+)(?:-(\d+))?", place)
    if not found:
        return "{} isn't a file and a line, such as infra/db.tf:12".format(place)
    path = (root / found.group(1)).resolve()
    if SECRET_FILE.search(found.group(1).replace("\\", "/")):
        return "{} is a file that holds secrets: don't open or cite it".format(found.group(1))
    if root not in path.parents or not path.is_file():
        return "{} isn't in the repo".format(found.group(1))
    text = text_of(path)
    first, last = int(found.group(2)), int(found.group(3) or found.group(2))
    if text is None or not 1 <= first <= last <= len(text.splitlines()):
        return "{} has no such line".format(place)
    return None


def answer_problem(review, question, found):
    """Why one answer doesn't hold up, or None."""
    result, risk = found.get("result"), found.get("risk")
    if question not in QUESTIONS or QUESTIONS[question][0] not in review.data["pillars"]:
        return "isn't a question in this review"
    if result not in RESULTS:
        return "has no result: {}".format(", ".join(RESULTS))
    if result in ("partly", "doesnt"):
        if risk not in RISKS:
            return "says something's wrong, so it needs --risk {}".format("|".join(RISKS))
        if not found.get("note"):
            return "says something's wrong, so it needs --note with what"
    elif risk:
        return "has a risk, and says nothing's wrong"
    if result != "unknown" and not found.get("at") and not found.get("person"):
        return "has no source: --at <file>:<line>, or --person <their role>"
    for practice in found.get("practices", []):
        base, _, n = practice.partition("-BP")
        if base != question or not n.isdigit() or not 1 <= int(n) <= QUESTIONS[question][2]:
            return "{} isn't one of its best practices, {}-BP01 to BP{:02d}".format(practice, question, QUESTIONS[question][2])
    return next((why for why in (place_problem(review.root(), at) for at in found.get("at", [])) if why), None)


def answer(review, question, result, risk=None, at=(), person=None, note="", practices=()):
    question = question.upper()
    found = {"result": result, "at": [place.replace("\\", "/") for place in at], "note": " ".join((note or "").split()),
             "on": date.today().isoformat()}
    found.update({key: value for key, value in (("risk", risk), ("person", " ".join((person or "").split())),
                                                ("practices", sorted(p.upper() for p in practices))) if value})
    why = answer_problem(review, question, found)
    if why:
        raise Refused("{} {}".format(question, why))
    if any(holds_secret(str(value)) for value in (found["note"], person or "")):
        raise Refused("that holds something that looks like a secret. Say where it is and what kind, never its value")
    review.data["answers"][question] = found
    review.save()
    print("{}: {}".format(question, RESULTS[result].lower()))


def counts(review, pillar):
    results = [review.answer(q)["result"] for q in review.questions() if QUESTIONS[q][0] == pillar]
    return [results.count(result) for result in RESULTS]


def status(review):
    out = ["Review {} of {}: {} of {} questions answered.".format(
        review.name, review.data["project"], len(review.data["answers"]), len(review.questions()))]
    for pillar in review.data["pillars"]:
        good, partly, bad, unknown = counts(review, pillar)
        out.append("  {:<23} {} in good shape, {} partly, {} at risk, {} not known".format(
            PILLARS[pillar][1], good, partly, bad, unknown))
    left = [q for q in review.questions() if q not in review.data["answers"]]
    if review.data["listed"] != LISTED:
        out.append("  AWS's list has changed since this review began ({} then, {} now). Start a new one to use it.".format(
            review.data["listed"], LISTED))
    if (review.data.get("aws") or {}).get("job"):
        out.append("  AWS's own review was started and not collected. Run: {} aws {}".format(TYPED, review.name))
    if left:
        out.append("Next: {}. {} {}".format(left[0], QUESTIONS[left[0]][1], link(left[0])))
    else:
        out.append("Next: summary.md, the tickets, then {} report {}".format(TYPED, review.name))
    return "\n".join(out)


def questions(review, pillar=None):
    if pillar and pillar not in review.data["pillars"]:
        raise Refused("this review covers {}".format(", ".join(review.data["pillars"])))
    for q in review.questions():
        if pillar in (None, QUESTIONS[q][0]):
            print("{:<7} {:<10} {}\n        {} ({} best practices)".format(
                q, RESULTS[review.answer(q)["result"]] if q in review.data["answers"] else "-", QUESTIONS[q][1], link(q),
                QUESTIONS[q][2]))


# -- the report ------------------------------------------------------------

def cell(text):
    """Text for a table cell. What AWS sent back or a person said can't end the cell, or add a heading or a link."""
    return " ".join(re.sub(r"([|\[\]<>`*_#!])", r"\\\1", str(text)).split())


def source(found):
    said = "{}, {}".format(cell(found["person"]), found["on"]) if found.get("person") else ""
    return " ".join(["`{}`".format(at) for at in found.get("at", [])] + ([said] if said else []))


def tickets(review):
    """[(file name, text, the finding it's for or None)] in order."""
    out = []
    for path in sorted(review.dir.glob("ticket-*.md"), key=lambda p: (len(p.name), p.name)):
        text = path.read_text(encoding="utf-8")
        named = FINDING.search(text)
        out.append((path.name, text, named.group(1) if named else None))
    return out


def findings(review):
    """{ID: risk} of everything found wrong, here or by AWS."""
    out = {q: a["risk"] for q, a in review.data["answers"].items() if a["result"] in ("partly", "doesnt")}
    out.update({"AWS{}".format(n): one["priority"] for n, one in enumerate(review.recommendations(), 1)})
    return out


def compose(review):
    """report.md, whole, from the record, summary.md and the tickets."""
    data, asked = review.data, review.questions()
    name = lambda q: "[{}]({}) {}".format(q, link(q), QUESTIONS[q][1])  # noqa: E731
    wrong = sorted((q for q in asked if review.answer(q)["result"] in ("partly", "doesnt")),
                   key=lambda q: (RISKS.index(review.answer(q)["risk"]), asked.index(q)))
    unknown = [q for q in asked if review.answer(q)["result"] == "unknown"]
    good = [q for q in asked if review.answer(q)["result"] == "meets"]
    left_out = [PILLARS[p][1].lower() for p in PILLARS if p not in data["pillars"]]
    last = max([a["on"] for a in data["answers"].values()] + [data["started"]])
    out = ["# Well-Architected review: {}".format(review.name), "",
           "**This isn't a review by AWS, or a certificate.** It's one careful reading of `{}` and what its team said, "
           "against the questions in the AWS Well-Architected Framework as they were on {}. Last answer: {}. {} of {} "
           "questions have no answer yet{}.".format(
               data["project"], data["listed"], last, len(unknown), len(asked),
               ", and it didn't look at {}".format(" or ".join(left_out)) if left_out else ""), "",
           "## In short", "", (review.read("summary.md") or "").strip(), "", "## At a glance", "",
           "| Pillar | " + " | ".join(RESULTS.values()) + " |", "|---|" + "---|" * len(RESULTS)]
    out += ["| {} | {} |".format(PILLARS[p][1], " | ".join(map(str, counts(review, p)))) for p in data["pillars"]]
    out += ["", "## What's at risk", ""]
    if wrong:
        out += ["| Risk | Question | What we found | Where |", "|---|---|---|---|"]
        for q in wrong:
            a = review.answer(q)
            out.append("| {} | {} | {}{} | {} |".format(
                a["risk"].capitalize(), name(q), cell(a["note"]),
                " ({})".format(", ".join(a["practices"])) if a.get("practices") else "", source(a)))
    else:
        out.append("Nothing was found at risk in the questions that have an answer.")
    out += ["", "## What isn't known", ""]
    if unknown:
        out += ["| Question | What would settle it |", "|---|---|"]
        out += ["| {} | {} |".format(name(q), cell(review.answer(q)["note"]) or "Nobody has looked yet") for q in unknown]
    else:
        out.append("Every question has an answer.")
    out += ["", "## What's in good shape", ""]
    if good:
        out += ["| Question | Why | Where |", "|---|---|---|"]
        out += ["| {} | {} | {} |".format(name(q), cell(review.answer(q)["note"]), source(review.answer(q))) for q in good]
    else:
        out.append("Nothing yet.")
    if (data.get("aws") or {}).get("collected"):
        out += ["", "## What AWS's own review said", "",
                "From AWS's automated review (*Well-Architected optimization*), collected {}. It read the infrastructure "
                "code and nothing else, and covers {}. These are AWS's words, and nobody has checked them against the code "
                "unless a row above says the same.".format(
                    data["aws"]["collected"], ", ".join(PILLARS[p][1].lower() for p in data["aws"]["pillars"])), ""]
        if review.recommendations():
            out += ["| | Priority | Pillar | Recommendation | Effort |", "|---|---|---|---|---|"]
            out += ["| AWS{} | {} | {} | **{}** {} | {} |".format(
                n, one["priority"].capitalize(), cell(one["pillar"].replace("_", " ").capitalize()), cell(one["title"]),
                cell(one["what"]), one["effort"].capitalize()) for n, one in enumerate(review.recommendations(), 1)]
        else:
            out.append("It had no recommendations.")
    out += ["", "## Tickets", ""]
    drafted = tickets(review)
    out += ["- `{}`, for {}".format(file, finding or "nothing named") for file, _, finding in drafted] or ["None drafted."]
    return "\n".join(out) + "\n"


def check(review):
    """Everything wrong with the review, one line each."""
    out, answers = [], review.data["answers"]
    if not answers:
        return ["no question is answered yet"]
    for question, found in sorted(answers.items()):
        why = answer_problem(review, question, found)
        if why:
            out.append("{} {}".format(question, why))
    summary, known, drafted = review.read("summary.md") or "", findings(review), tickets(review)
    if not summary.strip():
        out.append("summary.md is missing or empty: three sentences for someone who reads nothing else")
    if len(drafted) > MOST_TICKETS:
        out.append("{} tickets: keep the {} that matter most".format(len(drafted), MOST_TICKETS))
    if known and not drafted:
        out.append("something is at risk and no ticket is drafted")
    for name, text, finding in drafted:
        parts = re.split(r"^## +(.+?) *$", text, flags=re.M)
        sections = dict(zip(parts[1::2], parts[2::2]))
        for heading in TICKET:
            if not re.sub(r"<!--.*?-->", "", sections.get(heading, ""), flags=re.S).strip(" -\n"):
                out.append("{}: \"{}\" is missing or empty".format(name, heading))
        if finding not in known:
            out.append("{}: {}".format(name, "{} isn't something this review found wrong".format(finding) if finding else
                                       "it doesn't say which finding it's for: <!-- finding: SEC08 -->"))
    covered = {finding for _, _, finding in drafted}
    lowest = max([RISKS.index(known[f]) for f in covered if f in known], default=-1)
    missed = [q for q in known if not q.startswith("AWS") and q not in covered and RISKS.index(known[q]) < lowest]
    if missed:
        out.append("{} is a {} risk with no ticket, and a lesser one has a ticket".format(missed[0], known[missed[0]]))
    for name, text in [("summary.md", summary)] + [(name, text) for name, text, _ in drafted]:
        bare = re.sub(r"`[^`\n]*`|<!--.*?-->", "", text, flags=re.S)
        out += ["{}: a placeholder is left in: {}".format(name, match.group(0)) for match in PLACEHOLDER.finditer(bare)]
        if any(holds_secret(line) for line in text.split("\n")):
            out.append("{}: it holds something that looks like a secret".format(name))
    if not out and review.read("report.md") != compose(review):
        out.append("report.md {}: run {} report {}".format(
            "isn't written yet" if review.read("report.md") is None else "isn't what the record says now", TYPED, review.name))
    return out


# -- AWS's own review ------------------------------------------------------

KEYS = {"profile": r"[\w.@+-]+", "region": r"[a-z]{2}(-[a-z]+)+-\d", "bucket": r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]",
        "agent_profile": r"arn:aws[a-z0-9-]*:wellarchitected:([a-z0-9-]+):(\d{12}):agent-profile/[\w-]+"}


def aws_settings(review):
    """What loop.json says about this repo, each value checked, since they go on a command line."""
    try:
        found = json.loads((ROOT / "loop.json").read_text(encoding="utf-8")).get("well_architected")
    except (OSError, ValueError, AttributeError):
        found = None
    mine = found.get(review.data["project"]) if isinstance(found, dict) else None
    if not isinstance(mine, dict):
        raise Refused("loop.json's \"well_architected\" has nothing for {}. docs/well-architected.md shows what goes "
                      "there".format(review.data["project"]))
    for key, pattern in KEYS.items():
        if not isinstance(mine.get(key), str) or not re.fullmatch(pattern, mine[key]) or mine[key].startswith("-"):
            raise Refused("loop.json's \"well_architected\" needs {} for {}".format(key, review.data["project"]))
    region, account = re.fullmatch(KEYS["agent_profile"], mine["agent_profile"]).groups()
    if region != mine["region"]:
        raise Refused("agent_profile is in {}, and region says {}".format(region, mine["region"]))
    return dict({key: mine[key] for key in KEYS}, account=account)


def aws(settings, *args, check=True):
    """The aws command's answer, read as JSON. It signs in by itself, from the profile's name."""
    try:
        done = subprocess.run(AWS + ["--profile", settings["profile"], "--region", settings["region"], "--output", "json",
                                     "--no-cli-pager"] + list(args), capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
    except FileNotFoundError:
        raise Refused("the aws command isn't installed")
    except subprocess.TimeoutExpired:
        raise Refused("aws {} {} took over five minutes".format(*args[:2]))
    if done.returncode != 0:
        if not check:
            return None
        said = " ".join(done.stderr.decode("utf-8", "replace").split())[-300:]
        raise Refused("aws {} {} failed: {}".format(args[0], args[1], said))
    try:
        return json.loads(done.stdout.decode("utf-8", "replace") or "{}")
    except ValueError:
        raise Refused("aws {} {} answered with something that isn't JSON".format(*args[:2]))


def pack(root, where):
    """Zip the committed infrastructure code to where. Its file names."""
    if git(root, "status", "--porcelain", "--untracked-files=no"):
        raise Refused("the repo has edits that aren't committed. Commit or stash them first, so what AWS reads is what's there")
    files, _, _ = infrastructure(root)
    if not files:
        raise Refused("there's no Terraform, CloudFormation or CDK code in it for AWS to read")
    for name, text in files.items():
        for n, line in enumerate(text.split("\n"), 1):
            if holds_secret(line, name):
                raise Refused("{}:{} looks like a secret, so nothing was uploaded. Take it out, and replace the secret".format(name, n))
    with zipfile.ZipFile(str(where), "w", zipfile.ZIP_DEFLATED) as archive:
        for name in files:
            archive.write(str(Path(root) / name), name)
    if Path(where).stat().st_size > MAX_ZIP:
        raise Refused("its infrastructure code is over AWS's limit of 25 MB zipped")
    return sorted(files)


def said_yes(question):
    if not sys.stdin or not sys.stdin.isatty():
        return False
    try:
        return input(question + "\nType yes to go on: ").strip().lower() == "yes"
    except EOFError:
        return False


def when(text):
    """An AWS time as a datetime, whichever way the aws command writes it."""
    try:
        if isinstance(text, (int, float)):
            return datetime.fromtimestamp(text, timezone.utc)
        found = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        return found if found.tzinfo else found.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        raise Refused("AWS gave a time that can't be read: {!r}".format(text))


def delete_upload(settings, job):
    """Delete the upload, that version of it included. False when it couldn't."""
    version = ["--version-id", job["version"]] if job.get("version") else []
    return aws(settings, "s3api", "delete-object", "--bucket", job["bucket"], "--key", job["key"],
               "--expected-bucket-owner", settings["account"], *version, check=False) is not None


def aws_start(review, settings, pillars, yes):
    """Upload the code and start AWS's review. The job, saved, so a run that's cut off can be picked up."""
    root = review.root()
    ready = aws(settings, "wellarchitected", "get-agent-profile", "--profile-arn", settings["agent_profile"])
    if ready.get("eligibleForArchitectureGeneration") is False:
        raise Refused("AWS says that agent profile can't review infrastructure code. Its fields with a problem: {}".format(
            ", ".join(sorted(map(str, ready.get("fieldErrors") or {}))) or "none named"))
    with tempfile.TemporaryDirectory(prefix="sanvio-wa-") as tmp:
        archive = Path(tmp) / "infrastructure.zip"
        names = pack(root, archive)
        review.write("upload.txt", "\n".join(names) + "\n")
        ask = ("This uploads {} committed file{} of infrastructure code from {} to s3://{} in account {}, and starts AWS's "
               "review of {}.\n  {}{}\nAWS may process it outside {}, keeps its recommendations in your account, and gives no "
               "price on the pages we read. The upload is deleted when the review is over.").format(
                   len(names), "" if len(names) == 1 else "s", review.data["project"], settings["bucket"], settings["account"],
                   ", ".join(PILLARS[p][1].lower() for p in pillars), "\n  ".join(names[:15]),
                   "\n  and {} more. The whole list: {}".format(len(names) - 15, review.dir / "upload.txt") if len(names) > 15
                   else "", settings["region"])
        if yes:
            print(ask)
        elif not said_yes(ask):
            raise Refused("nothing was uploaded or started. Add --yes once a person has agreed to this:\n" + ask)
        job = {"bucket": settings["bucket"], "key": "sanvio-well-architected/{}-{}.zip".format(review.name, secrets.token_hex(8)),
               "pillars": pillars}
        put = aws(settings, "s3api", "put-object", "--bucket", job["bucket"], "--key", job["key"], "--body", str(archive),
                  "--expected-bucket-owner", settings["account"])
    job["version"] = put.get("VersionId")
    context = {"s3Uri": "s3://{}/{}".format(job["bucket"], job["key"]),
               "lensArns": ["arn:aws:wellarchitected::aws:lens/wellarchitected"]}
    if job["version"]:
        context["s3VersionId"] = job["version"]
    try:
        begun = aws(settings, "wellarchitected", "start-agent-recommendation-generation",
                    "--profile-arn", settings["agent_profile"], "--types", "ARCHITECTURE", "--name", "sanvio-" + review.name,
                    "--scope", json.dumps({"pillars": [AWS_PILLARS[p] for p in pillars]}),
                    "--additional-context", json.dumps(context))
        job.update(id=begun["id"], started=str(begun["createdAt"]))
    except BaseException as why:
        gone = delete_upload(settings, job)
        if not isinstance(why, (Refused, KeyError)):
            raise
        raise Refused("AWS's review didn't start: {}. {}".format(
            why, "The upload was deleted" if gone else "The upload couldn't be deleted: s3://{bucket}/{key}".format(**job)))
    review.data["aws"] = dict(review.data.get("aws") or {}, job=job)
    review.save()
    return job


def aws_results(settings, job):
    """What this run recommended, going by the time: AWS gives no way to ask for one run's."""
    began, token, out = when(job["started"]), None, []
    while True:
        page = aws(settings, "wellarchitected", "list-agent-recommendations", "--profile-arn", settings["agent_profile"],
                   "--state", "OPEN", *(["--next-token", token] if token else []))
        for one in page.get("items", []):
            if one.get("type") == "ARCHITECTURE" and max(when(one[key]) for key in ("createdAt", "lastModifiedAt")
                                                         if one.get(key) is not None) >= began:
                full = aws(settings, "wellarchitected", "get-agent-recommendation", "--recommendation-arn", one["recommendationArn"])
                fix = full.get("remediationSummary") or {}
                priority = str(one.get("priority", "")).lower()
                out.append({"title": str(one.get("title", ""))[:200], "what": str(fix.get("recommendation") or
                                                                                 one.get("description", ""))[:600],
                            "pillar": str(one.get("pillar", "")), "priority": priority if priority in RISKS else "medium",
                            "effort": str(one.get("effort", "")).lower(), "arn": one["recommendationArn"]})
        token = page.get("nextToken")
        if not token:
            return sorted(out, key=lambda one: (RISKS.index(one["priority"]), one["title"]))


def aws_review(review, yes=False, wait=90, sleep=time.sleep):
    settings = aws_settings(review)
    pillars = [p for p in review.data["pillars"] if p in AWS_PILLARS]
    if not pillars:
        raise Refused("AWS's own review covers {}, and this review has none of them".format(", ".join(AWS_PILLARS)))
    job = (review.data.get("aws") or {}).get("job")
    if job:
        print("Picking up the review started {}.".format(job["started"]))
    else:
        job = aws_start(review, settings, pillars, yes)
        print("Started. You can stop waiting with Ctrl-C, and run this again later to collect it.")
    until = time.monotonic() + wait * 60
    while True:
        now = aws(settings, "wellarchitected", "get-agent-recommendation-generation", "--profile-arn", settings["agent_profile"],
                  "--generation-id", job["id"])
        if now.get("status") in ("COMPLETED", "ERROR"):
            break
        if time.monotonic() >= until:
            raise Refused("AWS hasn't finished after {} minutes. Run {} aws {} again later. Until then the upload stays at "
                          "s3://{}/{}".format(wait, TYPED, review.name, job["bucket"], job["key"]))
        sleep(30)
    failed = now["status"] == "ERROR"
    if not failed:
        found = aws_results(settings, job)
        review.data["aws"] = {"collected": date.today().isoformat(), "pillars": job["pillars"], "recommendations": found}
    gone = delete_upload(settings, job)
    if failed:
        review.data["aws"].pop("job")
    review.save()
    if not gone:
        print("The upload couldn't be deleted. Delete it yourself: s3://{bucket}/{key}".format(**job), file=sys.stderr)
    if failed:
        raise Refused("AWS's review failed: {}".format(" ".join(str((now.get("errorDetails") or {}).get("message", "no reason given")).split())[:300]))
    print("AWS made {} recommendation{}. They're in the report, marked as AWS's.".format(len(found), "" if len(found) == 1 else "s"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    commands = {name: sub.add_parser(name, help=about) for name, about in (
        ("start", "begin a review, or say where it left off"), ("questions", "the questions, with links to AWS's pages"),
        ("answer", "save one answer and where it came from"), ("status", "what's answered, by pillar, and what's next"),
        ("aws", "run AWS's own automated review of the infrastructure code, after a yes"),
        ("report", "write report.md from the record"), ("check", "exit 1 until the review holds up"))}
    for one in commands.values():
        one.add_argument("review")
    commands["start"].add_argument("--project", metavar="FOLDER", help="the repo to review, such as projects/app")
    commands["start"].add_argument("--pillars", metavar="LIST", help="only these, split by commas (default: all six)")
    commands["questions"].add_argument("pillar", nargs="?", choices=list(PILLARS))
    p = commands["answer"]
    p.add_argument("question", help="its ID, such as SEC08")
    p.add_argument("result", choices=list(RESULTS))
    p.add_argument("--risk", choices=RISKS, help="how bad, when it's partly or doesnt")
    p.add_argument("--at", action="append", default=[], metavar="FILE:LINE", help="where the code shows it. Can be given again")
    p.add_argument("--person", metavar="ROLE", help="who said it, by role and never by name")
    p.add_argument("--note", default="", help="what's wrong, or why it's fine, or who might know")
    p.add_argument("--practice", action="append", default=[], metavar="ID", help="the best practice, such as SEC08-BP02")
    commands["aws"].add_argument("--yes", action="store_true", help="a person has agreed to the upload and the review")
    commands["aws"].add_argument("--wait", type=int, default=90, metavar="MINUTES", help="how long to wait (default: %(default)s)")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        review = Review(args.review, must_exist=args.command != "start")
        if args.command == "start":
            start(review, args.project, args.pillars)
        elif args.command == "questions":
            questions(review, args.pillar)
        elif args.command == "answer":
            answer(review, args.question, args.result, args.risk, args.at, args.person, args.note, args.practice)
        elif args.command == "aws":
            aws_review(review, args.yes, args.wait)
        elif args.command == "report":
            review.write("report.md", compose(review))
            print(review.dir / "report.md")
        elif args.command == "check":
            wrong = check(review)
            print("\n".join("FAIL " + line for line in wrong) or "PASS every answer has a source, and the report says what the record says")
            return 1 if wrong else 0
        else:
            print(status(review))
    except Refused as why:
        print("Refused: {}".format(why), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
