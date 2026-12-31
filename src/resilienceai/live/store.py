"""SQLite storage for one live session. Values always travel as bound parameters."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

from ..features import FEATURE_NAMES

_EVENT_COLUMNS = ["event_id", "source", "event_time", "arrival_time", "client_id", "path", "status",
                  "bytes_out", "latency_ms", "username", "outcome"]

_SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS events (
  row INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT, source TEXT, event_time REAL,
  arrival_time REAL, client_id TEXT, path TEXT, status REAL, bytes_out REAL, latency_ms REAL,
  username TEXT, outcome TEXT, window INTEGER, handling TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_live_events ON events (client_id, window);
CREATE TABLE IF NOT EXISTS decisions (
  client_id TEXT, window INTEGER, observed INTEGER, verdict_conventional TEXT,
  verdict_phase1_aware TEXT, verdict_confidence TEXT, verdict_hybrid TEXT, reason TEXT,
  grouped INTEGER, model TEXT, margin REAL, completeness REAL, score_hybrid REAL,
  score_random_forest REAL, score_isolation_forest REAL, score_statistical_baseline REAL,
  features TEXT, PRIMARY KEY (client_id, window));
CREATE INDEX IF NOT EXISTS idx_live_decisions ON decisions (window);
CREATE TABLE IF NOT EXISTS windows (window INTEGER PRIMARY KEY, body TEXT NOT NULL);
"""

_DECISION_COLUMNS = ["client_id", "window", "observed", "verdict_conventional",
                     "verdict_phase1_aware", "verdict_confidence", "verdict_hybrid", "reason",
                     "grouped", "model", "margin", "completeness", "score_hybrid",
                     "score_random_forest", "score_isolation_forest",
                     "score_statistical_baseline"]


class LiveStore:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        with closing(self._connect()) as db, db:
            db.executescript(_SCHEMA)
        self.clear()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def clear(self) -> None:
        with closing(self._connect()) as db, db:
            for name in ("events", "decisions", "windows"):
                db.execute(f"DELETE FROM {name}")

    def add_events(self, frame: pd.DataFrame, handling: str, window_seconds: float) -> None:
        if frame.empty:
            return
        frame = frame.reindex(columns=[*_EVENT_COLUMNS, "reason"])
        window = (pd.to_numeric(frame["event_time"], errors="coerce") // window_seconds)
        rows = []
        for values, w, why in zip(_rows(frame[_EVENT_COLUMNS]), window, frame["reason"],
                                  strict=True):
            rows.append((*values, None if pd.isna(w) else int(w),
                         f"rejected: {why}" if handling == "rejected" else handling))
        marks = ",".join("?" * (len(_EVENT_COLUMNS) + 2))
        with closing(self._connect()) as db, db:
            db.executemany(f"INSERT INTO events ({','.join(_EVENT_COLUMNS)},window,handling) "
                           f"VALUES ({marks})", rows)

    def add_window(self, body: dict, clients: pd.DataFrame) -> None:
        clients = clients.reset_index()
        features = [json.dumps({k: None if pd.isna(v) else float(v) for k, v in r.items()})
                    for r in clients[FEATURE_NAMES].to_dict("records")]
        frame = clients[_DECISION_COLUMNS].copy()
        frame["observed"], frame["grouped"] = (frame["observed"].astype(int),
                                               frame["grouped"].astype(int))
        rows = [(*values, f) for values, f in zip(_rows(frame), features, strict=True)]
        marks = ",".join("?" * (len(_DECISION_COLUMNS) + 1))
        with closing(self._connect()) as db, db:
            db.executemany(f"INSERT OR REPLACE INTO decisions ({','.join(_DECISION_COLUMNS)},"
                           f"features) VALUES ({marks})", rows)
            db.execute("INSERT OR REPLACE INTO windows VALUES (?,?)",
                       (body["window"], json.dumps(body)))

    # --- queries --------------------------------------------------------------------------
    def windows(self, limit: int) -> list[dict]:
        rows = self._all("SELECT body FROM windows ORDER BY window DESC LIMIT ?", (limit,))
        return [json.loads(r["body"]) for r in reversed(rows)]

    def window(self, index: int) -> dict | None:
        rows = self._all("SELECT body FROM windows WHERE window = ?", (index,))
        return json.loads(rows[0]["body"]) if rows else None

    def events(self, source=None, client=None, verdict=None, search=None, limit=100,
               before_row=None, decided=False) -> list[dict]:
        where, values = [], []
        for clause, value in (("e.source = ?", source), ("e.client_id = ?", client),
                              ("d.verdict_hybrid = ?", verdict), ("e.row < ?", before_row)):
            if value is not None:
                where.append(clause)
                values.append(value)
        if decided:
            where.append("d.verdict_hybrid IS NOT NULL")
        if search:
            escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            columns = ("e.client_id", "e.path", "e.username", "e.outcome", "e.event_id",
                       "CAST(e.status AS TEXT)")
            where.append("(" + " OR ".join(f"{c} LIKE ? ESCAPE '\\'" for c in columns) + ")")
            values.extend([f"%{escaped}%"] * len(columns))
        sql = ("SELECT e.*, d.verdict_hybrid AS verdict, d.score_hybrid AS score, d.reason, "
               "d.model FROM events e LEFT JOIN decisions d "
               "ON d.client_id = e.client_id AND d.window = e.window "
               + (f"WHERE {' AND '.join(where)} " if where else "") + "ORDER BY e.row DESC LIMIT ?")
        return [dict(r) for r in self._all(sql, (*values, limit))]

    def decisions(self, verdict=None, client=None, reviewable=False, limit=100) -> list[dict]:
        where, values = [], []
        if verdict:
            where.append("verdict_hybrid = ?")
            values.append(verdict)
        if client:
            where.append("client_id = ?")
            values.append(client)
        if reviewable:
            where.append("grouped = 0 AND verdict_hybrid != 'NORMAL'")
        sql = (f"SELECT {','.join(_DECISION_COLUMNS)} FROM decisions "
               + (f"WHERE {' AND '.join(where)} " if where else "")
               + "ORDER BY window DESC, margin DESC, client_id LIMIT ?")
        return [dict(r) for r in self._all(sql, (*values, limit))]

    def decision(self, client: str, window: int) -> dict | None:
        rows = self._all("SELECT * FROM decisions WHERE client_id = ? AND window = ?",
                         (client, window))
        if not rows:
            return None
        return {**dict(rows[0]), "features": json.loads(rows[0]["features"])}

    def related_events(self, client: str, window: int, limit: int = 200) -> list[dict]:
        return [dict(r) for r in self._all(
            "SELECT * FROM events WHERE client_id = ? AND window BETWEEN ? AND ? "
            "ORDER BY event_time LIMIT ?", (client, window - 1, window + 1, limit))]

    def _all(self, sql: str, values: tuple) -> list[sqlite3.Row]:
        with closing(self._connect()) as db:
            return db.execute(sql, values).fetchall()


def _rows(frame: pd.DataFrame) -> list[tuple]:
    clean = frame.astype(object).where(frame.notna(), None)
    return list(clean.itertuples(index=False, name=None))
