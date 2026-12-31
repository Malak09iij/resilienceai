import pandas as pd
import pytest
from conftest import auth, frame, gateway

from resilienceai.ingest import ingest, read_events
from resilienceai.schema import COLUMNS
from resilienceai.store import EventStore


def run(rows):
    return ingest(frame(rows), max_age=3600, clock_skew=1)


def test_valid_events_pass_unchanged():
    result = run([gateway("a", 1), auth("b", 2)])
    assert list(result.events["event_id"]) == ["a", "b"]
    assert len(result.rejected) == len(result.duplicates) == 0


@pytest.mark.parametrize(("change", "reason"), [
    ({"client_id": None}, "missing client_id"),
    ({"event_id": None}, "missing event_id"),
    ({"event_time": "yesterday"}, "missing event_time"),
    ({"source": "firewall"}, "unknown source"),
    ({"event_time": 100.0, "arrival_time": 5.0}, "event_time is in the future"),
    ({"event_time": 0.0, "arrival_time": 9999.0}, "event is too old"),
])
def test_bad_rows_are_quarantined_with_a_reason(change, reason):
    result = run([gateway("good", 1), {**gateway("bad", 1), **change}])
    assert list(result.events["event_id"]) == ["good"]
    assert list(result.rejected["reason"]) == [reason]


def test_missing_measurement_is_kept_not_rejected():
    result = run([gateway("a", 1, status=None), gateway("b", 1, status="oops"),
                  gateway("c", 1, status=-5)])
    assert len(result.events) == 3
    assert result.events["status"].isna().all()


def test_duplicates_keep_only_the_first_arrival():
    result = run([gateway("a", 1, arrival=9.0), gateway("a", 1, arrival=1.1)])
    assert list(result.events["arrival_time"]) == [1.1]
    assert list(result.duplicates["arrival_time"]) == [9.0]


def test_out_of_order_events_are_sorted_by_arrival():
    result = run([gateway("late", 1, arrival=20), gateway("early", 5, arrival=5.1)])
    assert list(result.events["event_id"]) == ["early", "late"]


def test_empty_input_is_handled():
    result = run([])
    assert len(result.events) == 0


def test_missing_column_and_missing_or_empty_file_give_clear_errors(tmp_path):
    with pytest.raises(ValueError, match="missing columns"):
        ingest(pd.DataFrame({"event_id": ["a"]}), 3600, 1)
    with pytest.raises(FileNotFoundError):
        read_events(tmp_path / "nope.csv")
    (tmp_path / "empty.csv").write_text("")
    with pytest.raises(ValueError, match="empty"):
        read_events(tmp_path / "empty.csv")


def test_store_ignores_duplicates_across_batches_and_keeps_rejects(tmp_path):
    store = EventStore(tmp_path / "events.db")
    assert store.save(run([gateway("a", 1), auth("b", 2)])) == 2
    assert store.save(run([gateway("a", 1), gateway("c", 3), gateway(None, 3)])) == 1
    loaded = store.load()
    assert list(loaded["event_id"]) == ["a", "b", "c"]
    assert list(loaded[COLUMNS].columns) == COLUMNS
    assert pd.isna(loaded.loc[0, "username"])
