"""Phase 2 evaluation. This is the only place where engine output meets ground truth.

Step 1  replay()  runs the live engine on telemetry alone and returns its verdicts.
Step 2  score()   joins those verdicts with the labels afterwards.

The scored universe is the union of
  * every client-window in which something really happened (ground truth), and
  * every client-window the engine gave a verdict on (some of these clients were just idle).
Real activity the engine never knew about is kept as NO_VERDICT. For an attack that counts as
a silent miss: nobody was told anything about that client.
"""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from .decision import INSUFFICIENT, NORMAL, SUSPICIOUS
from .engine import POLICIES, replay
from .faults import FaultSpec, inject
from .metrics import _div, _f1

NO_VERDICT = "NO_VERDICT"
PHASES = ("before", "during", "after")


def plan(config: dict) -> Iterator[tuple[str, float, int, list[FaultSpec]]]:
    e = config["experiment"]
    yield "clean", 0.0, 0, []
    for name, s in e["scenarios"].items():
        # Pure outages contain no randomness, so repeating them would fake precision.
        random = any(f["fault"] != "source_outage" for f in s["faults"])
        for intensity in s["intensities"]:
            for seed in e["seeds"] if random else [0]:
                yield name, intensity, seed, [
                    FaultSpec(f["fault"], f.get("intensity", intensity), e["fault_start"],
                              e["fault_end"], seed * 10 + i, f.get("source"))
                    for i, f in enumerate(s["faults"])]


def score_table(clients: pd.DataFrame, units: pd.DataFrame) -> pd.DataFrame:
    """Join engine verdicts with ground truth."""
    verdicts = clients.set_index(["client_id", "window"])
    table = verdicts.join(units[["is_attack", "attack_kind", "campaign", "first_attack"]],
                          how="outer")
    table["is_attack"] = table["is_attack"].astype("boolean").fillna(False).astype(bool)
    for policy in POLICIES:
        table[f"verdict_{policy}"] = table[f"verdict_{policy}"].astype(object).fillna(NO_VERDICT)
    table["grouped"] = table["grouped"].astype("boolean").fillna(False).astype(bool)
    return table.sort_index()


def measure(is_attack: np.ndarray, verdict: np.ndarray, hours: float,
            grouped: np.ndarray | None = None) -> dict[str, float]:
    a, v = np.asarray(is_attack, dtype=bool), np.asarray(verdict)
    alert, held = v == SUSPICIOUS, v == INSUFFICIENT
    silent = (v == NORMAL) | (v == NO_VERDICT)
    grouped = np.zeros(len(a), dtype=bool) if grouped is None else grouped & held
    tp, fp, n, attacks = int((a & alert).sum()), int((~a & alert).sum()), len(a), int(a.sum())
    precision, recall = _div(tp, tp + fp), _div(tp, attacks)
    decided = int((alert | (v == NORMAL)).sum())
    return {
        "units": n, "attacks": attacks, "alerts": tp + fp, "withheld": int(held.sum()),
        "precision": precision, "recall": recall, "f1": _f1(precision, recall),
        "false_positive_rate": _div(fp, n - attacks),
        "silent_miss_rate": _div(int((a & silent).sum()), attacks),
        "attacks_withheld_rate": _div(int((a & held).sum()), attacks),
        "abstention_rate": _div(int(held.sum()), n),
        "coverage": _div(decided, n),
        "benign_withheld_rate": _div(int((~a & held).sum()), n - attacks),
        "no_verdict_rate": _div(int((v == NO_VERDICT).sum()), n),
        "alerts_per_hour": _div(tp + fp, hours),
        "reviews_per_hour": _div(int((held & ~grouped).sum()), hours),
        "grouped_per_hour": _div(int((held & grouped).sum()), hours),
        "review_attack_share": _div(int((a & held & ~grouped).sum()),
                                    int((held & ~grouped).sum())),
    }


