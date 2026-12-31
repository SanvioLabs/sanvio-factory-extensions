"""Jira Cloud as the loop's tracker (the skeleton's SPEC-008): the client every call to the REST API goes through, the
reader that turns a ticket's rich text into the Markdown the loop's agents read, and the tracker itself. The code
stays on GitHub, or on whatever loop.json's "code_host" names.

Standard library only, as the rest of scripts/ is. Jira Cloud only; Jira Data Center is out of scope. Sign-in is an
Atlassian API token, read once from what's piped in or typed, and held in memory. Never from the environment: another
program running as the same user can read a process's environment, even once the process has dropped it. The tracker
reads tickets, changes the loop's two labels and comments. It never moves a ticket to another status.
From Sanvio Factory Extensions by Sanvio Labs, MIT: https://github.com/SanvioLabs/sanvio-factory-extensions
"""

import base64
import collections
import getpass
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

from adapters import AdapterError, repo as adapters_repo

NAME = "jira"
# Where every call goes, with the site's cloud ID after it: the address Atlassian gives for a scoped API token, a
# service account's among them. No setting changes the host, so a clone can't send the token anywhere else; a test
# patches it to reach the fake.
BASE = "https://api.atlassian.com/ex/jira"
EMAIL, TOKEN = "JIRA_EMAIL", "JIRA_API_TOKEN"  # nosec B105 (the variables' names, not a token)
CLOUD_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
PROJECT = re.compile(r"[A-Z][A-Z0-9_]{1,99}")
CALL_TIMEOUT = 60  # seconds a call may take
MAX_WAIT = 300  # the longest Retry-After waited out. A longer one fails the call, and the loop's next poll tries again

Call = collections.namedtuple("Call", "method path")
# Every call the tracker can make. One not named here is refused before anything is sent, and the tests' fake serves
# these alone. There is no transition here, so the loop can't move a ticket through its workflow.
CALLS = {
    "myself": Call("GET", "myself"),
    "permissions": Call("GET", "mypermissions"),
    "search": Call("POST", "search/jql"),
    "issues": Call("POST", "issue/bulkfetch"),
    "issue": Call("GET", "issue/{key}"),
    "labels": Call("PUT", "issue/{key}"),
    "comment": Call("POST", "issue/{key}/comment"),
    "fields": Call("GET", "field"),
}


class JiraError(Exception):
    """A call that failed: its HTTP status, or why it never got one. Never the answer's body or a header, which can
    carry a ticket's text or what the request sent."""

    def __init__(self, why, status=None):
        self.status = status
        super().__init__(why)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would follow a redirect with the Authorization header still on it. A redirect is a failed call."""

    def redirect_request(self, *args, **kwargs):
        return None


_kept = {}  # the sign-in, in memory alone
IN_ENVIRONMENT = "in environment"  # set in _kept when a token was found there, which is refused
TOKEN_ROOM = 8192  # the most read for a token: Atlassian's are a few hundred characters
TOKEN_WAIT = 120  # seconds to wait for one to be piped in: long enough for a person to unlock a keychain


def clear_environment():
    """Take the sign-in's names out of this process's environment, so nothing it starts is given them. The email is
    kept. A token there is dropped, and only that there was one is remembered, for sign_in_problem() to refuse."""
    email, token = os.environ.pop(EMAIL, None), os.environ.pop(TOKEN, None)
    if email and email.strip():
        _kept[EMAIL] = email.strip()
    if token is not None:
        _kept[IN_ENVIRONMENT] = True


def private_stdin():
    """What's piped to this process, as a file descriptor of its own, with stdin left empty, so nothing started
    afterwards can read a token off it. Nothing is read here. None at a terminal, or with no stdin."""
    try:
        if os.isatty(0):
            return None
        pipe = os.dup(0)  # no child inherits it
        empty = os.open(os.devnull, os.O_RDONLY)
    except OSError:
        return None
    os.dup2(empty, 0)
    os.close(empty)
    return pipe


def first_line(pipe):
    """The first line that comes down pipe within TOKEN_WAIT seconds, or all of it when it closes without one. Blank
    when neither happens in time: part of a line is no token. Read on a thread, since Windows can't wait on a pipe
    with a limit any other way; the thread closes the pipe, so it's never closed under a read."""
    said = []

    def read():
        text = b""
        try:
            while len(text) < TOKEN_ROOM and b"\n" not in text:
                more = os.read(pipe, TOKEN_ROOM - len(text))
                if not more:
                    break
                text += more
            said.append(text)
        except OSError:
            pass
        finally:
            os.close(pipe)
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(TOKEN_WAIT)
    return said[0].split(b"\n")[0].decode("utf-8-sig") if said else ""  # PowerShell can put a mark at the front


