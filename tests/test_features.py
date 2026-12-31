import numpy as np
from conftest import auth, frame, gateway

from resilienceai.features import FEATURE_NAMES, extract_features, ground_truth_units
from resilienceai.training import read_labels  # noqa: F401  (public helper stays importable)


def features(rows):
    return extract_features(frame(rows), window=10, grace=2)


def test_counts_and_rates():
    row = features([
        gateway("g1", 1, path="/login", status=401.0), auth("a1", 1, username="u1"),
        gateway("g2", 2, path="/login", status=200.0),
        auth("a2", 2, username="u2", outcome="success"),
        gateway("g3", 3, path="/missing", status=404.0),
    ]).loc[("c1", 0)]
    assert row["requests"] == 3
    assert row["client_errors"] == 2
    assert row["not_found"] == 1
    assert np.isclose(row["client_error_rate"], 2 / 3)
    assert row["login_attempts"] == 2
    assert row["login_failures"] == 1
    assert row["distinct_usernames"] == 2


def test_late_event_is_not_used():
    # Window 0 is decided at t = 12. The second event arrives at t = 13.
    row = features([gateway("a", 1), gateway("b", 2, arrival=13.0)]).loc[("c1", 0)]
    assert row["requests"] == 1


def test_event_order_does_not_change_features():
    rows = [gateway(f"g{i}", i, path=f"/{i}") for i in range(9)]
    assert features(rows).equals(features(rows[::-1]))


def test_unknown_status_is_not_counted_as_success():
    row = features([gateway("a", 1, status=401.0), gateway("b", 2, status=None)]).loc[("c1", 0)]
    assert row["client_error_rate"] == 1.0


def test_empty_input_gives_an_empty_table_with_all_columns():
    table = features([])
    assert len(table) == 0
    assert list(table.columns) == FEATURE_NAMES


def test_ground_truth_keeps_clients_that_telemetry_lost():
    import pandas as pd
    events = frame([gateway("gw-r1", 1), gateway("gw-r2", 12, client="c2")])
    labels = pd.DataFrame([("r2", "k1", "brute_force")],
                          columns=["request_id", "campaign", "attack_kind"])
    units = ground_truth_units(events, labels, 10)
    assert units["is_attack"].to_dict() == {("c1", 0): False, ("c2", 1): True}
