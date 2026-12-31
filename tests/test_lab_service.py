"""These tests start the real HTTP service on a free loopback port."""

import http.client
import json

import pytest

from resilienceai.ingest import ingest, read_events, read_labels
from resilienceai.lab.capture import capture_session
from resilienceai.lab.service import LOOPBACK, LabService
from resilienceai.lab.traffic import plan_session


def test_service_logs_real_requests_and_never_logs_passwords():
    service = LabService()
    service.start()
    try:
        conn = http.client.HTTPConnection(LOOPBACK, service.port, timeout=5)

        def post(body, rid):
            conn.request("POST", "/login", body, {"X-Lab-Client": "c", "X-Request-Id": rid})
            response = conn.getresponse()
            response.read()
            return response.status

        assert post(json.dumps({"username": "user001", "password": "S3CRET"}), "r1") == 401
        assert post(json.dumps({"username": "user001", "password": "correct-001"}), "r2") == 200
        assert post("not json", "r3") == 400
        assert post("[1, 2]", "r4") == 400
        conn.request("GET", "/nope", headers={"X-Lab-Client": "c", "X-Request-Id": "r5"})
        response = conn.getresponse()
        response.read()
        assert response.status == 404
    finally:
        service.stop()
    outcomes = [e["outcome"] for e in service.events if e["source"] == "auth"]
    assert outcomes == ["failure", "success"]
    assert "S3CRET" not in json.dumps(service.events)
    assert all(e["arrival_time"] >= e["event_time"] for e in service.events)


def test_service_is_loopback_only():
    service = LabService()
    assert service._server.server_address[0] == "127.0.0.1"
    service._server.server_close()


def test_short_capture_produces_ingestible_events_without_labels_inside(tmp_path):
    info = capture_session(tmp_path, "mini", seed=1, duration=4, attack_kinds=["brute_force"],
                           n_browsers=3, n_attackers=1)
    raw = read_events(tmp_path / "mini.events.csv.gz")
    assert info["failed_requests"] == 0 and len(raw) == info["events"] > 0
    assert len(ingest(raw, 3600, 1).rejected) == 0
    assert "attack_kind" not in raw.columns
    assert list(read_labels(tmp_path / "mini.labels.csv.gz").columns) == [
        "request_id", "campaign", "attack_kind"]


def test_plan_is_reproducible_and_client_ids_do_not_reveal_attackers():
    a = plan_session(1, 600, ["brute_force"], 5, 2)
    assert a == plan_session(1, 600, ["brute_force"], 5, 2)
    ids = {c["client_id"] for c in a}
    assert ids.isdisjoint({c["client_id"] for c in plan_session(2, 600, ["brute_force"], 5, 2)})
    assert all("attack" not in i for i in ids)
    with pytest.raises(ValueError):
        capture_session(None, "x", 1, 1, ["ransomware"], 1, 1)