def read_token(pipe):
    """Keep the API token: the first line from pipe, a file descriptor, which is closed, or asked for with nothing
    shown when pipe is None and there's a terminal. One that's refused already, or has no email to go with it, is
    never read. Windows calls its empty device a terminal, so nothing is asked for there."""
    if _kept.get(IN_ENVIRONMENT) or not _kept.get(EMAIL):
        if pipe is not None:
            os.close(pipe)
        return
    said = ""
    try:
        if pipe is not None:
            said = first_line(pipe)
        elif os.name != "nt" and os.isatty(0):
            said = getpass.getpass("Jira API token (nothing shows): ")
    except (EOFError, OSError, UnicodeDecodeError):
        said = ""
    if said.strip():
        _kept[TOKEN] = said.strip()


def credentials():
    """(email, token), None for one there isn't."""
    return _kept.get(EMAIL), _kept.get(TOKEN)


def sign_in_problem():
    """Why there's no sign-in, or None. Never says any of the token."""
    if _kept.get(IN_ENVIRONMENT):
        return TOKEN + " is set in the environment, where other programs running as you can read it, so it isn't " \
            "used. Unset it and pipe the token in: docs/jira.md has the command"
    if not _kept.get(EMAIL):
        return EMAIL + " isn't set where this starts, so it can't sign in to Jira: docs/jira.md has the command"
    if not _kept.get(TOKEN):
        return "no Jira API token was piped in, so it can't sign in to Jira. If the command that prints it failed, " \
            "that looks the same: docs/jira.md has the command"
    return None


ASKED = "asked"  # set in _kept once the token has been asked for, whatever came
_one_at_a_time = threading.Lock()


def sign_in():
    """Take the sign-in the first time a tracker is built. ./factory check builds several, so a token that didn't
    come isn't waited for or asked for again. With no JIRA_EMAIL, stdin isn't touched: a hook's event comes there."""
    with _one_at_a_time:
        clear_environment()
        if _kept.get(EMAIL) and not _kept.get(IN_ENVIRONMENT) and not _kept.get(ASKED):
            _kept[ASKED] = True
            read_token(private_stdin())


class Client:
    """Calls one Jira Cloud site's REST API. The token is held in memory and sent only in the Authorization header:
    never logged, written, or put in a URL, a command line or an error. sleep is time's, swapped in tests."""

    def __init__(self, cloud_id, email, token, sleep=time.sleep):
        self.cloud_id, self.sleep = cloud_id, sleep
        self._basic = base64.b64encode("{}:{}".format(email, token).encode("utf-8")).decode("ascii")
        self._opener = urllib.request.build_opener(_NoRedirect())

    def call(self, name, query=None, body=None, key=None):
        """The parsed JSON a call on CALLS answers with, or None for an empty answer."""
        call = CALLS.get(name)
        if call is None:
            raise JiraError("not a call the tracker makes")
        url = "{}/{}/rest/api/3/{}".format(BASE, self.cloud_id, call.path.replace("{key}", quote(key or "", safe="")))
        if query:
            url += "?" + urlencode(query)
        data = None if body is None else json.dumps(body).encode("utf-8")
        status, headers, raw = self._send(call.method, url, data)
        if status == 429:
            wait = headers.get("Retry-After") or ""
            if wait.isdigit() and int(wait) <= MAX_WAIT:
                self.sleep(int(wait))
                status, headers, raw = self._send(call.method, url, data)
        if status == 401:
            raise JiraError("HTTP 401: the API token was refused, has expired, or lacks a scope", 401)
        if not 200 <= status < 300:
            raise JiraError("HTTP {}".format(status), status)
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            raise JiraError("Jira's answer wasn't JSON")

    def _send(self, method, url, data):
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("Authorization", "Basic " + self._basic)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            # BASE is a fixed https address, never a setting, so no scheme a caller chose is opened.
            with self._opener.open(request, timeout=CALL_TIMEOUT) as answer:  # nosec B310
                return answer.status, answer.headers, answer.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.headers, b""
        except (urllib.error.URLError, OSError):
            raise JiraError("couldn't reach Jira")


