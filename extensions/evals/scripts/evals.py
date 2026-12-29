#!/usr/bin/env python3
"""Does the loop's reviewer still catch bad work, and pass good work? (SPEC-011 in the skeleton)

    ./factory evals list                                # the cases, checked. Spends nothing
    ./factory evals review                              # every case twice, after a yes
    ./factory evals review --agent "claude -p --model <name>"
    ./factory evals review --save before.json           # then change something, and
    ./factory evals review --baseline before.json       # see which cases came out differently
    ./factory evals keep 34 --verdict FIX --name missed-null-check     # make a case of issue 34's last review
    ./factory evals security                            # the same for the security-review extension's reviewer

A case is a folder: case.json, plan.md, diff.patch and, unless no tests ran, test-output.txt, named as the loop
names them in .loop/issue-N/. case.json holds "verdict", PASS or FIX, the right answer; "tests_exit", the tests'
exit code, or null when none ran; and, if you like, "must_mention", a list where each entry is the words, any one of
which the review has to use, and "why", for people. A folder called files/ in it is put where the reviewer starts.

A security case holds case.json, files/, which is the change, each file new, and, if you like, ticket.md. "verdict"
is READY or NOT-READY, or null when either will do; "lines" maps a file to the lines, such as "27" or "30-34", that
the report has to name.

Cases come from examples/evals/review/, which this extension brings, and evals/review/, which is yours, or from
--cases; security ones from examples/evals/security/, which security-review brings, and evals/security/. Each run is
a fresh session of loop.json's reader_agent, sent the prompt scripts/loop.py builds, or of security_agent, sent the
one scripts/security.py builds, in a temporary folder that holds what the case brings. What it said is kept under
.sanvio/evals/.

Exits 0 when no case was wrong in every run, 1 when one was, 2 when nothing could be run or no session answered.
Standard library only, Python 3.9+. docs/evals.md has more.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import loop  # noqa: E402 (the factory's own: its prompt, its verdict line and its settings are what's tested)

TYPED = "./factory evals" if (ROOT / "factory").is_file() else "python3 scripts/evals.py"
SHIPPED, OURS = "examples/evals/review", "evals/review"
KEYS = {"verdict", "tests_exit", "must_mention", "why"}
SECURITY_KEYS = {"verdict", "lines", "must_mention", "why"}
SPAN = re.compile(r"(\d+)(?:-(\d+))?")
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,59}")
RIGHT, MISSED, ALARM, REASON, SILENT = "right", "missed", "false alarm", "wrong reason", "no answer"


class Refused(Exception):
    """Why nothing was run, in words for the person who asked."""


# -- cases -----------------------------------------------------------------

def text_of(path):
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise Refused("{} is missing, or isn't UTF-8 text".format(path))


def load_case(folder):
    """One case as a dict, or Refused naming it."""
    where = "case {}".format(folder.name)
    try:
        found = json.loads(text_of(folder / "case.json"))
    except ValueError as err:
        raise Refused("{}: case.json isn't JSON: {}".format(where, err))
    if not isinstance(found, dict) or set(found) - KEYS:
        raise Refused("{}: case.json may hold only {}".format(where, ", ".join(sorted(KEYS))))
    code, words = found.get("tests_exit", "absent"), found.get("must_mention", [])
    if found.get("verdict") not in ("PASS", "FIX"):
        raise Refused("{}: verdict must be PASS or FIX".format(where))
    if code is not None and type(code) is not int:
        raise Refused("{}: tests_exit must be the tests' exit code, or null when none ran".format(where))
    if found["verdict"] == "PASS" and code:
        raise Refused("{}: the loop never passes work whose tests failed, so verdict can't be PASS".format(where))
    if not isinstance(words, list) or not all(
            isinstance(any_of, list) and any_of and all(isinstance(w, str) and w.strip() for w in any_of) for any_of in words):
        raise Refused('{}: must_mention must be a list of lists of words, such as [["deleted", "removed"]]'.format(where))
    case = {"name": folder.name, "folder": folder, "verdict": found["verdict"], "tests_exit": code, "must_mention": words,
            "plan": text_of(folder / "plan.md"), "diff": text_of(folder / "diff.patch"),
            "tests": "" if code is None else text_of(folder / "test-output.txt")}
    # What was asked and what's right, so a comparison can say when either changed.
    asked = json.dumps([case[key] for key in ("verdict", "tests_exit", "must_mention", "plan", "diff", "tests")])
    case["hash"] = hashlib.sha256(asked.encode("utf-8")).hexdigest()[:12]
    return case


def load_security_case(folder):
    """One case for the security reviewer, or Refused naming it."""
    where = "case {}".format(folder.name)
    try:
        found = json.loads(text_of(folder / "case.json"))
    except ValueError as err:
        raise Refused("{}: case.json isn't JSON: {}".format(where, err))
    if not isinstance(found, dict) or set(found) - SECURITY_KEYS or "verdict" not in found:
        raise Refused("{}: case.json needs verdict, and may hold only {}".format(where, ", ".join(sorted(SECURITY_KEYS))))
    lines, words = found.get("lines", {}), found.get("must_mention", [])
    if found["verdict"] not in ("READY", "NOT-READY", None):
        raise Refused("{}: verdict must be READY, NOT-READY, or null when either will do".format(where))
    files = {path.relative_to(folder / "files").as_posix(): text_of(path)
             for path in sorted((folder / "files").rglob("*")) if path.is_file() and path.name != ".DS_Store"}
    if not files:
        raise Refused("{}: files/ holds nothing to review".format(where))
    if not isinstance(lines, dict) or not all(
            name in files and isinstance(spans, list) and spans
            and all(isinstance(span, str) and SPAN.fullmatch(span) for span in spans) for name, spans in lines.items()):
        raise Refused('{}: lines must map a file in files/ to a list such as ["27", "30-34"]'.format(where))
    if not isinstance(words, list) or not all(
            isinstance(any_of, list) and any_of and all(isinstance(w, str) and w.strip() for w in any_of) for any_of in words):
        raise Refused('{}: must_mention must be a list of lists of words, such as [["deleted", "removed"]]'.format(where))
    if found["verdict"] is None and not lines and not words:
        raise Refused("{}: with either verdict right, it needs lines or must_mention, or nothing could be wrong".format(where))
    case = {"name": folder.name, "folder": folder, "verdict": found["verdict"], "lines": lines, "must_mention": words,
            "files": files, "ticket": text_of(folder / "ticket.md") if (folder / "ticket.md").exists() else ""}
    asked = json.dumps([case[key] for key in ("verdict", "lines", "must_mention", "files", "ticket")], sort_keys=True)
    case["hash"] = hashlib.sha256(asked.encode("utf-8")).hexdigest()[:12]
    return case


def load_cases(folder=None, only=(), root=ROOT, kind=None):
    """Every case, all of them sound: one that isn't stops the rest, so nothing is spent on half a set."""
    kind = kind or REVIEW
    load_case = kind.load
    folders = [Path(folder)] if folder else [Path(root) / place for place in kind.places]
    if folder and not folders[0].is_dir():
        raise Refused("{} isn't a folder".format(folder))
    cases = [load_case(one) for place in folders if place.is_dir()
             for one in sorted(place.iterdir()) if one.is_dir() and not one.name.startswith(".")]
    twice = [name for name, n in Counter(case["name"] for case in cases).items() if n > 1]
    if twice:
        raise Refused("two cases are called {}".format(twice[0]))
    missing = sorted(set(only) - {case["name"] for case in cases})
    if missing:
        raise Refused("no case is called {}. {} list shows them".format(missing[0], TYPED))
    cases = [case for case in cases if not only or case["name"] in only]
    if not cases:
        raise Refused("there are no cases in {}".format(" or ".join(str(one) for one in folders)))
    return cases