def _expected_silent(missed: np.ndarray, rank: np.ndarray, withheld: int) -> float:
    """Misses left after withholding the ``withheld`` lowest-ranked verdicts. Ties are resolved
    by exact expectation, so no strategy gains from the order of the rows."""
    groups = pd.DataFrame({"rank": rank, "missed": missed}).groupby("rank")["missed"]
    size, hits = groups.size().to_numpy(), groups.sum().to_numpy()
    taken = np.clip(withheld - (np.cumsum(size) - size), 0, size)
    return float(missed.sum() - (hits * taken / size).sum())


def matched(table: pd.DataFrame) -> list[dict]:
    """Everyone withholds exactly as many verdicts as the hybrid policy did in this run.

    The first four strategies use the Phase 1 forest's alerts. The last two use the hybrid's
    alerts, which isolates the value of the hybrid *withholding rule* from its better models.
    """
    a = table["is_attack"].to_numpy()
    attacks, n = int(a.sum()), len(a)
    hybrid = table["verdict_hybrid"].to_numpy()
    k = int((hybrid == INSUFFICIENT).sum())
    known = hybrid != NO_VERDICT
    p1 = table["verdict_conventional"].to_numpy() == SUSPICIOUS
    h_alert = hybrid == SUSPICIOUS
    rf = table["score_random_forest"].astype(float).fillna(-np.inf).to_numpy()
    margin = table["margin"].astype(float).fillna(-np.inf).to_numpy()
    severity = table["severity"].astype(float).fillna(0).to_numpy()
    lost = int((a & ~known).sum())

    def row(strategy, alerts, rank):
        pool = known & ~alerts
        silent = _expected_silent(a[pool], np.zeros(pool.sum()) if rank is None else rank[pool], k)
        caught = int((a & alerts).sum())
        held_attacks = attacks - lost - caught - silent
        return {"strategy": strategy, "withheld": k, "abstention_rate": _div(k, n),
                "recall": _div(caught, attacks), "silent_miss_rate": _div(silent + lost, attacks),
                "benign_withheld_rate": _div(k - held_attacks, n - attacks),
                "false_positive_rate": _div(int((~a & alerts).sum()), n - attacks)}

    return [
        {**row("conventional", p1, None), "withheld": 0, "abstention_rate": 0.0,
         "benign_withheld_rate": 0.0,
         "silent_miss_rate": _div(int((a & ~p1).sum()), attacks)},
        row("random", p1, None),
        row("phase1_health", p1, -severity),
        row("confidence", p1, -rf),
        {**row("hybrid", h_alert, None),
         "silent_miss_rate": _div(int((a & ((hybrid == NORMAL) | ~known)).sum()), attacks),
         "benign_withheld_rate": _div(int((~a & (hybrid == INSUFFICIENT)).sum()), n - attacks)},
        row("hybrid_models+confidence", h_alert, -margin),
    ]


def fault_timing(windows, incidents: list[dict], start: float, end: float) -> dict[str, float]:
    """Latency from the fault's start to the first incident, and from its end to all clear."""
    opened = [i["opened_at"] for i in incidents if start < i["opened_at"] <= end + 12]
    healthy = [w.decided_at for w in windows
               if w.decided_at >= end and all(s == "OK" for s in w.states.values())]
    closed = [i["closed_at"] for i in incidents if start < i["opened_at"] <= end + 12]
    return {
        "incident_opened_after_s": min(opened) - start if opened else float("nan"),
        "telemetry_healthy_after_s": min(healthy) - end if opened and healthy else float("nan"),
        "incident_closed_after_s": max(closed) - end
        # An incident can close during a mild fault that comes and goes; that is not recovery.
        if closed and all(c is not None for c in closed) and max(closed) >= end
        else float("nan"),
    }


