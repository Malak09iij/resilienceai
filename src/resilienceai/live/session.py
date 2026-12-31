"""One live laboratory session: traffic -> service -> collector -> gate -> engine -> storage."""

from __future__ import annotations

import logging
import random
import threading
import time

import pandas as pd

from ..decision import INSUFFICIENT, NORMAL, SUSPICIOUS
from ..engine import POLICIES, StreamEngine
from ..lab.service import LabService
from ..lab.traffic import ATTACK_KINDS, Client, GroundTruth, plan_session
from ..schema import COLUMNS
from .clock import LabClock
from .gate import FaultGate, FaultSettings
from .scorekeeper import Scorekeeper
from .store import LiveStore

log = logging.getLogger("resilienceai.live")

LOOP_SECONDS = 0.25
SETTLE_SECONDS = 0.3   # let events stamped just before a deadline reach the engine first
IDLE, RUNNING, PAUSED, FINISHED, FAILED = "idle", "running", "paused", "finished", "failed"


class LabError(ValueError):
    """The request makes no sense in the current session state."""


class LiveClient(Client):
    """The Phase 1 client, but it follows the laboratory clock and can be told to attack."""

    def __init__(self, port: int, spec: dict, seed: int, clock: LabClock,
                 stop: threading.Event, scorekeeper: Scorekeeper):
        super().__init__(port, spec["client_id"], spec["profile"], f"{seed}-{spec['client_id']}",
                         float("inf"), GroundTruth(), spec["campaigns"])
        self._clock, self._stop_event, self._score = clock, stop, scorekeeper
        self.manual: tuple[float, float, str] | None = None

    def run(self) -> None:
        self._pause(1.0)
        behave = getattr(self, f"_{self.profile}")
        while not self._stop_event.is_set():
            now = self._clock()
            plans = [self.manual] if self.manual else []
            active = next((c for c in [*plans, *self.campaigns] if c[0] <= now < c[1]), None)
            if active:
                self._attack = (f"{self.client_id}@{active[0]:.0f}", active[2])
                getattr(self, f"_attack_{active[2]}")()
            else:
                self._attack = None
                behave()
        self._conn.close()

    def _send(self, method, path, payload=None) -> None:
        while self._clock.paused and not self._stop_event.is_set():
            time.sleep(0.05)
        if self._stop_event.is_set():
            return
        self._score.request_sent(self.client_id, self._clock(),
                                 self._attack[1] if self._attack else None)
        super()._send(method, path, payload)

    def _pause(self, mean: float) -> None:
        wait = min(self.rng.expovariate(1 / mean), mean * 5)
        self._stop_event.wait(wait)