# Atlassian Document Format, what Jira keeps rich text in, to Markdown and back.

WHITE = re.compile(r"#?f{3}(?:f{3})?|white", re.I)
MEDIA = ("media", "mediaInline", "mediaSingle", "mediaGroup")
INLINE = {"text", "hardBreak", "mention", "emoji", "placeholder", "status", "date", "inlineCard", "mediaInline",
          "inlineExtension"}


class Reader:
    """A document to Markdown. Nothing is dropped without a word: what Markdown can't show, such as an attachment, a
    macro or a kind of content this reader doesn't know, leaves a line in brackets saying so, with any text it holds.
    hides is True when the document has white text with no colour behind it, which a person wouldn't see."""

    def __init__(self):
        self.hides = False

    def markdown(self, doc):
        if isinstance(doc, str):  # a plain text field
            return doc.strip()
        return self.blocks(self.content(doc), False).strip("\n") if isinstance(doc, dict) else ""

    @staticmethod
    def content(node):
        return [n for n in node.get("content") or [] if isinstance(n, dict)]

    def blocks(self, nodes, backed):
        return "\n\n".join(text for text in (self.block(node, backed) for node in nodes) if text.strip())

    def block(self, node, backed):
        kind, attrs, inside = node.get("type"), node.get("attrs") or {}, self.content(node)
        if kind in ("paragraph", "caption"):
            return self.inline(inside, backed)
        if kind == "heading":
            return "#" * min(max(int(attrs.get("level") or 1), 1), 6) + " " + self.inline(inside, backed)
        if kind in ("bulletList", "orderedList", "taskList", "decisionList"):
            return self.items(kind, int(attrs.get("order") or 1), inside, backed)
        if kind == "codeBlock":
            code = "".join(str(n.get("text") or "") for n in inside)
            fence = "`" * max([3] + [len(run) + 1 for run in re.findall(r"`+", code)])
            return "{}{}\n{}\n{}".format(fence, attrs.get("language") or "", code, fence)
        if kind in ("blockquote", "panel"):
            return "\n".join(("> " + line).rstrip() for line in self.blocks(inside, backed).split("\n"))
        if kind == "rule":
            return "---"
        if kind in ("expand", "nestedExpand"):
            title = str(attrs.get("title") or "").strip()
            return "\n\n".join(part for part in ("**{}**".format(title) if title else "",
                                                 self.blocks(inside, backed)) if part)
        if kind == "table":
            return self.table(inside)
        if kind in ("layoutSection", "layoutColumn"):
            return self.blocks(inside, backed)
        if kind in ("blockCard", "embedCard"):
            return self.card(attrs)
        if kind in ("mediaSingle", "mediaGroup") and inside:
            return self.blocks(inside, backed)
        if kind in INLINE:  # out of place, but its text is still the ticket's
            return self.span(node, backed)
        held = self.blocks(inside, backed)
        return self.unshown(kind, attrs) + ("\n\n" + held if held else "")

    @staticmethod
    def unshown(kind, attrs=None):
        alt = str((attrs or {}).get("alt") or "").strip()
        return "[{}{} not shown here: open the ticket in Jira to see it]".format(
            "attachment" if kind in MEDIA else "Jira content ({})".format(kind), ' "{}"'.format(alt) if alt else "")

    @staticmethod
    def card(attrs):
        return "<{}>".format(attrs["url"]) if attrs.get("url") else Reader.unshown("link")

    def items(self, kind, first, nodes, backed):
        out = []
        for at, node in enumerate(nodes):
            if node.get("type") in ("taskList", "decisionList"):  # a nested one is a child of the list, not of an item
                out.append("  " + self.block(node, backed).replace("\n", "\n  "))
                continue
            done = (node.get("attrs") or {}).get("state") == "DONE"
            mark = "{}. ".format(first + at) if kind == "orderedList" else \
                "- [{}] ".format("x" if done else " ") if kind == "taskList" else "- "
            inside = self.content(node)
            if node.get("type") in ("taskItem", "decisionItem"):
                text = self.inline(inside, backed)
            else:
                text = self.blocks(inside, backed)
                if all(n.get("type") in ("paragraph", "bulletList", "orderedList") for n in inside):
                    text = re.sub(r"\n{2,}", "\n", text)
            out.append(mark + text.replace("\n", "\n" + " " * (len(mark) if kind == "orderedList" else 2)))
        return "\n".join(out)

    def table(self, rows):
        out = []
        for row in rows:
            cells = []
            for cell in self.content(row):
                text = self.blocks(self.content(cell), bool((cell.get("attrs") or {}).get("background")))
                cells.append(re.sub(r"\n+", "<br>", text).replace("|", "\\|"))
            out.append("| " + " | ".join(cells) + " |")
            if len(out) == 1:
                out.append("|" + " --- |" * len(cells))
        return "\n".join(out)

    def inline(self, nodes, backed):
        return "".join(self.span(node, backed) for node in nodes)

    def span(self, node, backed):
        kind, attrs = node.get("type"), node.get("attrs") or {}
        if kind == "text":
            return self.text(node, backed)
        if kind == "hardBreak":
            return "\n"
        if kind in ("mention", "emoji", "placeholder"):
            return str(attrs.get("text") or attrs.get("shortName") or "")
        if kind == "status":
            return "[{}]".format(attrs.get("text") or "")
        if kind == "date":
            try:
                return (datetime(1970, 1, 1, tzinfo=timezone.utc)
                        + timedelta(milliseconds=int(attrs.get("timestamp")))).strftime("%Y-%m-%d")
            except (TypeError, ValueError, OverflowError):
                return "[date]"
        if kind == "inlineCard":
            return self.card(attrs)
        return self.unshown(kind, attrs) + self.inline(self.content(node), backed)

    def text(self, node, backed):
        text = str(node.get("text") or "")
        marks = {m.get("type"): m.get("attrs") or {} for m in node.get("marks") or [] if isinstance(m, dict)}
        body = text.strip()
        if not body:
            return text
        if not backed and "backgroundColor" not in marks and \
                WHITE.fullmatch(str((marks.get("textColor") or {}).get("color") or "")):
            self.hides = True
        lead, tail = text[:len(text) - len(text.lstrip())], text[len(text.rstrip()):]
        if "code" in marks:
            body = "`` {} ``".format(body) if "`" in body else "`{}`".format(body)
        for mark, sign in (("strong", "**"), ("em", "*"), ("strike", "~~")):
            if mark in marks:
                body = sign + body + sign
        href = (marks.get("link") or {}).get("href")
        if href and href != body:
            body = "[{}]({})".format(body, href)
        return lead + body + tail