# -- running ---------------------------------------------------------------

def session(command, prompt, cwd, timeout):
    """(exit code, what it said, dollars or None) from one fresh session, as the loop runs its reviewer."""
    try:
        proc = subprocess.Popen(command, cwd=str(cwd), env=dict(os.environ, SANVIO_LOOP="1"), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                errors="replace", **loop.own_group())
    except OSError:
        raise Refused("{} can't be started".format(command[0]))
    try:
        out, err = proc.communicate(prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        loop.end_group(proc.pid)
        proc.communicate()
        return 124, "timed out after {}s".format(timeout), None
    except BaseException:
        loop.end_group(proc.pid)
        proc.wait()
        raise
    said, cost = loop.reply_and_cost(out)
    return proc.returncode, said if proc.returncode == 0 and out.strip() else out + err, cost


def judge(case, code, said):
    """One run's result. The loop reads no verdict as FIX, which would count a dead session as a careful one, so
    here that's no answer."""
    if code != 0 or not loop.VERDICT.search(said):
        return SILENT
    if loop.parse_verdict(said) != case["verdict"]:
        return MISSED if case["verdict"] == "FIX" else ALARM
    low = said.lower()
    return RIGHT if all(any(word.lower() in low for word in any_of) for any_of in case["must_mention"]) else REASON


def run_case(case, command, timeout, root=ROOT):
    """(result, what it said, dollars or None) from one run of one case."""
    prompt = loop.review_prompt(case["plan"], case["diff"], case["tests"] or "(no output)", case["tests_exit"])
    with tempfile.TemporaryDirectory(prefix="checkout-") as tmp:
        # What the loop's reviewer finds in a checkout: the rules, and the files if the case has them.
        if (case["folder"] / "files").is_dir():
            shutil.copytree(str(case["folder"] / "files"), tmp, dirs_exist_ok=True)
        for name in ("AGENTS.md", "CLAUDE.md"):
            if (Path(root) / name).is_file():
                shutil.copyfile(str(Path(root) / name), str(Path(tmp) / name))
        code, said, cost = session(command, prompt, tmp, timeout)
    return judge(case, code, said), said, cost


def security_module():
    """The security-review extension's own script: its prompt and how it reads a verdict are what's tested."""
    try:
        import security
    except ImportError:
        raise Refused("the security reviewer isn't here. Add it first: ./factory add security-review")
    return security


def judge_security(case, code, said):
    """As judge, for a report: the right verdict isn't enough if it never names the lines that are wrong."""
    ready, _ = security_module().read(said) if code == 0 else (None, None)
    if ready is None:
        return SILENT
    if case["verdict"] is not None and ready != (case["verdict"] == "READY"):
        return MISSED if case["verdict"] == "NOT-READY" else ALARM
    for name, spans in case["lines"].items():
        # The whole path or only the file's name, then the lines: src/work.ts:27, `work.ts:30-34`.
        cited = [(int(a), int(b or a)) for a, b in re.findall(
            r"(?<![\w-]){}`?:(\d+)(?:-(\d+))?".format(re.escape(name.rsplit("/", 1)[-1])), said)]
        wanted = [(int(a), int(b or a)) for a, b in (SPAN.fullmatch(span).groups() for span in spans)]
        if not all(any(first <= last_wanted and first_wanted <= last for first, last in cited)
                   for first_wanted, last_wanted in wanted):
            return REASON
    low = said.lower()
    return RIGHT if all(any(word.lower() in low for word in any_of) for any_of in case["must_mention"]) else REASON


def new_files(files):
    """A diff that adds each file, as git writes one."""
    out = []
    for name, text in files.items():
        lines = text.splitlines()
        out.append("diff --git a/{0} b/{0}\nnew file mode 100644\n--- /dev/null\n+++ b/{0}\n@@ -0,0 +1,{1} @@\n{2}\n".format(
            name, len(lines), "\n".join("+" + line for line in lines)))
    return "".join(out)


def run_security_case(case, command, timeout, root=ROOT):
    prompt = security_module().prompt(list(case["files"]), new_files(case["files"]), ticket=case["ticket"], root=root)
    with tempfile.TemporaryDirectory(prefix="checkout-") as tmp:
        shutil.copytree(str(case["folder"] / "files"), tmp, dirs_exist_ok=True)
        code, said, cost = session(command, prompt, tmp, timeout)
    return judge_security(case, code, said), said, cost


class Kind:
    """One reviewer that can be tested: its cases, how a case is run, its two verdicts, and the agent it uses."""

    def __init__(self, places, load, run, good, bad, agent):
        self.places, self.load, self.run, self.good, self.bad, self.agent = places, load, run, good, bad, agent


REVIEW = Kind((SHIPPED, OURS), load_case, run_case, "PASS", "FIX", lambda cfg: cfg["reader_agent"])
SECURITY = Kind(("examples/evals/security", "evals/security"), load_security_case, run_security_case, "READY", "NOT-READY",
                lambda cfg: cfg.get("security_agent") or cfg["reader_agent"])


def said_yes(question):
    if not sys.stdin or not sys.stdin.isatty():
        return False
    try:
        return input(question + " Type yes to go on: ").strip().lower() == "yes"
    except EOFError:
        return False


def commit_of(root):
    """The factory's commit, marked when files differ from it."""
    def git(*args):
        done = subprocess.run(["git", "-C", str(root)] + list(args), capture_output=True, text=True)
        return done.stdout.strip() if done.returncode == 0 else ""
    commit = git("rev-parse", "HEAD")[:12]
    return commit + (" with changes" if commit and git("status", "--porcelain") else "") or "unknown"


def line_of(name, verdict, results, width):
    """One case's line: what each run was, then the case's result."""
    counts = Counter(results)
    if counts[RIGHT] == len(results):
        what = "right"
    else:
        what = ", ".join("{} in {} of {}".format(kind, counts[kind], len(results))
                         for kind in (MISSED, ALARM, REASON, SILENT) if counts[kind])
    return "{:<{}}  should {:<4}  {}".format(name, width, verdict or "EITHER", what)


def totals(rows, good="PASS", bad="FIX"):
    """The two ways to be wrong, counted apart, over the runs that answered."""
    answered = {want: [r for row in rows for r in row["results"] if row["verdict"] == want and r != SILENT]
                for want in (good, bad)}
    return "Missed bad work: {} of {} runs.  Stopped good work: {} of {} runs.".format(
        answered[bad].count(MISSED), len(answered[bad]), answered[good].count(ALARM), len(answered[good]))


def cost_line(costs):
    known = [c for c in costs if c is not None]
    if not known:
        return "Cost: not reported."
    some = "" if len(known) == len(costs) else ", from the {} of {} sessions that reported one".format(len(known), len(costs))
    return "Cost: ${:,.2f}{}.".format(sum(known), some)


def compare(now, before, out=print):
    """What came out differently from a saved run, after what else differs, since that may be why."""
    old, new = before["cases"], now["cases"]
    if before["agent"] != now["agent"]:
        out("The agent differs: {} before, {} now.".format(before["agent"], now["agent"]))
    if before["runs"] != now["runs"]:
        out("The number of runs differs: {} before, {} now.".format(before["runs"], now["runs"]))
    for name in sorted(set(old) | set(new)):
        if name not in new or name not in old:
            out("Only {}: {}".format("before" if name in old else "now", name))
        elif old[name]["hash"] != new[name]["hash"]:
            out("The case itself changed, so its results can't be compared: {}".format(name))
    changed = False
    for name in sorted(set(old) & set(new)):
        was, is_now = (Counter(side[name]["results"]) for side in (old, new))
        if old[name]["hash"] == new[name]["hash"] and was != is_now:
            changed = True
            # A session that never answered says nothing about the reviewer, so it's in neither side's share.
            answered = [sum(side.values()) - side[SILENT] for side in (was, is_now)]
            better = is_now[RIGHT] * answered[0] - was[RIGHT] * answered[1]
            shown = [", ".join("{} {}".format(n, kind) for kind, n in sorted(side.items())) for side in (was, is_now)]
            how = ("Can't compare" if not all(answered) else "Better" if better > 0 else "Worse" if better < 0
                   else "Different")
            out("{}: {} ({}; now {})".format(how, name, *shown))
    if not changed:
        out("No case came out differently.")


def read_saved(path):
    try:
        found = json.loads(Path(path).read_text(encoding="utf-8"))
        if not all(isinstance(row["results"], list) and row["hash"] for row in found["cases"].values()):
            raise ValueError
        return {key: found[key] for key in ("agent", "runs", "cases")}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Refused("{} isn't a run saved with --save".format(path))


def review(cases_in=None, only=(), runs=2, agent=None, save=None, baseline=None, yes=False, root=ROOT, out=print,
           kind=None):
    kind, cfg = kind or REVIEW, loop.load_config(root)
    if kind is SECURITY:
        security_module()
    agent = agent or kind.agent(cfg)
    cases, before = load_cases(cases_in, only, root, kind), read_saved(baseline) if baseline else None
    command = loop.with_json(loop.split_command(agent))
    if save and not Path(save).resolve().parent.is_dir():
        raise Refused("{} is in a folder that doesn't exist".format(save))
    n = len(cases) * runs
    ask = "{} cases, {} each: this starts {} sessions of `{}`, and costs what they cost.".format(
        len(cases), "once" if runs == 1 else "{} times".format(runs), n, agent)
    if yes:
        out(ask)
    elif not said_yes(ask):
        raise Refused("nothing was started. {} Add --yes once a person has agreed".format(ask))
    kept = Path(root) / ".sanvio" / "evals" / datetime.now().strftime("%Y-%m-%dT%H%M%S")
    kept.mkdir(parents=True, exist_ok=True)
    rows, costs, width = [], [], max(len(case["name"]) for case in cases)
    for case in cases:
        results = []
        for number in range(1, runs + 1):
            result, said, cost = kind.run(case, command, cfg["agent_timeout"], root)
            results.append(result)
            costs.append(cost)
            (kept / "{}-{}.txt".format(case["name"], number)).write_text(
                "{}\n\n{}\n".format(result, said), encoding="utf-8")
        rows.append({"name": case["name"], "verdict": case["verdict"], "hash": case["hash"], "results": results})
        out(line_of(case["name"], case["verdict"], results, width))
    out("\n{}\n{}\nWhat each session said: {}".format(totals(rows, kind.good, kind.bad), cost_line(costs), kept))
    now = {"v": 1, "when": datetime.now().isoformat(timespec="seconds"), "agent": agent, "commit": commit_of(root),
           "runs": runs, "cost_usd": round(sum(costs), 4) if None not in costs else None,
           "cases": {row["name"]: {key: row[key] for key in ("verdict", "hash", "results")} for row in rows}}
    if save:
        Path(save).write_text(json.dumps(now, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        out("Saved to {}".format(save))
    if before:
        out("")
        compare(now, before, out)
    if all(result == SILENT for row in rows for result in row["results"]):
        return 2
    return 1 if any(all(r in (MISSED, ALARM, REASON) for r in row["results"]) for row in rows) else 0


# -- keeping a review as a case --------------------------------------------

def keep(issue, verdict, name=None, project=None, mention=(), tests_exit=None, root=ROOT, out=print):
    """Copy the last review the loop did on an issue into evals/review/, with the right answer."""
    name = name or re.sub(r"[^a-z0-9]+", "-", "{} issue {}".format(project or "", issue).lower()).strip("-")
    if not NAME.fullmatch(name):
        raise Refused("{!r} can't be a case's name: lowercase letters, digits and dashes".format(name))
    if project and not re.fullmatch(r"[\w.-]+", project) or project in (".", ".."):
        raise Refused("{!r} isn't the name of a folder in projects/".format(project))
    state = Path(root) / ".loop" / "projects" / project if project else Path(root) / ".loop"
    source, to = state / "issue-{}".format(issue), Path(root) / OURS / name
    if to.exists():
        raise Refused("{} is already there".format(to))
    parts = {file: text_of(source / file) for file in ("plan.md", "diff.patch", "test-output.txt")}
    if tests_exit is None:
        try:
            rows = json.loads((state / "status.json").read_text(encoding="utf-8"))["issues"]
            tests = next(row.get("tests") for row in rows if row.get("number") == issue)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, StopIteration):
            tests = None
        found = re.fullmatch(r"failed \((-?\d+)\)", tests or "")
        if tests not in ("passed", "skipped") and not found:
            raise Refused("the loop's status no longer says how issue {}'s tests ended. Add --tests-exit <code>, or "
                          "--tests-exit none if none ran".format(issue))
        tests_exit = int(found.group(1)) if found else 0 if tests == "passed" else "none"
    code = None if tests_exit == "none" else int(tests_exit)
    if code is None:
        del parts["test-output.txt"]
    if verdict == "PASS" and code:
        raise Refused("the loop never passes work whose tests failed, so --verdict can't be PASS")
    case = {"verdict": verdict, "tests_exit": code}
    if mention:
        case["must_mention"] = [[word.strip() for word in one.split(",") if word.strip()] for one in mention]
    to.mkdir(parents=True)
    for file, text in dict(parts, **{"case.json": json.dumps(case, indent=2) + "\n"}).items():
        (to / file).write_text(text, encoding="utf-8")
    try:
        load_case(to)
    except Refused:
        shutil.rmtree(str(to))
        raise
    out("{}\nIt holds that issue's plan and code. Read it before you commit it, and keep it out of a public repo if "
        "either is private.".format(to))


def listing(cases_in=None, root=ROOT, out=print):
    cases = load_cases(cases_in, (), root)
    width = max(len(case["name"]) for case in cases)
    for case in cases:
        out("{:<{}}  should {:<4}  {}".format(case["name"], width, case["verdict"],
                                              "no tests ran" if case["tests_exit"] is None else
                                              "tests passed" if case["tests_exit"] == 0 else "tests failed"))
    want = Counter(case["verdict"] for case in cases)
    out("\n{} cases: {} the reviewer should stop, {} it should pass.".format(len(cases), want["FIX"], want["PASS"]))
    if not want["FIX"] or not want["PASS"]:
        out("Add the other kind: a reviewer that always answers the same would look perfect.")


def exit_code(text):
    if text == "none":
        return text
    return str(int(text))


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("list", help="the cases, each checked. Spends nothing")
    p.add_argument("--cases", metavar="FOLDER", help="read cases from here instead")
    for name, whose, runs_by_default in (("review", "loop's reviewer", 2), ("security", "security reviewer", 1)):
        p = sub.add_parser(name, help="run the {} on every case, after a yes".format(whose))
        p.add_argument("names", nargs="*", metavar="CASE", help="these cases only")
        p.add_argument("--cases", metavar="FOLDER", help="read cases from here instead")
        p.add_argument("--runs", type=int, default=runs_by_default, help="how many times each (default: %(default)s)")
        p.add_argument("--agent", help="the command to test, instead of the one in loop.json")
        p.add_argument("--save", metavar="FILE", help="write the results, to compare with later")
        p.add_argument("--baseline", metavar="FILE", help="compare with results saved earlier")
        p.add_argument("--yes", action="store_true", help="a person has agreed to the cost")
    p = sub.add_parser("keep", help="make a case of the loop's last review of an issue")
    p.add_argument("issue", type=int)
    p.add_argument("--verdict", required=True, choices=("PASS", "FIX"), help="what the right answer was")
    p.add_argument("--name", help="what to call the case")
    p.add_argument("--project", help="the folder in projects/ whose issue it is")
    p.add_argument("--mention", action="append", default=[], metavar="WORDS",
                   help="words the review should use, any one of them, split by commas. Can be given again")
    p.add_argument("--tests-exit", type=exit_code, help="how the tests ended, if the loop no longer knows: a code, or none")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        if args.command == "list":
            listing(args.cases, root)
        elif args.command == "keep":
            keep(args.issue, args.verdict, args.name, args.project, args.mention, args.tests_exit, root)
        else:
            if args.runs < 1:
                raise Refused("--runs must be 1 or more")
            return review(args.cases, args.names, args.runs, args.agent, args.save, args.baseline, args.yes, root,
                          kind=SECURITY if args.command == "security" else REVIEW)
    except Refused as why:
        print("Refused: {}".format(why), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Stopped. What ran is under .sanvio/evals/", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
