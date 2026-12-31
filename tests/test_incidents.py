import pandas as pd

from resilienceai.incidents import DEGRADED, OK, SILENT, IncidentTracker

R = {"gateway": {"volume_drop": 0.5}, "auth": {"volume_drop": 0.1}}


def clients(n, grouped=True):
    return pd.DataFrame({"grouped": [grouped] * n}, index=[f"c{i}" for i in range(n)])


def run(states, held=30):
    tracker = IncidentTracker(open_after=2, close_after=2)
    for w, state in enumerate(states):
        tracker.update(w, 10, (w + 1) * 10 + 2, {"gateway": state, "auth": OK}, R,
                       clients(held, state != OK))
    return tracker


def test_silent_source_opens_one_incident_for_all_clients():
    tracker = run([OK, SILENT, SILENT, SILENT])
    (incident,) = tracker.history()
    assert incident["source"] == "gateway" and incident["opened_at"] == 22
    assert incident["withheld"] == 90 and len(incident["clients"]) == 30
    assert incident["closed_at"] is None


def test_single_degraded_window_is_not_an_incident():
    assert run([OK, DEGRADED, OK, OK]).history() == []


def test_two_degraded_windows_are_and_the_start_is_backdated():
    (incident,) = run([OK, DEGRADED, DEGRADED, OK, OK]).history()
    assert incident["first_problem_at"] == 10 and incident["opened_at"] == 32
    assert incident["closed_at"] == 52


def test_brief_recovery_does_not_split_an_incident():
    assert len(run([SILENT, OK, SILENT, OK, OK]).history()) == 1


def test_a_later_failure_is_a_new_incident():
    assert len(run([SILENT, OK, OK, SILENT]).history()) == 2


def test_worst_state_is_kept():
    (incident,) = run([DEGRADED, DEGRADED, SILENT, DEGRADED]).history()
    assert incident["state"] == SILENT and incident["symptoms"]["volume_drop"] == 0.5
