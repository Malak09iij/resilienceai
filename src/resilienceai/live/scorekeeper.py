"""Ground truth for the live laboratory. The engine has no reference to this object.

The simulated clients report every request they send, including requests whose log records are
later lost. After the engine has decided a window, the scorekeeper compares.
"""

from __future__ import annotations

import threading

import numpy as np
import pandas as pd

from ..engine import POLICIES
from ..evaluate_phase2 import NO_VERDICT, measure


class Scorekeeper:
    def __init__(self, window: float) -> None:
        self._window = window
        self._lock = threading.Lock()
        self._truth: dict[tuple[str, int], str | None] = {}
        self._rows: list[dict] = []
        self._fault_seen = False

    def request_sent(self, client: str, at: float, attack: str | None) -> None:
        key = (client, int(at // self._window))
        with self._lock:
            self._truth[key] = attack or self._truth.get(key)

    def truth_for(self, client: str, window: int) -> dict:
        with self._lock:
            key = (client, window)
            return {"active": key in self._truth, "attack": self._truth.get(key)}

    def window_decided(self, window: int, clients: pd.DataFrame, fault_active: bool) -> None:
        self._fault_seen |= fault_active
        phase = "during" if fault_active else "after" if self._fault_seen else "before"
        with self._lock:
            truth = {c: a for (c, w), a in self._truth.items() if w == window}
            for client in set(truth) | set(clients.index):
                known = client in clients.index
                self._rows.append({
                    "window": window, "phase": phase, "is_attack": truth.get(client) is not None,
                    "grouped": bool(clients.at[client, "grouped"]) if known else False,
                    **{p: clients.at[client, f"verdict_{p}"] if known else NO_VERDICT
                       for p in POLICIES}})

    def report(self) -> list[dict]:
        with self._lock:
            table = pd.DataFrame(self._rows)
        out = []
        if table.empty:
            return out
        for phase in ("before", "during", "after"):
            part = table[table["phase"] == phase]
            if part.empty:
                continue
            hours = part["window"].nunique() * self._window / 3600
            for policy in POLICIES:
                grouped = part["grouped"].to_numpy() if policy == "hybrid" else None
                result = measure(part["is_attack"].to_numpy(), part[policy].to_numpy(), hours,
                                 grouped)
                out.append({"phase": phase, "policy": policy,
                            "windows": int(part["window"].nunique()),
                            **{k: None if isinstance(v, float) and np.isnan(v) else v
                               for k, v in result.items()}})
        return out
