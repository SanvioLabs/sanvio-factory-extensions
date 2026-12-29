#!/usr/bin/env python3
"""A page that shows what the loop is doing: a column for each step, and a card for each issue.

    ./factory monitor              # serve it and open the browser
    ./factory monitor --no-open    # serve it and print the address

It reads .loop/status.json, and each project's own when the projects extension is on. While the page is open it also
asks the tracker what's ready and what's blocked, and the code host whether the pull requests it shows were merged,
once a minute at most. It changes nothing: it has no way to label, comment, merge, start or stop.

The page is served on 127.0.0.1 only, and each request needs the key made when this started. Everything it shows from
an issue, an agent or a file is shown as plain text. docs/monitor.md has more.

Standard library only, Python 3.9+.
From the monitor extension, https://github.com/SanvioLabs/sanvio-factory-extensions, MIT; the spec is SPEC-019 in
https://github.com/SanvioLabs/sanvio-factory-skeleton.
"""
import argparse
import hmac
import json
import re
import secrets
import stat
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime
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
SHOWN = 200000  # characters of one file a card shows
# What a card opens from .loop/issue-<N>/, and nothing else there: title, file, whether its end matters most.
FILES = (("Plan", "plan.md", False), ("Tests", "test-output.txt", True), ("Review", "review.md", False),
         ("Changes", "diff.patch", False), ("The issue, as the loop read it", "ticket.md", False))


# -- small things ----------------------------------------------------------

def number_of(value):
    return value if type(value) is int and value > 0 else None


def amount(value):
    return value if type(value) in (int, float) and 0 <= value < 1e9 else None


def moment(text, shift=0.0):
    """A time the loop wrote, in seconds since the epoch, or None."""
    try:
        return datetime.fromisoformat(text).timestamp() + shift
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
        if number and number not in found:
            found.add(number)
            yield number, row


def queue_of(status):
    waiting = status.get("queue")
    return {q["number"]: str(q.get("title") or "") for q in (waiting if isinstance(waiting, list) else [])
            if isinstance(q, dict) and number_of(q.get("number"))}


def pr_state(row, seen):
    """merged, closed or open, or None when nobody has said."""
    recorded = row.get("recorded")
    if isinstance(recorded, list) and len(recorded) == 2 and recorded[0] == row.get("pr"):
        return recorded[1]  # the loop saw it, and kept the checkout, so the row still says pr
    return seen.prs.get(row.get("pr")) if isinstance(row.get("pr"), str) else None


def place(number, row, running, queue, seen, shift=0.0):
    """(column, kind, what to say about it) for one issue. Every issue gets exactly one column, from here alone.

    The order matters. An issue being worked on is still in the queue, so that's asked first. An issue back in the
    queue is Waiting whatever its older row says. The tracker's answer counts only when it was asked for after the
    loop last wrote the row, or an issue that has just stopped would jump back for a minute."""
    state, step = row.get("state"), STEPS.get(row.get("step"), "planning")
    at = moment(row.get("updated"), shift)
    if state == "working" and running:
        return step, "now", ""
    if state == "working" and running is None:
        return step, "unsure", "This is the last thing its loop wrote."
    ready_known = seen.ready is not None and newer(seen.ready_at, at)
    blocked_known = seen.blocked is not None and newer(seen.blocked_at, at)
    if number in (seen.ready if ready_known else queue):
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
    # The queue is from when the loop last looked. The tracker's list replaces it once it's the newer of the two.
    fresh = seen.ready is not None and newer(seen.ready_at, moment(status.get("updated"), shift))
    waiting = {**({} if fresh else queue), **(seen.ready or {})}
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
    column, kind, why = place(number, row, running, queue_of(status), seen, shift)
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
    return {"number": number, "title": title or "(no title)", "column": column, "kind": kind, "tag": tag, "why": why,
            "facts": ", ".join(facts), "pr": web_link(row.get("pr")) if column in ("you", "done") else None}


# -- one loop --------------------------------------------------------------

