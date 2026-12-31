"""Run one capture session: start the service, let the clients loose, write the dataset."""

from __future__ import annotations

import time
from pathlib import Path

import pandas as pd

from ..schema import COLUMNS
from .service import LabService
from .traffic import ATTACK_KINDS, Client, GroundTruth, plan_session


def capture_session(out_dir: Path, name: str, seed: int, duration: float,
                    attack_kinds: list[str], n_browsers: int, n_attackers: int) -> dict:
    unknown = set(attack_kinds) - set(ATTACK_KINDS)
    if unknown:
        raise ValueError(f"Unknown attack kinds: {sorted(unknown)}")
    out_dir.mkdir(parents=True, exist_ok=True)
    service, truth = LabService(), GroundTruth()
    service.start()
    start = time.time()
    clients = [
        Client(service.port, spec["client_id"], spec["profile"], f"{seed}-{spec['client_id']}",
               start + duration, truth, spec["campaigns"])
        for spec in plan_session(seed, duration, attack_kinds, n_browsers, n_attackers)
    ]
    for client in clients:
        client.start()
    for client in clients:
        client.join(timeout=duration + 60)
    service.stop()

    events = pd.DataFrame(service.events, columns=COLUMNS)
    # Relative times keep the published dataset free of real-world timestamps.
    events["event_time"] = (events["event_time"] - start).round(4)
    events["arrival_time"] = (events["arrival_time"] - start).round(4)
    events = events.sort_values(["arrival_time", "event_time", "event_id"])
    labels = pd.DataFrame(truth.rows, columns=["request_id", "campaign", "attack_kind"])
    events.to_csv(out_dir / f"{name}.events.csv.gz", index=False)
    labels.sort_values("request_id").to_csv(out_dir / f"{name}.labels.csv.gz", index=False)
    return {"name": name, "events": len(events), "attack_requests": len(labels),
            "clients": len(clients), "failed_requests": sum(c.failures for c in clients)}
