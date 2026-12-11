"""HTTP mock server on ``http.server.ThreadingHTTPServer`` (stdlib only).

``MockServer`` binds port 0 by default (kernel picks a free port), runs in
a background thread, and stops cleanly — the shape tests want::

    with MockServer(RouteSet.from_json_file("examples/routes.json")) as server:
        ... requests to server.url ...
        Verifier(server.journal).assert_called("get-user", times=1)
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .faults import FaultEngine
from .journal import Journal, JournalEntry
from .matching import Request, find_match
from .routes import Route, RouteSet
from .templating import TemplateContext, render_headers, render_value, render_string


class _RouteRuntime:
    """Mutable per-route state: call counter + fault RNG."""

    def __init__(self, route: Route) -> None:
        self.route = route
        self.engine = FaultEngine(route.latency, route.fault)
        self.calls = 0
        self.lock = threading.Lock()

    def next_call_index(self) -> int:
        with self.lock:
            index = self.calls
            self.calls += 1
            return index


class MockServer:
    def __init__(self, route_set: RouteSet, host: str = "127.0.0.1", port: int = 0,
                 journal: Journal | None = None,
                 journal_path: str | Path | None = None) -> None:
        self.route_set = route_set
        self.host = host
        self.journal = journal if journal is not None else Journal(journal_path)
        self._runtimes = {id(r): _RouteRuntime(r) for r in route_set.routes}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "api-mock-lab/1.0"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass  # the journal is our log; keep test output clean

            def _handle(self) -> None:
                outer._dispatch(self)

            do_GET = _handle
            do_POST = _handle
            do_PUT = _handle
            do_PATCH = _handle
            do_DELETE = _handle
            do_HEAD = _handle
            do_OPTIONS = _handle

        self._httpd = ThreadingHTTPServer((host, port), Handler)
        self._httpd.daemon_threads = True
        self._thread: threading.Thread | None = None

    # -- lifecycle -------------------------------------------------------------
    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> "MockServer":
        if self._thread is not None:
            raise RuntimeError("server already started")
        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._thread is None:
            return
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)
        self._thread = None

    def __enter__(self) -> "MockServer":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    def reset(self) -> None:
        """Clear the journal and per-route scenario counters."""
        self.journal.clear()
        for runtime in self._runtimes.values():
            with runtime.lock:
                runtime.calls = 0

    # -- request handling --------------------------------------------------------
    def _dispatch(self, handler: BaseHTTPRequestHandler) -> None:
        length = int(handler.headers.get("Content-Length") or 0)
        raw = handler.rfile.read(length) if length > 0 else b""
        request = Request.build(handler.command, handler.path,
                                dict(handler.headers.items()), raw)
        entry = JournalEntry(
            method=request.method, path=request.path, query=dict(request.query),
            headers=dict(request.headers), body=request.raw_body,
            json_body=request.json_body)

        match = find_match(self.route_set, request)
        if match is None:
            entry.status = 404
            self.journal.record(entry)
            self._send(handler, 404, {"Content-Type": "application/json"},
                       json.dumps({"error": "no route matched",
                                   "method": request.method, "path": request.path}).encode())
            return

        route = match.route
        entry.matched_route = route.id
        entry.path_params = dict(match.path_params)
        runtime = self._runtimes[id(route)]

        # Fault pipeline order is part of the seeded-determinism contract.
        delay_ms = runtime.engine.next_delay_ms()
        entry.delay_ms = delay_ms
        if delay_ms > 0:
            time.sleep(delay_ms / 1000.0)

        if runtime.engine.should_drop():
            entry.status = 0
            entry.dropped = True
            self.journal.record(entry)
            handler.close_connection = True
            try:
                handler.connection.shutdown(2)  # SHUT_RDWR
            except OSError:
                pass
            handler.connection.close()
            return

        if runtime.engine.should_error():
            entry.status = route.fault.error_status
            self.journal.record(entry)
            self._send(handler, route.fault.error_status,
                       {"Content-Type": "application/json"},
                       json.dumps({"error": "injected fault",
                                   "route": route.id}).encode())
            return

        spec = route.next_response(runtime.next_call_index())
        ctx = TemplateContext(match.path_params, request.query,
                              request.headers, request.json_body)
        headers = render_headers(spec.headers, ctx)
        if spec.text is not None:
            payload = str(render_string(spec.text, ctx)).encode("utf-8")
            headers.setdefault("Content-Type", "text/plain; charset=utf-8")
        elif spec.body is not None:
            payload = json.dumps(render_value(spec.body, ctx)).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        else:
            payload = b""
        entry.status = spec.status
        self.journal.record(entry)
        self._send(handler, spec.status, headers, payload,
                   head_only=(request.method == "HEAD"))

    @staticmethod
    def _send(handler: BaseHTTPRequestHandler, status: int,
              headers: dict[str, str], payload: bytes, head_only: bool = False) -> None:
        handler.send_response(status)
        for key, value in headers.items():
            handler.send_header(key, value)
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        if payload and not head_only:
            handler.wfile.write(payload)
