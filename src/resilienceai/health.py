"""Telemetry health: is the input good enough to be believed?

This module never sees detector scores, labels or fault settings. It sees what a real
monitor would see: the events that have arrived so far.

Five measurements per source and window:
  missing_field_rate  share of expected measurement values that are blank
  late_rate           share of arrivals whose window had already been decided
  duplicate_rate      share of arrivals that repeat an event id
  volume_drop         how far below its normal volume the source is (0 = normal, 1 = nothing)
  silence_seconds     time since the source last delivered anything

A source is DEGRADED when any measurement exceeds its limit.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .features import add_window
from .ingest import IngestResult
from .schema import MEASUREMENT_FIELDS

MEASUREMENTS = ["missing_field_rate", "late_rate", "duplicate_rate", "volume_drop",
                "silence_seconds"]


def measure(result: IngestResult, n_windows: int, window: float, grace: float,
            typical_volume: dict[str, float]) -> pd.DataFrame:
    """One row for every (window, expected source), even if that source sent nothing at all.
    ``typical_volume`` names the expected sources and how many events each normally sends.
    Row w uses only events that arrived before window w is
    decided, i.e. before ``(w + 1) * window + grace``."""
    kept = add_window(result.events, window, grace)
    copies = result.duplicates
    decided_at = (np.arange(n_windows) + 1) * window + grace

    rows = []
    for source, volume in typical_volume.items():
        mine = kept[kept["source"] == source].sort_values("arrival_time", kind="stable")
        arrivals = mine["arrival_time"].to_numpy()
        # Which decision interval did each event arrive in?
        slot = np.searchsorted(decided_at, arrivals, side="left")
        blanks = mine[MEASUREMENT_FIELDS[source]].isna().mean(axis=1).to_numpy()
        late = ~mine["on_time"].to_numpy()
        n_arrived = _count(slot, n_windows)
        copy_times = copies.loc[copies["source"] == source, "arrival_time"].to_numpy()
        n_copies = _count(np.searchsorted(decided_at, copy_times, side="left"), n_windows)
        n_usable = _count(mine.loc[mine["on_time"], "window"].to_numpy(), n_windows)
        # Time of the latest arrival before each decision (0.0 = session start, if none yet).
        padded = np.concatenate([[0.0], arrivals])
        last_seen = padded[np.searchsorted(arrivals, decided_at, side="right")]
        rows.append(pd.DataFrame({
            "window": np.arange(n_windows),
            "source": source,
            "missing_field_rate": _ratio(_count(slot, n_windows, blanks), n_arrived),
            "late_rate": _ratio(_count(slot, n_windows, late), n_arrived),
            "duplicate_rate": _ratio(n_copies, n_arrived + n_copies),
            "volume_drop": np.clip(1 - n_usable / volume, 0, 1),
            "silence_seconds": decided_at - last_seen,
        }))
    return pd.concat(rows, ignore_index=True)


def _count(slots: np.ndarray, n: int, weights: np.ndarray | None = None) -> np.ndarray:
    slots = np.asarray(slots, dtype="int64")
    keep = (slots >= 0) & (slots < n)
    w = None if weights is None else np.asarray(weights, dtype="float64")[keep]
    return np.bincount(slots[keep], weights=w, minlength=n).astype("float64")


def _ratio(top: np.ndarray, bottom: np.ndarray) -> np.ndarray:
    """top / bottom, and 0 where nothing arrived (silence and volume cover that case)."""
    return np.divide(top, bottom, out=np.zeros_like(top), where=bottom > 0)


def typical_volumes(result: IngestResult, n_windows: int, window: float, grace: float,
                    expected_sources: list[str]) -> dict[str, float]:
    """Median events per window for each expected source, learned from clean training data."""
    frame = add_window(result.events, window, grace)
    volumes = {s: float(np.median(_count(frame.loc[frame["source"] == s, "window"].to_numpy(),
                                         n_windows)))
               for s in expected_sources}
    silent = [s for s, v in volumes.items() if v == 0]
    if silent:
        raise ValueError(f"Expected sources with no typical volume in training data: {silent}")
    return volumes


@dataclass
class HealthLimits:
    """limits[source][measurement] = highest acceptable reading."""

    limits: dict[str, dict[str, float]] = field(default_factory=dict)

    def assess(self, readings: pd.DataFrame) -> pd.DataFrame:
        """Return one row per window: ``degraded`` and human-readable ``reasons``."""
        reasons: dict[int, list[str]] = {int(w): [] for w in readings["window"].unique()}
        for source, limits in self.limits.items():
            mine = readings[readings["source"] == source]
            for name, limit in limits.items():
                breaches = mine.loc[mine[name] > limit, ["window", name]]
                for w, value in breaches.itertuples(index=False):
                    reasons[int(w)].append(f"{source}.{name}={value:.2f} (limit {limit:.2f})")
        return pd.DataFrame({
            "severity": self._severity(readings).reindex(list(reasons)).to_numpy(),
            "degraded": [bool(r) for r in reasons.values()],
            "reasons": ["; ".join(r) for r in reasons.values()],
        }, index=pd.Index(reasons, name="window")).sort_index()


    def _severity(self, readings: pd.DataFrame) -> pd.Series:
        """Worst reading in each window, as a multiple of its limit (above 1 = breached).
        Used only to rank windows when strategies are compared at equal coverage."""
        ratios = [readings.loc[readings["source"] == s, name]
                  / max(limit, 0.01) for s, limits in self.limits.items()
                  for name, limit in limits.items()]
        worst = pd.concat(ratios).groupby(level=0).max()
        return worst.groupby(readings["window"]).max()


def noise_floor_limits(clean: pd.DataFrame, quantile: float, silence_factor: float) -> HealthLimits:
    """The strictest sensible limits: anything beyond normal clean variation is a breach."""
    out = {}
    for source, mine in clean.groupby("source"):
        limits = {m: float(mine[m].quantile(quantile)) for m in MEASUREMENTS}
        limits["silence_seconds"] = float(mine["silence_seconds"].max()) * silence_factor
        out[str(source)] = limits
    return HealthLimits(out)
