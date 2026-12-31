"""SQLite persistence for ingested events and quarantined rows."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from .ingest import IngestResult
from .schema import COLUMNS

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY, source TEXT NOT NULL, event_time REAL NOT NULL,
    arrival_time REAL NOT NULL, client_id TEXT NOT NULL,
    path TEXT, status REAL, bytes_out REAL, latency_ms REAL, username TEXT, outcome TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_time ON events (event_time);
CREATE TABLE IF NOT EXISTS rejected (event_id TEXT, source TEXT, reason TEXT NOT NULL);
"""


class EventStore:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript(_SCHEMA)

    def save(self, result: IngestResult) -> int:
        """Insert events; returns how many were new. The primary key is a second line of
        defence against duplicates that arrive in different batches."""
        rows = _to_rows(result.events[COLUMNS])
        marks = ",".join("?" * len(COLUMNS))
        with closing(sqlite3.connect(self.path)) as db, db:
            before = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            db.executemany(
                f"INSERT OR IGNORE INTO events ({','.join(COLUMNS)}) VALUES ({marks})", rows)
            db.executemany("INSERT INTO rejected VALUES (?,?,?)",
                           _to_rows(result.rejected[["event_id", "source", "reason"]]))
            after = db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        return after - before

    def load(self) -> pd.DataFrame:
        with closing(sqlite3.connect(self.path)) as db:
            return pd.read_sql_query("SELECT * FROM events ORDER BY arrival_time, event_id", db)


def _to_rows(frame: pd.DataFrame) -> list[tuple]:
    clean = frame.astype(object).where(frame.notna(), None)
    return list(clean.itertuples(index=False, name=None))