def run_one(models, session, specs: list[FaultSpec], config: dict) -> dict[str, list[dict]]:
    raw = session.raw
    for spec in specs:
        raw = inject(raw, spec)
    clients, windows, incidents = replay(raw, models, config, session.n_windows)
    table = score_table(clients, session.units)

    e, size = config["experiment"], config["pipeline"]["window_seconds"]
    window = table.index.get_level_values("window").to_numpy()
    first, last = e["fault_start"] // size, e["fault_end"] // size
    masks = {"before": window < first, "during": (window >= first) & (window < last),
             "after": window >= last, "whole": np.ones(len(window), dtype=bool)}
    spans = {"before": first, "during": last - first, "after": session.n_windows - last,
             "whole": session.n_windows}
    outages = [s for s in specs if s.fault == "source_outage"]
    end = e["fault_end"]
    if len(specs) == len(outages) == 1:
        end = specs[0].start + specs[0].intensity * (specs[0].end - specs[0].start)
    timing = fault_timing(windows, incidents, e["fault_start"], end) if specs else {}

    out: dict[str, list[dict]] = {"runs": [], "matched": [], "attacks": [], "incidents": [],
                                  "reasons": []}
    for phase, mask in masks.items():
        part = table[mask]
        for policy in POLICIES:
            out["runs"].append({"policy": policy, "phase": phase, **measure(
                part["is_attack"], part[f"verdict_{policy}"], spans[phase] * size / 3600,
                part["grouped"].to_numpy() if policy == "hybrid" else None),
                **(timing if policy == "hybrid" and phase == "during" else {})})
    out["matched"] = matched(table[masks["during"]])
    during = table[masks["during"] & table["is_attack"].to_numpy()]
    for policy in ("conventional", "hybrid"):
        for kind, group in during.groupby("attack_kind"):
            alerted = int((group[f"verdict_{policy}"] == SUSPICIOUS).sum())
            out["attacks"].append({"policy": policy, "attack_kind": kind, "attacks": len(group),
                                   "alerted": alerted})
    for reason, group in table[masks["during"]].groupby("reason"):
        out["reasons"].append({"reason": reason, "units": len(group),
                               "attacks": int(group["is_attack"].sum())})
    out["incidents"] = [{"count": len(incidents), "withheld": sum(i["withheld"] for i in incidents),
                         "outside_fault": sum(not specs or i["opened_at"] <= e["fault_start"]
                                              or i["first_problem_at"] >= end + 2 * size
                                              for i in incidents)}]
    return out


def _session_job(args) -> dict[str, list[dict]]:
    models, session, config = args
    out: dict[str, list[dict]] = {}
    for scenario, intensity, seed, specs in plan(config):
        key = {"session": session.name, "scenario": scenario, "intensity": intensity, "seed": seed}
        for name, rows in run_one(models, session, specs, config).items():
            out.setdefault(name, []).extend({**key, **r} for r in rows)
    return out


def run_all(models, sessions, config: dict, workers: int = 2,
            progress=lambda m: None) -> dict[str, pd.DataFrame]:
    collected: dict[str, list[dict]] = {}
    with ProcessPoolExecutor(workers) as pool:
        jobs = [(models, s, config) for s in sessions]
        for session, part in zip(sessions, pool.map(_session_job, jobs), strict=True):
            for name, rows in part.items():
                collected.setdefault(name, []).extend(rows)
            progress(f"{session.name}: done")
    return {name: pd.DataFrame(rows) for name, rows in collected.items()}


def summarise(frame: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Average seeds within a session, then mean and spread across sessions."""
    values = [c for c in frame.columns if c not in {*keys, "session", "seed"}]
    by_session = frame.groupby([*keys, "session"], sort=False)[values].mean().reset_index()
    grouped = by_session.groupby(keys, sort=False)[values]
    out, sd = grouped.mean(), grouped.std()
    for m in ("recall", "silent_miss_rate", "benign_withheld_rate"):
        if m in values:
            out[f"{m}_sd"] = sd[m]
    return out.reset_index()
