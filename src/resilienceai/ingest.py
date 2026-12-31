"""Ingestion: read events, reject malformed ones with a reason, remove duplicates.

The same functions serve files, experiments and small live batches, so what is tested
here is what runs everywhere.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from .schema import COLUMNS, IDENTITY_FIELDS, NUMERIC_FIELDS, SOURCES

_DTYPES = {c: "string" for c in COLUMNS if c not in NUMERIC_FIELDS}


@dataclass
class IngestResult:
    events: pd.DataFrame      # valid, first copy only, in arrival order
    rejected: pd.DataFrame    # quarantined rows plus a "reason" column
    duplicates: pd.DataFrame  # later copies of an event_id already seen


def read_events(path: str | Path) -> pd.DataFrame:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Event file not found: {path}")
    try:
        frame = pd.read_csv(path, dtype=_DTYPES)
    except pd.errors.EmptyDataError as exc:
        raise ValueError(f"Event file is empty: {path}") from exc
    missing = [c for c in COLUMNS if c not in frame.columns]
    if missing:
        raise ValueError(f"{path} is missing columns: {missing}")
    return frame[COLUMNS]


def read_labels(path: str | Path) -> pd.DataFrame:
    return pd.read_csv(path, dtype="string")


def ingest(raw: pd.DataFrame, max_age: float, clock_skew: float) -> IngestResult:
    """Validate and de-duplicate. Never raises on bad *rows*; they are returned as rejected."""
    missing = [c for c in COLUMNS if c not in raw.columns]
    if missing:
        raise ValueError(f"Events are missing columns: {missing}")
    frame = raw[COLUMNS].copy()

    # A non-numeric measurement ("status": "oops") becomes a gap, not a crash.
    for column in NUMERIC_FIELDS:
        frame[column] = pd.to_numeric(frame[column], errors="coerce").astype("float64")
    for column in ("status", "bytes_out", "latency_ms"):
        frame.loc[frame[column] < 0, column] = float("nan")

    reason = pd.Series("", index=frame.index, dtype=object)

    def reject(mask: pd.Series, why: str) -> None:
        reason[mask & (reason == "")] = why

    for column in IDENTITY_FIELDS:
        reject(frame[column].isna(), f"missing {column}")
    reject(~frame["source"].isin(SOURCES), "unknown source")
    age = frame["arrival_time"] - frame["event_time"]
    reject(age < -clock_skew, "event_time is in the future")
    reject(age > max_age, "event is too old")

    bad = reason != ""
    rejected = frame[bad].assign(reason=reason[bad])
    # Stable sort: ties keep their original order, so results are reproducible.
    valid = frame[~bad].sort_values("arrival_time", kind="stable")
    is_copy = valid.duplicated("event_id", keep="first")
    return IngestResult(
        events=valid[~is_copy].reset_index(drop=True),
        rejected=rejected.reset_index(drop=True),
        duplicates=valid[is_copy].reset_index(drop=True),
    )
