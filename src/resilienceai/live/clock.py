"""Laboratory time. It starts at zero and stands still while a session is paused, so a pause
is not mistaken for a telemetry outage."""

from __future__ import annotations

import threading
import time


class LabClock:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._base = time.monotonic()
        self._frozen: float | None = None

    def __call__(self) -> float:
        with self._lock:
            return self._frozen if self._frozen is not None else time.monotonic() - self._base

    @property
    def paused(self) -> bool:
        return self._frozen is not None

    def pause(self) -> None:
        with self._lock:
            if self._frozen is None:
                self._frozen = time.monotonic() - self._base

    def resume(self) -> None:
        with self._lock:
            if self._frozen is not None:
                self._base = time.monotonic() - self._frozen
                self._frozen = None
