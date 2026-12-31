"""Request limits and browser protections, kept small enough to read in one sitting."""

from __future__ import annotations

import time
from collections import deque
from urllib.parse import urlparse

from starlette.requests import Request
from starlette.responses import JSONResponse

WINDOW_SECONDS = 60.0
MAX_BODY_BYTES = 2_000
MAX_TRACKED_ADDRESSES = 5_000

HEADERS = {
    "Content-Security-Policy": "default-src 'self'; "
                               "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; "
                               "form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


class RateLimiter:
    """Sliding one-minute window per client address, in memory."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        if len(self._hits) > MAX_TRACKED_ADDRESSES:
            self._hits = {k: h for k, h in self._hits.items() if h and h[-1] > now - WINDOW_SECONDS}
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= now - WINDOW_SECONDS:
            hits.popleft()
        if len(hits) >= self.per_minute:
            return False
        hits.append(now)
        return True


def install(app, requests_per_minute: int, changes_per_minute: int) -> None:
    everything, changes = RateLimiter(requests_per_minute), RateLimiter(changes_per_minute)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        response = _refuse(request, everything, changes) or await call_next(request)
        for name, value in HEADERS.items():
            response.headers.setdefault(name, value)
        return response


def _refuse(request: Request, everything: RateLimiter, changes: RateLimiter):
    if not request.url.path.startswith("/api/"):
        return None
    address = request.client.host if request.client else "unknown"
    changing = request.method not in ("GET", "HEAD")
    if not everything.allow(address) or (changing and not changes.allow(address)):
        return JSONResponse({"detail": "Too many requests. Wait a minute and try again."}, 429,
                            headers={"Retry-After": "60"})
    if changing:
        # Another website must not be able to drive a laboratory running on this machine.
        origin = request.headers.get("origin")
        if origin and urlparse(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Requests from other websites are not accepted."}, 403)
        length = request.headers.get("content-length", "0")
        if "transfer-encoding" in request.headers or not length.isdigit() \
                or int(length) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "Request body is too large."}, 413)
    return None
