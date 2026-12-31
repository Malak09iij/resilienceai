import numpy as np
import pandas as pd
import pytest

from resilienceai.decision import (
    INSUFFICIENT,
    NORMAL,
    SUSPICIOUS,
    decide_conventional,
    decide_reliability_aware,
)
from resilienceai.metrics import (
    confidence_control,
    evaluate,
    health_timing,
    matched_coverage,
    random_control_silent_miss_rate,
)

SCORES = pd.Series([0.9, 0.1, np.nan])  # alert, quiet, client not seen


def test_healthy_telemetry_matches_the_conventional_detector():
    healthy = pd.Series([False] * 3)
    aware = decide_reliability_aware(SCORES, 0.5, healthy)
    assert list(aware) == list(decide_conventional(SCORES, 0.5)) == [SUSPICIOUS, NORMAL, NORMAL]


def test_degraded_telemetry_keeps_alerts_and_withholds_normal():
    aware = decide_reliability_aware(SCORES, 0.5, pd.Series([True] * 3))
    assert list(aware) == [SUSPICIOUS, INSUFFICIENT, INSUFFICIENT]


def test_unknown_health_is_treated_as_degraded():
    aware = decide_reliability_aware(SCORES, 0.5, pd.Series([None] * 3))
    assert NORMAL not in set(aware)


def test_misaligned_inputs_are_refused():
    with pytest.raises(ValueError):
        decide_reliability_aware(SCORES, 0.5, pd.Series([True], index=[99]))


def test_metrics_by_hand():
    truth = pd.Series([True, True, True, True, False, False, False, False])
    said = pd.Series([SUSPICIOUS, SUSPICIOUS, NORMAL, INSUFFICIENT,
                      SUSPICIOUS, NORMAL, NORMAL, INSUFFICIENT])
    m = evaluate(truth, said)
    assert m["recall"] == 0.5                       # withheld attack is not a detection
    assert np.isclose(m["selective_recall"], 2 / 3)
    assert np.isclose(m["precision"], 2 / 3)
    assert m["silent_miss_rate"] == 0.25
    assert m["false_positive_rate"] == 0.25
    assert m["coverage"] == 0.75


def test_abstaining_on_everything_scores_zero_not_perfect():
    truth = pd.Series([True, False])
    m = evaluate(truth, pd.Series([INSUFFICIENT] * 2))
    assert m["recall"] == 0 and m["coverage"] == 0
    assert np.isnan(m["precision"])


def test_no_attacks_gives_undefined_recall_not_a_crash():
    m = evaluate(pd.Series([False]), pd.Series([NORMAL]))
    assert np.isnan(m["recall"]) and m["false_positive_rate"] == 0


def test_controls_withhold_the_requested_number():
    scores = pd.Series([0.9, 0.4, 0.1, np.nan])
    control = confidence_control(scores, 0.5, withheld=1)
    assert list(control) == [SUSPICIOUS, INSUFFICIENT, NORMAL, NORMAL]
    # Withholding half of the NORMAL verdicts at random is expected to catch half the misses.
    assert random_control_silent_miss_rate(4, negatives=20, withheld=10, attacks=8) == 0.25


def test_health_timing():
    flags = pd.Series([False, False, True, True, False], index=range(5))
    t = health_timing(flags, window=10, grace=2, start=20, end=40)
    assert t == {"time_to_notice_s": 12.0, "recovery_s": 12.0}


def test_matched_strategies_share_coverage_and_alerts():
    truth = pd.Series([True, True, True, False, False, False, False, False, False, False])
    scores = pd.Series([0.9, 0.1, 0.4, 0.45, 0.2, 0.2, 0.2, 0.2, 0.2, 0.2])
    severity = pd.Series([1, 5, 1, 1, 5, 1, 1, 1, 1, 1])
    rows = pd.DataFrame(matched_coverage(truth, scores, severity, 0.5, [0.8])).set_index("strategy")
    assert (rows["withheld"] == 2).all() and (rows["coverage"] == 0.8).all()
    assert rows["recall"].nunique() == 1                                 # same alerts for all
    assert np.isclose(rows.loc["health", "silent_miss_rate"], 1 / 3)     # finds the 0.1 miss
    assert np.isclose(rows.loc["confidence", "silent_miss_rate"], 1 / 3)  # finds the 0.4 miss
    assert np.isclose(rows.loc["random", "silent_miss_rate"], (2 - 2 * 2 / 9) / 3)


def test_matched_health_gains_nothing_when_all_windows_look_the_same():
    truth = pd.Series([True, False, False, False])
    rows = pd.DataFrame(matched_coverage(truth, pd.Series([0.1, 0.2, 0.3, 0.4]),
                                         pd.Series([1.0] * 4), 0.5, [0.5])).set_index("strategy")
    assert rows.loc["health", "silent_miss_rate"] == rows.loc["random", "silent_miss_rate"] == 0.5


def test_workload_and_legitimate_user_cost():
    truth = pd.Series([True, False, False, False])
    said = pd.Series([INSUFFICIENT, INSUFFICIENT, NORMAL, SUSPICIOUS])
    m = evaluate(truth, said, hours=0.5)
    assert m["recall"] == 0  # withheld is not detected
    assert np.isclose(m["benign_abstention_rate"], 1 / 3)
    assert m["withheld_per_hour"] == 4 and m["alerts_per_hour"] == 2
    assert m["withheld_attack_share"] == 0.5