class Repo:
    """One loop the page shows: the factory's own, or a project's."""

    def __init__(self, key, name, root, folder, cfg, command, problem=None):
        self.key, self.name, self.root, self.dir = key, name, Path(root), Path(folder)
        self.cfg, self.command, self.problem = cfg, command, problem
        self.lock = threading.Lock()  # around what a request and the asking thread both change
        self.status, self.shift, self.wrote = {}, 0.0, None
        self.read_at = None  # when status.json was last read whole
        self.unread = None
        self.seen, self.asking, self.asked = Seen(), False, None
        self.failed, self.good = {}, {}  # {tracker or code_host: why}, {the same: when it last answered}
        self.texts = {}  # {number: (when, what the tracker said)}
        self.tracker = self.code_host = self.me = None
        if cfg is not None:
            for kind in ("tracker", "code_host"):
                try:
                    setattr(self, kind, looks_only(adapters.load(kind, cfg.get(kind, "github"), asker(self.root), cfg)))
                except adapters.AdapterError as err:
                    self.problem = self.problem or str(err)

    def read(self):
        """Read status.json. One that can't be read leaves the last one, and says so."""
        path = self.dir / "status.json"
        try:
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
        ready = {i["number"]: str(i["title"]) for i in loop.ready(self.tracker.ready(), self.me, self.cfg)}
        with self.lock:
            self.seen.ready, self.seen.ready_at = ready, at
        at = time.time()
        blocked = {i["number"]: str(i["title"]) for i in self.tracker.blocked()}
        with self.lock:
            self.seen.blocked, self.seen.blocked_at = blocked, at
        # An issue the loop left part way, and that neither list has, was closed or taken off the loop by a person.
        for number, row in rows_of(self.status):
            if row.get("state") in ("pr", "merged", "closed", "skipped") or number in ready or number in blocked:
                continue
            if row.get("state") == "working" and loop.running(self.dir) is not False:
                continue
            at = time.time()
            state = self.tracker.state(number)
            with self.lock:
                self.seen.states[number] = (state, at)

    def ask_code_host(self):
        links = [row["pr"] for _, row in rows_of(self.status) if row.get("state") == "pr" and web_link(row.get("pr"))
                 and pr_state(row, self.seen) not in ("merged", "closed")]
        for link in links:
            state = self.code_host.pr_state(link)[0]
            with self.lock:
                self.seen.prs[link] = state

    def loop_says(self, running, cards, now):
        """One sentence on the loop, and the command that goes with it."""
        run, stop = "./factory " + self.command.format("run"), "./factory " + self.command.format("stop")
        if running is None:
            last = " It last wrote {} ago.".format(ago(now - self.wrote)) if self.wrote else ""
            return ("can't tell if it's running: it may be in a container or on another machine, or have died "
                    "there." + last), "Only if you're sure it isn't running: " + run
        if not running:
            return "not running" if self.wrote else "not run yet", "To start it: " + run
        if (self.dir / "STOP").exists():
            return "stopping at its next step", ""
        on = next((c["number"] for c in cards if c["kind"] == "now"), None)
        return "working on #{}".format(on) if on else "looking for work", "To stop it at its next step: " + stop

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
                "problems": self.problems(now)}, cards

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
            found.append({"title": title, "text": text})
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
        said = [found["body"].strip() or "(no text)"] + [
            "{} on {}:\n{}".format(c["author"] or "Someone", c["at"][:10], c["body"].strip()) for c in found["comments"]]
        answer = {"text": "\n\n---\n\n".join(said)[:SHOWN], "url": web_link(found.get("url"))}
        self.texts[number] = (time.monotonic(), answer)
        return answer


def read_plain(base, folder, name):
    """(text, when it was written) of folder/name, or (None, 0) unless it's an ordinary file really there: a link, or
    a folder that is one, could show any file on this machine."""
    path = folder / name
    try:
        if path.resolve(strict=True) != base.resolve() / folder.name / name or not stat.S_ISREG(path.lstat().st_mode):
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
                              "projects {} " + name, why))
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


# -- the page's server -----------------------------------------------------
# The same as the voice extension's: an extension can't rely on another being there. A fix here belongs there too.

class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "monitor", ""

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
        if url.path not in ("/api/state", "/api/files", "/api/issue"):
            return self.reply(404, {"error": "not found"})
        if not self.allowed():
            return None
        try:
            if url.path == "/api/state":
                return self.reply(200, self.server.monitor.state())
            asked = parse_qs(url.query)
            repo, number = self.server.monitor.repo(asked.get("repo", [""])[0]), asked.get("number", [""])[0]
            if repo is None or not re.match(r"^[1-9][0-9]{0,9}\Z", number):
                return self.reply(400, {"error": "Name a repo on the page and an issue's number."})
            found = repo.files(int(number)) if url.path == "/api/files" else repo.issue(int(number))
        except Exception as err:  # one bad answer mustn't leave the page waiting
            print("ERROR {}: {}".format(type(err).__name__, err), file=sys.stderr)
            return self.reply(500, {"error": "Something went wrong. The terminal running this has the error."})
        return self.reply(200, found)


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
    return ("this factory's scripts are older than monitor needs: take the skeleton's 2027.01 or later into your "
            "factory, then run it again")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--no-open", action="store_true", help="print the address and leave the browser alone")
    parser.add_argument("--port", type=int, default=0, help="this port rather than a free one")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    why = too_old()
    if why:
        print("REFUSED " + why, file=sys.stderr)
        return 1
    try:
        server = Server(Monitor(), args.port)
    except (OSError, OverflowError):
        print("ERROR port {} can't be used. Leave --port out to take a free one.".format(args.port), file=sys.stderr)
        return 1
    print("The monitor is at {}\nKeep that address to yourself: it shows your issues and code. Ctrl-C ends this; the "
          "loop isn't touched.".format(server.address()), flush=True)
    if not args.no_open:
        webbrowser.open(server.address())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
