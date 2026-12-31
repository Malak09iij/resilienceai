"""The streaming detection engine, used by BOTH the live laboratory and the experiments.

It receives telemetry events and the time. It has no parameter through which labels, fault
settings or a list of "true" clients could be passed in. Which clients to judge is worked out
from telemetry alone:

  observed   the client left usable events in this window
  expected   the client was active in every recent healthy window, but left nothing now,
             while a source is unhealthy

A client that was never seen, or only comes and goes, cannot be judged. The evaluation code
counts such cases as missed; the engine does not pretend to know about them.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .decision import INSUFFICIENT, NORMAL, SUSPICIOUS
from .features import extract_features
from .health import MEASUREMENTS
from .incidents import DEGRADED, OK, SILENT, IncidentTracker
from .ingest import IngestResult, ingest
from .schema import AUTH, COLUMNS, GATEWAY, MEASUREMENT_FIELDS

POLICIES = ("conventional", "phase1_aware", "confidence", "hybrid")

# Why the hybrid policy decided what it did.
REASONS = {
    "alert": "Score passed the alert threshold",
    "alert_fallback": "Alert from the backup model that uses only the remaining source",
    "borderline": "Score is too close to the alert threshold to call normal",
    "blind_field": "A field the detector needs is missing from all of this client's events",
    "source_silent": "This client's evidence should be in a source that is silent",
    "client_absent": "A steadily active client left no telemetry while a source is unhealthy",
    "normal": "Enough evidence, and the score is low",
}
GROUPED_REASONS = ("blind_field", "source_silent", "client_absent")


@dataclass
class HybridSettings:
    """Every number here is computed from validation data by phase2.py."""

    threshold: float
    fallback_threshold: dict[str, float]        # keyed by the source that is SILENT
    borderline_from: dict[str, float]           # keyed by OK / DEGRADED
    fallback_borderline_from: dict[str, float]  # keyed by the source that is SILENT
    essential: dict[str, bool]                  # does losing this source hide attacks?
    confidence_from: float                      # lower edge for the plain confidence policy


@dataclass
class WindowResult:
    window: int
    start: float
    end: float
    decided_at: float
    readings: dict[str, dict[str, float]]
    states: dict[str, str]
    clients: pd.DataFrame
    incidents: list[dict]
    event_counts: dict[str, int]
    processing_ms: float


@dataclass
class _Counters:
    arrived: dict = field(default_factory=dict)
    blanks: dict = field(default_factory=dict)
    late: dict = field(default_factory=dict)
    copies: dict = field(default_factory=dict)


class StreamEngine:
    def __init__(self, models, config: dict, with_all_detectors: bool = True):
        p, e = config["pipeline"], config["engine"]
        self.window, self.grace = p["window_seconds"], p["grace_seconds"]
        self._max_age, self._skew = p["max_event_age_seconds"], p["clock_skew_seconds"]
        self._silent_drop, self._roster_windows = e["silent_volume_drop"], e["roster_windows"]
        self._memory = e["dedupe_memory_seconds"]
        self._blind_min_events = e["blind_min_events"]
        self.models = models
        self.detectors = (models.detectors if with_all_detectors
                          else {"random_forest": models.detectors["random_forest"]})
        self.incidents = IncidentTracker(e["incident_open_after"], e["incident_close_after"])
        self.next_window = 0
        self._seen: dict[str, float] = {}
        self._buffer: list[pd.DataFrame] = []
        self._pending: list[IngestResult] = []     # batches not yet counted for health
        self._last_seen = dict.fromkeys(models.typical_volume, 0.0)
        self._recent: deque[frozenset] = deque(maxlen=self._roster_windows)

    # --- input --------------------------------------------------------------------------
    def add(self, raw: pd.DataFrame) -> IngestResult:
        """Validate and de-duplicate one batch, also against earlier batches."""
        result = ingest(raw, self._max_age, self._skew)
        repeated = result.events["event_id"].isin(self._seen.keys())
        result = IngestResult(
            events=result.events[~repeated].reset_index(drop=True),
            rejected=result.rejected,
            duplicates=pd.concat([result.duplicates, result.events[repeated]], ignore_index=True)
            if repeated.any() else result.duplicates)
        self._seen.update(zip(result.events["event_id"], result.events["arrival_time"],
                              strict=True))
        if len(result.events) or len(result.duplicates):
            self._pending.append(result)
        return result

    # --- output -------------------------------------------------------------------------
    def deadline(self, window: int) -> float:
        return (window + 1) * self.window + self.grace

    def advance(self, now: float) -> list[WindowResult]:
        """Decide every window whose deadline has passed."""
        results = []
        while self.deadline(self.next_window) <= now:
            results.append(self._decide(self.next_window))
            self.next_window += 1
        return results

    def _decide(self, w: int) -> WindowResult:
        began, deadline = time.perf_counter(), self.deadline(w)
        arrived, copies = self._take_arrivals(deadline)
        in_window = np.floor(arrived["event_time"] / self.window).astype("int64")
        self._buffer.append(arrived[in_window >= w])
        buffered = pd.concat(self._buffer, ignore_index=True)
        mine = np.floor(buffered["event_time"] / self.window).astype("int64") == w
        usable = buffered[mine]
        self._buffer = [buffered[~mine]]

        readings = self._measure(arrived, in_window, copies, usable, w, deadline)
        states = self._states(readings)
        table = extract_features(usable, self.window, self.grace).droplevel("window")
        clients = self._judge(table, usable, readings, states, w)
        incidents = self.incidents.update(w, self.window, deadline, states, readings, clients)
        if not incidents:  # nothing to group under: these become individual reviews
            clients["grouped"] = False
        # Only healthy windows teach us who is normally here. During a fault this memory stands
        # still; otherwise a long outage would make everyone "normally absent".
        if all(s == OK for s in states.values()):
            self._recent.append(frozenset(table.index))
        self._seen = {k: t for k, t in self._seen.items() if t > deadline - self._memory} \
            if w % 10 == 9 else self._seen
        counts = {s: int((arrived["source"] == s).sum()) for s in readings}
        counts["duplicates"] = len(copies)
        return WindowResult(w, w * self.window, (w + 1) * self.window, deadline, readings, states,
                            clients, incidents, counts, (time.perf_counter() - began) * 1000)

    def _take_arrivals(self, deadline: float) -> tuple[pd.DataFrame, pd.DataFrame]:
        """Split off what had arrived by the deadline; keep the rest for the next window."""
        if not self._pending:
            # An empty batch with proper column types, so later arithmetic still works.
            empty = ingest(pd.DataFrame(columns=COLUMNS), self._max_age, self._skew).events
            return empty, empty
        events = pd.concat([r.events for r in self._pending], ignore_index=True)
        copies = pd.concat([r.duplicates for r in self._pending], ignore_index=True)
        now, copies_now = events["arrival_time"] <= deadline, copies["arrival_time"] <= deadline
        later = IngestResult(events[~now], pd.DataFrame(), copies[~copies_now])
        self._pending = [later] if len(later.events) or len(later.duplicates) else []
        return events[now], copies[copies_now]

    # --- telemetry health (same five definitions as Phase 1) --------------------------------
    def _measure(self, arrived, in_window, copies, usable, w, deadline) -> dict:
        readings = {}
        for source, volume in self.models.typical_volume.items():
            here = (arrived["source"] == source).to_numpy()
            n, n_copies = int(here.sum()), int((copies["source"] == source).sum())
            if n:
                self._last_seen[source] = float(arrived["arrival_time"][here].max())
            fields = arrived.loc[here, MEASUREMENT_FIELDS[source]]
            on_time = (usable["source"] == source).sum()
            readings[source] = {
                "missing_field_rate": float(fields.isna().to_numpy().mean()) if n else 0.0,
                "late_rate": float((in_window[here] < w).mean()) if n else 0.0,
                "duplicate_rate": n_copies / (n + n_copies) if n + n_copies else 0.0,
                "volume_drop": float(np.clip(1 - on_time / volume, 0, 1)),
                "silence_seconds": deadline - self._last_seen[source],
            }
        return readings

    def _states(self, readings: dict) -> dict[str, str]:
        states = {}
        for source, values in readings.items():
            limits = self.models.limits.limits[source]
            if (values["silence_seconds"] > limits["silence_seconds"]
                    or values["volume_drop"] >= self._silent_drop):
                states[source] = SILENT
            elif any(values[m] > limits[m] for m in MEASUREMENTS):
                states[source] = DEGRADED
            else:
                states[source] = OK
        return states

    # --- which clients, and what do we say about them? ----------------------------------------
    def _expected(self) -> frozenset:
        """Historical normal behaviour: clients seen in every one of the last healthy windows."""
        if len(self._recent) < self._roster_windows:
            return frozenset()
        return frozenset.intersection(*self._recent)

    def _judge(self, table, usable, readings, states, w) -> pd.DataFrame:
        unhealthy = any(s != OK for s in states.values())
        absent = sorted(self._expected() - set(table.index)) if unhealthy else []
        index = pd.Index([*table.index, *absent], name="client_id", dtype=object)
        out = pd.DataFrame(index=index)
        out["window"] = w
        out["observed"] = index.isin(table.index)
        for name, detector in self.detectors.items():
            out[f"score_{name}"] = detector.score(table).reindex(index)
        evidence = client_evidence(usable, self._blind_min_events).reindex(index)
        out["completeness"] = evidence["completeness"].astype(float).fillna(0.0)

        m, s = self.models, self.models.settings
        rf = out["score_random_forest"]
        rf_alert = (rf >= m.detectors["random_forest"].threshold_).to_numpy()
        # Baselines keep their original behaviour, including its flaw: no score means NORMAL.
        out["verdict_conventional"] = np.where(rf_alert, SUSPICIOUS, NORMAL)
        out["verdict_phase1_aware"] = np.where(
            rf_alert, SUSPICIOUS, INSUFFICIENT if unhealthy else NORMAL)
        out["verdict_confidence"] = np.select(
            [rf_alert, (rf >= s.confidence_from).to_numpy()], [SUSPICIOUS, INSUFFICIENT], NORMAL)
        out["severity"] = max(
            readings[src][k] / max(limit, 0.01)
            for src, limits in m.limits.limits.items() for k, limit in limits.items())
        self._hybrid(out, table, states, evidence)
        return out.join(table)

    def _hybrid(self, out: pd.DataFrame, table: pd.DataFrame, states: dict,
                evidence: pd.DataFrame) -> None:
        m, s = self.models, self.models.settings
        main = m.main.score(table).reindex(out.index)
        out["score_hybrid"], out["model"] = main, "full"
        alert = (main >= s.threshold).to_numpy(copy=True)
        reason = np.where(alert, "alert", "normal").astype(object)
        # How close each score is to its own threshold (1.0 = at the threshold).
        out["margin"] = main / s.threshold

        silent = [src for src, state in states.items() if state == SILENT]
        band = s.borderline_from[OK if all(v == OK for v in states.values()) else DEGRADED]
        borderline = (main >= band).to_numpy(copy=True)

        if len(silent) == 1:
            lost = silent[0]
            backup = m.fallback[lost].score(usable_by_fallback(table, lost)).reindex(out.index)
            limit = s.fallback_threshold[lost]
            by_backup = (backup >= limit).to_numpy() & ~alert
            borderline |= (backup >= s.fallback_borderline_from[lost]).to_numpy()
            reason[by_backup] = "alert_fallback"
            alert |= by_backup
            better = ((backup / limit) > out["margin"].fillna(-1)).to_numpy()
            out.loc[better, "score_hybrid"] = backup[better]
            out.loc[better, "model"] = f"{AUTH if lost == GATEWAY else GATEWAY}_only"
            out.loc[better, "margin"] = (backup / limit)[better]

        observed = out["observed"].to_numpy()
        # Every client's evidence is in the gateway log, but the auth log only concerns clients
        # that used the login page. The gateway log still tells us who did.
        hidden = np.zeros(len(out), dtype=bool)
        if GATEWAY in silent and s.essential[GATEWAY]:
            hidden[:] = True
        elif AUTH in silent and s.essential[AUTH]:
            hidden = evidence["used_login"].astype("boolean").fillna(True).to_numpy(dtype=bool)
        blind = evidence["blind"].astype("boolean").fillna(False).to_numpy(dtype=bool)
        open_cases = ~alert
        for mask, why in (  # weakest claim first; later rows overwrite earlier ones
            (blind, "blind_field"),
            (hidden, "source_silent"),
            (borderline, "borderline"),
            (~observed, "client_absent"),
        ):
            reason[open_cases & mask] = why
        # Safety net: a missing score must never end up as NORMAL.
        reason[(reason == "normal") & out["score_hybrid"].isna().to_numpy()] = "client_absent"
        out["reason"] = reason
        out["verdict_hybrid"] = np.select(
            [alert, reason == "normal"], [SUSPICIOUS, NORMAL], INSUFFICIENT)
        out["grouped"] = np.isin(reason, GROUPED_REASONS)


def usable_by_fallback(table: pd.DataFrame, lost: str) -> pd.DataFrame:
    """Blank the lost source's features and keep only clients the other source can describe."""
    keep = table["requests"] > 0 if lost == AUTH else table["login_attempts"] > 0
    out = table[keep].copy()
    out[SOURCE_FEATURES[lost]] = np.nan
    return out


