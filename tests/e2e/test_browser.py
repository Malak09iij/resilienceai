"""Drives the real application in a real browser: server, live traffic, faults, all six pages.

Not part of the normal test run. It needs trained models and a built frontend:
    pip install -e ".[e2e]" && playwright install chromium
    pytest tests/e2e
Set CHROMIUM_PATH to use a browser that is already installed.
"""

import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect
ROOT = Path(__file__).resolve().parents[2]
SHOTS = os.environ.get("SCREENSHOTS")


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    if not (ROOT / "models/phase2.joblib").is_file():
        pytest.skip("train the models first")
    if not (ROOT / "frontend/dist/index.html").is_file():
        pytest.skip("build the frontend first")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "RESILIENCEAI_DATABASE": str(tmp_path_factory.mktemp("db") / "live.db")}
    server = subprocess.Popen([sys.executable, "-m", "resilienceai.cli", "serve", "--port",
                               str(port)], cwd=ROOT, env=env)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(f"{url}/api/status", timeout=1)
            break
        except OSError:
            time.sleep(0.2)
    yield url
    server.terminate()
    server.wait(timeout=15)


@pytest.fixture(scope="module")
def page(base):
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.problems = []
        page.on("pageerror", lambda e: page.problems.append(str(e)))
        page.on("console", lambda m: page.problems.append(m.text) if m.type == "error" else None)
        yield page
        browser.close()


def shot(page, name):
    if SHOTS:
        page.evaluate("window.scrollTo(0, 0)")
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


def test_whole_journey(page, base):
    page.goto(base)
    expect(page.get_by_text("No laboratory data yet")).to_be_visible()
    page.get_by_role("link", name="Start a session in the Experiment lab").click()
    page.get_by_role("button", name="Start session").click()
    expect(page.get_by_text("Session started.")).to_be_visible()
    # Healthy period, long enough for the engine to learn who is normally present.
    expect(page.get_by_role("banner")).to_contain_text(re.compile(r"01:0\d"), timeout=80_000)

    # Gateway outage: must become visible through telemetry, as an incident.
    page.get_by_label("Gateway log outage").check()
    page.get_by_role("button", name="Apply faults").click()
    expect(page.get_by_text("Faults applied.")).to_be_visible()
    page.get_by_role("button", name="Run activity").click()
    expect(page.get_by_text(re.compile("Brute-force login started from"))).to_be_visible()
    page.get_by_role("link", name="Overview").click()
    sources = page.get_by_role("region", name="Source availability")
    expect(sources.get_by_text("Silent", exact=True)).to_be_visible(timeout=30_000)
    expect(page.get_by_role("region", name="Source incidents")).to_contain_text("Open")
    page.wait_for_timeout(30_000)
    shot(page, "overview")

    # Restore, then a partial fault.
    page.get_by_role("link", name="Experiment lab").click()
    page.get_by_role("button", name="Restore telemetry").click()
    expect(page.get_by_text("Telemetry restored.")).to_be_visible()
    page.wait_for_timeout(35_000)
    page.get_by_role("slider", name=re.compile("Missing fields")).fill("40")
    page.get_by_role("button", name="Apply faults").click()
    page.wait_for_timeout(30_000)
    table = page.get_by_role("region", name="Live performance by phase")
    for phase in ("Before fault", "During fault", "After fault"):
        expect(table).to_contain_text(phase)
    shot(page, "experiment-lab")

    page.get_by_role("link", name="Live event monitor").click()
    page.get_by_role("searchbox").fill("login")
    page.get_by_label("Client verdict").select_option("decided")
    stream = page.get_by_role("region", name="Event stream")
    expect(stream).to_contain_text("/login")
    expect(stream).not_to_contain_text("/profile")
    expect(stream).not_to_contain_text("Not decided yet")
    shot(page, "event-monitor")

    page.get_by_role("link", name="Investigation").click()
    shot(page, "investigation-queue")
    page.get_by_role("combobox").select_option("verdict=SUSPICIOUS")
    page.get_by_role("region", name="Decisions").get_by_role("link").first.click()
    expect(page.get_by_role("heading", name="What pushed the score up")).to_be_visible()
    page.get_by_role("button", name="Reveal what really happened").click()
    shot(page, "investigation-detail")

    page.get_by_role("link", name="Detection comparison").click()
    expect(page.get_by_role("region", name="Matched comparison")).to_contain_text("Random")
    shot(page, "detection-comparison")
    page.get_by_role("link", name="Research and methodology").click()
    expect(page.get_by_role("heading", name="Research question")).to_be_visible()
    shot(page, "research")

    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("link", name="Overview").click()
    expect(page.get_by_role("region", name="Source availability")).to_be_visible()
    overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    shot(page, "overview-mobile")
    assert overflow <= 0

    page.get_by_role("link", name="Experiment lab").click()
    page.get_by_role("button", name="Pause").click()
    expect(page.get_by_role("banner")).to_contain_text("Paused")
    page.get_by_role("button", name="Reset").click()
    expect(page.get_by_role("banner")).to_contain_text("Not started")
    assert page.problems == []
