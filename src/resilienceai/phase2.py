"""Train the Phase 2 models and choose every limit from training and validation data."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import yaml

from .detectors import Detector, RandomForestDetector
from .engine import HybridSettings, usable_by_fallback
from .faults import FaultSpec, inject
from .health import HealthLimits
from .incidents import DEGRADED, OK
from .schema import AUTH, GATEWAY
from .training import (
    Bundle,
    Session,
    assert_no_leakage,
    load_session,
    run_ingest,
    session_features,
)


@dataclass
class Phase2Models:
    """Everything the streaming engine needs. Contains no labels and no client names."""

    detectors: dict[str, Detector]       # the three Phase 1 detectors, unchanged
    main: Detector                       # used by the hybrid policy
    main_name: str
    fallback: dict[str, Detector]        # keyed by the source that is SILENT
    limits: HealthLimits                 # Phase 1 limits calibrated for Random Forest
    typical_volume: dict[str, float]
    settings: HybridSettings


def load_phase2_config(base: str | Path = "config/default.yaml",
                       extra: str | Path = "config/phase2.yaml") -> dict:
    """Phase 1 settings plus Phase 2 sections. 'capture' and 'experiment' come from Phase 2."""
    from .config import load_config
    path = Path(extra)
    if not path.is_file():
        raise FileNotFoundError(f"Config file not found: {path}. Run from the project folder.")
    config = {**load_config(base), **yaml.safe_load(path.read_text(encoding="utf-8"))}
    return config


def train_phase2(phase1: Bundle, train_session: Session, val: Session,
                 config: dict) -> tuple[Phase2Models, pd.DataFrame]:
    assert_no_leakage([train_session, val])
    h, m = config["hybrid"], config["models"]
    alpha = m["target_false_positive_rate"]

    def forest() -> RandomForestDetector:
        return RandomForestDetector(m["random_seed"], **m["random_forest"])

    clean_x, clean_y = _table(train_session, None, config)
    val_x, val_y = _table(val, None, config)
    damaged_val = [_table(val, spec, config)
                   for spec in _specs(h["validation_damage"], _length(val, config), 900)]

    # Candidate 1: the unchanged Phase 1 forest. Candidate 2: one that has also seen damage.
    original = phase1.detectors["random_forest"]
    training_damage = _specs(h["training_damage"], _length(train_session, config), 100)
    parts = [(clean_x, clean_y), *[_table(train_session, s, config) for s in training_damage]]
    hardened = forest().fit(pd.concat([x for x, _ in parts]),
                            pd.concat([y for _, y in parts]))
    hardened.set_threshold(hardened.score(val_x)[~val_y], alpha)
    selection = pd.DataFrame([_candidate_row(name, d, (val_x, val_y), damaged_val, val)
                              for name, d in (("phase1_forest", original),
                                              ("damage_trained_forest", hardened))])
    base, new = selection.iloc[0], selection.iloc[1]
    use_new = (new.damaged_recall > base.damaged_recall
               and new.clean_recall >= base.clean_recall - h["candidate_max_clean_loss"]
               and new.damaged_fpr <= h["candidate_max_fpr"])
    selection["chosen"] = [not use_new, bool(use_new)]
    main = hardened if use_new else original

    # Backup models: each learns from one source only, on clients that source can describe.
    fallback, fb_threshold, fb_border, essential = {}, {}, {}, {}
    clean_miss = _miss(main, val_x, val_y, val)
    for lost in (GATEWAY, AUTH):
        x = usable_by_fallback(clean_x, lost)
        fallback[lost] = forest().fit(x, clean_y.loc[x.index])
        vx, vy = _table(val, FaultSpec("source_outage", 1.0, 0, _length(val, config), 0, lost),
                        config)
        vx = usable_by_fallback(vx, lost)
        benign = fallback[lost].score(vx)[~vy.loc[vx.index]]
        fallback[lost].set_threshold(benign, alpha)
        fb_threshold[lost] = fallback[lost].threshold_
        fb_border[lost] = _band(benign, alpha + h["borderline_budget_degraded"])
        essential[lost] = bool(_miss(fallback[lost], vx, vy.loc[vx.index], val) - clean_miss
                               > h["essential_tolerance"])

    benign_clean = main.score(val_x)[~val_y]
    benign_damaged = pd.concat([main.score(x)[~y] for x, y in damaged_val])
    settings = HybridSettings(
        threshold=main.threshold_,
        fallback_threshold=fb_threshold,
        borderline_from={OK: _band(benign_clean, alpha + h["borderline_budget_healthy"]),
                         DEGRADED: _band(benign_damaged, alpha + h["borderline_budget_degraded"])},
        fallback_borderline_from=fb_border,
        essential=essential,
        confidence_from=_band(original.score(val_x)[~val_y], alpha + h["confidence_budget"]),
    )
    models = Phase2Models(phase1.detectors, main, "damage_trained_forest" if use_new else
                          "phase1_forest", fallback, phase1.calibrated_limits["random_forest"],
                          phase1.typical_volume, settings)
    return models, selection


def _band(benign_scores: pd.Series, budget: float) -> float:
    """Lower edge of the borderline band: this share of benign scores lies above it."""
    return float(np.quantile(benign_scores, 1 - budget))


def _length(session: Session, config: dict) -> float:
    return session.n_windows * config["pipeline"]["window_seconds"]


def _specs(damage: list[dict], end: float, seed: int) -> list[FaultSpec]:
    return [FaultSpec(d["fault"], d["intensity"], 0, end, seed + i) for i, d in enumerate(damage)]


def _table(session: Session, spec: FaultSpec | None, config: dict):
    """Features and labels for TRAINING. Labels are joined here and never leave this module."""
    raw = session.raw if spec is None else inject(session.raw, spec)
    x = session_features(run_ingest(raw, config), session.units, config)
    return x, session.units.loc[x.index, "is_attack"]


def _miss(detector: Detector, x: pd.DataFrame, y: pd.Series, session: Session) -> float:
    """Missed share of ALL attack windows, including those that left no usable telemetry."""
    caught = int((detector.score(x)[y] >= detector.threshold_).sum())
    return 1 - caught / int(session.units["is_attack"].sum())


def _candidate_row(name, detector, clean, damaged, session) -> dict:
    def fpr(x, y):
        return float((detector.score(x)[~y] >= detector.threshold_).mean())
    return {"candidate": name, "threshold": detector.threshold_,
            "clean_recall": 1 - _miss(detector, *clean, session), "clean_fpr": fpr(*clean),
            "damaged_recall": float(np.mean([1 - _miss(detector, *d, session) for d in damaged])),
            "damaged_fpr": float(np.mean([fpr(*d) for d in damaged]))}


def load_phase2_sessions(names: list[str], config: dict, root: Path) -> list[Session]:
    return [load_session(root / "phase2", n, config) for n in names]


def save_phase2(models: Phase2Models, model_dir: Path) -> None:
    model_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(models, model_dir / "phase2.joblib", compress=3)


def load_phase2(model_dir: Path) -> Phase2Models:
    path = model_dir / "phase2.joblib"
    if not path.is_file():
        raise FileNotFoundError(f"No Phase 2 model at {path}. Run 'resilienceai train-phase2'.")
    return joblib.load(path)
