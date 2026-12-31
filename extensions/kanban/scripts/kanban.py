#!/usr/bin/env python3
"""Keep one kanban:<column> label on each ticket, so a board in your tracker shows where the loop has it.

    ./factory kanban sync                    # put the right label on every open ticket, and on the loop's merged ones
    ./factory kanban move <issue> <column>   # put one ticket in a column now
    scripts/kanban.py hook                   # what its hooks run, with the loop's event on stdin

The columns are Backlog, Ready, Building, Blocked, Review and Done. Each comes from the loop's own state in
.loop/status.json, the ticket's labels and its pull request:

    Done      its pull request was merged
    Blocked   it has the blocked label
    Review    its pull request is open
    Building  a loop that's running is working on it: planning, building or testing
    Ready     it has the ready label
    Backlog   anything else

A pull request link in .loop/status.json is used only when it's a pull request on this repo's own host and repo, since
an agent's code can write to that file. A ticket is unblocked the loop's own way: its blocked label is replaced with
the ready one.

It adds the one right kanban: label, takes off any other kanban: label, and makes a missing kanban: label first. It
never adds or takes off a label without the kanban: prefix, the ready and blocked labels included. When gh fails it
says why and exits 0, so the loop carries on, and the next sync puts the label right. A ticket gh fails on doesn't stop
a sync: the rest are still put right.

Standard library only, Python 3.9+.
From the kanban extension, https://github.com/SanvioLabs/sanvio-factory-extensions, MIT. docs/kanban.md has more.
"""
import json
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
PREFIX = "kanban:"
COLUMNS = ("backlog", "ready", "building", "blocked", "review", "done")
COLOURS = {"backlog": "ededed", "ready": "0e8a16", "building": "1d76db", "blocked": "b60205", "review": "fbca04",
           "done": "5319e7"}
WHAT = {"backlog": "Not on the loop yet", "ready": "Waits for the loop", "building": "The loop is working on it",
        "blocked": "The loop stopped on it", "review": "Its pull request waits for review",
        "done": "Its pull request was merged"}
GH_SECONDS = 60
LISTED = 500  # open tickets one sync looks at, the newest first
ASK_AT_MOST = 120  # seconds a sync keeps asking about the rest once gh has failed on one


class GhFailed(Exception):
    pass


def run_gh(args):
    """gh's output for args, or GhFailed with why."""
    try:
        done = subprocess.run(["gh"] + list(args), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=GH_SECONDS)
    except FileNotFoundError:
        raise GhFailed("gh isn't installed")
    except subprocess.TimeoutExpired:
        raise GhFailed("gh took more than {} seconds".format(GH_SECONDS))
    if done.returncode:
        raise GhFailed((done.stderr or done.stdout or "gh exited {}".format(done.returncode)).strip())
    return done.stdout


def the_loop(root):
    sys.path.insert(0, str(root / "scripts"))
    import loop
    return loop


def loop_labels(root):
    """(ready label, blocked label), as the loop reads them from loop.json."""
    cfg = the_loop(root).load_config(root)
    return cfg["ready_label"], cfg["blocked_label"]


def loop_running(root):
    """Whether a loop is running, or None when it can't tell. A loop that was stopped or killed leaves its last ticket
    as working in status.json, so that word alone doesn't make it Building. A core from before 2027.01 has no
    loop.running, so there it's the PID in the lock."""
    try:
        loop = the_loop(root)
        if getattr(loop, "running", None):
            return loop.running(root / ".loop")
        return bool(loop.pid_alive(int((root / ".loop" / "lock").read_text())))
    except FileNotFoundError:
        return False
    except Exception:  # noqa: BLE001 - when it can't tell, the loop's own word stands
        return None


