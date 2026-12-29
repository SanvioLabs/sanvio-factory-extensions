"""A fake Azure DevOps for the azure-devops extension's tests: an HTTP server on 127.0.0.1 that serves exactly the
calls in azure_devops.CALLS, at their api-version and content type, and records each one. Ported from Sanvio
Factory's tests/fake_azure_devops.py.

A request that isn't on the list, or carries the wrong api-version or content type, gets a 405 and goes in
refused, which a test fails on. So a test can pass only by making the calls it asserts, never by a fake that
says yes to anything.
"""
# From Sanvio Factory Extensions by Sanvio Labs, MIT: https://github.com/SanvioLabs/sanvio-factory-extensions

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, unquote, urlsplit


def _route(template):
    """A template's path as a pattern: each {name} one path segment, as sent (quoted)."""
    parts = re.split(r"(\{\w+\})", template)
    return re.compile("/".join([r"/(?P<organisation>[^/]+)", "".join(
        "(?P<{}>[^/]+)".format(p[1:-1]) if p.startswith("{") else re.escape(p) for p in parts)]) + "$")


class FakeAzureDevOps:
    """reply(name, ...) sets what a call answers, in order, the last one standing for every later call; without
    one, a call answers 200 and {}. handle(name, fn) answers it with fn(call) -> (status, body, headers) instead,
    for a fake that keeps state. Each call is recorded as a dict: name, method, path, params (the path's names,
    decoded), query, body (parsed JSON), content_type and authorization."""

    def __init__(self, calls):
        self.calls = calls
        # A call whose query is fixed is matched on it too, and before one at the same path that has none.
        self.routes = sorted(((name, call.method, _route(call.path)) for name, call in calls.items()),
                             key=lambda route: -len(calls[route[0]].query))
        self.recorded, self.refused = [], []
        self.replies, self.handlers = {}, {}
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # quiet: the test reads recorded, not stderr
                pass

            def answer(self, method):
                fake.serve(self, method)

            def do_GET(self):
                self.answer("GET")

            def do_POST(self):
                self.answer("POST")

            def do_PATCH(self):
                self.answer("PATCH")

            def do_PUT(self):
                self.answer("PUT")

            def do_DELETE(self):
                self.answer("DELETE")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = "http://127.0.0.1:{}".format(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def reply(self, name, status=200, body=None, headers=None):
        assert name in self.calls, name
        self.replies.setdefault(name, []).append((status, {} if body is None else body, headers or {}))

    def handle(self, name, fn):
        assert name in self.calls, name
        self.handlers[name] = fn

    def named(self, name):
        return [c for c in self.recorded if c["name"] == name]

    def serve(self, request, method):
        split = urlsplit(request.path)
        length = int(request.headers.get("Content-Length") or 0)
        raw = request.rfile.read(length) if length else b""
        query = dict(parse_qsl(split.query, keep_blank_values=True))
        seen = {"method": method, "path": split.path, "query": query,
                "content_type": request.headers.get("Content-Type"),
                "authorization": request.headers.get("Authorization")}
        for name, want, route in self.routes:
            found = route.fullmatch(split.path)
            call = self.calls[name]
            if not found or method != want or any(query.get(k) != v for k, v in call.query.items()):
                continue
            if query.get("api-version") != call.version or \
                    (raw and seen["content_type"] != call.content_type):
                break
            try:
                body = json.loads(raw) if raw else None
            except ValueError:
                break
            seen.update(name=name, body=body, params={k: unquote(v) for k, v in found.groupdict().items()})
            with self.lock:
                self.recorded.append(seen)
                if name in self.handlers:
                    status, out, headers = self.handlers[name](seen)
                else:
                    queue = self.replies.get(name) or [(200, {}, {})]
                    status, out, headers = queue.pop(0) if len(queue) > 1 else queue[0]
            return self.send(request, status, out, headers)
        with self.lock:
            self.refused.append(seen)
        return self.send(request, 405, {"message": "not a call the client may make"}, {})

    @staticmethod
    def send(request, status, body, headers):
        data = json.dumps(body).encode() if body is not None else b""
        request.send_response(status)
        for key, value in headers.items():
            request.send_header(key, str(value))
        request.send_header("Content-Type", "application/json")
        request.send_header("Content-Length", str(len(data)))
        request.end_headers()
        request.wfile.write(data)


class Boards:
    """State behind the fake for the tracker: work items, their tags, states, children and comments. Ported from
    Sanvio Factory's Boards, with what the skeleton's tracker reads.

    add(id, title, ...) puts a work item in. Its tags are a list; its state a name the type's states map to a
    category, as Azure Boards' Basic process does. children lists its child work items' ids, as Child links;
    rank sets its backlog order field, Stack Rank, or Backlog Priority with scrum=True; extra sets any other
    field. A tag change carrying a stale /rev test gets the 412 a failed JSON Patch test gets; edit_denied makes
    every change a 403. fail[name] = (status, body) makes that call fail.

    For the code host: pull(id, ...) puts a pull request in, in the shape Azure Repos returns, and policy(...) a
    branch policy. Opening a pull request linked to no work item, or with a description over DESCRIPTION_MOST
    UTF-16 code units, is refused with a 400, and a second active one from the same branch into the same target
    with a 409, as Azure Repos does."""

    DESCRIPTION_MOST = 4000
    BUILD = "0609b952-1397-4640-95ec-e00a01b2c241"
    REVIEWERS = "fa4e907d-c16b-4a4c-9dfa-4906e5d171dd"

    STATES = {kind: [{"name": "To Do", "category": "Proposed"}, {"name": "Doing", "category": "InProgress"},
                     {"name": "Done", "category": "Completed"}, {"name": "Removed", "category": "Removed"}]
              for kind in ("Issue", "Epic", "Feature", "Task")}
    CHILD = "System.LinkTypes.Hierarchy-Forward"

    def __init__(self, fake, organisation="fabrikam-example", project="Fabrikam Fiber"):
        self.fake, self.organisation, self.project = fake, organisation, project
        self.items, self.comments, self.fail = {}, {}, {}
        self.edit_denied, self.moved_once = False, set()
        self.said, self.page_size = {}, 200  # {work item: its comments, as Azure Boards returns them}
        self.states = dict(self.STATES)
        self.pulls, self.policies, self.next_pr = {}, [], 100
        self.project_id, self.repo_id = "p-guid", "r-guid"
        for name, fn in (("wiql", self.wiql), ("work_items", self.work_items), ("work_item", self.work_item),
                         ("update_work_item", self.update), ("add_comment", self.add_comment),
                         ("comments", self.read_comments),
                         ("type_states", self.type_states), ("repository", self.repository),
                         ("pull_requests", self.pull_requests), ("pull_request", self.pull_request),
                         ("create_pull_request", self.create_pull_request),
                         ("policy_configurations", self.policy_configurations)):
            fake.handle(name, self.failing(name, fn))

    def failing(self, name, fn):
        return lambda call: (*self.fail[name], {}) if name in self.fail else fn(call)

    def add(self, id, title="A work item", description="", tags=(), state="To Do", kind="Issue", assigned=None,
            children=(), rank=None, scrum=False, **extra):
        relations = [{"rel": self.CHILD, "url": "https://dev.azure.com/{}/_apis/wit/workItems/{}".format(
            self.organisation, child), "attributes": {"isLocked": False, "name": "Child"}} for child in children]
        fields = {"System.Title": title, "System.Description": description, "System.State": state,
                  "System.WorkItemType": kind, "System.TeamProject": self.project}
        if tags:
            fields["System.Tags"] = "; ".join(tags)
        if assigned:
            fields["System.AssignedTo"] = {"displayName": assigned.split("@")[0], "uniqueName": assigned}
        if rank is not None:
            fields["Microsoft.VSTS.Common.BacklogPriority" if scrum else "Microsoft.VSTS.Common.StackRank"] = rank
        fields.update(extra)
        self.items[id] = {"id": id, "rev": 1, "fields": fields, "relations": relations}

    def item_tags(self, id):
        return [t.strip() for t in (self.items[id]["fields"].get("System.Tags") or "").split(";") if t.strip()]

    def move_once(self, id):
        """The next change to the work item finds its revision moved, as a commit Azure Repos links by itself
        moves it."""
        self.moved_once.add(id)

    def wiql(self, call):
        found = re.search(r"\[System\.Tags\] CONTAINS '((?:[^']|'')*)'", (call["body"] or {}).get("query", ""))
        word = found.group(1).replace("''", "'").lower() if found else None
        ids = [i for i, item in sorted(self.items.items())
               if word is None or word in (item["fields"].get("System.Tags") or "").lower()]
        return 200, {"workItems": [{"id": i} for i in ids]}, {}

    def work_items(self, call):
        ids = [int(i) for i in call["query"].get("ids", "").split(",") if i]
        if len(ids) > 200:
            return 400, {"message": "too many ids"}, {}
        return 200, {"count": len(ids), "value": [self.items[i] for i in ids if i in self.items]}, {}

    def work_item(self, call):
        item = self.items.get(int(call["params"]["id"])) if call["params"]["id"].isdigit() else None
        return (200, item, {}) if item else (404, {"message": "not found"}, {})

    def update(self, call):
        id = int(call["params"]["id"])
        item = self.items.get(id)
        if item is None:
            return 404, {}, {}
        if self.edit_denied:
            return 403, {"message": "no permission to edit work items in this area"}, {}
        if id in self.moved_once:
            self.moved_once.discard(id)
            item["rev"] += 1
        for op in call["body"]:
            if op["op"] == "test" and op["path"] == "/rev" and op["value"] != item["rev"]:
                return 412, {"message": "rev mismatch"}, {}
        for op in call["body"]:
            if not op["path"].startswith("/fields/"):
                continue
            name = op["path"][len("/fields/"):]
            if op["op"] == "remove":
                item["fields"].pop(name, None)
            elif name != "System.Tags" or op["value"]:  # Azure leaves the tags as they were when they're set to ""
                item["fields"][name] = op["value"]
        item["rev"] += 1
        return 200, item, {}

    def add_comment(self, call):
        self.comments.setdefault(int(call["params"]["id"]), []).append(call["body"]["text"])
        return 200, {"id": 1}, {}

    def read_comments(self, call):
        """The said ones, page_size at a time, each page naming the next as Azure Boards does."""
        found, at = self.said.get(int(call["params"]["id"]), []), int(call["query"].get("continuationToken", 0))
        page = {"totalCount": len(found), "comments": found[at:at + self.page_size]}
        if at + self.page_size < len(found):
            page["continuationToken"] = str(at + self.page_size)
        return 200, page, {}

    def type_states(self, call):
        states = self.states.get(call["params"]["type"])
        return (200, {"count": len(states), "value": states}, {}) if states else (404, {}, {})

    def web_url(self):
        return "https://dev.azure.com/{}/{}/_git/web".format(self.organisation, self.project.replace(" ", "%20"))

    def pull(self, id, source="loop/issue-3", target="main", status="active", head="a" * 40, fork=False,
             closed=None, **more):
        pr = {"pullRequestId": id, "status": status, "sourceRefName": "refs/heads/" + source,
              "targetRefName": "refs/heads/" + target, "lastMergeSourceCommit": {"commitId": head},
              "repository": {"id": self.repo_id, "name": "web", "webUrl": self.web_url(),
                             "project": {"id": self.project_id, "name": self.project}}}
        if closed:
            pr["closedDate"] = closed
        if fork:
            pr["forkSource"] = {"name": "refs/heads/" + source, "repository": {"id": "someone-elses"}}
        pr.update(more)
        self.pulls[id] = pr
        return pr

    def policy(self, kind="build", ref="refs/heads/main", repo="r-guid", match="exact", enabled=True,
               blocking=True, name=None):
        type_id = {"build": self.BUILD, "reviewers": self.REVIEWERS}.get(kind, kind)
        self.policies.append({"id": len(self.policies) + 1, "isEnabled": enabled, "isBlocking": blocking,
                              "type": {"id": type_id, "displayName": name or kind.title()},
                              "settings": {"scope": [{"refName": ref, "matchKind": match, "repositoryId": repo}]}})

    def repository(self, call):
        return 200, {"id": self.repo_id, "name": "web", "webUrl": self.web_url(),
                     "project": {"id": self.project_id, "name": self.project}}, {}

    def pull_request(self, call):
        pr = self.pulls.get(int(call["params"]["id"])) if call["params"]["id"].isdigit() else None
        return (200, pr, {}) if pr else (404, {"message": "not found"}, {})

    def pull_requests(self, call):
        query = call["query"]
        source = query.get("searchCriteria.sourceRefName")
        status = query.get("searchCriteria.status", "active")
        found = [pr for _, pr in sorted(self.pulls.items())
                 if (source is None or pr.get("sourceRefName") == source)
                 and (status == "all" or pr.get("status") == status)]
        found = found[:int(query.get("$top", "101"))]
        return 200, {"count": len(found), "value": found}, {}

    def create_pull_request(self, call):
        body = call["body"] or {}
        if not body.get("workItemRefs"):
            return 400, {"message": "the fake refuses a pull request linked to no work item"}, {}
        # Azure Repos counts a description in UTF-16 code units, so a character past U+FFFF counts twice.
        if len((body.get("description") or "").encode("utf-16-le")) // 2 > self.DESCRIPTION_MOST:
            return 400, {"message": "description too long"}, {}
        for pr in self.pulls.values():
            if pr.get("status") == "active" and pr.get("sourceRefName") == body.get("sourceRefName") and \
                    pr.get("targetRefName") == body.get("targetRefName"):
                return 409, {"message": "an active pull request for the source and target branch already exists"}, {}
        self.next_pr += 1
        source, target = (body.get(k, "")[len("refs/heads/"):] for k in ("sourceRefName", "targetRefName"))
        pr = self.pull(self.next_pr, source, target, title=body.get("title"), description=body.get("description"),
                       workItemRefs=body.get("workItemRefs"))
        return 201, pr, {}

    def policy_configurations(self, call):
        return 200, {"count": len(self.policies), "value": self.policies}, {}

