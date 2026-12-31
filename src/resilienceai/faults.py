"""Controlled fault injection for *recorded or local* telemetry.

A fault is a pure function: (events, spec) -> damaged copy. It works on data frames only, so
it cannot reach a network. The same spec and seed always produce the same damage.

"intensity" is a share between 0 and 1:
  missing_records  share of events lost
  missing_fields   share of measurement values blanked
  delayed_events   share of events delivered 5-30 s late (which also reorders them)
  duplicates       share of events delivered twice
  source_outage    share of the fault period during which one source is silent
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .schema import MEASUREMENT_FIELDS, SOURCES

DELAY_RANGE_SECONDS = (5.0, 30.0)


@dataclass(frozen=True)
class FaultSpec:
    fault: str
    intensity: float
    start: float
    end: float
    seed: int = 0
    source: str | None = None  # None = every source

    def __post_init__(self) -> None:
        if self.fault not in FAULTS:
            raise ValueError(f"Unknown fault '{self.fault}'. Choose from {sorted(FAULTS)}")
        if not 0 <= self.intensity <= 1:
            raise ValueError(f"intensity must be between 0 and 1, got {self.intensity}")
        if not self.end > self.start:
            raise ValueError("fault end must be after its start")
        if self.source is not None and self.source not in SOURCES:
            raise ValueError(f"Unknown source '{self.source}'. Choose from {list(SOURCES)}")
        if self.fault == "source_outage" and self.source is None:
            raise ValueError("source_outage needs a source")


def inject(events: pd.DataFrame, spec: FaultSpec) -> pd.DataFrame:
    frame = events.reset_index(drop=True).copy()
    active = frame["event_time"].between(spec.start, spec.end, inclusive="left")
    if spec.source:
        active &= frame["source"] == spec.source
    rng = np.random.default_rng(spec.seed)
    damaged = FAULTS[spec.fault](frame, active, spec, rng)
    return damaged.sort_values("arrival_time", kind="stable").reset_index(drop=True)


def _missing_records(frame, active, spec, rng):
    return frame[~(active & (rng.random(len(frame)) < spec.intensity))]


def _missing_fields(frame, active, spec, rng):
    for source, fields in MEASUREMENT_FIELDS.items():
        for field in fields:
            lost = active & (frame["source"] == source) & (rng.random(len(frame)) < spec.intensity)
            frame.loc[lost, field] = None
    return frame


def _delayed_events(frame, active, spec, rng):
    late = active & (rng.random(len(frame)) < spec.intensity)
    delay = rng.uniform(*DELAY_RANGE_SECONDS, len(frame))
    frame.loc[late, "arrival_time"] += delay[late]
    return frame


def _duplicates(frame, active, spec, rng):
    copies = frame[active & (rng.random(len(frame)) < spec.intensity)].copy()
    copies["arrival_time"] += rng.uniform(0, 2, len(copies))
    return pd.concat([frame, copies], ignore_index=True)


def _source_outage(frame, active, spec, rng):
    # The block sits at the start of the fault period; no randomness is needed.
    outage_end = spec.start + spec.intensity * (spec.end - spec.start)
    return frame[~(active & (frame["event_time"] < outage_end))]


FAULTS: dict[str, Callable] = {
    "missing_records": _missing_records,
    "missing_fields": _missing_fields,
    "delayed_events": _delayed_events,
    "duplicates": _duplicates,
    "source_outage": _source_outage,
}