def loop_rows(root):
    """{issue number: its row in .loop/status.json}. A file that's missing or can't be read gives none."""
    try:
        status = json.loads((root / ".loop" / "status.json").read_text(encoding="utf-8"))
        rows = status.get("issues") if isinstance(status, dict) else None
    except (OSError, ValueError):
        return {}
    found = {}
    for row in rows if isinstance(rows, list) else []:
        number = row.get("number") if isinstance(row, dict) else None
        if type(number) is int and number > 0 and number not in found:  # the loop keeps the newest first
            found[number] = row
    return found


def names(labels):
    return [label["name"] if isinstance(label, dict) else str(label) for label in labels or []]


def column(labels, row, pr, ready, blocked, running=None):
    """The one column for a ticket. pr is its pull request's state: OPEN, MERGED, CLOSED or None. running is whether a
    loop is running: False means a working row was left by a loop that stopped."""
    state = (row or {}).get("state")
    if pr == "MERGED" or state == "merged":
        return "done"
    if blocked in labels:
        return "blocked"
    if pr == "OPEN":
        return "review"
    if state == "working" and running is not False:
        return "building"
    if ready in labels:
        return "ready"
    return "backlog"


class Board:
    """The kanban: labels on one repo's tickets, changed only where they're wrong."""

    def __init__(self, root, repo=None, gh=None, labels=None):
        self.root, self.gh = root, gh or run_gh
        self.repo = ["--repo", repo] if repo else []
        self.ready, self.blocked = labels or loop_labels(root)
        self.made = None  # the kanban: labels the repo has, once asked
        self.home = None  # (host, /owner/repo) of the repo, once asked
        self.running = None  # [whether a loop is running], once asked
        self.failed = []  # (ticket, why) for each one gh failed on in a sync

    def ask(self, args):
        return json.loads(self.gh(list(args) + self.repo) or "null")

    def ours(self, link):
        """link when it's a pull request on this repo's own host and repo, else None. status.json is a file an agent's
        code can write to, so its word alone doesn't send gh, with its token, to another site, or hand gh a flag."""
        if not isinstance(link, str) or link.startswith("-") or any(c.isspace() or ord(c) < 32 for c in link):
            return None
        if self.home is None:
            # gh repo view takes the repo by itself, not with --repo
            url = (json.loads(self.gh(["repo", "view"] + self.repo[1:] + ["--json", "url"]) or "null") or {}).get("url")
            parts = urlsplit(url if isinstance(url, str) else "")
            self.home = (parts.netloc.lower(), parts.path.rstrip("/").lower()) if parts.scheme == "https" else ("", "")
        host, repo = self.home
        parts = urlsplit(link)
        head, _, number = parts.path.rstrip("/").rpartition("/pull/")
        if not host or parts.scheme != "https" or parts.netloc.lower() != host or parts.query or parts.fragment:
            return None
        return link if head.lower() == repo and number.isdigit() else None

    def pr_state(self, row):
        if (row or {}).get("state") not in ("pr", "merged"):
            return None
        link = self.ours(row.get("pr"))
        return self.ask(["pr", "view", link, "--json", "state"]).get("state") if link else None

    def loop_running(self):
        if self.running is None:
            self.running = [loop_running(self.root)]
        return self.running[0]

    def make(self, label):
        if self.made is None:
            self.made = set(names(self.ask(["label", "list", "--search", PREFIX, "--limit", "100", "--json", "name"])))
        if label not in self.made:
            name = label[len(PREFIX):]
            self.gh(["label", "create", label, "--color", COLOURS[name], "--description", WHAT[name]] + self.repo)
            self.made.add(label)

    def put(self, number, labels, where):
        """Leave the ticket with kanban:<where> as its only kanban: label. Whether anything changed."""
        want = PREFIX + where
        mine = [label for label in labels if label.startswith(PREFIX) and label not in (self.ready, self.blocked)]
        if mine == [want]:
            return False
        args = ["issue", "edit", str(number)]
        if want not in mine:
            self.make(want)
            args += ["--add-label", want]
        wrong = [label for label in mine if label != want]
        if wrong:
            args += ["--remove-label", ",".join(wrong)]
        self.gh(args + self.repo)
        print("kanban: #{} is in {}".format(number, where.capitalize()))
        return True

    def labels_of(self, number):
        return names(self.ask(["issue", "view", str(number), "--json", "labels"]).get("labels"))

    def place(self, number, labels=None, row=None):
        labels = self.labels_of(number) if labels is None else labels
        running = self.loop_running() if (row or {}).get("state") == "working" else None
        return self.put(number, labels, column(labels, row, self.pr_state(row), self.ready, self.blocked, running))

    def sync(self):
        """Put each ticket right. One that gh fails on is named, kept in self.failed, and the rest still go, until gh
        has failed and ASK_AT_MOST seconds have passed, so a gh that's down doesn't hold the loop up for long."""
        rows = loop_rows(self.root)
        listed = self.ask(["issue", "list", "--state", "open", "--limit", str(LISTED), "--json", "number,labels"])
        listed = listed if isinstance(listed, list) else []
        if len(listed) >= LISTED:
            print("kanban: the repo has {0} or more open tickets, and a sync looks at the newest {0}. Older ones keep "
                  "the kanban: label they have.".format(LISTED), file=sys.stderr)
        todo = [(issue["number"], names(issue.get("labels"))) for issue in listed]
        seen = {number for number, _ in todo}
        # A merge closes its ticket, so the loop's own tickets with a pull request are looked at too, once each.
        todo += [(number, None) for number, row in rows.items()
                 if number not in seen and row.get("state") in ("pr", "merged")]
        began = time.monotonic()
        for at, (number, labels) in enumerate(todo):
            if self.failed and time.monotonic() - began > ASK_AT_MOST:
                left = len(todo) - at
                print("kanban: gh kept failing, so {} ticket{} wait for the next sync.".format(
                    left, "" if left == 1 else "s"), file=sys.stderr)
                break
            try:
                self.place(number, labels, rows.get(number))
            except (GhFailed, ValueError, KeyError, TypeError, AttributeError) as err:
                self.failed.append((number, err))
                print("kanban: #{} left as it was ({}). The next sync puts it right.".format(number, err),
                      file=sys.stderr)

    def move(self, number, where):
        return self.put(number, self.labels_of(number), where)