MARKDOWN_SPAN = re.compile(r"`([^`\n]+)`|\*\*([^*\n]+)\*\*|\[([^\]\n]+)\]\((https?://[^\s)]+)\)|(https?://[^\s<>)]+)")
MOST_COMMENT = 30000  # characters of a comment sent; Jira refuses one that's too long, and the loop's are short


def _spans(line):
    """One line of the loop's Markdown as text nodes: code, bold and links keep their shape, all else is as written."""
    out, at = [], 0

    def add(text, mark=None):
        if text:  # Jira refuses an empty text node
            out.append(dict({"type": "text", "text": text}, **({"marks": [mark]} if mark else {})))
    for found in MARKDOWN_SPAN.finditer(line):
        add(line[at:found.start()])
        code, bold, words, href, url = found.groups()
        at = found.end()
        if code:
            add(code, {"type": "code"})
        elif bold:
            add(bold, {"type": "strong"})
        elif words:
            add(words, {"type": "link", "attrs": {"href": href}})
        else:
            kept = url.rstrip(".,;:!?'\"")
            at -= len(url) - len(kept)
            add(kept, {"type": "link", "attrs": {"href": kept}})
    add(line[at:])
    return out


def document(text):
    """A comment the loop wrote in Markdown, as the document Jira takes: paragraphs, bullet lists and code blocks."""
    text = text if len(text) <= MOST_COMMENT else text[:MOST_COMMENT] + "\n\n(Cut here to fit a Jira comment.)"
    out, lines, code = [], [], None

    def flush():
        spans = []
        for line in lines:
            spans += ([{"type": "hardBreak"}] if spans else []) + _spans(line)
        if spans:
            out.append({"type": "paragraph", "content": spans})
        lines.clear()

    def block(rows):
        body = "\n".join(rows)
        out.append(dict({"type": "codeBlock"}, **({"content": [{"type": "text", "text": body}]} if body else {})))
    for line in text.splitlines():
        if line.startswith("```"):
            if code is None:
                flush()
                code = []
            else:
                block(code)
                code = None
        elif code is not None:
            code.append(line)
        elif line.startswith("- ") and line[2:].strip():
            flush()
            if not (out and out[-1]["type"] == "bulletList"):
                out.append({"type": "bulletList", "content": []})
            out[-1]["content"].append({"type": "listItem", "content": [
                {"type": "paragraph", "content": _spans(line[2:].strip())}]})
        elif line.strip():
            lines.append(line.strip())
        else:
            flush()
    if code is not None:
        block(code)
    flush()
    return {"type": "doc", "version": 1, "content": out or [{"type": "paragraph", "content": []}]}


