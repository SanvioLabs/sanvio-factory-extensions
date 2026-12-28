#!/usr/bin/env python3
"""A page that shows what the loop is doing: a column for each step, and a card for each issue.

    ./factory monitor              # serve it and open the browser
    ./factory monitor --no-open    # serve it and print the address
    scripts/monitor.py record      # what its two hooks run: add one line to the history

It reads .loop/status.json, and each project's own when the projects extension is on. While the page is open it also
asks the tracker what's ready and what's blocked, and the code host whether the pull requests it shows were merged,
once a minute at most. Its Trends view reads the history that record keeps.

It can do four things, each only after a yes to a message that says what will happen: put an issue on the loop, try a
blocked one again, start a loop and stop one. Both of the first show the issue's whole text, and label nothing when it
changed before the yes. The loop reads the issue again when it takes it, so a later edit still counts. It
never comments, merges or edits, and nothing it reads can press a button.

The page is served on 127.0.0.1 only, and each request needs the key made when this started. Everything it shows from
an issue, an agent or a file is shown as plain text. docs/monitor.md has more.

record is for the loop's hooks, off until a person turns them on (./factory hooks on monitor). It keeps scripts/export.py's
record of each issue that ends and each pull request that closes, the projects' included, in .loop/history.jsonl.

Standard library only, Python 3.9+.
From the monitor extension, https://github.com/SanvioLabs/sanvio-factory-extensions, MIT; the spec is SPEC-019 in
https://github.com/SanvioLabs/sanvio-factory-skeleton.
"""
import argparse
import hmac
import json
import os
import re
import secrets
import shutil
import stat
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import webbrowser
from contextlib import contextmanager
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import adapters  # noqa: E402 (beside this file, however this one was loaded)
import loop  # noqa: E402

PAGE = Path(__file__).resolve().parent / "monitor.html"
STEPS = {"SHAPE": "planning", "BUILD": "building", "VALIDATE": "checking", "SCALE": "checking"}
COLUMNS = ("waiting", "planning", "building", "checking", "you", "done")
ASK_EVERY = 60  # seconds between two looks at the tracker and the code host
ISSUE_KEPT = 60  # seconds one issue's text is kept, so opening a card twice asks once
ASK_SECONDS = 30  # how long one question may take
ASK_AT_MOST = 120  # seconds a look goes on for once a question has failed
SHOWN = 200000  # characters of one file a card shows
ACTIONS = ("label", "start", "stop")  # all a page may ask for. label is for a new issue and a blocked one
OFFER_SECONDS = 1800  # how long a message waits for its yes: long enough to read a long issue
OFFERS = 50  # messages kept waiting at once, the newest
DRY_RUN_SECONDS = 90
HISTORY = "history.jsonl"  # in the factory's own .loop, for its loop and every project's
HISTORY_VERSION = 1  # on each line, so a later reader knows what it holds
RECORDED = ("post:issue", "post:pr")
KEEP_DAYS = 90
TRENDS_DAYS = (14, 30, 90)  # how far back Trends can look
ENOUGH = 5  # the fewest pull requests a middle value is given for
LINE_MOST = 4000  # characters in one line of it. record's are under 1000, and a huge one can take minutes to read
LOCK_SECONDS = 5  # how long record waits for another loop's
# Characters that show as nothing, or turn the text around them, so an agent can read what a person can't see. A tab, a
# line's end, an emoji's own joiners and those some scripts need are left alone: marked() decides.
UNSEEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f"
                    "\u2028-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb\U0001bca0-\U0001bca3"
                    "\U0001d173-\U0001d17a\U000e0000-\U000e0fff]|\r(?!\n)")
# What a card opens from .loop/issue-<N>/, and nothing else there: title, file, whether its end matters most.
FILES = (("Plan", "plan.md", False), ("Tests", "test-output.txt", True), ("Review", "review.md", False),
         ("Changes", "diff.patch", False), ("The issue, as the loop read it", "ticket.md", False))


# -- small things ----------------------------------------------------------

def number_of(value):
    return value if type(value) is int and value > 0 else None


def amount(value):
    return value if type(value) in (int, float) and 0 <= value < 1e9 else None


def moment(text, shift=0.0):
    """A time the loop or a code host wrote, in seconds since the epoch, or None. One before 1970 or after 2096 is None
    too: nothing writes it, and a calendar can't hold them all."""
    try:
        # A code host ends its times in Z, some after parts of a second, and Python before 3.11 reads neither.
        at = datetime.fromisoformat(re.sub(r"(\.\d+)?Z\Z", "+00:00", text)).timestamp() + shift
        return at if 0 <= at < 4e9 else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def count(n, one):
    return "{} {}{}".format(n, one, "" if n == 1 else "s")


