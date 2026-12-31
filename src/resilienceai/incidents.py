"""Group widespread telemetry problems into a few source-level incidents.

If the gateway log dies, every client becomes unjudgeable for the same reason. That is one
problem for one person to fix, not thirty reviews every ten seconds. Grouping does not detect
anything and does not remove the affected clients from the metrics; it only changes how the
work reaches a human.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import pandas as pd

OK, DEGRADED, SILENT = "OK", "DEGRADED", "SILENT"


@dataclass
class Incident:
    id: int
    source: str
    state: str                    # worst state reached
    first_window: int
    first_problem_at: float       # start of the first bad window
    opened_at: float
    closed_at: float | None = None
    symptoms: dict[str, float] = field(default_factory=dict)  # worst reading per measurement
    withheld: int = 0             # client verdicts withheld because of this incident
    clients: list[str] = field(default_factory=list)


class IncidentTracker:
    def __init__(self, open_after: int, close_after: int):
        self.open_after, self.close_after = open_after, close_after
        self.incidents: list[Incident] = []
        self._bad: dict[str, int] = {}
        self._good: dict[str, int] = {}

    def active(self) -> dict[str, Incident]:
        return {i.source: i for i in self.incidents if i.closed_at is None}

    def history(self) -> list[dict]:
        return [asdict(i) for i in self.incidents]

    def update(self, window: int, length: float, now: float, states: dict[str, str],
               readings: dict, clients: pd.DataFrame) -> list[dict]:
        """Open, extend and close incidents. Returns those open during this window."""
        active = self.active()
        grouped = clients.index[clients["grouped"].to_numpy(dtype=bool)]
        for source, state in states.items():
            if state == OK:
                self._bad[source] = 0
                self._good[source] = self._good.get(source, 0) + 1
                if source in active and self._good[source] >= self.close_after:
                    active.pop(source).closed_at = now
                continue
            self._good[source] = 0
            self._bad[source] = self._bad.get(source, 0) + 1
            needed = 1 if state == SILENT else self.open_after
            if source not in active and self._bad[source] >= needed:
                first = window - self._bad[source] + 1
                incident = Incident(len(self.incidents) + 1, source, state, first,
                                    first * length, now)
                self.incidents.append(incident)
                active[source] = incident
            if source in active:
                incident = active[source]
                if state == SILENT:
                    incident.state = SILENT
                for name, value in readings[source].items():
                    incident.symptoms[name] = max(incident.symptoms.get(name, 0.0), value)
        # Attach grouped verdicts to the worst open incident, once.
        if active and len(grouped):
            owner = max(active.values(), key=lambda i: (i.state == SILENT, -i.id))
            owner.withheld += len(grouped)
            owner.clients = sorted(set(owner.clients) | set(grouped))
        return [asdict(i) for i in active.values()]
