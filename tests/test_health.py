import numpy as np
from conftest import auth, frame, gateway, make_session

from resilienceai.faults import FaultSpec, inject
from resilienceai.health import HealthLimits, measure
from resilienceai.ingest import ingest

VOLUME = {"gateway": 10.0, "auth": 10.0}


def readings(raw, n=3):
    r = measure(ingest(raw, 3600, 1), n, 10, 2, VOLUME)
    return r.set_index(["source", "window"])


def steady(n_windows=3):
    return [gateway(f"g{i}", i + 0.5) for i in range(n_windows * 10)]


def test_healthy_stream_reads_zero():
    r = readings(frame(steady())).loc["gateway"]
    rates = ["missing_field_rate", "late_rate", "duplicate_rate", "volume_drop"]
    assert (r[rates] == 0).all().all()


def test_missing_field_rate_is_measured():
    rows = steady()
    for row in rows[:10]:
        row["status"] = None  # one of four gateway measurements
    r = readings(frame(rows)).loc["gateway", "missing_field_rate"]
    assert np.isclose(r[0], 10 * 0.25 / 12, atol=0.01)  # 12 events arrive before t = 12


def test_duplicates_and_late_events_are_measured():
    rows = steady()
    rows += [{**rows[0], "arrival_time": 1.0}, {**rows[1], "arrival_time": 2.0}]
    rows[2]["arrival_time"] = 25.0
    r = readings(frame(rows)).loc["gateway"]
    assert r["duplicate_rate"][0] > 0
    assert r["late_rate"][0] == 0      # cannot be known yet...
    assert r["late_rate"][2] > 0       # ...only once the event turns up
    assert np.isclose(r["volume_drop"][0], 0.1)


def test_silent_source_is_noticed_and_a_missing_source_does_not_crash():
    rows = [gateway("g0", 1)] + [auth(f"a{i}", i + 0.5) for i in range(30)]
    r = readings(frame(rows))
    assert r.loc[("gateway", 2), "silence_seconds"] > 30
    assert r.loc[("auth", 2), "silence_seconds"] < 5
    empty = readings(frame([]))
    assert (empty["volume_drop"] == 1).all()


def test_assessment_uses_only_past_arrivals():
    """Changing the future must not change an earlier health reading."""
    raw = make_session("h", 9).raw
    damaged = inject(raw, FaultSpec("missing_fields", 0.9, 150, 300, 1))
    before, after = readings(raw, 30), readings(damaged, 30)
    early = before.index.get_level_values("window") < 13  # window 13 is decided at t = 142
    assert before[early].equals(after[early])
    assert not before.equals(after)


def test_reasons_name_the_source_and_measurement():
    r = measure(ingest(frame(steady()), 3600, 1), 3, 10, 2, VOLUME)
    health = HealthLimits({"auth": {"silence_seconds": 5.0}, "gateway": {}}).assess(r)
    assert health["degraded"].all()
    assert "auth.silence_seconds" in health.loc[0, "reasons"]
