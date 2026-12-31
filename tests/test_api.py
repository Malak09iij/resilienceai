"""The HTTP API, including one test against a real server for the live stream."""

import json
import socket
import threading
import time

import httpx
import pytest
from conftest import ROOT
from fastapi.testclient import TestClient

from resilienceai.phase2 import save_phase2
from resilienceai.server.app import create_app
from resilienceai.server.protection import RateLimiter
from resilienceai.server.settings import Settings


@pytest.fixture
def settings(phase2_models, tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    save_phase2(phase2_models, tmp_path)
    return Settings(models=tmp_path, results=ROOT / "results", database=tmp_path / "live.db",
                    static=tmp_path / "none", max_minutes=1)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c


def test_status_before_start(client):
    body = client.get("/api/status").json()
    assert body["state"] == "idle" and body["last_window"] is None
    assert client.get("/api/windows").json() == [] and client.get("/api/performance").json() == []


def test_missing_model_is_explained(settings, tmp_path):
    from dataclasses import replace
    with TestClient(create_app(replace(settings, models=tmp_path / "nothing"))) as c:
        assert "train-phase2" in c.get("/api/status").json()["error"]
        assert c.post("/api/session/start", json={}).status_code == 503


def test_controls_change_backend_state(client):
    assert client.post("/api/session/start", json={}).json()["state"] == "running"
    assert client.post("/api/session/start", json={}).status_code == 409
    body = client.put("/api/faults", json={"missing_fields": 0.4, "auth_outage": True}).json()
    assert body["faults"]["missing_fields"] == 0.4 and body["faults"]["active"]
    assert client.app.state.lab["session"]._gate.settings.auth_outage is True
    assert client.delete("/api/faults").json()["faults"]["active"] is False
    r = client.post("/api/activity", json={"kind": "password_spray", "seconds": 10})
    assert r.status_code in (200, 409)
    assert client.post("/api/session/pause").json()["state"] == "paused"
    assert client.post("/api/session/resume").json()["state"] == "running"
    assert client.post("/api/session/reset").json()["state"] == "idle"
    assert client.put("/api/faults", json={}).status_code == 409


@pytest.mark.parametrize(("method", "path", "body"), [
    ("PUT", "/api/faults", {"missing_fields": 1.5}),
    ("PUT", "/api/faults", {"missing_fields": -0.1}),
    ("PUT", "/api/faults", {"command": "rm -rf /"}),
    ("POST", "/api/activity", {"kind": "ddos"}),
    ("POST", "/api/activity", {"kind": "brute_force", "target": "http://example.com"}),
    ("POST", "/api/activity", {"kind": "brute_force", "seconds": 99999}),
    ("POST", "/api/session/start", {"port": 80}),
    ("GET", "/api/events?limit=100000", None),
    ("GET", "/api/events?source=firewall", None),
    ("GET", "/api/events?search=" + "a" * 61, None),
    ("GET", "/api/decisions?verdict=MAYBE", None),
    ("GET", "/api/decisions/..%2F..%2Fetc/1", None),
    ("GET", "/api/decisions/s1-c01/-5", None),
])
def test_invalid_input_is_refused(client, method, path, body):
    assert client.request(method, path, json=body).status_code in (404, 422)


def test_unknown_address_and_decision_are_404(client):
    assert client.get("/api/nothing").status_code == 404
    assert client.get("/api/decisions/s1-c01/1").status_code == 404


def test_other_websites_cannot_control_the_laboratory(client):
    r = client.post("/api/session/start", json={}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert client.get("/api/status").json()["state"] == "idle"
    ok = client.post("/api/session/reset", headers={"Origin": "http://testserver"})
    assert ok.status_code == 200


def test_unknown_host_is_refused(client):
    assert client.get("/api/status", headers={"Host": "evil.example"}).status_code == 400


def test_large_body_is_refused(client):
    r = client.put("/api/faults", content=b"{" + b" " * 5000 + b"}",
                   headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_security_headers_are_present(client):
    headers = client.get("/api/status").headers
    assert "default-src 'self'" in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"


def test_rate_limits(settings):
    from dataclasses import replace
    with TestClient(create_app(replace(settings, changes_per_minute=3))) as c:
        codes = [c.post("/api/session/reset").status_code for _ in range(5)]
        assert codes == [200, 200, 200, 429, 429]
        assert c.get("/api/status").status_code == 200  # reading still works
    limiter = RateLimiter(2)
    assert [limiter.allow("a"), limiter.allow("a"), limiter.allow("a"), limiter.allow("b")] == [
        True, True, False, True]


def test_demo_mode_is_stricter(monkeypatch):
    monkeypatch.setenv("RESILIENCEAI_DEMO", "1")
    monkeypatch.setenv("RESILIENCEAI_HOSTS", "demo.example")
    demo, normal = Settings.from_env(), Settings()
    assert demo.max_minutes < normal.max_minutes
    assert demo.changes_per_minute < normal.changes_per_minute
    assert demo.allowed_hosts == ("demo.example",)
    app = create_app(demo)
    assert app.docs_url is None and app.openapi_url is None


def test_decision_detail_explains_and_keeps_truth_separate(client):
    client.post("/api/session/start", json={})
    end = time.time() + 25
    found = []
    while time.time() < end and not found:
        found = client.get("/api/decisions?limit=5").json()
        time.sleep(0.3)
    d = found[0]
    body = client.get(f"/api/decisions/{d['client_id']}/{d['window']}").json()
    assert body["reason_text"] and body["window"]["states"] and body["events"]
    assert "attack" in body["lab_truth"]
    assert not {"attack", "truth", "is_attack"} & set(body["decision"])


def test_recorded_results_are_served(client):
    body = client.get("/api/results").json()
    assert {r["policy"] for r in body["summary"]} == {"conventional", "phase1_aware", "confidence",
                                                      "hybrid"}


def test_live_stream_over_a_real_connection(settings):
    import uvicorn
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(settings), host="127.0.0.1", port=port,
                                           log_level="error", timeout_graceful_shutdown=1))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        while not server.started:
            time.sleep(0.05)
        httpx.post(f"{base}/api/session/start", json={})
        seen = []
        with httpx.stream("GET", f"{base}/api/stream", timeout=15) as r:
            assert r.headers["content-type"].startswith("text/event-stream")
            for line in r.iter_lines():
                if line.startswith("data: "):
                    seen.append(json.loads(line[6:]))
                if len(seen) == 4:
                    break
        assert seen[-1]["elapsed"] > seen[0]["elapsed"]
        assert seen[-1]["totals"]["received"] > seen[0]["totals"]["received"]
    finally:
        server.should_exit = True
        thread.join(timeout=15)
