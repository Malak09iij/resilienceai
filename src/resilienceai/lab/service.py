"""A small, deliberately boring web service that exists only to produce real telemetry.

It binds to 127.0.0.1 and nothing else. It has no real users, stores no secrets, and never
logs a submitted password.

Telemetry path: request handler -> in-memory queue -> collector thread -> CSV rows.
``event_time`` is stamped by the handler, ``arrival_time`` by the collector, so the
normal collection delay in the dataset is measured, not invented.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from ..schema import AUTH, GATEWAY

LOOPBACK = "127.0.0.1"
COLLECTOR_POLL_SECONDS = 0.1

PAGES = ["/", "/accounts", "/cards", "/transfers", "/statements", "/support", "/profile", "/rates"]
USERS = {f"user{i:03d}": f"correct-{i:03d}" for i in range(200)}
RECORDS_PER_EXPORT_PAGE = 200


class LabService:
    """Runs the HTTP server and the collector; collected events end up in ``self.events``."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self.events: list[dict] = []
        self._queue: queue.Queue[dict] = queue.Queue()
        self._stop = threading.Event()
        self._server = ThreadingHTTPServer((LOOPBACK, 0), self._make_handler())
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._threads = [
            threading.Thread(target=self._server.serve_forever, daemon=True),
            threading.Thread(target=self._collect, daemon=True),
        ]

    def start(self) -> None:
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._stop.set()
        self._threads[1].join(timeout=5)
        self._server.server_close()

    def drain(self) -> list[dict]:
        """Take everything collected so far (used by the live laboratory)."""
        count = len(self.events)
        batch = self.events[:count]
        del self.events[:count]
        return batch

    def _collect(self) -> None:
        while not (self._stop.is_set() and self._queue.empty()):
            time.sleep(COLLECTOR_POLL_SECONDS)
            arrival = self._clock()
            while True:
                try:
                    event = self._queue.get_nowait()
                except queue.Empty:
                    break
                event["arrival_time"] = arrival
                self.events.append(event)

    def _make_handler(self):
        log_queue, clock = self._queue, self._clock

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True

            def log_message(self, *args) -> None:  # silence default stderr logging
                pass

            def do_GET(self) -> None:
                started = time.perf_counter()
                url = urlparse(self.path)
                if url.path in PAGES:
                    # Page sizes differ per page and are stable over time.
                    status, body = 200, b"x" * (900 + 350 * PAGES.index(url.path))
                elif url.path == "/api/records":
                    page = parse_qs(url.query).get("page", ["0"])[0]
                    rows = [
                        {"page": page, "row": i, "amount": i * 7 % 101, "note": "synthetic record"}
                        for i in range(RECORDS_PER_EXPORT_PAGE)
                    ]
                    status, body = 200, json.dumps(rows).encode()
                else:
                    status, body = 404, b'{"error": "not found"}'
                self._reply(status, body, url.path, started)

            def do_POST(self) -> None:
                started = time.perf_counter()
                length = min(int(self.headers.get("Content-Length", 0)), 10_000)
                raw = self.rfile.read(length)
                if urlparse(self.path).path != "/login":
                    self._reply(404, b'{"error": "not found"}', self.path, started)
                    return
                try:
                    form = json.loads(raw)
                    username, password = str(form["username"]), str(form["password"])
                except (ValueError, KeyError, TypeError):
                    self._reply(400, b'{"error": "bad request"}', "/login", started)
                    return
                ok = USERS.get(username) == password
                self._log(
                    {
                        "event_id": f"auth-{self._request_id()}",
                        "source": AUTH,
                        "username": username,
                        "outcome": "success" if ok else "failure",
                    }
                )
                self._reply(200 if ok else 401, json.dumps({"ok": ok}).encode(), "/login", started)

            def _request_id(self) -> str:
                return self.headers.get("X-Request-Id", "unknown")

            def _log(self, fields: dict) -> None:
                fields["event_time"] = clock()
                fields["client_id"] = self.headers.get("X-Lab-Client", "unknown")
                log_queue.put(fields)

            def _reply(self, status: int, body: bytes, path: str, started: float) -> None:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self._log(
                    {
                        "event_id": f"gw-{self._request_id()}",
                        "source": GATEWAY,
                        "path": path,
                        "status": status,
                        "bytes_out": len(body),
                        "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                    }
                )

        return Handler
