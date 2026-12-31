import copy

import joblib
import numpy as np
import pandas as pd
import pytest
from conftest import make_session

from resilienceai.experiment import run_all, summarise
from resilienceai.faults import FaultSpec, inject
from resilienceai.features import FEATURE_NAMES
from resilienceai.training import (
    assert_no_leakage,
    run_ingest,
    session_features,
    train,
)


def test_every_detector_ranks_the_obvious_attack_higher(bundle, sessions, config):
    test = sessions["test1"]
    x = session_features(run_ingest(test.raw, config), test.units, config)
    attack = test.units.loc[x.index, "is_attack"]
    for detector in bundle.detectors.values():
        scores = detector.score(x)
        assert scores[attack].median() > scores[~attack].median()


def test_inference_handles_missing_features_and_empty_input(bundle):
    blank = pd.DataFrame([[np.nan] * len(FEATURE_NAMES)], columns=FEATURE_NAMES)
    for detector in bundle.detectors.values():
        assert np.isfinite(detector.score(blank)).all()
        assert len(detector.score(blank.iloc[:0])) == 0


def test_model_survives_save_and_load(bundle, sessions, config, tmp_path):
    x = session_features(run_ingest(sessions["test1"].raw, config), sessions["test1"].units, config)
    joblib.dump(bundle, tmp_path / "b.joblib")
    loaded = joblib.load(tmp_path / "b.joblib")
    for name, detector in bundle.detectors.items():
        pd.testing.assert_series_equal(detector.score(x), loaded.detectors[name].score(x))


def test_explanation_points_at_login_features_for_a_login_attack(bundle, sessions, config):
    test = sessions["test1"]
    x = session_features(run_ingest(test.raw, config), test.units, config)
    row = x[test.units.loc[x.index, "is_attack"]].nlargest(1, "login_failures")
    names = {name for name, _, _ in bundle.detectors["statistical_baseline"].explain(row)}
    assert names & {"login_failures", "login_attempts", "client_errors"}


def test_leaking_sessions_are_refused(sessions, config):
    assert_no_leakage(list(sessions.values()))
    with pytest.raises(ValueError, match="leakage"):
        train(sessions["train"], sessions["train"], config)


def test_training_never_reads_the_test_session(bundle, sessions, config):
    """Retraining gives identical thresholds and limits; test data is not even an argument."""
    again = train(sessions["train"], sessions["val"], config)
    for name in bundle.detectors:
        assert again.detectors[name].threshold_ == bundle.detectors[name].threshold_
        assert again.calibrated_limits[name].limits == bundle.calibrated_limits[name].limits


def test_calibrated_limits_are_never_stricter_and_silence_is_not_relaxed(bundle):
    strict = bundle.strict_limits.limits
    for limits in bundle.calibrated_limits.values():
        for source, values in limits.limits.items():
            assert all(values[m] >= strict[source][m] for m in values)
            assert values["silence_seconds"] == strict[source]["silence_seconds"]


@pytest.fixture(scope="module")
def results(bundle, sessions, config):
    return run_all(bundle, [sessions["test1"]], config)


def test_experiments_are_reproducible(results, bundle, config):
    again = run_all(bundle, [make_session("test1", 3)], config)
    for name in results:
        pd.testing.assert_frame_equal(results[name], again[name])


def test_layer_never_changes_alerts_and_never_adds_silent_misses(results):
    keys = ["detector", "scope", "scenario", "intensity", "seed"]
    by = {p: g.set_index(keys) for p, g in results["runs"].groupby("policy")}
    plain, aware = by["conventional"], by["reliability_aware"]
    assert (plain["tp"] == aware["tp"]).all() and (plain["fp"] == aware["fp"]).all()
    assert (aware["silent_misses"] <= plain["silent_misses"]).all()


def test_total_outage_leaves_no_silent_miss_once_noticed(results):
    results = results["runs"]
    r = results[(results["scenario"] == "gateway_outage") & (results["intensity"] == 1.0)
                & (results["policy"] == "reliability_aware") & (results["scope"] == "fault_period")]
    assert (r["silent_misses"] == 0).all()


def test_summary_averages_seeds_before_sessions(results):
    summary = summarise(results["runs"])
    assert summary["coverage"].between(0, 1).all()
    assert (summary["recall_min"].fillna(0) <= summary["recall_max"].fillna(0)).all()


def test_stream_with_no_events_at_all_is_degraded_not_safe(bundle, sessions, config):
    from resilienceai.experiment import run_one
    test = copy.deepcopy(sessions["test1"])
    test.raw = inject(test.raw, FaultSpec("missing_records", 1.0, 0, 300, 1))
    assert len(test.raw) == 0
    rows = run_one(bundle, test, None, config)["runs"]
    aware = [r for r in rows if r["policy"] == "reliability_aware"]
    assert all(r["units"] == r["unseen_units"] > 0 for r in aware)  # nobody was dropped
    assert all(r["coverage"] == 0 and r["silent_misses"] == 0 for r in aware)