DONE = "done"  # the key of the status category every finished status is in, whatever the site calls the status
READ = ["summary", "description", "labels", "status", "assignee", "issuetype"]
BATCH = 100  # the most tickets one bulk read takes for fields like these
MOST = 1000  # the most tickets one list reads, as GitHub's tracker does
RECONCILE = 50  # the most tickets a search can be told were just changed
TITLE_MOST = 200  # GitHub refuses a pull request title over 256 characters, and the loop adds to this one
NEEDS = (("BROWSE_PROJECTS", "see tickets"), ("EDIT_ISSUES", "change a ticket's labels"), ("ADD_COMMENTS", "comment"))
HIDDEN = ("The loop won't take this ticket: its description holds white text, which an agent would read and a person "
          "wouldn't see. Take it out or give it a colour, then replace {blocked} with {ready}.")


LOOP = Path(__file__).resolve().parent.parent.parent / "loop.py"


def closes_anothers_issue():
    """Whether this factory's loop is from before 2027.01, which writes "Closes #3" in every pull request, whatever the
    tracker. Merging SHOP-3's would close the code host's own issue 3. The text is that version's, word for word."""
    try:
        return 'return ("Closes #{n}.' in LOOP.read_text(encoding="utf-8")
    except OSError:
        return False


class Tracker(adapters_repo.Tracker):
    """One Jira project: labels are the markers, child tickets an epic's children, in backlog order. SHOP-123 is number
    123 to the loop, so its branch is loop/issue-123, and a ticket from another project is never taken for one."""

    NAME = NAME
    SIGN_IN = "pipe the API token to this command, with JIRA_EMAIL set for it (docs/jira.md, Signing in)"

    def __init__(self, run, cfg):
        super().__init__(run, cfg)
        if closes_anothers_issue():
            raise AdapterError("work with this version of the factory", NAME, "its pull requests would close your code "
                               "host's own issues of the same number. Update the factory to 2027.01 or later")
        said = cfg.get("jira")
        said = said if isinstance(said, dict) else {}
        cloud_id, self.project = said.get("cloud_id"), said.get("project")
        if not (isinstance(cloud_id, str) and CLOUD_ID.fullmatch(cloud_id)
                and isinstance(self.project, str) and PROJECT.fullmatch(self.project)):
            raise AdapterError("find the project", NAME, '"jira" in loop.json needs the site\'s "cloud_id" and the '
                                                        '"project" key in capitals, such as SHOP: docs/jira.md')
        for key in ("ready_label", "blocked_label"):
            if key not in cfg:  # check_setup.py gives loop.json as written, where the loop fills in its own default
                continue
            if not isinstance(cfg[key], str) or not cfg[key] or re.search(r"\s", cfg[key]):
                raise AdapterError("use its labels", NAME, "{} in loop.json is empty or has a space, and a Jira label "
                                                          "can't".format(key))
        sign_in()
        why = sign_in_problem()
        if why:
            raise AdapterError("sign in", NAME, why)
        self.api = Client(cloud_id, *credentials())
        self.changed = []  # ids of the tickets this run changed, newest last, which a search may not know about yet
        self.levels = {}  # number -> its type's level: above 0 is an epic
        self.known_fields = None

    def ask(self, action, name, **kwargs):
        """Jira's answer to one call, or AdapterError naming action."""
        try:
            return self.api.call(name, **kwargs)
        except JiraError as err:
            raise AdapterError(action, NAME, str(err))

    def key(self, number):
        return "{}-{}".format(self.project, int(number))

    def number(self, raw):
        """A ticket's number, or None for one from another project."""
        found = re.fullmatch(re.escape(self.project) + r"-([1-9]\d*)", str(raw.get("key") or ""))
        return int(found.group(1)) if found else None

    def signed_in(self):
        """True, or why the loop couldn't do its work: a project it can't see looks the same as an empty queue."""
        try:
            self.api.call("myself")
            found = self.api.call("permissions", query={
                "projectKey": self.project, "permissions": ",".join(name for name, _ in NEEDS)}) or {}
        except JiraError as err:
            if err.status == 404:
                return "there's no {} project in Jira that this account can see".format(self.project)
            return "couldn't use Jira's sign-in: {}".format(err)
        held = found.get("permissions") or {}
        lacks = [does for name, does in NEEDS if (held.get(name) or {}).get("havePermission") is not True]
        return "this Jira account can't {} in {}".format(" or ".join(lacks), self.project) if lacks else True

    def me(self):
        return str((self.ask("read who is signed in", "myself") or {}).get("accountId") or "")

    def search(self, action, jql, whole=False):
        """The ids a search finds, in its order, up to MOST. With whole, more than that is an error. A search can lag
        behind a change, so it's told which tickets this run changed, and its caller reads each one again."""
        ids, page, asked = [], None, {"jql": jql, "fields": ["id"], "maxResults": BATCH}
        if self.changed:
            asked["reconcileIssues"] = [int(i) for i in self.changed]
        while True:
            found = self.ask(action, "search", body=dict(asked, **({"nextPageToken": page} if page else {}))) or {}
            ids += [str(raw["id"]) for raw in found.get("issues") or [] if isinstance(raw, dict) and raw.get("id")]
            page = found.get("nextPageToken")
            if len(ids) >= MOST:
                if whole and (page or len(ids) > MOST):
                    raise AdapterError(action, NAME, "there are more than {}".format(MOST))
                return ids[:MOST]
            if not page:
                return ids

    def read(self, action, ids):
        """{id: ticket} as Jira holds them now. A ticket that's gone since the search is left out."""
        found = {}
        for start in range(0, len(ids), BATCH):
            answer = self.ask(action, "issues", body={"issueIdsOrKeys": ids[start:start + BATCH], "fields": READ}) or {}
            if answer.get("issueErrors"):
                raise AdapterError(action, NAME, "Jira couldn't read {} of the tickets".format(
                    len(answer["issueErrors"])))
            for raw in answer.get("issues") or []:
                if isinstance(raw, dict):
                    found[str(raw.get("id"))] = raw
        return found

    @staticmethod
    def closed(raw):
        return (((raw.get("fields") or {}).get("status") or {}).get("statusCategory") or {}).get("key") == DONE

    @staticmethod
    def labels(raw):
        return [str(label) for label in (raw.get("fields") or {}).get("labels") or []]

    def as_item(self, raw):
        """The ticket in the loop's one shape, its title led by its whole key, so the pull request's is too. A label
        matching the ready or blocked one in another case is given the loop's own."""
        fields, number = raw.get("fields") or {}, self.number(raw)
        ours = {self.cfg[key].casefold(): self.cfg[key] for key in ("ready_label", "blocked_label")}
        summary = " ".join(str(fields.get("summary") or "").split())
        reader = Reader()
        body = reader.markdown(fields.get("description"))
        if len(summary) > TITLE_MOST:
            body = "**Summary:** {}\n\n{}".format(summary, body)
            summary = summary[:TITLE_MOST - 1].rstrip() + "\u2026"
        who = (fields.get("assignee") or {}).get("accountId")
        level = (fields.get("issuetype") or {}).get("hierarchyLevel")
        self.levels[number] = level if isinstance(level, int) else 0
        item = adapters_repo.item(number, "{}: {}".format(raw["key"], summary), body,
                                  [ours.get(label.casefold(), label) for label in self.labels(raw)],
                                  [str(who)] if who else [], "closed" if self.closed(raw) else "open")
        return self.refused(item) if reader.hides else item

    def refused(self, item):
        """item, carrying the blocked label because its description hides text: an agent would read what the ticket's
        reviewer never saw. The ticket is labelled and told why, once, unless it's someone else's to fix. A failure to
        label it changes nothing the loop does, and the next poll tries again."""
        blocked, ready = self.cfg["blocked_label"], self.cfg["ready_label"]
        if item["state"] != "open" or blocked in item["markers"]:
            return item
        waiting = ready in item["markers"]
        item = dict(item, markers=item["markers"] + [blocked])
        try:
            if waiting and (not item["assignees"] or self.me() in item["assignees"]):
                self.mark(item["number"], add=[blocked], remove=[ready])
                self.comment(item["number"], HIDDEN.format(blocked=blocked, ready=ready))
        except AdapterError:
            pass
        return item

    def labelled(self, action, label):
        ids = self.search(action, 'project = "{}" AND labels = "{}" AND statusCategory != Done ORDER BY key ASC'.format(
            self.project, label.replace("\\", "\\\\").replace('"', '\\"')))
        found = self.read(action, ids)
        items = [self.as_item(found[i]) for i in ids if i in found and self.number(found[i]) is not None]
        return [item for item in items if item["state"] == "open" and label in item["markers"]]

    def ready(self):
        return self.labelled("list the ready tickets", self.cfg["ready_label"])

    def blocked(self):
        return self.labelled("list the blocked tickets", self.cfg["blocked_label"])

    def children(self, number):
        """An epic's child tickets, or a ticket's subtasks. An epic with none is an error, not a ticket to build: its
        children may only be too new for the search to know."""
        action = "read {}'s child tickets".format(self.key(number))
        jql = 'parent = "{}" ORDER BY '.format(self.key(number))
        try:
            ids = self.search(action, jql + "Rank ASC", whole=True)
        except AdapterError as err:
            if err.why != "HTTP 400":  # a site with no Rank field, which comes with Jira's boards
                raise
            ids = self.search(action, jql + "key ASC", whole=True)
        if not ids:
            if self.levels.get(int(number), 0) > 0:
                raise AdapterError(action, NAME, "it's an epic with no child tickets to work")
            return []
        found = self.read(action, ids)
        gone = [i for i in ids if i not in found]
        if gone:
            raise AdapterError(action, NAME, "{} of {} didn't come back".format(len(gone), len(ids)))
        away = [str(raw.get("key")) for raw in found.values() if self.number(raw) is None]
        if away:
            raise AdapterError(action, NAME, "{} {} in another project, and the loop works {} alone".format(
                ", ".join(away[:5]), "is" if len(away) == 1 else "are", self.project))
        return [self.as_item(found[i]) for i in ids]

    def one(self, action, number, fields):
        """One ticket as it is now. Jira answers an old key with the ticket it was moved to, which isn't this one."""
        raw = self.ask(action, "issue", key=self.key(number), query={"fields": ",".join(fields)}) or {}
        if self.number(raw) != int(number):
            raise AdapterError(action, NAME, "it has been moved to another key")
        return raw

    def state(self, number):
        raw = self.one("read {}'s state".format(self.key(number)), number, ["status"])
        return "closed" if self.closed(raw) else "open"

    def mark(self, number, add=(), remove=()):
        """The labels changed in one call, each by its own add or remove, so one a person puts on meanwhile stays. A
        label comes off however it's written. Nothing is sent when they're already as asked."""
        action = "change the labels on {}".format(self.key(number))
        raw = self.one(action, number, ["labels"])
        have, drop = self.labels(raw), {label.casefold() for label in remove}
        change = [{"remove": label} for label in have if label.casefold() in drop]
        change += [{"add": label} for label in add if label not in have]
        if not change:
            return
        self.ask(action, "labels", key=self.key(number), body={"update": {"labels": change}})
        changed = str(raw.get("id") or "")
        if changed.isdigit():
            self.changed = [i for i in self.changed if i != changed][1 - RECONCILE:] + [changed]

    def comment(self, number, text):
        self.ask("comment on {}".format(self.key(number)), "comment", key=self.key(number),
                 body={"body": document(text)})

    def field_ids(self, action):
        """{the name loop.json gives: the field's id}. A name no field has, or two do, is an error: a ticket worked
        without the acceptance criteria someone meant to include is worse than one that waits."""
        names, out = self.cfg.get("fields") or [], {}
        if names and self.known_fields is None:
            self.known_fields = [f for f in self.ask(action, "fields") or [] if isinstance(f, dict) and f.get("id")]
        for name in names:
            ids = [f["id"] for f in self.known_fields if f["id"] == name] or \
                [f["id"] for f in self.known_fields if str(f.get("name") or "").casefold() == name.casefold()]
            if len(ids) != 1:
                raise AdapterError(action, NAME, "{} fields in Jira are called {}: use one's id, such as {}".format(
                    len(ids), name, ids[0]) if ids else "no field in Jira is called {}".format(name))
            out[name] = ids[0]
        return out

    def fields(self, number):
        """The fields loop.json's "fields" names, by name or id, as Markdown. One holding white text is refused."""
        action = "read {}'s fields".format(self.key(number))
        ids = self.field_ids(action)
        if not ids:
            return {}
        have = self.one(action, number, sorted(set(ids.values()))).get("fields") or {}
        out = {}
        for name, field in ids.items():
            if have.get(field) is None:
                continue
            reader = Reader()
            out[name] = plain(have[field], reader)
            if reader.hides:
                raise AdapterError(action, NAME, "{} holds white text a person wouldn't see".format(name))
        return out


def plain(value, reader):
    """A field's value as text: rich text, a choice, a person, a number, or a list of them."""
    if isinstance(value, list):
        return ", ".join(text for text in (plain(one, reader) for one in value) if text)
    if isinstance(value, dict):
        if value.get("type") == "doc":
            return reader.markdown(value)
        text = next((str(value[k]) for k in ("displayName", "value", "name", "key") if value.get(k)), "")
        child = value.get("child")
        return "{}: {}".format(text, plain(child, reader)) if isinstance(child, dict) else text
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return "" if value is None else str(value).strip()
