"""The fault gate sits between the log collector and the engine, one event at a time.

It gives the live laboratory the same faults the experiments use (faults.py), but adjustable
while traffic is flowing. The engine is never told what is set here.
"""

from __future__ import annotations

import heapq
import itertools
import random
import threading
from dataclasses import asdict, dataclass

from ..faults import DELAY_RANGE_SECONDS
from ..schema import MEASUREMENT_FIELDS


@dataclass(frozen=True)
class FaultSettings:
    missing_records: float = 0.0
    missing_fields: float = 0.0
    delayed_events: float = 0.0
    duplicates: float = 0.0
    auth_outage: bool = False
    gateway_outage: bool = False

    def __post_init__(self) -> None:
        for name in ("missing_records", "missing_fields", "delayed_events", "duplicates"):
            if not 0 <= getattr(self, name) <= 0.9:
                raise ValueError(f"{name} must be between 0 and 0.9")

    @property
    def active(self) -> bool:
        return self != FaultSettings()

    def to_dict(self) -> dict:
        return {**asdict(self), "active": self.active}


class FaultGate:
    def __init__(self, seed: int = 0) -> None:
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self._held: list[tuple[float, int, dict]] = []  # delayed copies, by release time
        self._order = itertools.count()
        self.settings = FaultSettings()
        self.dropped = 0

    def configure(self, settings: FaultSettings) -> None:
        with self._lock:
            self.settings = settings

    def pass_through(self, events: list[dict], now: float) -> list[dict]:
        """Apply the current faults and return whatever should reach the engine now."""
        with self._lock:
            s, rng, out = self.settings, self._rng, []
            for event in events:
                if (event["source"] == "auth" and s.auth_outage
                        or event["source"] == "gateway" and s.gateway_outage
                        or rng.random() < s.missing_records):
                    self.dropped += 1
                    continue
                event = dict(event)
                for name in MEASUREMENT_FIELDS[event["source"]]:
                    if rng.random() < s.missing_fields:
                        event[name] = None
                copies = [event]
                if rng.random() < s.duplicates:
                    copies.append({**event, "arrival_time": event["arrival_time"]
                                   + rng.uniform(0, 2)})
                if rng.random() < s.delayed_events:
                    event["arrival_time"] += rng.uniform(*DELAY_RANGE_SECONDS)
                for item in copies:
                    if item["arrival_time"] <= now:
                        out.append(item)
                    else:
                        heapq.heappush(self._held,
                                       (item["arrival_time"], next(self._order), item))
            while self._held and self._held[0][0] <= now:
                out.append(heapq.heappop(self._held)[2])
            return out
