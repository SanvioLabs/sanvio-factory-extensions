"""Azure DevOps as the loop's tracker and code host (the skeleton's SPEC-008): reading an Azure Repos origin, the
client every call to the REST API goes through, and the reader that turns a work item's text into the Markdown
the loop reads.

Standard library only, as the rest of scripts/ is. Azure DevOps Services only, dev.azure.com and the older
<organisation>.visualstudio.com; Azure DevOps Server is out of scope. Sign-in is the organisation's own Microsoft
Entra ID through az, so its single sign-on and conditional access apply, and no token is kept.
Ported from Sanvio Factory's scripts/azure_devops.py.
From Sanvio Factory Extensions by Sanvio Labs, MIT: https://github.com/SanvioLabs/sanvio-factory-extensions
"""

import base64
import collections
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlencode

from adapters import AdapterError, repo as adapters_repo

AzureRepo = collections.namedtuple("AzureRepo", "organisation project repository")

# An organisation's name as Azure DevOps allows it: letters, digits and hyphens, a letter or digit at each end.
ORGANISATION = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,48}[A-Za-z0-9])?")
# The characters Azure DevOps refuses in a project's or repository's name, control characters, and a percent
# sign, which only a name decoded twice would carry.
REFUSED_IN_NAME = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|;#$%{},+=\[\]]')

# Each form a clone URL takes, matched whole and case-blind on the host. A path segment is anything but a slash,
# a query or a fragment, so neither can hide in one; its name is checked once decoded.
_SEGMENT = r"[^/?#\s]+"
FORMS = (
    re.compile(r"https://(?:[^@/?#\s]*@)?dev\.azure\.com/(?P<org>{0})/(?:(?P<project>{0})/)?_git/(?P<repo>{0})/?"
               .format(_SEGMENT), re.I),
    re.compile(r"https://(?:[^@/?#\s]*@)?(?P<org>[A-Za-z0-9-]+)\.visualstudio\.com/(?:DefaultCollection/)?"
               r"(?:(?P<project>{0})/)?_git/(?P<repo>{0})/?".format(_SEGMENT), re.I),
    re.compile(r"(?:ssh://)?git@ssh\.dev\.azure\.com[:/]v3/(?P<org>{0})/(?P<project>{0})/(?P<repo>{0})/?"
               .format(_SEGMENT), re.I),
    re.compile(r"(?:ssh://)?[^@/?#\s]+@vs-ssh\.visualstudio\.com[:/]v3/(?P<org>{0})/(?P<project>{0})/(?P<repo>{0})/?"
               .format(_SEGMENT), re.I),
)


def _name(raw):
    """A project's or repository's name, decoded once, or None where Azure DevOps wouldn't have it."""
    name = unquote(raw)
    # A leading dot refuses "." and ".." too.
    if not name or len(name) > 64 or name.startswith(("_", ".")) or name.endswith(".") \
            or REFUSED_IN_NAME.search(name):
        return None
    return name


def repo_of(url):
    """The AzureRepo an Azure Repos clone URL names, or None for any other URL. Any user or password in the URL
    is dropped: only the three names are kept."""
    if not isinstance(url, str):
        return None
    for form in FORMS:
        found = form.fullmatch(url)
        if not found:
            continue
        organisation = found.group("org")
        if not ORGANISATION.fullmatch(organisation):
            return None
        repository = _name(found.group("repo"))
        project = _name(found.group("project")) if found.group("project") else repository
        if repository is None or project is None:
            return None
        return AzureRepo(organisation, project, repository)
    return None


# A tag Azure Boards' rich text editor writes, which the reader handles.
HTML_TAG = re.compile(r"<(?:!--|/?(?:p|div|br|span|ul|ol|li|h[1-6]|a|b|strong|i|em|u|code|pre|table|tr|td|th|img|"
                      r"blockquote|hr|font|script|style|template|noscript)\b)", re.I)
# Styles that keep an element's text off the page, while it stays in the field an agent reads.
HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![\d.]*[1-9])|"
                          r"opacity\s*:\s*0(?![\d.]*[1-9])", re.I)
HIDDEN_TAGS = {"script", "style", "template", "noscript"}
VOID_TAGS = {"br", "img", "hr", "input", "meta", "link", "col", "area", "base", "wbr", "source"}
SPACE = re.compile(r"[ \t\r\n\f\v\xa0]+")

# Whether text is the editor's HTML. The editor wraps what it writes in block elements, so only one of
# those, or markup that hides text, counts, and only outside code: a Markdown author's `<div>` in backticks, a
# fenced example, a <b> in running text or a <!-- note --> leave Markdown as it is, with its lines.
EDITOR_BLOCK = re.compile(r"<(?:/?(?:div|p|ul|ol|li|h[1-6]|table|tr|blockquote|pre)\b|br\b)", re.I)
HIDING_TAG = re.compile(r"<(?:script|style|template|noscript)\b", re.I)
A_TAG = re.compile(r"<[a-z][^<>]*>", re.I)
HIDDEN_ATTRIBUTE = re.compile(r"\shidden(?=[\s=/>])", re.I)
CODE = re.compile(r"```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]*`", re.S)


