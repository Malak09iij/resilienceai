"""Small hand-made sessions so the tests are fast and do not depend on the real dataset."""

import copy
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from resilienceai.config import load_config
from resilienceai.features import ground_truth_units
from resilienceai.schema import AUTH, COLUMNS, GATEWAY
from resilienceai.training import Session, train

ROOT = Path(__file__).resolve().parents[1]


def gateway(event_id, t, client="c1", path="/", status=200.0, arrival=None, **extra):
    return {"event_id": event_id, "source": GATEWAY, "event_time": t,
            "arrival_time": t + 0.05 if arrival is None else arrival, "client_id": client,
            "path": path, "status": status, "bytes_out": 1000.0, "latency_ms": 1.0, **extra}


def auth(event_id, t, client="c1", username="user001", outcome="failure", arrival=None):
    return {"event_id": event_id, "source": AUTH, "event_time": t,
            "arrival_time": t + 0.05 if arrival is None else arrival, "client_id": client,
            "username": username, "outcome": outcome}


def frame(rows):
    return pd.DataFrame(rows, columns=COLUMNS)


def make_session(name: str, seed: int, duration: int = 300, clients: int = 10) -> Session:
    """Benign browsing for everyone, plus an obvious login attack by client 0."""
    rng = np.random.default_rng(seed)
    rows, labels, n = [], [], 0
    for c in range(clients):
        client = f"{name}-c{c}"
        t = rng.uniform(0, 2)
        while t < duration:
            attacking = c == 0 and (t // 50) % 2 == 1
            rid = f"{client}-{n}"
            n += 1
            if attacking or rng.random() < 0.15:
                ok = not attacking and rng.random() < 0.8
                rows.append(auth(f"auth-{rid}", t, client,
                                 outcome="success" if ok else "failure"))
                rows.append(gateway(f"gw-{rid}", t, client, "/login", 200.0 if ok else 401.0))
            else:
                rows.append(gateway(f"gw-{rid}", t, client, f"/p{rng.integers(5)}"))
            if attacking:
                labels.append((rid, f"{client}@{t // 50}", "brute_force"))
            t += rng.exponential(0.4 if attacking else 1.5)
    raw = frame(rows).sort_values("arrival_time").reset_index(drop=True)
    truth = pd.DataFrame(labels, columns=["request_id", "campaign", "attack_kind"])
    n_windows = duration // 10
    units = ground_truth_units(raw, truth, 10)
    return Session(name, raw, units[units.index.get_level_values("window") < n_windows], n_windows)


@pytest.fixture(scope="session")
def config():
    c = copy.deepcopy(load_config(ROOT / "config" / "default.yaml"))
    c["models"]["isolation_forest"]["n_estimators"] = 30
    c["models"]["random_forest"]["n_estimators"] = 30
    c["health"]["calibration_intensities"] = [0.2, 0.5, 0.9]
    c["health"]["calibration_seeds"] = [1]
    c["experiment"].update(fault_start=100, fault_end=200, seeds=[1])
    return c


@pytest.fixture(scope="session")
def sessions():
    return {n: make_session(n, s) for n, s in (("train", 1), ("val", 2), ("test1", 3))}


@pytest.fixture(scope="session")
def bundle(sessions, config):
    return train(sessions["train"], sessions["val"], config)


@pytest.fixture(scope="session")
def p2config(config):
    from resilienceai.phase2 import load_phase2_config
    p2 = load_phase2_config(ROOT / "config" / "default.yaml", ROOT / "config" / "phase2.yaml")
    p2 = copy.deepcopy(p2)
    p2["models"] = config["models"]
    p2["hybrid"]["training_damage"] = p2["hybrid"]["training_damage"][:1]
    p2["hybrid"]["validation_damage"] = p2["hybrid"]["validation_damage"][:2]
    p2["experiment"].update(fault_start=100, fault_end=200)
    return p2


@pytest.fixture(scope="session")
def phase2_models(bundle, sessions, p2config):
    from resilienceai.phase2 import train_phase2
    return train_phase2(bundle, sessions["train"], sessions["val"], p2config)[0]
