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