def ago(seconds):
    """A length of time as a person says it, in one unit."""
    minutes = int(max(0, seconds) // 60)
    if minutes < 1:
        return "less than a minute"
    if minutes < 60:
        return count(minutes, "minute")
    return count(minutes // 60, "hour") if minutes < 48 * 60 else count(minutes // (24 * 60), "day")


def web_link(text):
    """text when it's an https address, else None: the page makes a link of nothing else."""
    if not isinstance(text, str) or re.search(r"[\s\x00-\x1f\x7f\\]", text):
        return None
    try:
        parts = urlsplit(text)
        return text if parts.scheme == "https" and parts.hostname else None
    except ValueError:
        return None


def quiet():
    """subprocess's arguments for a command that opens no console window on Windows."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if loop.on_windows() else {}


def apart():
    """The same, for one that goes on when this ends: in a process group of its own."""
    group = loop.own_group()
    if loop.on_windows():
        group["creationflags"] |= subprocess.CREATE_NO_WINDOW
    return group


def unseen(found):
    """Whether this match hides anything. An emoji's joiner and the mark that colours it don't, nor does a joiner
    between two letters of a script that needs one, such as Persian."""
    before, after = found.string[:found.start()][-1:], found.string[found.end():found.end() + 1]
    kinds = [unicodedata.category(c) if c else "" for c in (before, after)]
    if found.group() in "\ufe0e\ufe0f":
        return kinds[0][:1] not in ("S", "P", "N")
    if found.group() in "\u200c\u200d":
        emoji = kinds[1][:1] == "S" and (kinds[0][:1] == "S" or before == "\ufe0f")
        return not emoji and not all(kind[:1] in ("L", "M") and c > "\u05ff" for kind, c in zip(kinds, (before, after)))
    return True


def marked(text):
    """(text with each character nobody can see written as [U+202E] and the like, how many there were)."""
    hits = []

    def show(found):
        if not unseen(found):
            return found.group()
        hits.append(found)
        return "[U+{:04X}]".format(ord(found.group()))
    return UNSEEN.sub(show, text), len(hits)


def message(title, *says, **more):
    """What a person is shown: a title, paragraphs, and with a code, the button that says yes to it."""
    return dict({"title": marked(title)[0], "says": [marked(line)[0] for line in says if line]}, **more)


def as_text(found):
    """An issue's text and every comment, as written."""
    return "\n\n---\n\n".join([found["body"].strip() or "(no text)"] + [
        "{} on {}:\n{}".format(c["author"] or "Someone", c["at"][:10], c["body"].strip()) for c in found["comments"]])


def spoken():
    """This process's environment, for a loop whose words are read back: Windows would print them in a code page of its
    own, and stop at an emoji."""
    return dict(os.environ, PYTHONIOENCODING="utf-8")


def asker(folder):
    """The command runner an adapter is given: it runs in the repo, so gh picks that one, and never waits for a
    person."""
    def run(argv):
        try:
            done = subprocess.run(argv, cwd=str(folder), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=ASK_SECONDS, **quiet())
        except FileNotFoundError:
            return 127, "command not found: {}".format(argv[0])
        except subprocess.TimeoutExpired:
            return 124, "no answer after {} seconds".format(ASK_SECONDS)
        except OSError as err:
            return 126, "couldn't run {}: {}".format(argv[0], type(err).__name__)
        return done.returncode, done.stdout + done.stderr
    return run


def looks_only(side):
    """The adapter with its ways to change anything taken out. An adapter can change an item as it lists them: Azure
    Boards' marks one that hides text as blocked, which is for the loop to do, not for a page someone opened."""
    def refuse(*args, **kwargs):
        raise adapters.AdapterError("this page only looks, so it changes nothing")
    side.mark = side.comment = side.create_pr = refuse
    return side


# -- which column ----------------------------------------------------------

class Seen:
    """What the tracker and the code host said, and when each question was asked. None is never answered."""

    def __init__(self):
        self.ready = self.blocked = None  # {number: title}
        self.ready_at = self.blocked_at = 0.0
        self.states = {}  # {number: (open or closed, when)}
        self.prs = {}  # {link: open, merged or closed}


def newer(at, wrote):
    """Whether an answer asked for at `at` is newer than what the loop wrote, if it wrote anything."""
    return wrote is None or at > wrote


def rows_of(status):
    """The issues in status.json the page can place: each whole number once, the newest first as the loop keeps them."""
    found, rows = set(), status.get("issues")
    for row in rows if isinstance(rows, list) else []:
        number = number_of(row.get("number")) if isinstance(row, dict) else None
        if number and number not in found and all(isinstance(row.get(k), (str, type(None))) for k in ("state", "step")):
            found.add(number)
            yield number, row


def queue_of(status):
    waiting = status.get("queue")
    return {q["number"]: str(q.get("title") or "") for q in (waiting if isinstance(waiting, list) else [])
            if isinstance(q, dict) and number_of(q.get("number"))}


def queue_newer(status, seen, shift=0.0):
    """Whether the loop's queue is from after the tracker's own list. `queued` is when it was read; a loop from before
    it was written says only when it last wrote anything."""
    return seen.ready is None or not newer(seen.ready_at, moment(status.get("queued") or status.get("updated"), shift))


def pr_state(row, seen):
    """merged, closed or open, or None when nobody has said."""
    recorded = row.get("recorded")
    if isinstance(recorded, list) and len(recorded) == 2 and recorded[0] == row.get("pr"):
        return recorded[1]  # the loop saw it, and kept the checkout, so the row still says pr
    return seen.prs.get(row.get("pr")) if isinstance(row.get("pr"), str) else None


def place(number, row, running, queue, seen, shift=0.0, latest=False):
    """(column, kind, what to say about it) for one issue. Every issue gets exactly one column, from here alone.

    latest is whether the queue is newer than the tracker's list. The order matters. An issue being worked on is still
    in the queue, so that's asked first. An issue back in the queue is Waiting whatever its older row says. The
    tracker's answer counts only when it was asked for after the loop last wrote the row, or an issue that has just
    stopped would jump back for a minute."""
    state, step = row.get("state"), STEPS.get(row.get("step"), "planning")
    at = moment(row.get("updated"), shift)
    if state == "working" and running:
        return step, "now", ""
    if state == "working" and running is None:
        return step, "unsure", "This is the last thing its loop wrote."
    ready_known = seen.ready is not None and newer(seen.ready_at, at)
    blocked_known = seen.blocked is not None and newer(seen.blocked_at, at)
    waits = seen.ready if ready_known and not latest else queue
    # A sub-issue carries no ready label of its own: the loop goes on with it while its epic does.
    unfinished = state in ("working", "interrupted", "stopped")
    if number in waits or (unfinished and row.get("epic") in waits and not (blocked_known and number in seen.blocked)):
        why = {"working": "Its last run ended part way. The loop takes it up again.",
               "interrupted": "Its last run ended part way. The loop takes it up again.",
               "stopped": "Stopped part way. The loop takes it up again."}.get(state, "")
        return "waiting", "", why
    if state in ("merged", "closed", "skipped"):
        found = state
    elif state == "pr":
        found = pr_state(row, seen) or "open"
    else:
        found = None
    if found == "open":
        return "you", "pr", "Its tests were skipped, so it's untested." if row.get("tests") == "skipped" else ""
    if blocked_known and number in seen.blocked:
        note = str(row.get("note") or "") if state == "blocked" else ""
        return "you", "blocked", note or "The reason isn't on this machine. Its comments on the issue may say."
    if found:
        return "done", found, "The issue was closed before the loop finished." if found == "skipped" else ""
    said, asked = seen.states.get(number, (None, 0.0))
    if said == "closed" and newer(asked, at):
        return "done", "skipped", "The issue was closed before the loop finished."
    if state == "blocked" and not blocked_known:
        return "you", "blocked", str(row.get("note") or "The loop didn't say why.")
    if not ready_known and state != "blocked":
        return "waiting", "", "Its last run ended part way. The loop takes it up again."
    return "you", "off", ("Not on the loop now. The loop takes it once it has the ready label, no blocked label, and "
                          "nobody else assigned.")


def to_place(status, running, seen, shift=0.0):
    """[(number, title, row)] for every issue the page shows: the loop's own, then what the tracker adds."""
    queue, found = queue_of(status), []
    for number, row in rows_of(status):
        found.append((number, str(row.get("title") or ""), row))
    known = {number for number, _, _ in found}
    # The newer of the two lists of what's ready: the loop's, from when it last looked, or the tracker's.
    waiting = {**(queue if queue_newer(status, seen, shift) else {}), **(seen.ready or {})}
    for number, title in sorted(waiting.items()):
        if number not in known:
            found.append((number, title, {}))
    known |= set(waiting)
    for number, title in sorted((seen.blocked or {}).items()):
        if number not in known:
            found.append((number, title, {}))
    return found


def card(number, title, row, running, status, seen, now, shift=0.0):
    """One issue as the page shows it, its times and money already in words."""
    column, kind, why = place(number, row, running, queue_of(status), seen, shift, queue_newer(status, seen, shift))
    on = column in STEPS.values()
    facts, started, at = [], moment(row.get("started"), shift), moment(row.get("updated"), shift)
    if column != "waiting":
        rounds, most = number_of(row.get("round")), number_of(row.get("max_rounds"))
        if rounds:
            facts.append("round {}{}".format(rounds, " of {}".format(most) if most and on else ""))
        minutes = amount(row.get("minutes"))
        if on and started:
            facts.append(ago(now - started) + " so far")
        elif minutes is not None:
            facts.append("worked on for " + ago(minutes * 60))
        cost = amount(row.get("cost_usd"))
        if cost is not None:
            facts.append("${:,.2f}".format(cost))
        if column == "you" and at and row.get("state") in ("pr", "blocked"):
            facts.append("waiting for you {}".format(ago(now - at)))
    tag = {"pr": "Review its pull request", "blocked": "Blocked", "off": "Not on the loop", "merged": "Merged",
           "closed": "Pull request closed, not merged", "skipped": "Issue closed", "unsure": "May have stopped"}.get(kind, "")
    # A requeued issue's link is to its last run's pull request, so it's left off.
    return {"number": number, "title": marked(title)[0] or "(no title)", "column": column, "kind": kind, "tag": tag,
            "why": marked(why)[0],
            "facts": ", ".join(facts), "pr": web_link(row.get("pr")) if column in ("you", "done") else None}


# -- the history -----------------------------------------------------------

def keep_days():
    """SANVIO_KEEP_DAYS as a whole number of days above 0, else KEEP_DAYS, as the core's gateway.py reads it."""
    try:
        days = int(os.environ.get("SANVIO_KEEP_DAYS") or KEEP_DAYS)
    except ValueError:
        return KEEP_DAYS
    return min(days, 36500) if days > 0 else KEEP_DAYS


def held():
    return (os.environ.get("SANVIO_HOLD") or "").strip().lower() in ("on", "1", "true", "yes")


def with_zone(text):
    """The loop's time with this machine's zone on it. The loop writes none, and one in a container can be on another
    zone than the page that reads the line. An hour that comes twice, as clocks go back, is the one nearer now."""
    said = datetime.fromisoformat(text)
    return min((said.replace(fold=fold).astimezone() for fold in (0, 1)),
               key=lambda at: abs(at.timestamp() - time.time())).isoformat(timespec="seconds")


def record(stdin, folder):
    """Add the event a hook was given to the history. Then drop the lines past their days, unless they're held."""
    import export  # the core's: the record is the one it sends, so there's one list of what's in it
    event = json.load(stdin)
    if event.get("at") not in RECORDED:
        raise ValueError("not an event it records")
    line = dict({key: event.get(name) for key, name in export.FIELDS}, v=HISTORY_VERSION, time=with_zone(event["time"]))
    path = folder / HISTORY
    folder.mkdir(parents=True, exist_ok=True)
    guard = folder / "history.lock"
    with history_lock(guard) as alone:
        with ours(path, 0o666) as out:
            if out.tell():  # a machine that lost power can leave half a line, which mustn't take this one with it
                out.seek(-1, os.SEEK_END)
                torn = out.read(1) != b"\n"
            else:
                torn = False
            out.write((b"\n" if torn else b"") + json.dumps(line, sort_keys=True).encode("utf-8") + b"\n")
        if not alone:
            print("monitor: the line was added, but old ones weren't looked for: something else has {}".format(guard),
                  file=sys.stderr)
        elif not held():
            prune(path, time.time() - keep_days() * 86400)


def ours(path, mode):
    """A file open to add to, made if it isn't there, and never through a link."""
    if path.is_symlink():  # said here for Windows, which has no O_NOFOLLOW
        raise OSError("{} is a link".format(path.name))
    flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    return os.fdopen(os.open(str(path), flags, mode), "a+b")


@contextmanager
def history_lock(path):
    """Whether this has the history to itself. Each project's loop writes to it too, and a line added while another
    drops the old ones would be lost. The system lets go of the lock if this dies. One that can't be had in time means
    the line is still added and nothing old is dropped, though that line can be lost if the other is dropping some."""
    with ours(path, 0o600) as guard:  # nobody else's, or any account here could hold it
        until = time.monotonic() + LOCK_SECONDS
        try:
            alone = loop.try_lock(guard)
            while not alone and time.monotonic() < until:
                time.sleep(0.02)
                alone = loop.try_lock(guard)
        except OSError:  # a disk that has no locks
            alone = False
        yield alone


def dated(line):
    """(what a line of the history holds, when it was written), or (None, None) when it can't be read."""
    try:
        found = json.loads(line) if len(line) <= LINE_MOST else None
        at = moment(found["time"])
    except (ValueError, KeyError, TypeError, RecursionError):
        at = None
    return (None, None) if at is None else (found, at)


def prune(path, before):
    """Drop the lines written before a time. The new file replaces the old whole, so a reader sees one or the other. A
    line whose time can't be read stays. When it can't be done now, the next line's turn does it."""
    def old(line):
        at = dated(line)[1]
        return at is not None and at < before
    part = path.with_name(HISTORY + ".part")
    try:
        lines = path.read_bytes().splitlines(keepends=True)
        kept = [line for line in lines if not old(line)]
        if len(kept) == len(lines):
            return
        part.unlink(missing_ok=True)  # a new file, so a link put there isn't written through
        with open(part, "xb") as out:
            out.write(b"".join(kept))
        for _ in range(10):  # Windows won't replace a file while the page is reading it
            try:
                return os.replace(part, path)
            except PermissionError:
                time.sleep(0.1)
        part.unlink()
    except OSError as err:
        print("monitor: old lines weren't dropped ({})".format(type(err).__name__), file=sys.stderr)


def record_main(stdin, folder):
    try:
        record(stdin, folder)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
        print("monitor: nothing was recorded ({}: {})".format(type(err).__name__, err), file=sys.stderr)
        return 1
    return 0


# -- what the history says -------------------------------------------------

def read_history(folder):
    """(the lines it can read, each with its time in seconds as "when", how many it can't, whether there's a file it
    couldn't open)."""
    path = folder / HISTORY
    text, _ = read_plain(folder, folder, HISTORY)
    if text is None:
        return [], 0, path.is_symlink() or path.exists()
    found, unread = [], 0
    for line in text.splitlines():
        one, when = dated(line)
        if one and type(one.get("v")) is int and one["v"] == HISTORY_VERSION and one.get("at") in RECORDED:
            found.append(dict(one, when=when))
        else:
            unread += 1
    return found, unread, False


def middle(values):
    return round(statistics.median(values), 1) if len(values) >= ENOUGH else None


def figures(lines, days, now):
    """What Trends shows of the last `days` days, as numbers, for the page and for anything else that draws them. A
    figure there isn't enough for is None, and each comes with how many issues it rests on.

    An issue's end gives its cost, its rounds and its time. Its pull request's close repeats those, so it gives only
    how and when that closed. An issue tried again ends once each time."""
    def day(at):
        return datetime.fromtimestamp(at).date()

    def its_pr(line):
        return json.dumps([line.get(key) for key in ("repo", "issue", "pr")])
    if not lines:
        return {"starts": None, "days": days}
    starts, today = day(min(line["when"] for line in lines)), day(now)
    first = max(starts, today - timedelta(days=days - 1))
    each = [{"day": (first + timedelta(days=n)).isoformat(), "merged": 0, "blocked": 0, "cost": 0.0, "ended": 0, "uncosted": 0}
            for n in range((today - first).days + 1)]
    by_day = {one["day"]: one for one in each}
    ends = [line for line in lines if line["at"] == "post:issue"]
    opened, closes = {}, {}
    for line in ends:
        if line.get("outcome") == "pr":
            opened.setdefault(its_pr(line), []).append(line)
    for line in lines:
        if line["at"] == "post:pr" and line.get("outcome") in ("merged", "closed"):
            # The later line, for one closed, then opened again and merged.
            closes[its_pr(line)] = line
    judged = passed = closed = paid = 0
    for line in ends:
        on = by_day.get(day(line["when"]).isoformat())
        if on is None:
            continue
        cost = amount(line.get("cost_usd"))
        on["ended"] += 1
        on["cost"] += cost or 0
        on["uncosted"] += cost is None
        on["blocked"] += line.get("outcome") == "blocked"
        if line.get("outcome") in ("pr", "blocked"):
            judged += 1
            passed += line.get("rounds") == 1 and line.get("tests") == "passed" and line.get("review") == "PASS"
    worked, waited = [], []
    for line in closes.values():
        at = moment(line.get("pr_closed_at"))
        shut = line["when"] if at is None else at
        on = by_day.get(day(shut).isoformat())
        if on is None:
            continue
        on["merged"] += line["outcome"] == "merged"
        closed += line["outcome"] == "closed"
        # The run that opened it: the last to end before it closed, or, when it was merged before the loop had noted
        # the end, the first after. Without one, what it cost and how long it waited aren't known.
        runs = opened.get(its_pr(line), [])
        run = ([one for one in runs if one["when"] <= shut] or runs[:1] or [None])[-1]
        if run is None:
            continue
        paid += line["outcome"] == "merged" and day(run["when"]).isoformat() in by_day
        minutes = amount(run.get("minutes"))
        if minutes is not None and at is not None:
            worked.append(minutes)
            waited.append(max(0, at - run["when"]) / 60)
    for one in each:
        one["cost"] = round(one["cost"], 2)
    merged, blocked, ended, uncosted = (sum(one[key] for one in each) for key in ("merged", "blocked", "ended", "uncosted"))
    cost = round(sum(one["cost"] for one in each), 2) if ended > uncosted else None
    return {"starts": starts.isoformat(), "days": days, "each": each,
            "finished": {"merged": merged, "blocked": blocked, "closed": closed},
            "spent": {"cost": cost, "ended": ended, "uncosted": uncosted, "merges": paid,  # those whose run is in the cost
                      "each_merge": round(cost / paid, 2) if paid and cost is not None else None},
            "first_round": {"passed": passed, "of": judged},
            "usual_minutes": {"worked": middle(worked), "waited": middle(waited), "of": len(worked), "needs": ENOUGH}}


# -- one loop --------------------------------------------------------------

class Repo:
    """One loop the page shows: the factory's own, or a project's."""

    def __init__(self, key, name, root, folder, cfg, command, problem=None, home=None):
        self.key, self.name, self.root, self.dir = key, name, Path(root), Path(folder)
        self.home = Path(home or root)  # the factory, whose scripts run every loop
        self.cfg, self.command, self.problem = cfg, command, problem
        self.lock = threading.Lock()  # around what a request and the asking thread both change
        self.status, self.shift, self.wrote = {}, 0.0, None
        self.read_at = None  # when status.json was last read whole
        self.unread = None
        self.seen, self.asking, self.asked = Seen(), False, None
        self.failed, self.good = {}, {}  # {tracker or code_host: why}, {the same: when it last answered}
        self.texts = {}  # {number: (when, what the tracker said)}
        self.tracker = self.code_host = self.labeller = self.me = None
        if cfg is not None:
            for kind in ("tracker", "code_host"):
                try:
                    setattr(self, kind, looks_only(adapters.load(kind, cfg.get(kind, "github"), asker(self.root), cfg)))
                except adapters.AdapterError as err:
                    self.problem = self.problem or str(err)
        # The one adapter that can change an item, used by relabel() alone. None when this tracker can't show an issue
        # whole, since nothing is labelled unread.
        if self.tracker and type(self.tracker).item is not adapters.repo.Tracker.item:
            self.labeller = adapters.load("tracker", cfg.get("tracker", "github"), asker(self.root), cfg)

    def read(self):
        """Read status.json. One that can't be read leaves the last one, and says so."""
        path = self.dir / "status.json"
        try:
            if path.is_symlink():  # the loop writes a file of its own, so this is someone else's
                raise OSError
            wrote = path.stat().st_mtime
            found = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(found, dict):
                raise ValueError
        except FileNotFoundError:
            if self.wrote is not None:  # it was there, so this isn't a loop that never ran
                self.unread = "Its status file is gone."
            return
        except (OSError, ValueError):
            self.unread = "Its status file can't be read."
            return
        self.status, self.wrote, self.read_at, self.unread = found, wrote, time.time(), None
        # The loop writes this machine's time with no zone. One in a container may be on another: the file's own time
        # says how far off it is, to the quarter hour that zones differ by.
        said = moment(found.get("updated"))
        off = 0.0 if said is None else round((wrote - said) / 900) * 900.0
        self.shift = off if abs(off) <= 14 * 3600 else 0.0

    def ask(self):
        """Ask the tracker and the code host, in a thread, when a page wants it and the last time was long enough ago."""
        with self.lock:
            if self.asking or self.cfg is None or (self.asked is not None and time.monotonic() - self.asked < ASK_EVERY):
                return
            self.asking, self.asked = True, time.monotonic()
        threading.Thread(target=self.ask_now, daemon=True).start()

    def ask_now(self):
        try:
            if self.tracker:
                self.try_side("tracker", self.ask_tracker)
            if self.code_host:
                self.try_side("code_host", self.ask_code_host)
        finally:
            self.asking = False

    def try_side(self, side, questions):
        """Ask one side its questions, stopping at the first it can't answer. What it said before stays."""
        try:
            questions()
        except adapters.AdapterError as err:
            self.failed[side] = str(err)
        except Exception as err:  # an adapter's own mistake mustn't leave the page showing an old answer as new
            self.failed[side] = "{} failed ({})".format(side.replace("_", " "), type(err).__name__)
        else:
            self.failed.pop(side, None)
            self.good[side] = time.time()

    def ask_tracker(self):
        at = time.time()
        self.me = self.me or self.tracker.me()
        listed = self.tracker.ready()
        ready = {i["number"]: str(i["title"]) for i in loop.ready(listed, self.me, self.cfg)}
        # One the adapter says is blocked while the tracker doesn't yet: the loop will mark it when it looks.
        held = {i["number"]: str(i["title"]) for i in listed if adapters.repo.has_marker(i, self.cfg, "blocked_label")}
        with self.lock:
            self.seen.ready, self.seen.ready_at = ready, at
        at = time.time()
        blocked = {**held, **{i["number"]: str(i["title"]) for i in self.tracker.blocked()}}
        with self.lock:
            self.seen.blocked, self.seen.blocked_at = blocked, at
        self.good["tracker"] = time.time()

        def state(number):
            at = time.time()
            said = self.tracker.state(number)
            with self.lock:
                self.seen.states[number] = (said, at)
        # An issue the loop left part way, and that neither list has, was closed or taken off the loop by a person.
        self.each("tracker", state, [
            number for number, row in rows_of(self.status)
            if row.get("state") not in ("pr", "merged", "closed", "skipped") and number not in ready
            and number not in blocked and not (row.get("state") == "working" and loop.running(self.dir) is not False)])

    def each(self, side, ask, things):
        """Ask about each thing. One that can't be answered, such as a deleted issue, doesn't cost the rest theirs."""
        failed, began = None, time.monotonic()
        for thing in things:
            try:
                ask(thing)
                self.good[side] = time.time()
            except adapters.AdapterError as err:
                failed = failed or err
            if failed and time.monotonic() - began > ASK_AT_MOST:
                break
        if failed:
            raise failed

    def ask_code_host(self):
        links = [row["pr"] for _, row in rows_of(self.status) if row.get("state") == "pr" and web_link(row.get("pr"))
                 and pr_state(row, self.seen) not in ("merged", "closed")]

        def state(link):
            said = self.code_host.pr_state(link)[0]
            with self.lock:
                self.seen.prs[link] = said
        self.each("code_host", state, links)

    def loop_says(self, running, cards, now):
        """One sentence on the loop, and a command to type where the page can't offer a button."""
        run = "./factory " + self.command.format("run")
        if running is None:
            last = " It last wrote {} ago.".format(ago(now - self.wrote)) if self.wrote else ""
            return ("can't tell if it's running: it may be in a container or on another machine, or have died "
                    "there." + last), "Only if you're sure it isn't running: " + run
        if not running:
            waiting = sum(c["column"] == "waiting" for c in cards)
            return ("not running" if self.wrote else "not run yet") + (", so {} can't move until you start it".format(
                "the issue that's waiting" if waiting == 1 else "the {} issues waiting".format(waiting)) if waiting else ""), ""
        if (self.dir / "STOP").exists():
            return "stopping at its next step", ""
        on = next((c["number"] for c in cards if c["kind"] == "now"), None)
        return "working on #{}".format(on) if on else "looking for work", ""

    def problems(self, now):
        """What couldn't be read, each with the last time it could."""
        def last(at):
            return " Last read {} ago.".format(ago(now - at)) if at else " Never read since this page started."
        found = [self.problem] if self.problem else []
        if self.unread:
            found.append(self.unread + last(self.read_at))
        # A copy: the asking thread may add one meanwhile.
        return found + [why.rstrip(".") + "." + last(self.good.get(side)) for side, why in sorted(dict(self.failed).items())]

    def view(self):
        self.read()
        self.ask()
        running, now = loop.running(self.dir), time.time()
        with self.lock:
            cards = [card(number, title, row, running, self.status, self.seen, now, self.shift)
                     for number, title, row in to_place(self.status, running, self.seen, self.shift)]
        # The oldest first where work waits its turn, as the loop takes them; elsewhere the loop's own order, newest first.
        cards.sort(key=lambda c: c["number"] if c["column"] == "waiting" else 0)
        says, command = self.loop_says(running, cards, now)
        for one in cards:
            one["repo"] = self.key
        return {"key": self.key, "name": self.name, "running": running, "says": says, "command": command,
                "problems": self.problems(now), "labels": self.labeller is not None,
                "start": running is False and self.cfg is not None and not self.problem,
                "stop": running is True and not (self.dir / "STOP").exists()}, cards

    def files(self, number):
        """What the loop kept on one issue, from the fixed list and never through a link."""
        folder, found = self.dir / "issue-{}".format(number), []
        row = next((row for n, row in rows_of(self.status) if n == number), {})
        started = moment(row.get("started"), self.shift)
        for title, name, tail in FILES:
            text, wrote = read_plain(self.dir, folder, name)
            if text is None:
                continue
            # The folder is used again by the issue's next run, so a file can be from the one before.
            if started is None or wrote < started - 2:
                title += ", from an earlier run"
            if len(text) > SHOWN:
                text = "(only the last part is shown)\n" + text[-SHOWN:] if tail else \
                    text[:SHOWN] + "\n(only the first part is shown)"
            # Test output is left as it is: its colours are such characters.
            found.append({"title": title, "text": text if tail else marked(text)[0]})
        return found

    def issue(self, number):
        """The issue as the tracker has it now: {"text", "url"}, or {"problem"}. Kept a minute."""
        kept = self.texts.get(number)
        if kept and time.monotonic() - kept[0] < ISSUE_KEPT:
            return kept[1]
        if not self.tracker:
            return {"problem": self.problem or "There's no tracker to ask."}
        try:
            found = self.tracker.item(number)
        except adapters.AdapterError as err:
            return {"problem": str(err)}
        except Exception as err:  # an adapter's own mistake, said in place of the text
            return {"problem": "The tracker failed ({}).".format(type(err).__name__)}
        if found is None:
            return {"problem": "This factory's tracker can't give one issue's text yet."}
        text = as_text(found)
        if len(text) > SHOWN:
            text = text[:SHOWN] + "\n(only the first part is shown)"
        answer = {"text": marked(text)[0], "url": web_link(found.get("url"))}
        self.texts[number] = (time.monotonic(), answer)
        return answer

    # What a person can say yes to. Each offer_ gives (a message, what the yes is for), the second None when there's
    # nothing to say yes to. Each do_ is that yes, and looks again first.

    def whole(self, number):
        """(the issue as an agent would get it, its open sub-issues), read now."""
        found = self.tracker.item(number)
        if found is None:
            raise adapters.AdapterError("read #{}: this factory's tracker can't show one issue whole".format(number))
        def as_worked(one):
            """With the fields the loop hands its agents as part of the ticket."""
            if not self.cfg.get("fields"):
                return one
            return dict(one, body=loop.with_fields(one["body"], self.tracker.fields(one["number"]), self.cfg["fields"]))
        return as_worked(found), [as_worked(kid) for kid in self.tracker.children(number) if kid["state"] == "open"]

    def offer_label(self, number, changed=False):
        name = "#{}".format(number)
        if self.labeller is None:  # its settings can have broken since the page offered this
            return message("{} can't be read".format(name), self.problem, "Nothing was changed."), None
        try:
            found, kids = self.whole(number)
            self.me = self.me or self.tracker.me()
        except adapters.AdapterError as err:
            return message("{} can't be read".format(name), str(err), "Nothing was changed."), None
        row, state = next((row for n, row in rows_of(self.status) if n == number), {}), loop.running(self.dir)
        blocked = adapters.repo.has_marker(found, self.cfg, "blocked_label")
        title, nothing = "{} {}".format(name, found["title"]), "Nothing was changed."
        if found["state"] != "open":
            return message(title, "It's closed, so the loop won't take it.", nothing), None
        if row.get("state") == "working" and state is not False:
            return message(title, "The loop is working on it, or was when it last wrote.", nothing), None
        if adapters.repo.has_marker(found, self.cfg, "ready_label") and not blocked:
            return message(title, "It's on the loop already.", self.idle(state), nothing), None
        if found.get("refused"):
            return message(title, found["refused"], nothing), None
        text = as_text(found) + "".join("\n\n=== Sub-issue #{}: {} ===\n\n{}".format(
            kid["number"], kid["title"], kid["body"].strip() or "(no text)") for kid in kids)
        says = ["It changed since you read it, so nothing was labelled. This is how it reads now."] if changed else []
        if blocked:
            why = str(row.get("note") or "") if row.get("state") == "blocked" else ""
            says.append("It stopped because: " + why if why else
                        "The reason it stopped isn't on this machine. Its comments, below, may say.")
            says.append("If it still says the same, it will probably stop again. Edit it first if it needs fixing.")
        says.append("Read it first: an agent follows this text with nobody watching. The loop reads it again when it "
                    "takes it, so an edit made after your yes counts too.")
        shown, dark = marked(text)
        hidden, dark = text.count("<!--"), dark + marked(found["title"])[1]
        if hidden:
            says.append("It has {} its own page doesn't show, in the text below after <!--. An agent reads {}.".format(
                count(hidden, "hidden comment"), "it" if hidden == 1 else "them"))
        if dark:
            says.append("It has {} that can't be seen, shown here as [U+202E] and the like.".format(count(dark, "character")))
        if found["comments"]:
            says.append("Its own text comes first below, then {}.".format(count(len(found["comments"]), "comment")))
        if kids:
            says.append("It has {}. The loop works those one at a time, not this issue, so their text is below too, "
                        "without their comments.".format(count(len(kids), "open sub-issue")))
        if found["assignees"] and self.me not in found["assignees"]:
            says.append("It's assigned to {}, so the loop won't take it until that changes.".format(
                " and ".join(found["assignees"])))
        if row.get("state") == "pr" and pr_state(row, self.seen) not in ("merged", "closed"):
            says.append("Its last pull request is still open, so the loop waits until that's merged or closed.")
        yes = "Yes, try it again" if blocked else "Yes, put it on the loop"
        return message(title, *says, text=shown, yes=yes), json.dumps([found, kids], sort_keys=True)

    def do_label(self, number, read):
        offer, now = self.offer_label(number, changed=True)
        if now != read:  # its text, its comments or its labels, so what was read isn't what would be labelled
            return offer, now
        return self.relabel(number, json.loads(read)[0]), None

    def relabel(self, number, found):
        remove = [self.cfg["blocked_label"]] if adapters.repo.has_marker(found, self.cfg, "blocked_label") else []
        try:
            self.labeller.mark(number, add=[self.cfg["ready_label"]], remove=remove)
        except adapters.AdapterError as err:
            return message("#{}'s labels may be half changed".format(number), str(err),
                           "Look at the issue before you try again.")
        finally:
            self.asked = None  # so the board asks the tracker at its next look
            self.texts.pop(number, None)
        return message("#{} is waiting for the loop".format(number), self.idle(loop.running(self.dir)), done=True)

    def idle(self, running):
        return {True: "", False: "No loop is running on {}, so it waits until you start one.".format(self.name),
                None: "This page can't tell if a loop is running on {}.".format(self.name)}[running]

    def argv(self, verb, *more):
        """The command ./factory runs for this loop."""
        script, name = ("loop.py", []) if self.key == "." else ("projects.py", [self.name])
        return [sys.executable, str(self.home / "scripts" / script), verb] + name + list(more)

    def would_take(self):
        """(what the loop would take first, None), or (None, why it can't start), from the loop's own dry run."""
        try:
            done = subprocess.run(self.argv("run", "--dry-run"), cwd=str(self.home), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=DRY_RUN_SECONDS, stdin=subprocess.DEVNULL,
                                  env=spoken(), **quiet())
        except (OSError, subprocess.TimeoutExpired):
            return None, "The loop's dry run didn't finish, so the page can't say what it would take."
        lines = done.stdout.splitlines()
        for line in lines:
            found = re.match(r'^\S+ INFO #(\d+) DISCOVER would pick "(.*)"$', line)
            if found:
                return "It takes #{} first, \"{}\", then every other issue that's ready.".format(*found.groups()), None
        why = [found.group(1) for found in (re.match(r"^\S+ ERROR (?:-|#\d+) (.*)$", line) for line in lines) if found] \
            or done.stderr.splitlines()
        if why or done.returncode:
            return None, (why[-1][:300] if why else "It can't start. Run ./factory check to see why.")
        held = [found.group(1) for found in (re.match(r"^\S+ \w+ (?:-|#\d+) WAIT (.*)$", line) for line in lines) if found]
        return "{}. It looks again every {} seconds.".format(
            "It would take nothing yet: " + "; ".join(held[:3]) if held else "Nothing is ready now",
            self.cfg.get("poll_seconds")), None

    def offer_start(self, _number=None, changed=False):
        running, title = loop.running(self.dir), "Start the loop on {}?".format(self.name)
        if running is not False:
            return message(title, "It's running already." if running else
                           "This page can't tell if it's running, and two at once could work the same issue."), None
        if self.cfg is None or self.problem:
            return message(title, self.problem), None
        takes, why = self.would_take()
        if why:
            return message("The loop on {} can't start".format(self.name), why), None
        return message(title, "This changed since you read it, so nothing was started." if changed else "", takes, "It uses your model account, and keeps going until you stop it, even with this page "
                                     "closed.", yes="Yes, start it"), takes

    def do_start(self, _number, read):
        offer, now = self.offer_start(changed=True)
        if now != read:  # it runs already, can't, or would take another issue first
            return offer, now
        said = self.dir / "monitor-run.txt"
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            said.unlink(missing_ok=True)  # a new file, so a link put there isn't written through
            with open(said, "x", encoding="utf-8") as out:
                proc = subprocess.Popen(self.argv("run"), cwd=str(self.home), stdin=subprocess.DEVNULL, stdout=out,
                                        stderr=subprocess.STDOUT, env=spoken(), **apart())
        except OSError as err:
            return message("The loop on {} didn't start".format(self.name), type(err).__name__), None
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            threading.Thread(target=proc.wait, daemon=True).start()  # collected when it ends, so its pid isn't kept
            return message("The loop on {} was started".format(self.name), done=True), None
        said, _ = read_plain(self.dir, self.dir, "monitor-run.txt")
        return message("The loop on {} ended as soon as it started".format(self.name),
                       (said or "").strip()[-600:] or "It said nothing."), None

    def offer_stop(self, _number=None):
        title = "Stop the loop on {}?".format(self.name)
        running = loop.running(self.dir)
        if not running:
            return message(title, "It isn't running." if running is False else
                           "This page can't tell if it's running. Stop it where it was started."), None
        on = next((n for n, row in rows_of(self.status) if row.get("state") == "working"), None)
        return message(title, "It's working on #{}. That issue keeps its label, so the loop takes it again when you "
                              "start it.".format(on) if on else "", "It ends at its next step, which can take a while.",
                       yes="Yes, stop it"), "stop"

    def do_stop(self, _number, _read):
        if not loop.running(self.dir):
            return self.offer_stop()
        try:
            code = subprocess.run(self.argv("stop"), cwd=str(self.home), capture_output=True, timeout=30,
                                  stdin=subprocess.DEVNULL, **quiet()).returncode
        except (OSError, subprocess.TimeoutExpired):
            code = 1
        if code:
            return message("The loop on {} may not have been told to stop".format(self.name),
                           "Type ./factory " + self.command.format("stop")), None
        return message("The loop on {} stops at its next step".format(self.name), done=True), None


def read_plain(base, folder, name):
    """(text, when it was written) of folder/name, or (None, 0) unless it's an ordinary file really there: a link, or
    a folder that is one, could show any file on this machine."""
    path = folder / name
    try:
        if path.resolve(strict=True) != base.resolve() / folder.relative_to(base) / name or not stat.S_ISREG(path.lstat().st_mode):
            return None, 0
        return path.read_text(encoding="utf-8", errors="replace"), path.stat().st_mtime
    except (OSError, RuntimeError):  # RuntimeError: a link to itself, before Python 3.13
        return None, 0


# -- every loop ------------------------------------------------------------

class Monitor:
    """Every loop this factory has, the factory's own first."""

    def __init__(self, root=None):
        self.root = Path(root or ROOT)
        self.lock = threading.Lock()
        self.known, self.repos = None, []
        self.acting = {}  # {repo's key: a lock around one yes}, here since a changed setting makes a new Repo
        self.offers = {}  # {code: (repo's key, action, number, what was read, when)}, each good for one yes

    def projects(self):
        """(the projects extension's module, the names of the clones it runs), or (None, []) without it."""
        if not (self.root / "scripts" / "projects.py").is_file():
            return None, []
        try:
            import projects
            folder = self.root / "projects"
            names = sorted(p.name for p in folder.iterdir() if projects.NAME.match(p.name) and not p.is_symlink()
                           and (p / ".git").exists()) if folder.is_dir() else []
        except Exception as err:  # whatever its own import raised: the factory's loop is still worth showing
            print("ERROR projects can't be read ({})".format(type(err).__name__), file=sys.stderr)
            return None, []
        return projects, names

    def signature(self, names):
        """What the list of loops rests on, so it's built again when a repo is cloned or a setting changes."""
        def wrote(path):
            try:
                return path.stat().st_mtime_ns
            except OSError:
                return None
        return [wrote(self.root / "loop.json")] + [(n, wrote(self.root / "projects" / n / "loop.json")) for n in names]

    def build(self, module, names):
        try:
            cfg, why = loop.load_config(self.root), None
        except (OSError, ValueError):
            cfg, why = None, "loop.json can't be read, so the tracker isn't asked."
        repos = [Repo(".", self.root.resolve().name, self.root, self.root / ".loop", cfg, "{}", why)]
        for name in names:
            try:
                cfg, why = module.settings(self.root, name), None
            except module.Refused as err:
                cfg, why = None, str(err)
            except Exception as err:  # one project's settings mustn't take the page down
                cfg, why = None, "Its settings can't be read ({}).".format(type(err).__name__)
            repos.append(Repo(name, name, self.root / "projects" / name, module.state_dir(self.root, name), cfg,
                              "projects {} " + name, why, self.root))
        return repos

    def current(self):
        with self.lock:
            module, names = self.projects()
            signature = self.signature(names)
            if signature != self.known:
                self.known, self.repos = signature, self.build(module, names)
            return self.repos

    def repo(self, key):
        return next((repo for repo in self.current() if repo.key == key), None)

    def state(self):
        repos, cards = [], []
        for repo in self.current():
            about, found = repo.view()
            repos.append(about)
            cards += found
        return {"repos": repos, "cards": cards}

    def trends(self, days):
        """The figures for every loop here, since they share one history."""
        lines, unread, shut = read_history(self.root / ".loop")
        return dict(figures(lines, days, time.time()), unread=unread, shut=shut)

    def ask(self, key, action, number):
        """The message a person reads before a yes, with the code that yes needs. None for what isn't on offer."""
        repo = self.repo(key)
        if repo is None or action not in ACTIONS or (action == "label" and repo.labeller is None):
            return None
        repo.read()
        return self.offer(repo, action, number, *getattr(repo, "offer_" + action)(number))

    def offer(self, repo, action, number, said, read):
        if read is None:
            return said
        code = secrets.token_urlsafe(16)
        with self.lock:
            self.offers[code] = (repo.key, action, number, read, time.monotonic())
            for old in list(self.offers)[:-OFFERS]:
                del self.offers[old]
        return dict(said, code=code)

    def yes(self, code):
        """Do what one message offered, once. What it says next can be another offer, when things have changed."""
        with self.lock:
            key, action, number, read, at = self.offers.pop(code, (None, None, None, None, 0.0))
            acting = self.acting.setdefault(key, threading.Lock())
        repo = self.repo(key) if key is not None else None
        if repo is None or time.monotonic() - at > OFFER_SECONDS:
            return message("That question isn't open any more", "Nothing was changed. Ask again.")
        with acting:  # one at a time, so two yeses to Start can't both find nothing running
            repo.read()
            return self.offer(repo, action, number, *getattr(repo, "do_" + action)(number, read))


# -- the page's server -----------------------------------------------------
# The same as the voice extension's: an extension can't rely on another being there. A fix here belongs there too.

class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "monitor", ""
    timeout = 10  # seconds a request may take to arrive, so one that never does isn't held open

    def log_message(self, *args):
        """Nothing: who looked, and at what, isn't written down."""

    def reply(self, code, body, kind="application/json", extra=()):
        data = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        for name, value in (("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(data))),
                            ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                            ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer")) + tuple(extra):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        """Whether the request names this server as itself, so another site can't reach it through a name it owns."""
        port = self.server.server_address[1]
        return self.headers.get("Host") in ("127.0.0.1:{}".format(port), "localhost:{}".format(port))

    def allowed(self):
        given = self.headers.get("X-Monitor-Key") or ""
        if self.local() and hmac.compare_digest(given.encode("utf-8"), self.server.key.encode("utf-8")):
            return True
        self.reply(403, {"error": "Open the address ./factory monitor printed."})
        return False

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/" and self.local():
            nonce = secrets.token_urlsafe(16)
            page = PAGE.read_text(encoding="utf-8").replace("__NONCE__", nonce)
            policy = ("default-src 'none'; script-src 'nonce-{0}'; style-src 'nonce-{0}'; connect-src 'self'; "
                      "base-uri 'none'; form-action 'none'; frame-ancestors 'none'").format(nonce)
            return self.reply(200, page, "text/html", [("Content-Security-Policy", policy)])
        if url.path not in ("/api/state", "/api/trends", "/api/files", "/api/issue"):
            return self.reply(404, {"error": "not found"})
        if not self.allowed():
            return None
        try:
            if url.path == "/api/state":
                return self.reply(200, self.server.monitor.state())
            asked = parse_qs(url.query)
            if url.path == "/api/trends":
                days = asked.get("days", [""])[0]
                if days not in map(str, TRENDS_DAYS):
                    return self.reply(400, {"error": "Trends covers {} days.".format(" or ".join(map(str, TRENDS_DAYS)))})
                return self.reply(200, self.server.monitor.trends(int(days)))
            repo, number = self.server.monitor.repo(asked.get("repo", [""])[0]), asked.get("number", [""])[0]
            if repo is None or not re.match(r"^[1-9][0-9]{0,9}\Z", number):
                return self.reply(400, {"error": "Name a repo on the page and an issue's number."})
            found = repo.files(int(number)) if url.path == "/api/files" else repo.issue(int(number))
        except Exception as err:  # one bad answer mustn't leave the page waiting
            print("ERROR {}: {}".format(type(err).__name__, err), file=sys.stderr)
            return self.reply(500, {"error": "Something went wrong. The terminal running this has the error."})
        return self.reply(200, found)

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = 0
        # Read before any answer: closing on unread bytes can lose the answer on Windows.
        body = self.rfile.read(size) if 0 < size <= 2000 else b""
        if not self.allowed():
            return None
        monitor, found = self.server.monitor, None
        try:
            asked = json.loads(body.decode("utf-8"))
            if self.path == "/api/yes" and set(asked) == {"code"} and isinstance(asked["code"], str):
                found = monitor.yes(asked["code"])
            elif self.path == "/api/ask" and set(asked) == {"repo", "action", "number"} and \
                    all(isinstance(asked[k], str) for k in ("repo", "action")) and \
                    (number_of(asked["number"]) if asked["action"] == "label" else asked["number"] is None):
                found = monitor.ask(asked["repo"], asked["action"], asked["number"])
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        except Exception as err:  # one bad answer mustn't leave the page waiting
            print("ERROR {}: {}".format(type(err).__name__, err), file=sys.stderr)
            return self.reply(500, {"error": "Something went wrong. The terminal running this has the error."})
        return self.reply(200, found) if found else self.reply(400, {"error": "That isn't something this page can do."})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not loop.on_windows()  # there it would let a second server take the same port unseen

    def __init__(self, monitor, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.monitor, self.key = monitor, secrets.token_urlsafe(24)

    def handle_error(self, request, client_address):
        """A browser that closed the tab part way isn't news. Anything else is."""
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)

    def address(self):
        """The key follows the #, which a browser keeps to itself."""
        return "http://127.0.0.1:{}/#{}".format(self.server_address[1], self.key)


def too_old():
    """Why this factory's core can't run the page, or None."""
    if getattr(loop, "running", None) and hasattr(adapters.repo.Tracker, "item"):
        return None
    return ("this factory's scripts are older than monitor needs: take the skeleton's 2027.02 or later into your "
            "factory, then run it again")


def open_browser(address):
    """Open the page through a file only this account can read, and give back its folder. A command line is there for
    everyone on this machine to see, and the address has the key in it."""
    folder = Path(tempfile.mkdtemp(prefix="factory-monitor-"))
    page = folder / "open.html"
    page.write_text('<!doctype html><meta charset="utf-8"><title>Factory monitor</title><script>location.replace({});'
                    '</script>'.format(json.dumps(address)), encoding="utf-8")
    webbrowser.open(page.as_uri())
    return folder


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("do", nargs="?", choices=("record",), help="what the loop's hooks run; not for a person")
    parser.add_argument("--no-open", action="store_true", help="print the address and leave the browser alone")
    parser.add_argument("--port", type=int, default=0, help="this port rather than a free one")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if args.do == "record":
        return record_main(sys.stdin, ROOT / ".loop")
    why = too_old()
    if why:
        print("REFUSED " + why, file=sys.stderr)
        return 1
    try:
        server = Server(Monitor(), args.port)
    except (OSError, OverflowError):
        print("ERROR port {} can't be used. Leave --port out to take a free one.".format(args.port), file=sys.stderr)
        return 1
    print("The monitor is at {}\nKeep that address to yourself: it shows your issues and code, and can start "
          "the loop. Ctrl-C ends this; a loop it started keeps going.".format(server.address()), flush=True)
    folder = None
    try:
        if not args.no_open:
            folder = open_browser(server.address())
            tidy = threading.Timer(60, shutil.rmtree, (folder,), {"ignore_errors": True})  # long after it's been read
            tidy.daemon = True
            tidy.start()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
