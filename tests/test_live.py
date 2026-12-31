"""The live laboratory with real threads, real HTTP and a real clock (short windows)."""

import copy
import time

import pytest

from resilienceai.live.clock import LabClock
from resilienceai.live.gate import FaultGate, FaultSettings
from resilienceai.live.scorekeeper import Scorekeeper
from resilienceai.live.session import LabError, LiveSession
from resilienceai.live.store import LiveStore


def event(i, source="gateway", t=1.0):
    base = {"event_id": f"{source}-{i}", "source": source, "event_time": t, "arrival_time": t,
            "client_id": "c"}
    return {**base, "path": "/", "status": 200, "bytes_out": 1, "latency_ms": 1.0} \
        if source == "gateway" else {**base, "username": "u", "outcome": "failure"}


# --- fault gate ------------------------------------------------------------------------------
def test_gate_passes_everything_when_healthy():
    events = [event(i) for i in range(50)]
    assert FaultGate().pass_through(events, 1.0) == events


def test_gate_outage_drops_only_that_source_and_restores():
    gate = FaultGate()
    mixed = [event(1), event(2, "auth")]
    gate.configure(FaultSettings(auth_outage=True))
    assert [e["source"] for e in gate.pass_through(mixed, 1.0)] == ["gateway"]
    gate.configure(FaultSettings())
    assert len(gate.pass_through(mixed, 1.0)) == 2
    assert gate.dropped == 1


def test_gate_rates_are_close_to_the_setting():
    events = [event(i) for i in range(4000)]
    gate = FaultGate(1)
    gate.configure(FaultSettings(missing_records=0.3))
    assert abs(len(gate.pass_through(events, 1.0)) / 4000 - 0.7) < 0.03
    gate.configure(FaultSettings(missing_fields=0.4))
    blank = sum(e["status"] is None for e in gate.pass_through(events, 1.0))
    assert abs(blank / 4000 - 0.4) < 0.03


def test_gate_holds_delayed_events_until_they_are_due():
    gate = FaultGate(1)
    gate.configure(FaultSettings(delayed_events=0.9))
    now = gate.pass_through([event(i) for i in range(200)], 1.0)
    assert len(now) < 60
    later = gate.pass_through([], 40.0)
    assert len(now) + len(later) == 200
    assert all(5 <= e["arrival_time"] - e["event_time"] <= 30 for e in later)


def test_gate_duplicates_and_leaves_the_input_untouched():
    gate, events = FaultGate(1), [event(i) for i in range(500)]
    before = copy.deepcopy(events)
    gate.configure(FaultSettings(duplicates=0.5, missing_fields=0.5))
    out = gate.pass_through(events, 1.0) + gate.pass_through([], 5.0)
    assert 700 < len(out) < 800 and events == before


def test_fault_settings_are_bounded():
    with pytest.raises(ValueError):
        FaultSettings(missing_records=1.5)


def test_clock_stands_still_while_paused():
    clock = LabClock()
    clock.pause()
    a = clock()
    time.sleep(0.05)
    assert clock() == a
    clock.resume()
    time.sleep(0.02)
    assert a < clock() < a + 0.05 + 0.04


# --- scorekeeper ------------------------------------------------------------------------------
def test_scorekeeper_counts_clients_the_engine_never_saw():
    import pandas as pd
    keeper = Scorekeeper(10)
    keeper.request_sent("c1", 5.0, "brute_force")
    keeper.request_sent("c1", 6.0, None)       # one attack request marks the whole window
    empty = pd.DataFrame(columns=["grouped"])
    keeper.window_decided(0, empty, fault_active=False)
    (row, *_) = keeper.report()
    assert row["attacks"] == 1 and row["recall"] == 0 and row["silent_miss_rate"] == 1


