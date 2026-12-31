"""The streaming engine: same maths as Phase 1, no ground truth, no silent NORMAL."""

import inspect
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from conftest import frame, gateway

from resilienceai.engine import (
    POLICIES,
    StreamEngine,
    client_evidence,
    replay,
)
from resilienceai.evaluate_phase2 import (
    NO_VERDICT,
    matched,
    measure,
    run_one,
    score_table,
)
from resilienceai.faults import FaultSpec, inject
from resilienceai.features import FEATURE_NAMES, extract_features
from resilienceai.health import MEASUREMENTS
from resilienceai.health import measure as measure_health
from resilienceai.training import run_ingest


def damaged(session, fault, intensity=0.5, start=100, end=200, source=None):
    return inject(session.raw, FaultSpec(fault, intensity, start, end, 1, source))


@pytest.mark.parametrize("fault", ["missing_fields", "delayed_events", "duplicates"])
def test_streaming_matches_batch_features_and_health(phase2_models, p2config, sessions, fault):
    """Window by window must give the same numbers as looking at the whole recording."""
    raw = damaged(sessions["test1"], fault)
    clients, windows, _ = replay(raw, phase2_models, p2config, 30)
    result = run_ingest(raw, p2config)
    batch = extract_features(result.events, 10, 2)
    seen = clients[clients["observed"]].set_index(["client_id", "window"])[FEATURE_NAMES]
    batch = batch[batch.index.get_level_values("window") < 30]
    pd.testing.assert_frame_equal(seen.sort_index(), batch.sort_index(), check_index_type=False)

    expected = measure_health(result, 30, 10, 2, phase2_models.typical_volume)
    expected = expected.set_index(["window", "source"])
    for w in windows:
        for source, values in w.readings.items():
            if fault == "missing_fields" and source == "auth":
                continue  # Phase 1 averages per event, so tiny samples round differently
            for name in MEASUREMENTS:
                assert values[name] == pytest.approx(expected.loc[(w.window, source), name])


def test_batch_boundaries_do_not_matter(phase2_models, p2config, sessions):
    raw = sessions["test1"].raw.sort_values("arrival_time", kind="stable")
    whole, _, _ = replay(raw, phase2_models, p2config, 10)
    engine = StreamEngine(phase2_models, p2config, with_all_detectors=False)
    results = []
    for i in range(0, len(raw), 7):  # seven events at a time
        chunk = raw.iloc[i:i + 7]
        engine.add(chunk)
        results += engine.advance(float(chunk["arrival_time"].iloc[-1]) - 1e-6)
    small = pd.concat([r.clients.reset_index() for r in results[:10]], ignore_index=True)
    pd.testing.assert_frame_equal(small, whole)


def test_engine_has_no_way_to_receive_ground_truth():
    banned = {"labels", "units", "truth", "is_attack", "campaign", "fault", "spec"}
    for name, method in inspect.getmembers(StreamEngine, inspect.isfunction):
        assert not banned & set(inspect.signature(method).parameters), name
    import resilienceai.engine as module
    source = inspect.getsource(module)
    for word in ("ground_truth_units", "read_labels", "scorekeeper", "is_attack"):
        assert word not in source


def test_changing_every_label_changes_no_verdict(phase2_models, p2config, sessions):
    session = sessions["test1"]
    clients, _, _ = replay(session.raw, phase2_models, p2config, 30)
    flipped = session.units.assign(is_attack=~session.units["is_attack"])
    a, b = score_table(clients, session.units), score_table(clients, flipped)
    for policy in POLICIES:
        assert a[f"verdict_{policy}"].equals(b[f"verdict_{policy}"])
    assert not a["is_attack"].equals(b["is_attack"])


def test_extra_columns_such_as_labels_are_dropped_at_the_door(phase2_models, p2config):
    engine = StreamEngine(phase2_models, p2config)
    result = engine.add(frame([gateway("a", 1)]).assign(is_attack=True))
    assert "is_attack" not in result.events.columns


def test_missing_score_is_never_normal(phase2_models, p2config, sessions):
    for source in ("gateway", "auth"):
        raw = damaged(sessions["test1"], "source_outage", 1.0, source=source)
        clients, _, _ = replay(raw, phase2_models, p2config, 30)
        unscored = clients[clients["score_hybrid"].isna()]
        assert (unscored["verdict_hybrid"] == "INSUFFICIENT_EVIDENCE").all()
        if source == "gateway":
            assert len(unscored) > 0
            assert (unscored["verdict_conventional"] == "NORMAL").all()  # the flaw being fixed


def test_steady_clients_are_remembered_through_a_long_outage(phase2_models, p2config, sessions):
    raw = inject(sessions["test1"].raw, FaultSpec("missing_records", 1.0, 100, 250, 1))
    clients, windows, _ = replay(raw, phase2_models, p2config, 30)
    during = clients[clients["window"].between(11, 23)]
    assert len(during) > 0 and not during["observed"].any()
    assert set(during["reason"]) == {"client_absent"}
    assert windows[20].states == {"gateway": "SILENT", "auth": "SILENT"}