class LiveSession:
    """Owns every thread of the laboratory. All public methods are safe to call from the API."""

    def __init__(self, models, config: dict, store: LiveStore, max_minutes: float) -> None:
        self._models, self._config, self._store = models, config, store
        self.window = config["pipeline"]["window_seconds"]
        self.max_seconds = max_minutes * 60
        self._lock = threading.RLock()
        self._clear()

    def _clear(self) -> None:
        self.state, self.error = IDLE, None
        self._clock: LabClock | None = None
        self._service: LabService | None = None
        self._clients: list[LiveClient] = []
        self._stop = threading.Event()
        self._loop: threading.Thread | None = None
        self._gate = FaultGate()
        self._fault_since_window = False
        self.scorekeeper = Scorekeeper(self.window)
        self._engine: StreamEngine | None = None
        self._totals = {"received": 0, "duplicates": 0, "rejected": 0}
        self._last: dict | None = None
        self._rate: list[tuple[float, int]] = []
        self._fault_log: list[dict] = []

    # --- controls --------------------------------------------------------------------------
    def start(self, suspicious_background: bool = True, seed: int | None = None) -> None:
        with self._lock:
            if self.state in (RUNNING, PAUSED):
                raise LabError("A session is already in progress. Reset it first.")
            self._shutdown()
            self._clear()
            self._store.clear()
            seed = random.randrange(10_000, 99_999) if seed is None else seed
            self._clock = LabClock()
            self._gate = FaultGate(seed)
            self._engine = StreamEngine(self._models, self._config)
            self._service = LabService(clock=self._clock)
            self._service.start()
            c = self._config["capture"]
            plan = plan_session(seed, self.max_seconds, list(ATTACK_KINDS), c["n_browsers"],
                                c["n_attackers"])
            for spec in plan:
                spec["can_attack"] = bool(spec["campaigns"])
                if not suspicious_background:
                    spec["campaigns"] = []
            self._clients = [LiveClient(self._service.port, spec, seed, self._clock, self._stop,
                                        self.scorekeeper) for spec in plan]
            self._attackers = [c for c, s in zip(self._clients, plan, strict=True)
                               if s["can_attack"]]
            for client in self._clients:
                client.start()
            self.state = RUNNING
            self._loop = threading.Thread(target=self._run, daemon=True)
            self._loop.start()

    def pause(self) -> None:
        with self._lock:
            self._require(RUNNING)
            self._clock.pause()
            self.state = PAUSED

    def resume(self) -> None:
        with self._lock:
            self._require(PAUSED)
            self._clock.resume()
            self.state = RUNNING

    def reset(self) -> None:
        with self._lock:
            self._shutdown()
            self._clear()
            self._store.clear()

    def set_faults(self, settings: FaultSettings) -> None:
        with self._lock:
            self._require(RUNNING, PAUSED)
            self._gate.configure(settings)
            self._fault_since_window |= settings.active
            self._fault_log.append({"at": round(self._clock(), 1), **settings.to_dict()})

    def launch_attack(self, kind: str, seconds: float) -> dict:
        if kind not in ATTACK_KINDS:
            raise LabError(f"Unknown activity '{kind}'.")
        with self._lock:
            self._require(RUNNING)
            now = self._clock()
            free = [c for c in self._attackers if not (c.manual and c.manual[1] > now)]
            if not free:
                raise LabError("Every simulated attacker is busy. Wait for one to finish.")
            # Prefer an idle client; otherwise this request replaces its scheduled activity.
            free.sort(key=lambda c: any(a <= now < b for a, b, _ in c.campaigns))
            free[0].manual = (now, now + seconds, kind)
            return {"client_id": free[0].client_id, "kind": kind, "until": round(now + seconds, 1)}

    def _require(self, *states: str) -> None:
        if self.state not in states:
            raise LabError(f"This needs a session that is {' or '.join(states)}; "
                           f"it is {self.state}.")

    def _shutdown(self) -> None:
        self._stop.set()
        if self._loop and self._loop is not threading.current_thread():
            self._loop.join(timeout=5)
        for client in self._clients:
            client.join(timeout=2)
        if self._service:
            self._service.stop()
            self._service = None

    # --- processing loop ----------------------------------------------------------------------
    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                self._step()
                if self._clock() >= self.max_seconds:
                    self._finish()
                    return
                self._stop.wait(LOOP_SECONDS)
        except Exception as error:  # surface the failure instead of freezing silently
            log.exception("Live processing stopped")
            self.state, self.error = FAILED, f"Processing stopped: {type(error).__name__}"
            self._stop.set()

    def _finish(self) -> None:
        self._stop.set()
        self._clock.pause()
        self.state = FINISHED

    def _step(self) -> None:
        now = self._clock()
        collected = self._service.drain()
        batch = self._gate.pass_through(collected, now)
        if batch:
            result = self._engine.add(pd.DataFrame(batch, columns=COLUMNS))
            self._store.add_events(result.events, "accepted", self.window)
            self._store.add_events(result.duplicates, "duplicate", self.window)
            self._store.add_events(result.rejected, "rejected", self.window)
            self._totals["received"] += len(batch)
            self._totals["duplicates"] += len(result.duplicates)
            self._totals["rejected"] += len(result.rejected)
        self._rate = [(t, n) for t, n in [*self._rate, (now, len(batch))] if t > now - 5]
        for r in self._engine.advance(now - SETTLE_SECONDS):
            self._fault_since_window |= self._gate.settings.active
            body = {
                "window": r.window, "start": r.start, "end": r.end, "decided_at": r.decided_at,
                "states": r.states, "readings": r.readings, "event_counts": r.event_counts,
                "processing_ms": round(r.processing_ms, 1),
                "fault_active": self._fault_since_window,
                "clients": len(r.clients), "clients_scored": int(r.clients["observed"].sum()),
                "verdicts": {p: {v: int((r.clients[f"verdict_{p}"] == v).sum())
                                 for v in (NORMAL, SUSPICIOUS, INSUFFICIENT)} for p in POLICIES},
                "grouped": int(r.clients["grouped"].sum()),
                "detector_alerts": {n: int((r.clients[f"score_{n}"] >= d.threshold_).sum())
                                    for n, d in self._models.detectors.items()},
            }
            self._store.add_window(body, r.clients)
            self.scorekeeper.window_decided(r.window, r.clients, self._fault_since_window)
            body["delay_ms"] = round((self._clock() - r.decided_at) * 1000)
            self._last = body
            self._fault_since_window = self._gate.settings.active

    # --- what the API shows ----------------------------------------------------------------------
    def snapshot(self) -> dict:
        clock, last = self._clock, self._last
        rate = self._rate
        span = max(rate[-1][0] - rate[0][0], 1.0) if len(rate) > 1 else 1.0
        engine = self._engine
        return {
            "state": self.state, "error": self.error,
            "traffic_origin": "live laboratory traffic from simulated clients",
            "elapsed": round(clock(), 1) if clock else 0.0, "max_seconds": self.max_seconds,
            "window_seconds": self.window,
            "events_per_second": round(sum(n for _, n in rate) / span, 1)
            if self.state == RUNNING else 0.0,
            "totals": {**self._totals, "dropped_by_fault": self._gate.dropped},
            "faults": self._gate.settings.to_dict(), "fault_log": self._fault_log[-20:],
            "last_window": last,
            "open_incidents": len(engine.incidents.active()) if engine else 0,
        }

    def incidents(self) -> list[dict]:
        return list(reversed(self._engine.incidents.history())) if self._engine else []
