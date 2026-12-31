"""Train detectors and choose every limit, using the train and validation sessions only."""

from __future__ import annotations

import hashlib
import json
import platform
from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn

from .decision import decide_conventional
from .detectors import Detector, build_detectors
from .faults import FaultSpec, inject
from .features import extract_features, ground_truth_units
from .health import (
    HealthLimits,
    measure,
    noise_floor_limits,
    typical_volumes,
)
from .ingest import IngestResult, ingest, read_events, read_labels
from .metrics import evaluate

# Which fault is used to find out how much of each measurement the detector tolerates.
CALIBRATED_BY = {
    "missing_field_rate": "missing_fields",
    "late_rate": "delayed_events",
    "volume_drop": "missing_records",
    "duplicate_rate": "duplicates",
}


@dataclass
class Session:
    name: str
    raw: pd.DataFrame
    units: pd.DataFrame
    n_windows: int


@dataclass
class Bundle:
    detectors: dict[str, Detector]
    typical_volume: dict[str, float]
    strict_limits: HealthLimits
    calibrated_limits: dict[str, HealthLimits]  # one per detector
    calibration_curve: pd.DataFrame


def load_session(data_dir: Path, name: str, config: dict) -> Session:
    window = config["pipeline"]["window_seconds"]
    raw = read_events(data_dir / f"{name}.events.csv.gz")
    n_windows = int(config["capture"]["sessions"][name]["duration"] // window)
    clean = run_ingest(raw, config).events
    units = ground_truth_units(clean, read_labels(data_dir / f"{name}.labels.csv.gz"), window)
    return Session(name, raw, units[units.index.get_level_values("window") < n_windows], n_windows)


def run_ingest(raw: pd.DataFrame, config: dict) -> IngestResult:
    p = config["pipeline"]
    return ingest(raw, max_age=p["max_event_age_seconds"], clock_skew=p["clock_skew_seconds"])


def session_features(result: IngestResult, units: pd.DataFrame, config: dict) -> pd.DataFrame:
    """Features for exactly the known units. Units with no usable telemetry are absent."""
    p = config["pipeline"]
    table = extract_features(result.events, p["window_seconds"], p["grace_seconds"])
    return table.loc[table.index.intersection(units.index)]


def score_units(detector: Detector, features: pd.DataFrame, units: pd.DataFrame) -> pd.Series:
    """Scores aligned to all units; NaN where the client was not seen at all."""
    return detector.score(features).reindex(units.index)


def session_readings(result: IngestResult, n_windows: int, volume: dict, config: dict):
    p = config["pipeline"]
    return measure(result, n_windows, p["window_seconds"], p["grace_seconds"], volume)


def train(train_session: Session, val_session: Session, config: dict) -> Bundle:
    assert_no_leakage([train_session, val_session])
    p, h = config["pipeline"], config["health"]

    train_result = run_ingest(train_session.raw, config)
    x_train = session_features(train_result, train_session.units, config)
    y_train = train_session.units.loc[x_train.index, "is_attack"]
    val_result = run_ingest(val_session.raw, config)
    x_val = session_features(val_result, val_session.units, config)
    y_val = val_session.units.loc[x_val.index, "is_attack"]

    detectors = {}
    for detector in build_detectors(config["models"]):
        detector.fit(x_train, y_train)
        detector.set_threshold(detector.score(x_val)[~y_val],
                               config["models"]["target_false_positive_rate"])
        detectors[detector.name] = detector

    volume = typical_volumes(train_result, train_session.n_windows, p["window_seconds"],
                             p["grace_seconds"], h["expected_sources"])
    clean_readings = session_readings(val_result, val_session.n_windows, volume, config)
    strict = noise_floor_limits(clean_readings, h["noise_quantile"], h["silence_factor"])
    curve = _harm_curve(detectors, val_session, volume, config)
    calibrated = {name: _calibrate(strict, curve[curve["detector"] == name], h["harm_tolerance"])
                  for name in detectors}
    return Bundle(detectors, volume, strict, calibrated, curve)


def _harm_curve(detectors: dict, session: Session, volume: dict, config: dict) -> pd.DataFrame:
    """Damage the VALIDATION session step by step; record how the readings and misses move."""
    h, rows = config["health"], []
    length = session.n_windows * config["pipeline"]["window_seconds"]
    for measurement, fault in CALIBRATED_BY.items():
        for intensity in [0.0, *h["calibration_intensities"]]:
            for seed in h["calibration_seeds"] if intensity else [0]:
                damaged = inject(session.raw, FaultSpec(fault, intensity, 0, length, seed))
                result = run_ingest(damaged, config)
                readings = session_readings(result, session.n_windows, volume, config)
                levels = readings.groupby("source")[measurement].median()
                features = session_features(result, session.units, config)
                for name, detector in detectors.items():
                    scores = score_units(detector, features, session.units)
                    outcome = evaluate(session.units["is_attack"],
                                       decide_conventional(scores, detector.threshold_))
                    rows.append({"detector": name, "measurement": measurement,
                                 "intensity": intensity, "seed": seed,
                                 "miss_rate": outcome["silent_miss_rate"],
                                 **{f"level_{s}": levels[s] for s in levels.index}})
    return pd.DataFrame(rows)


def _calibrate(strict: HealthLimits, curve: pd.DataFrame, tolerance: float) -> HealthLimits:
    """Raise each limit to the point where validation misses grow by more than ``tolerance``.

    The limit is halfway between the last tolerable and the first harmful reading. If nothing
    tested was harmful, it is the largest reading tested - never beyond what was tried.
    ``silence_seconds`` is deliberately not calibrated: a silent source is always a breach.
    """
    limits = {source: dict(values) for source, values in strict.limits.items()}
    for measurement, part in curve.groupby("measurement"):
        steps = part.groupby("intensity").mean(numeric_only=True).sort_index()
        extra = steps["miss_rate"] - steps["miss_rate"].iloc[0]
        harmful = np.flatnonzero(extra.to_numpy() > tolerance)
        for source, values in limits.items():
            level = steps[f"level_{source}"].to_numpy()
            first = harmful[0] if len(harmful) else None
            limit = level[-1] if first is None else (level[first - 1] + level[first]) / 2
            values[measurement] = max(values[measurement], float(limit))
    return HealthLimits(limits)


def assert_no_leakage(sessions: list[Session]) -> None:
    """Splits must share no client, event or attack campaign."""
    for i, a in enumerate(sessions):
        for b in sessions[i + 1:]:
            clients = set(a.raw["client_id"].dropna()) & set(b.raw["client_id"].dropna())
            events = set(a.raw["event_id"].dropna()) & set(b.raw["event_id"].dropna())
            if clients or events:
                raise ValueError(f"Data leakage: '{a.name}' and '{b.name}' share "
                                 f"{len(clients)} clients and {len(events)} events")


def save_bundle(bundle: Bundle, model_dir: Path, data_dir: Path, config: dict) -> None:
    model_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, model_dir / "bundle.joblib", compress=3)
    manifest = {
        "python": platform.python_version(), "scikit_learn": sklearn.__version__,
        "config_sha256": hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest(),
        "training_data_sha256": {n: file_sha256(data_dir / f"{n}.events.csv.gz")
                                 for n in ("train", "val")},
        "thresholds": {n: d.threshold_ for n, d in bundle.detectors.items()},
        "typical_volume": bundle.typical_volume,
        "strict_limits": bundle.strict_limits.limits,
        "calibrated_limits": {n: x.limits for n, x in bundle.calibrated_limits.items()},
    }
    (model_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n",
                                             encoding="utf-8")


def load_bundle(model_dir: Path) -> Bundle:
    """Only load bundles you trained yourself: joblib files can execute code when opened."""
    path = model_dir / "bundle.joblib"
    if not path.is_file():
        raise FileNotFoundError(f"No trained model at {path}. Run 'resilienceai train' first.")
    return joblib.load(path)


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