def is_html(text):
    """Whether a work item's text is HTML for the reader, rather than Markdown to pass through as it is."""
    outside = CODE.sub("", text)
    if EDITOR_BLOCK.search(outside) or HIDING_TAG.search(outside):
        return True
    return any(HIDDEN_STYLE.search(tag) or HIDDEN_ATTRIBUTE.search(tag) for tag in A_TAG.findall(outside))



def _commented(text):
    """text as one HTML comment, any -- in it broken so it can't close the comment early or open another."""
    text = SPACE.sub(" ", text).strip()
    while "--" in text:
        text = text.replace("--", "- -")
    return "<!-- {} -->".format(text)


class _Reader(HTMLParser):
    """HTML to the Markdown the loop parses: headings, paragraphs, lists, links, code, bold and italic keep their
    shape. Hidden text (an HTML comment, display:none and the other HIDDEN_STYLE, the hidden attribute, or
    HIDDEN_TAGS) is kept, but as one HTML comment, so hides_text() can tell a work item carries text a person
    never saw on the page."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.open, self.lists, self.hidden, self.href, self.pre = [], [], [], [], [], 0

    def text(self):
        return "".join(self.out)

    def newline(self, count):
        """End the output with at least count line breaks, unless nothing is out yet."""
        current = self.text()
        if not current.strip():
            return
        have = len(current) - len(current.rstrip("\n"))
        if have < count:
            self.out.append("\n" * (count - have))

    def write(self, text):
        if self.pre:
            self.out.append(text)
            return
        text = SPACE.sub(" ", text)
        if not self.out or self.text().endswith("\n"):
            text = text.lstrip()
        self.out.append(text)

    def hiding(self):
        return any(hides for _, hides in self.open)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        hides = tag in HIDDEN_TAGS or "hidden" in attrs or bool(HIDDEN_STYLE.search(attrs.get("style") or ""))
        if tag not in VOID_TAGS:
            self.open.append((tag, hides))
        if self.hiding():
            if tag not in VOID_TAGS:
                self.hidden.append(" ")
            return
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.newline(2)
            self.out.append("#" * int(tag[1]) + " ")
        elif tag in ("p", "blockquote", "table"):
            self.newline(2)
        elif tag in ("div", "tr"):
            self.newline(1)
        elif tag in ("ul", "ol"):
            self.newline(1)
            self.lists.append([tag, 0])
        elif tag == "li":
            self.newline(1)
            depth = max(len(self.lists), 1)
            if self.lists and self.lists[-1][0] == "ol":
                self.lists[-1][1] += 1
                marker = "{}. ".format(self.lists[-1][1])
            else:
                marker = "- "
            self.out.append("  " * (depth - 1) + marker)
        elif tag == "br":
            self.out.append("\n")
        elif tag == "hr":
            self.newline(2)
            self.out.append("---")
            self.newline(2)
        elif tag == "pre":
            self.newline(2)
            self.out.append("```\n")
            self.pre += 1
        elif tag == "code" and not self.pre:
            self.out.append("`")
        elif tag in ("b", "strong"):
            self.out.append("**")
        elif tag in ("i", "em"):
            self.out.append("*")
        elif tag == "a":
            self.href.append(attrs.get("href") or "")
            if self.href[-1]:
                self.out.append("[")
        elif tag == "img":
            self.out.append("![{}]({})".format(attrs.get("alt") or "", attrs.get("src") or ""))
        elif tag in ("td", "th"):
            self.out.append("| ")

    def handle_endtag(self, tag):
        if not any(name == tag for name, _ in self.open):
            return
        was_hiding = self.hiding()
        while self.open:
            name, _ = self.open.pop()
            if name == tag:
                break
        if was_hiding:
            if not self.hiding():
                self.flush()
            else:
                self.hidden.append(" ")
            return
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6", "p", "blockquote", "table"):
            self.newline(2)
        elif tag in ("div", "tr"):
            self.newline(1)
        elif tag in ("ul", "ol"):
            if self.lists:
                self.lists.pop()
            self.newline(1 if self.lists else 2)
        elif tag == "pre":
            self.pre = max(self.pre - 1, 0)
            if not self.text().endswith("\n"):
                self.out.append("\n")
            self.out.append("```")
            self.newline(2)
        elif tag == "code" and not self.pre:
            self.out.append("`")
        elif tag in ("b", "strong"):
            self.out.append("**")
        elif tag in ("i", "em"):
            self.out.append("*")
        elif tag == "a":
            href = self.href.pop() if self.href else ""
            if href:
                self.out.append("]({})".format(href))
        elif tag in ("td", "th"):
            self.out.append(" ")

    def handle_data(self, data):
        if self.hiding():
            self.hidden.append(data)
        else:
            self.write(data)

    def handle_comment(self, data):
        if self.hiding():
            self.hidden.append(" " + data + " ")
        else:
            self.hidden.append(data)
            self.flush()

    def flush(self):
        """Put the hidden text gathered so far out as one comment, as a paragraph of its own."""
        if self.hidden:
            self.newline(2)
            self.out.append(_commented("".join(self.hidden)))
            self.newline(2)
            self.hidden = []

    def close(self):
        super().close()
        self.open = []
        self.flush()


def hides_text(text):
    """Whether text holds anything its page wouldn't show, by the reader's own rule and whatever is_html() says:
    an HTML comment, or markup the reader keeps as one. is_html() only chooses how the text is formatted; this
    decides whether the loop takes the work item at all."""
    if not isinstance(text, str):
        return False
    reader = _Reader()  # it keeps an HTML comment as one, and writes hidden markup as one
    reader.feed(text)
    reader.close()
    return "<!--" in reader.text()


def markdown_of(text):
    """A work item's description or comment as the Markdown the loop reads. Markdown comes through as it
    is. HTML, as Azure Boards' editor writes it, is turned into Markdown, with any text the page wouldn't show
    kept as an HTML comment. None is empty."""
    if not isinstance(text, str):
        return ""
    if not is_html(text):
        return text
    reader = _Reader()
    reader.feed(text)
    reader.close()
    lines = [line.rstrip() for line in reader.text().split("\n")]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")
    return out + "\n" if out else ""


# Where every call goes. Nothing in loop.json or the environment changes it, so a clone can't send the token
# anywhere else; a test patches it to reach the fake.
BASE = "https://dev.azure.com"
# Azure DevOps' application ID in Microsoft Entra, which az takes as --resource (Microsoft Learn, "Use Microsoft
# Entra tokens with the Azure CLI": "Use the Azure DevOps application ID, not our resource URI"; read 2026-12-11).
RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
# Entra access tokens last an hour (Microsoft Learn, entra-oauth). Fetched again after this many seconds.
TOKEN_SECONDS = 50 * 60
AZ_TIMEOUT = 60  # seconds az may take to answer before the sign-in fails
CALL_TIMEOUT = 60  # seconds a call may take
COMMENT_PAGES = 25  # pages of 200 comments one work item may have
# The longest wait the client takes for the request limit, Retry-After or X-RateLimit-Delay. A longer one fails
# the call instead: the loop's next poll tries again, rather than a worker sleeping for an hour.
MAX_WAIT = 300
JSON = "application/json"
JSON_PATCH = "application/json-patch+json"

Call = collections.namedtuple("Call", "method path version content_type query")


def _call(method, path, version, content_type=JSON, query=None):
    return Call(method, path, version, content_type, query or {})


# Every call the client can make: method, path after the organisation, api-version, content type and any query
# it always carries. A call not named here is refused before anything is sent, and the fake backend serves these
# alone. None of them completes, approves or votes on a pull request: that would be a PATCH or PUT on one, or
# its reviewers. This list is the barrier, not the identity's permissions, since contributing to a pull request
# includes voting on it. Adding a comment is a preview api-version, pinned. The tracker and code host add only
# what they use: Sanvio Factory's list also has calls the skeleton's loop never makes.
CALLS = {
    "wiql": _call("POST", "{project}/_apis/wit/wiql", "7.1"),
    "work_items": _call("GET", "{project}/_apis/wit/workitems", "7.1"),
    "work_item": _call("GET", "{project}/_apis/wit/workitems/{id}", "7.1"),
    "update_work_item": _call("PATCH", "{project}/_apis/wit/workitems/{id}", "7.1", JSON_PATCH),
    "comments": _call("GET", "{project}/_apis/wit/workItems/{id}/comments", "7.1-preview.4",
                      query={"$top": "200", "order": "asc"}),
    "add_comment": _call("POST", "{project}/_apis/wit/workItems/{id}/comments", "7.1-preview.4",
                         query={"format": "markdown"}),
    "type_states": _call("GET", "{project}/_apis/wit/workitemtypes/{type}/states", "7.1"),
    "repository": _call("GET", "{project}/_apis/git/repositories/{repo}", "7.1"),
    "pull_requests": _call("GET", "{project}/_apis/git/repositories/{repo}/pullrequests", "7.1"),
    "pull_request": _call("GET", "{project}/_apis/git/repositories/{repo}/pullrequests/{id}", "7.1"),
    "create_pull_request": _call("POST", "{project}/_apis/git/repositories/{repo}/pullrequests", "7.1"),
    "policy_configurations": _call("GET", "{project}/_apis/policy/configurations", "7.1"),
}
# The path names the client fills from the repo it was made for, which a caller can't set.
FIXED = frozenset(("project", "repo"))
NAMES = re.compile(r"\{(\w+)\}")


class AzureDevOpsError(Exception):
    """A call that failed: its operation and HTTP status, or why it never got one. Never the response's body or
    a header, which can carry what the request sent."""

    def __init__(self, operation, status=None, why=None):
        self.operation, self.status, self.why = operation, status, why
        super().__init__("azure-devops {}: {}".format(operation, "HTTP {}".format(status) if status else why))


class SignInError(AzureDevOpsError):
    """az couldn't give a token: not installed, signed out, or no answer."""

    def __init__(self, why):
        super().__init__("sign-in", why=why)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would follow a redirect with the Authorization header still on it, to whatever host it names. The
    client follows none: a redirect is a failed call."""

    def redirect_request(self, *args, **kwargs):
        return None


def _seconds(value):
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if seconds >= 0 else None


def on_path(name):
    """The program's path from PATH, or None. shutil.which looks in the current folder first on Windows before Python
    3.12, whatever PATH says, so there each folder is looked in here."""
    if os.name != "nt" or os.path.dirname(name):
        return shutil.which(name)
    endings = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";")
    if name.lower().endswith(tuple(ending.lower() for ending in endings if ending)):
        endings = [""]
    paths = (os.path.join(folder, name + ending) for folder in os.environ.get("PATH", "").split(";")
             if os.path.isabs(folder) for ending in endings)
    return next((path for path in paths if os.path.isfile(path)), None)


class Client:
    """Calls Azure DevOps' REST API for one repo's organisation and project, as the identity az is signed in as.

    The token comes from az when it's first needed and again after TOKEN_SECONDS or a 401. It's held in memory
    and sent only in the Authorization header: never logged, written, put in a URL or a command line, or kept
    on an error. log takes one line for each call that fails, naming the operation and the status. az is the
    command's name, found on PATH, or a list to run as it is, as a test's stand-in is. sleep and clock are time's,
    swapped in tests."""

    def __init__(self, repo, log, az="az", sleep=time.sleep, clock=time.monotonic):
        self.repo, self.log, self.az, self.sleep, self.clock = repo, log, az, sleep, clock
        self._token, self._fetched, self._ready_at = None, None, None
        self._opener = urllib.request.build_opener(_NoRedirect())

    def call(self, name, query=None, body=None, missing_ok=False, **params):
        """The parsed JSON a call on CALLS answers with, or None for an empty answer. Raises AzureDevOpsError,
        after one log line, for a call off the list, a failed sign-in or a failed call. With missing_ok, a 404
        is an answer, not a failure: it raises unlogged, for a caller asking whether something exists."""
        try:
            return self._call(name, query, body, params)
        except AzureDevOpsError as err:
            if not (missing_ok and err.status == 404):
                self.log(str(err))
            raise

    def identity(self):
        """The account az is signed in as, from the token's upn or unique_name claim, read here and sent nowhere:
        the name Azure Boards gives an assignee. '' when the token names neither. Raises SignInError, after one
        log line, when az can't give a token."""
        try:
            token = self._fresh_token()
        except AzureDevOpsError as err:
            self.log(str(err))
            raise
        try:
            part = token.split(".")[1]
            claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        except (IndexError, ValueError):
            return ""
        for claim in ("upn", "unique_name"):
            value = claims.get(claim) if isinstance(claims, dict) else None
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    def _call(self, name, query, body, params):
        call = CALLS.get(name) if isinstance(name, str) else None
        if call is None:
            raise AzureDevOpsError(repr(name)[:60], why="not a call the client makes")
        if FIXED & set(params) or "api-version" in (query or {}):
            raise AzureDevOpsError(name, why="a caller set the project, the repository or the api-version")
        values = dict(params, project=self.repo.project, repo=self.repo.repository)
        missing = [key for key in NAMES.findall(call.path) if values.get(key) in (None, "")]
        if missing:
            raise AzureDevOpsError(name, why="no {} given".format(", ".join(missing)))
        path = NAMES.sub(lambda found: quote(str(values[found.group(1)]), safe=""), call.path)
        url = "{}/{}/{}?{}".format(BASE, quote(self.repo.organisation, safe=""), path,
                                   urlencode(dict(query or {}, **call.query, **{"api-version": call.version})))
        data = None if body is None else json.dumps(body).encode("utf-8")
        retried_sign_in = retried_limit = False
        while True:
            self._wait()
            status, headers, raw = self._send(name, call, url, data)
            self._note_limits(headers)
            if status == 401 and not retried_sign_in:
                retried_sign_in, self._token = True, None
                continue
            if status == 429 and not retried_limit:
                wait = _seconds(headers.get("Retry-After"))
                if wait is not None and wait <= MAX_WAIT:
                    retried_limit, self._ready_at = True, None
                    self.sleep(wait)
                    continue
            if not 200 <= status < 300:
                raise AzureDevOpsError(name, status)
            if not raw:
                return None
            try:
                return json.loads(raw)
            except ValueError:
                raise AzureDevOpsError(name, why="answered with something that isn't JSON")

    def _send(self, name, call, url, data):
        """(status, headers, body) for one request. A status that isn't 2xx comes back as itself, redirects
        included; a request that never got an answer raises."""
        request = urllib.request.Request(url, data=data, method=call.method)
        request.add_header("Authorization", "Bearer " + self._fresh_token())
        request.add_header("Accept", JSON)
        if data is not None:
            request.add_header("Content-Type", call.content_type)
        try:
            # BASE is a fixed https address, never a setting, so no scheme a caller chose is opened.
            with self._opener.open(request, timeout=CALL_TIMEOUT) as answer:  # nosec B310
                return answer.status, answer.headers, answer.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.headers, b""
        except (urllib.error.URLError, OSError):
            raise AzureDevOpsError(name, why="couldn't reach Azure DevOps")

    def _fresh_token(self):
        if self._token is None or self.clock() - self._fetched >= TOKEN_SECONDS:
            self._token, self._fetched = self._sign_in(), self.clock()
        return self._token

    def _sign_in(self):
        """A token from az, its exit code alone kept when it fails: az's own output can carry account details."""
        az = list(self.az) if isinstance(self.az, (list, tuple)) else [on_path(self.az)]
        if not az or az[0] is None:
            raise SignInError("az isn't installed")
        try:
            # A fixed argv and no shell.
            done = subprocess.run(  # nosec B603
                az + ["account", "get-access-token", "--resource", RESOURCE, "--query", "accessToken", "-o", "tsv"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=AZ_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise SignInError("az didn't answer in {}s".format(AZ_TIMEOUT))
        except OSError:
            raise SignInError("az couldn't be run")
        if done.returncode != 0:
            raise SignInError("az exited {}; run az login".format(done.returncode))
        token = done.stdout.decode("utf-8", "replace").strip()
        if not token or any(c.isspace() for c in token):
            raise SignInError("az printed no token")
        return token

    def _note_limits(self, headers):
        """Azure DevOps' request limit (Microsoft Learn, "Rate and usage limits": 200 TSTUs in any sliding
        five-minute window): Retry-After, or no requests left with a delay given, puts off the next call."""
        wait = _seconds(headers.get("Retry-After"))
        if wait is None and (headers.get("X-RateLimit-Remaining") or "").strip() == "0":
            wait = _seconds(headers.get("X-RateLimit-Delay"))
        self._ready_at = self.clock() + min(wait, MAX_WAIT) if wait else None

    def _wait(self):
        if self._ready_at is not None:
            left = self._ready_at - self.clock()
            self._ready_at = None
            if left > 0:
                self.sleep(left)


# The tracker and code host, for the skeleton's loop (SPEC-008). Everything above is the client they share.

# The az command the sign-in runs, found on PATH; a test points it at its stand-in, a list to run as it is.
AZ = "az"
NAME = "azure-devops"
# A work item type's state categories that count as closed (Microsoft Learn, "How workflow category states are
# used"): Resolved is still open, since the change isn't accepted yet.
CLOSED = ("Completed", "Removed")
CHILD = "System.LinkTypes.Hierarchy-Forward"  # Microsoft Learn, "Link type reference": a parent's Child link
# Backlog order: Stack Rank in the Agile, Basic and CMMI processes, Backlog Priority in Scrum (Microsoft Learn,
# "Backlog priority or stack rank order"). The lower value is taken as nearer the top, which the docs don't state.
RANKS = ("Microsoft.VSTS.Common.StackRank", "Microsoft.VSTS.Common.BacklogPriority")
BATCH = 200  # the most ids one batch read takes (Microsoft Learn, "Work Items - List")
MOST = 1000  # the most work items one list asks for, as GitHub's tracker does
TAG_TRIES = 3  # reads and tries again when the item's revision moved between the read and the change
HIDDEN = ("The loop won't take this work item: its description holds text the page doesn't show (an HTML comment "
          "or hidden markup), which an agent would read and a reviewer of the ticket wouldn't see. Take the "
          "hidden part out, then replace {blocked} with {ready}.")


class AzureSide:
    """What the tracker and code host share: the client, built at the first call, for the project loop.json's
    "azure_devops" names ({"organisation": ..., "project": ...}) or else the checkout's Azure Repos origin. The
    code host needs a repository too: "repository" there, or the origin's."""

    NAME = NAME
    NEEDS_REPOSITORY = False
    TOOLS = ("az",)
    SIGN_IN = "az login"

    def where(self):
        said = self.cfg.get("azure_devops")
        if said is not None:
            if not isinstance(said, dict):
                raise AdapterError("find the project", NAME, "azure_devops in loop.json isn't an object")
            organisation, project = said.get("organisation"), said.get("project")
            if not (isinstance(organisation, str) and ORGANISATION.fullmatch(organisation)) or \
                    not isinstance(project, str) or _name(project) != project:
                raise AdapterError("find the project", NAME, "azure_devops in loop.json needs an organisation "
                                                            "and a project, as Azure DevOps names them")
            repository = said.get("repository")
            if isinstance(repository, str) and _name(repository) == repository or not self.NEEDS_REPOSITORY:
                return AzureRepo(organisation, project, repository if isinstance(repository, str) else "")
        code, out = self.run(["git", "remote", "get-url", "origin"])
        found = repo_of((out or "").strip()) if code == 0 else None
        if found is None:
            raise AdapterError("find the project", NAME, "the origin isn't Azure Repos: set azure_devops in "
                                                        "loop.json to its organisation and project")
        return found

    @property
    def client(self):
        if getattr(self, "_client", None) is None:
            # The loop logs the AdapterError each failure becomes, so the client's own line would say it twice.
            self._client = Client(self.where(), lambda line: None, az=AZ)
        return self._client

    def ask(self, action, name, **kwargs):
        """The client's answer to one call, or AdapterError naming action: the status, or why there was none."""
        try:
            return self.client.call(name, **kwargs)
        except AzureDevOpsError as err:
            raise AdapterError(action, NAME, "HTTP {}".format(err.status) if err.status else err.why)


class Tracker(AzureSide, adapters_repo.Tracker):
    """Azure Boards: tags are the markers, Child links an epic's or feature's children, in backlog order."""

    def __init__(self, run, cfg):
        super().__init__(run, cfg)
        self.categories = {}  # work item type -> {state -> category}, read once per type

    def me(self):
        """The signed-in account, or "" for a service principal, whose token names none: it takes only work items
        assigned to nobody."""
        try:
            return self.client.identity().casefold()
        except AzureDevOpsError as err:
            raise AdapterError("read who is signed in", NAME, err.why or "HTTP {}".format(err.status))

    def closed(self, raw):
        fields = raw.get("fields") or {}
        kind, state = fields.get("System.WorkItemType"), fields.get("System.State")
        if kind not in self.categories:
            found = self.ask("read the states of {}".format(kind), "type_states", type=kind) or {}
            self.categories[kind] = {s.get("name"): s.get("category") for s in found.get("value") or []
                                     if isinstance(s, dict)}
        return self.categories[kind].get(state) in CLOSED

    @staticmethod
    def tags(raw):
        return [t.strip() for t in ((raw.get("fields") or {}).get("System.Tags") or "").split(";") if t.strip()]

    def as_item(self, raw):
        """The work item in the loop's one shape. A tag matching the ready or blocked label in another case is
        given the label's own, since Azure Boards' tags ignore case and the loop's don't."""
        fields = raw.get("fields") or {}
        labels = {self.cfg[key].casefold(): self.cfg[key] for key in ("ready_label", "blocked_label")}
        who = fields.get("System.AssignedTo")
        who = who.get("uniqueName") if isinstance(who, dict) else None
        return adapters_repo.item(raw.get("id"), fields.get("System.Title"),
                                  markdown_of(fields.get("System.Description")),
                                  [labels.get(t.casefold(), t) for t in self.tags(raw)],
                                  [who.casefold()] if isinstance(who, str) and who else [],
                                  "closed" if self.closed(raw) else "open")

    def read(self, action, ids):
        """The work items with these ids, every one, in the order asked."""
        found = {}
        for start in range(0, len(ids), BATCH):
            chunk = ",".join(str(i) for i in ids[start:start + BATCH])
            for raw in (self.ask(action, "work_items", query={"ids": chunk}) or {}).get("value") or []:
                if isinstance(raw, dict):
                    found[raw.get("id")] = raw
        missing = [i for i in ids if i not in found]
        if missing:
            raise AdapterError(action, NAME, "{} work item{} didn't come back".format(
                len(missing), "" if len(missing) == 1 else "s"))
        return [found[i] for i in ids]

    def tagged(self, action, label):
        # WIQL from loop.json's own label, its quotes doubled as WIQL escapes them: no item's text goes in.
        query = (  # nosec B608
            "SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project AND [System.Tags] "
            "CONTAINS '{}' ORDER BY [System.Id]").format(label.replace("'", "''"))
        found = self.ask(action, "wiql", query={"$top": MOST}, body={"query": query}) or {}
        ids = [w.get("id") for w in found.get("workItems") or [] if isinstance(w, dict)]
        # CONTAINS matches part of a tag too, so the tag is matched whole here.
        return [raw for raw in self.read(action, ids)
                if label.casefold() in (t.casefold() for t in self.tags(raw)) and not self.closed(raw)]

    def refused(self, raw, item):
        """item, carrying the blocked label when its description hides text: the loop never takes an item that
        does, since an agent would read what the ticket's reviewer never saw. The work item is tagged blocked
        and told why, once, unless it's someone else's to fix; a failure to tag it changes nothing the loop
        does, and the next poll tries again."""
        blocked, ready = self.cfg["blocked_label"], self.cfg["ready_label"]
        if item["state"] != "open" or blocked in item["markers"] or \
                not hides_text((raw.get("fields") or {}).get("System.Description")):
            return item
        item = dict(item, markers=item["markers"] + [blocked])
        try:
            if item["assignees"] and self.me() not in item["assignees"]:
                return item
            self.mark(item["number"], add=[blocked], remove=[ready])
            self.comment(item["number"], HIDDEN.format(blocked=blocked, ready=ready))
        except AdapterError:
            pass
        return item

    def ready(self):
        return [self.refused(raw, self.as_item(raw))
                for raw in self.tagged("list the ready work items", self.cfg["ready_label"])]

    def item(self, number):
        """One work item with its comments and the link to its page, for a page or a person to read. Hidden text stays,
        as an HTML comment, so whoever shows it can point it out."""
        action = "read #{}".format(number)
        raw = self.ask(action, "work_item", id=number)
        if not isinstance(raw, dict) or raw.get("id") != number:
            raise AdapterError(action, NAME, "the answer wasn't the work item")
        said, more = [], None
        for _ in range(COMMENT_PAGES):
            page = self.ask(action, "comments", id=number, query={"continuationToken": more} if more else None) or {}
            if not isinstance(page.get("comments"), list):
                raise AdapterError(action, NAME, "its comments came back unreadable")
            said += [c for c in page["comments"] if isinstance(c, dict) and not c.get("isDeleted")]
            more = page.get("continuationToken")
            if not more:
                break
        else:
            raise AdapterError(action, NAME, "it has more comments than this reads")
        where, refused = self.client.repo, {}
        if hides_text((raw.get("fields") or {}).get("System.Description")):
            refused = {"refused": "Its description holds text the work item's page doesn't show, so the loop won't take "
                                  "it. Edit the description to take that out first."}
        return dict(self.as_item(raw), **refused, url="{}/{}/{}/_workitems/edit/{}".format(
            BASE, quote(where.organisation, safe=""), quote(where.project, safe=""), number), comments=[
                {"author": (c.get("createdBy") or {}).get("displayName") or "", "at": c.get("createdDate") or "",
                 "body": markdown_of(c.get("text"))} for c in said])

    def blocked(self):
        return [self.as_item(raw) for raw in self.tagged("list the blocked work items", self.cfg["blocked_label"])]

    def children(self, number):
        action = "read #{}'s children".format(number)
        parent = self.ask(action, "work_item", id=number, query={"$expand": "relations"}) or {}
        ids = []
        for link in parent.get("relations") or []:
            if not isinstance(link, dict) or link.get("rel") != CHILD:
                continue
            tail = str(link.get("url") or "").rstrip("/").rsplit("/", 1)[-1]
            if tail.isdigit() and int(tail) not in ids:
                ids.append(int(tail))
        raws = self.read(action, ids)

        def rank(raw):
            fields = raw.get("fields") or {}
            value = next((fields[f] for f in RANKS if isinstance(fields.get(f), (int, float))), None)
            return value is None, value or 0, raw.get("id")
        return [self.refused(raw, self.as_item(raw)) for raw in sorted(raws, key=rank)]

    def state(self, number):
        raw = self.ask("read #{}'s state".format(number), "work_item", id=number) or {}
        return "closed" if self.closed(raw) else "open"

    def mark(self, number, add=(), remove=()):
        """One change to the tags, tested against the revision read, so an edit made in between fails it rather
        than being overwritten; then it reads again and tries afresh, up to TAG_TRIES times, since Azure Repos
        links a pushed commit that names the work item by itself. Nothing is sent when the tags are as asked."""
        action = "change the tags on #{}".format(number)
        drop = {t.casefold() for t in remove}
        for tries in range(1, TAG_TRIES + 1):
            raw = self.ask(action, "work_item", id=number) or {}
            have = self.tags(raw)
            tags = [t for t in have if t.casefold() not in drop]
            tags += [t for t in add if t.casefold() not in (k.casefold() for k in tags)]
            if tags == have:
                return
            # Azure answers 200 to tags set to "" and leaves them as they were, so the last one goes by a remove.
            change = {"op": "add", "path": "/fields/System.Tags", "value": "; ".join(tags)} if tags else \
                {"op": "remove", "path": "/fields/System.Tags"}
            try:
                self.client.call("update_work_item", id=number, body=[
                    {"op": "test", "path": "/rev", "value": raw.get("rev")}, change])
                return
            except AzureDevOpsError as err:
                if err.status != 412 or tries == TAG_TRIES:
                    raise AdapterError(action, NAME, "HTTP {}".format(err.status) if err.status else err.why)

    def comment(self, number, text):
        self.ask("comment on #{}".format(number), "add_comment", id=number, body={"text": text})

    def fields(self, number):
        """The fields loop.json's "fields" names that the work item has, as Markdown. One holding text its page
        wouldn't show is refused, naming the field and not its text."""
        action = "read #{}'s fields".format(number)
        have = (self.ask(action, "work_item", id=number) or {}).get("fields") or {}
        out = {}
        for name in self.cfg.get("fields") or []:
            value = have.get(name)
            if value is None:
                continue
            if isinstance(value, dict):  # a person, as Azure Boards gives an identity field
                value = value.get("displayName") or value.get("uniqueName") or ""
            if isinstance(value, str) and hides_text(value):
                raise AdapterError(action, NAME, "{} holds text the page doesn't show".format(name))
            out[name] = markdown_of(value) if isinstance(value, str) else str(value)
        return out


def utf16_units(text):
    """text's length as Azure Repos counts it, in UTF-16 code units: a character past U+FFFF is two."""
    return len(text.encode("utf-16-le")) // 2


def utf16_head(text, units):
    """The longest start of text that takes at most units UTF-16 code units, never half a character."""
    taken = 0
    for at, char in enumerate(text):
        taken += 2 if ord(char) > 0xFFFF else 1
        if taken > units:
            return text[:at]
    return text


class CodeHost(AzureSide, adapters_repo.CodeHost):
    """Azure Repos: pull requests, opened linked to their work item, and branch policies as protection. Nothing
    here completes, approves or votes on one: a person does, as the client's call list ensures."""

    NEEDS_REPOSITORY = True
    PROTECT = ("In Project settings > Repositories > the repository > Policies, add a branch policy on {} with a "
               "build validation that's required, so a change needs a pull request and a passing build.")
    STATE = {"active": "open", "completed": "merged", "abandoned": "closed"}
    # The most a description takes, in UTF-16 code units, which is how Azure Repos counts it: Sanvio Factory
    # measured 4,000 code points holding one emoji refused as over 4000 characters (2026-12-21).
    DESCRIPTION_MOST = 4000
    BUILD = "0609b952-1397-4640-95ec-e00a01b2c241"  # a build validation policy (Microsoft Learn, "Configurations")
    LINK = re.compile(r"https://\S+/pullrequest/(\d+)")

    def open_pr(self, branch):
        found = self.ask("list {}'s pull requests".format(branch), "pull_requests", query={
            "searchCriteria.sourceRefName": "refs/heads/" + branch, "searchCriteria.status": "active",
            "$top": 20}) or {}
        for pr in found.get("value") or []:
            if isinstance(pr, dict) and not pr.get("forkSource"):  # a fork's branch of the same name isn't ours
                return self.link(pr)
        return None

    @staticmethod
    def link(pr):
        return "{}/pullrequest/{}".format(str((pr.get("repository") or {}).get("webUrl") or "").rstrip("/"),
                                          pr.get("pullRequestId"))

    def create_pr(self, base, branch, title, body, item):
        number = item["number"]
        cut = ("\n\n*Cut to fit Azure Repos. The whole description is in `.loop/issue-{}/` where the loop ran.*"
               .format(number))
        text = body if utf16_units(body) <= self.DESCRIPTION_MOST else \
            utf16_head(body, self.DESCRIPTION_MOST - utf16_units(cut)) + cut
        made = self.ask("open a pull request for {}".format(branch), "create_pull_request", body={
            "sourceRefName": "refs/heads/" + branch, "targetRefName": "refs/heads/" + base, "title": title,
            "description": text, "workItemRefs": [{"id": str(number)}]}) or {}
        return self.link(made)

    def home(self):
        return (self.ask("read the repository's address", "repository") or {}).get("webUrl")

    def pr_state(self, link):
        found = self.LINK.fullmatch(str(link).strip())
        if not found:
            raise AdapterError("read a pull request's state", NAME, "{!r} isn't an Azure Repos pull request".format(
                str(link)[:200]))
        action = "read {}'s state".format(link)
        pr = self.ask(action, "pull_request", id=found.group(1)) or {}
        state = self.STATE.get(pr.get("status"))
        if state is None:
            raise AdapterError(action, NAME, "its status isn't active, completed or abandoned")
        closed = re.fullmatch(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?Z", str(pr.get("closedDate") or ""))
        return state, (pr.get("lastMergeSourceCommit") or {}).get("commitId") or "", \
            closed.group(1) + "Z" if closed else None

    def protection(self, base):
        """(whether base needs a pull request, how many build validations it requires). Any required branch
        policy on base means a change goes through a pull request (Microsoft Learn, "Branch policies")."""
        action = "read {}'s branch policies".format(base)
        repository = (self.ask(action, "repository") or {}).get("id")
        found = self.ask(action, "policy_configurations", query={"$top": 1000}) or {}
        ref = "refs/heads/" + base
        needs_pr, builds = False, 0
        for policy in found.get("value") or []:
            if not isinstance(policy, dict) or policy.get("isEnabled") is not True or \
                    policy.get("isBlocking") is not True:
                continue
            scopes = (policy.get("settings") or {}).get("scope") or []
            if not any(isinstance(scope, dict) and scope.get("repositoryId") in (None, repository) and (
                    scope.get("refName") == ref if scope.get("matchKind", "exact").lower() == "exact"
                    else ref.startswith(str(scope.get("refName") or "\0"))) for scope in scopes):
                continue
            needs_pr = True
            builds += (policy.get("type") or {}).get("id") == self.BUILD
        return needs_pr, builds