SOURCE_FEATURES = {
    GATEWAY: ["requests", "client_errors", "client_error_rate", "not_found", "distinct_paths",
              "log_bytes", "mean_latency_ms"],
    AUTH: ["login_attempts", "login_failures", "login_failure_rate", "distinct_usernames"],
}


def client_evidence(events: pd.DataFrame, min_events: int = 3) -> pd.DataFrame:
    """What this client's own events can and cannot support.

    completeness  share of the measurement values that are present (shown to analysts)
    blind         at least ``min_events`` events should carry status, bytes or login outcome, but
                  not one does, so the features built on it are filled-in guesses
    used_login    the gateway saw this client on /login, or lost the path and cannot say
    """
    known = pd.Series(0.0, index=events.index)
    expected = pd.Series(0.0, index=events.index)
    for source, fields in MEASUREMENT_FIELDS.items():
        here = events["source"] == source
        known[here] = events.loc[here, fields].notna().sum(axis=1).astype(float)
        expected[here] = float(len(fields))
    client = events["client_id"]
    sums = pd.DataFrame({"c": client, "k": known, "e": expected}).groupby("c").sum()
    out = pd.DataFrame({"completeness": sums["k"] / sums["e"]})
    gateway, auth = events["source"] == GATEWAY, events["source"] == AUTH
    out["blind"] = False
    for here, name in ((gateway, "status"), (gateway, "bytes_out"), (auth, "outcome")):
        values = events.loc[here, name].groupby(client[here])
        lost = (values.size() >= min_events) & (values.count() == 0)
        out["blind"] |= lost.reindex(out.index).astype("boolean").fillna(False).astype(bool)
    path = events.loc[gateway, "path"]
    login = ((path == "/login").astype("boolean").fillna(True) | path.isna()).astype(bool)
    out["used_login"] = login.groupby(client[gateway]).any().reindex(out.index)
    return out


def replay(raw: pd.DataFrame, models, config: dict, n_windows: int,
           with_all_detectors: bool = False) -> tuple[pd.DataFrame, list[WindowResult], list[dict]]:
    """Feed a recording through the live engine in arrival order. No labels are involved."""
    engine = StreamEngine(models, config, with_all_detectors)
    raw = raw.sort_values("arrival_time", kind="stable")
    arrival = raw["arrival_time"].to_numpy(dtype=float)
    windows, position = [], 0
    for w in range(n_windows):
        deadline = engine.deadline(w)
        end = int(np.searchsorted(arrival, deadline, side="right"))
        engine.add(raw.iloc[position:end])
        position = end
        windows.extend(engine.advance(deadline))
    clients = pd.concat([r.clients.reset_index() for r in windows], ignore_index=True)
    return clients, windows, engine.incidents.history()