# --- whole session ------------------------------------------------------------------------------
@pytest.fixture
def live(phase2_models, p2config, tmp_path):
    config = copy.deepcopy(p2config)
    config["pipeline"].update(window_seconds=2, grace_seconds=0.5)
    config["capture"].update(n_browsers=6, n_attackers=2)
    session = LiveSession(phase2_models, config, LiveStore(tmp_path / "live.db"), max_minutes=1)
    yield session
    session.reset()


def wait_for(condition, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError("condition not reached in time")


def windows(session):
    return session._store.windows(100)


def test_live_session_end_to_end(live):
    live.start(suspicious_background=False, seed=5)
    wait_for(lambda: len(windows(live)) >= 2)
    snap = live.snapshot()
    assert snap["state"] == "running" and snap["totals"]["received"] > 0
    assert snap["last_window"]["processing_ms"] > 0
    assert live._store.events(limit=5) and live._store.decisions(limit=5)

    # A gateway outage must reach the engine through missing telemetry alone.
    live.set_faults(FaultSettings(gateway_outage=True))
    wait_for(lambda: windows(live)[-1]["states"]["gateway"] == "SILENT")
    assert live.incidents()[0]["source"] == "gateway"
    dropped = live.snapshot()["totals"]["dropped_by_fault"]
    assert dropped > 0

    live.set_faults(FaultSettings())
    wait_for(lambda: windows(live)[-1]["states"]["gateway"] != "SILENT")
    assert {"during"} <= {r["phase"] for r in live.scorekeeper.report()}


def test_pause_freezes_traffic_and_windows(live):
    live.start(seed=6)
    wait_for(lambda: len(windows(live)) >= 1)
    live.pause()
    time.sleep(0.6)
    count, elapsed = len(windows(live)), live.snapshot()["elapsed"]
    received = live.snapshot()["totals"]["received"]
    time.sleep(1.5)
    assert len(windows(live)) == count and live.snapshot()["elapsed"] == elapsed
    assert live.snapshot()["totals"]["received"] == received
    live.resume()
    wait_for(lambda: len(windows(live)) > count)


def test_launched_attack_appears_in_telemetry_and_truth(live):
    live.start(suspicious_background=False, seed=7)
    wait_for(lambda: live.snapshot()["totals"]["received"] > 0)
    client = live.launch_attack("brute_force", 10)["client_id"]
    wait_for(lambda: any(e["outcome"] == "failure" and e["username"] == "user007"
                         for e in live._store.events(client=client, source="auth", limit=50)))
    assert any(live.scorekeeper.truth_for(client, w)["attack"] == "brute_force" for w in range(20))


def test_reset_deletes_data_and_wrong_state_is_refused(live):
    with pytest.raises(LabError):
        live.pause()
    live.start(seed=8)
    with pytest.raises(LabError):
        live.start()
    wait_for(lambda: len(windows(live)) >= 1)
    live.reset()
    assert live.snapshot()["state"] == "idle"
    assert windows(live) == [] and live._store.events() == []


def test_session_stops_at_its_time_limit(live):
    live.max_seconds = 2.0
    live.start(seed=9)
    wait_for(lambda: live.snapshot()["state"] == "finished", 8)
    count = live.snapshot()["totals"]["received"]
    time.sleep(0.5)
    assert live.snapshot()["totals"]["received"] == count


def test_processing_failure_is_reported_not_hidden(live, monkeypatch):
    live.start(seed=10)
    monkeypatch.setattr(live._engine, "advance", lambda now: 1 / 0)
    wait_for(lambda: live.snapshot()["state"] == "failed")
    assert "ZeroDivisionError" in live.snapshot()["error"]


def test_search_treats_wildcards_and_quotes_as_text(tmp_path):
    import pandas as pd
    store = LiveStore(tmp_path / "s.db")
    rows = [event(i) for i in range(3)]
    rows[0]["path"] = "/100%_real"
    store.add_events(pd.DataFrame(rows).assign(username=None, outcome=None), "accepted", 10)
    assert len(store.events(search="%")) == 1
    assert store.events(search="' OR 1=1 --") == []