def hook(event, root):
    """What the loop's event asks for: a sync before it looks for work, Building when it starts one, and the ticket's
    own column when it ends one."""
    at, number = event.get("at"), event.get("issue")
    board = Board(root, event.get("repo"))
    if at == "pre:discover":
        board.sync()
    elif at == "pre:build" and type(number) is int:
        board.move(number, "building")
    elif at == "post:issue" and type(number) is int:
        if event.get("outcome") == "pr" and event.get("pr"):  # its pull request just opened; the blocked label comes first
            labels = board.labels_of(number)
            board.put(number, labels, column(labels, None, "OPEN", board.ready, board.blocked))
        else:
            board.place(number, None, loop_rows(root).get(number))


def main(argv, stdin=sys.stdin, root=ROOT):
    usage = "usage: kanban sync | kanban move <issue> <column> | kanban hook\ncolumns: " + ", ".join(COLUMNS)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__ if argv else usage)
        return 0 if argv else 2
    try:
        if argv[0] == "sync" and len(argv) == 1:
            Board(root).sync()
        elif argv[0] == "move" and len(argv) == 3 and argv[1].lstrip("#").isdigit() and argv[2].lower() in COLUMNS:
            Board(root).move(int(argv[1].lstrip("#")), argv[2].lower())
        elif argv[0] == "hook" and len(argv) == 1:
            event = json.load(stdin)
            hook(event if isinstance(event, dict) else {}, root)
        else:
            print(usage, file=sys.stderr)
            return 2
    except (GhFailed, ValueError, KeyError, TypeError, AttributeError, OSError, ImportError) as err:
        print("kanban: labels left as they were ({}). The next sync puts them right.".format(err), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