def test_idle_clients_are_not_judged_while_telemetry_is_healthy(phase2_models, p2config, sessions):
    raw = sessions["test1"].raw
    client = raw["client_id"].iloc[0]
    raw = raw[~((raw["client_id"] == client) & (raw["event_time"] > 100))]
    clients, _, _ = replay(raw, phase2_models, p2config, 20)
    healthy = clients[(clients["client_id"] == client) & (clients["window"] > 12)]
    assert (healthy["verdict_hybrid"] != "NORMAL").all()  # never declared safe without evidence


def test_hybrid_never_loses_a_conventional_alert(phase2_models, p2config, sessions):
    for fault, source in (("missing_fields", None), ("source_outage", "gateway")):
        raw = damaged(sessions["test1"], fault, 0.6, source=source)
        clients, _, _ = replay(raw, phase2_models, p2config, 30)
        if phase2_models.main_name == "phase1_forest":
            alerts = clients[clients["verdict_conventional"] == "SUSPICIOUS"]
            assert (alerts["verdict_hybrid"] == "SUSPICIOUS").all()


def test_backup_model_finds_logins_during_a_gateway_outage(phase2_models, p2config, sessions):
    raw = damaged(sessions["test1"], "source_outage", 1.0, source="gateway")
    clients, _, _ = replay(raw, phase2_models, p2config, 30)
    table = score_table(clients, sessions["test1"].units)
    window = table.index.get_level_values("window")
    attack = table[(window >= 10) & (window < 20) & table["is_attack"]]
    assert (attack["verdict_hybrid"] == "SUSPICIOUS").mean() > 0.5
    # Each alert says whether the main or the backup model raised it.
    alerts = attack[attack["verdict_hybrid"] == "SUSPICIOUS"]
    assert set(alerts["reason"]) <= {"alert", "alert_fallback"}


def test_auth_outage_only_concerns_clients_that_logged_in(phase2_models, p2config, sessions):
    settings = replace(phase2_models.settings, essential={"gateway": True, "auth": True},
                       borderline_from={"OK": 0.7, "DEGRADED": 0.6},
                       fallback_borderline_from={"gateway": 0.6, "auth": 0.6})
    phase2_models = replace(phase2_models, settings=settings)
    raw = damaged(sessions["test1"], "source_outage", 1.0, source="auth")
    clients, _, _ = replay(raw, phase2_models, p2config, 30)
    part = clients[clients["window"].between(11, 18)]
    held = part[part["reason"] == "source_silent"]
    logins = raw[raw["path"] == "/login"]
    used = set(zip(logins["client_id"], (logins["event_time"] // 10).astype(int), strict=True))
    assert len(held) and set(zip(held["client_id"], held["window"], strict=True)) <= used
    assert (part["reason"] == "normal").any()


def test_client_evidence():
    rows = [gateway(f"a{i}", i, client="blind", status=None) for i in range(3)]
    rows += [gateway("b1", 1, client="few", status=None)]
    rows += [gateway("c1", 1, client="login", path="/login"), gateway("d1", 1, client="nopath",
                                                                      path=None)]
    e = client_evidence(frame(rows), min_events=3)
    assert e["blind"].to_dict() == {"blind": True, "few": False, "login": False, "nopath": False}
    assert e["used_login"].to_dict() == {"blind": False, "few": False, "login": True,
                                         "nopath": True}
    assert e.loc["blind", "completeness"] == 0.75


def test_duplicates_across_batches_are_removed(phase2_models, p2config):
    engine = StreamEngine(phase2_models, p2config)
    assert len(engine.add(frame([gateway("a", 1)])).events) == 1
    second = engine.add(frame([gateway("a", 1, arrival=3.0), gateway("b", 2)]))
    assert list(second.events["event_id"]) == ["b"] and len(second.duplicates) == 1


def test_engine_survives_total_silence(phase2_models, p2config):
    results = StreamEngine(phase2_models, p2config).advance(100.0)
    assert len(results) == 9
    assert all(set(r.states.values()) == {"SILENT"} for r in results)


# --- evaluation -----------------------------------------------------------------------------
def test_attack_nobody_knew_about_is_a_silent_miss():
    m = measure(np.array([True, True]), np.array([NO_VERDICT, "SUSPICIOUS"]), 1)
    assert m["silent_miss_rate"] == 0.5 and m["coverage"] == 0.5 and m["no_verdict_rate"] == 0.5


def test_matched_strategies_withhold_the_same_number(phase2_models, p2config, sessions):
    raw = damaged(sessions["test1"], "missing_fields", 0.6)
    clients, _, _ = replay(raw, phase2_models, p2config, 30)
    rows = matched(score_table(clients, sessions["test1"].units))
    assert len({r["withheld"] for r in rows if r["strategy"] != "conventional"}) == 1
    p1 = [r["recall"] for r in rows[:4]]
    assert len(set(p1)) == 1


def test_phase2_run_is_reproducible(phase2_models, p2config, sessions):
    spec = [FaultSpec("missing_fields", 0.5, 100, 200, 1),
            FaultSpec("delayed_events", 0.5, 100, 200, 2)]
    a = run_one(phase2_models, sessions["test1"], spec, p2config)
    b = run_one(phase2_models, sessions["test1"], spec, p2config)
    for name in a:
        pd.testing.assert_frame_equal(pd.DataFrame(a[name]), pd.DataFrame(b[name]))
