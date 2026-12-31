"""Run every scenario on the held-out test sessions and write tidy results."""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
import pandas as pd

from .decision import INSUFFICIENT, NORMAL, decide_conventional, decide_reliability_aware
from .faults import FaultSpec, inject
from .metrics import (
    campaign_latency,
    confidence_control,
    evaluate,
    health_timing,
    matched_coverage,
    random_control_silent_miss_rate,
)
from .training import (
    Bundle,
    Session,
    run_ingest,
    score_units,
    session_features,
    session_readings,
)

CONVENTIONAL = "conventional"
AWARE = "reliability_aware"
STRICT = "reliability_aware_strict"
CONFIDENCE = "control_confidence"
RANDOM = "control_random"


def plan(config: dict) -> Iterator[tuple[str, float, int, FaultSpec | None]]:
    e = config["experiment"]
    yield "clean", 0.0, 0, None
    for name, s in e["scenarios"].items():
        # An outage has no randomness, so repeating it with other seeds would fake precision.
        seeds = [0] if s["fault"] == "source_outage" else e["seeds"]
        for intensity in s["intensities"]:
            for seed in seeds:
                yield name, intensity, seed, FaultSpec(
                    s["fault"], intensity, e["fault_start"], e["fault_end"], seed, s.get("source"))


def run_all(bundle: Bundle, sessions: list[Session], config: dict,
            progress=lambda message: None) -> dict[str, pd.DataFrame]:
    out: dict[str, list[dict]] = {"runs": [], "per_attack": [], "matched": []}
    for session in sessions:
        for scenario, intensity, seed, spec in plan(config):
            key = {"session": session.name, "scenario": scenario, "intensity": intensity,
                   "seed": seed}
            for name, rows in run_one(bundle, session, spec, config).items():
                out[name].extend({**key, **row} for row in rows)
        progress(f"{session.name}: done")
    return {name: pd.DataFrame(rows) for name, rows in out.items()}


def run_one(bundle: Bundle, session: Session, spec: FaultSpec | None,
            config: dict) -> dict[str, list[dict]]:
    p, e = config["pipeline"], config["experiment"]
    window, grace = p["window_seconds"], p["grace_seconds"]
    result = run_ingest(session.raw if spec is None else inject(session.raw, spec), config)
    features = session_features(result, session.units, config)
    readings = session_readings(result, session.n_windows, bundle.typical_volume, config)
    strict_health = bundle.strict_limits.assess(readings)

    units = session.units
    unit_window = units.index.get_level_values("window")
    truth = units["is_attack"]
    first, last = e["fault_start"] // window, e["fault_end"] // window
    in_fault = (unit_window >= first) & (unit_window < last)
    fault_end = e["fault_end"]
    if spec and spec.fault == "source_outage":
        fault_end = spec.start + spec.intensity * (spec.end - spec.start)

    # Clients that really were active but left no usable telemetry. They stay in every metric.
    unseen = pd.Series(~units.index.isin(features.index), index=units.index)
    scopes = {"fault_period": (in_fault, (last - first) * window / 3600),
              "whole_session": (np.ones(len(units), dtype=bool), session.n_windows * window / 3600)}

    rows, attack_rows, matched_rows = [], [], []
    for name, detector in bundle.detectors.items():
        scores = score_units(detector, features, units)
        conventional = decide_conventional(scores, detector.threshold_)
        health = bundle.calibrated_limits[name].assess(readings)

        def aware(h: pd.DataFrame, scores=scores, detector=detector) -> pd.Series:
            degraded = pd.Series(h["degraded"].reindex(unit_window).to_numpy(), index=units.index)
            return decide_reliability_aware(scores, detector.threshold_, degraded)

        decisions = {CONVENTIONAL: conventional, AWARE: aware(health), STRICT: aware(strict_health)}
        withheld = int((decisions[AWARE] == INSUFFICIENT).sum())
        decisions[CONFIDENCE] = confidence_control(scores, detector.threshold_, withheld)

        for policy, d in decisions.items():
            timing = {}
            if policy in (AWARE, STRICT) and spec is not None:
                h = health if policy == AWARE else strict_health
                timing = health_timing(h["degraded"], window, grace, e["fault_start"], fault_end)
            if policy == CONVENTIONAL:
                timing = campaign_latency(units, d, window, grace, e["fault_start"], e["fault_end"])
            for scope, (mask, hours) in scopes.items():
                rows.append({"detector": name, "policy": policy, "scope": scope,
                             **evaluate(truth[mask], d[mask], hours), **timing,
                             "unseen_units": int(unseen[mask].sum())})
        severity = pd.Series(health["severity"].reindex(unit_window).to_numpy(), index=units.index)
        matched_rows.extend({"detector": name, **row} for row in matched_coverage(
            truth, scores, severity, detector.threshold_, e["matched_coverage_levels"]))
        # The random control is only meaningful with the whole session in view.
        whole = evaluate(truth, conventional)
        abstained = withheld / len(units)
        rows.append({"detector": name, "policy": RANDOM, "scope": "whole_session",
                     "units": whole["units"], "attacks": whole["attacks"],
                     "abstention_rate": abstained, "coverage": 1 - abstained,
                     "silent_miss_rate": random_control_silent_miss_rate(
                         whole["silent_misses"], int((conventional == NORMAL).sum()), withheld,
                         whole["attacks"])})
        hits = units[in_fault & truth].assign(d=conventional[in_fault & truth])
        for kind, group in hits.groupby("attack_kind"):
            attack_rows.append({"detector": name, "attack_kind": kind, "attacks": len(group),
                                "detected": int((group["d"] == "SUSPICIOUS").sum())})
    return {"runs": rows, "per_attack": attack_rows, "matched": matched_rows}


def summarise(runs: pd.DataFrame) -> pd.DataFrame:
    """Average seeds within a session first, then report mean/min/max across sessions.

    Sessions are the independent unit. Treating every seed as independent would make the
    results look more certain than they are.
    """
    keys = ["detector", "policy", "scope", "scenario", "intensity"]
    skip = {*keys, "session", "seed"}
    metrics = [c for c in runs.columns if c not in skip]
    by_session = runs.groupby([*keys, "session"], sort=False)[metrics].mean().reset_index()
    grouped = by_session.groupby(keys, sort=False)
    out = grouped[metrics].mean()
    for m in ("recall", "silent_miss_rate", "coverage"):
        out[f"{m}_sd"] = grouped[m].std()
        out[f"{m}_min"], out[f"{m}_max"] = grouped[m].min(), grouped[m].max()
    return out.reset_index()


def summarise_matched(matched: pd.DataFrame) -> pd.DataFrame:
    """Matched-coverage results: seeds averaged within sessions, then spread across sessions."""
    keys = ["detector", "scenario", "intensity", "target_coverage", "strategy"]
    values = ["coverage", "withheld", "recall", "silent_miss_rate", "benign_abstention_rate",
              "withheld_attack_share"]
    by_session = matched.groupby([*keys, "session"], sort=False)[values].mean().reset_index()
    grouped = by_session.groupby(keys, sort=False)
    out = grouped[values].mean()
    out["silent_miss_rate_sd"] = grouped["silent_miss_rate"].std()
    return out.reset_index()
