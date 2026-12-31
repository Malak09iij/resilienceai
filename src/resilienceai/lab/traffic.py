"""Simulated clients that send real HTTP requests to the local lab service.

Every client is a thread with its own seeded random generator. The *plan* (who does what,
when) is therefore reproducible; exact timings are not, because they are real.

Benign traffic is built to overlap with attack traffic on purpose:
  forgetful users fail several logins, a crawler requests many pages (some dead links),
  an export job downloads large responses, and an office gateway logs in many users.
"""

from __future__ import annotations

import http.client
import json
import random
import threading
import time
from dataclasses import dataclass, field

from .service import LOOPBACK, PAGES, USERS

ATTACK_KINDS = ("brute_force", "slow_brute_force", "content_discovery", "bulk_scraping",
                "password_spray")
USERNAMES = sorted(USERS)


@dataclass
class GroundTruth:
    """Labels are written here by the clients. They never enter the telemetry stream."""

    rows: list[tuple[str, str, str]] = field(default_factory=list)  # request_id, campaign, kind
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, request_id: str, campaign: str, kind: str) -> None:
        with self._lock:
            self.rows.append((request_id, campaign, kind))


class Client(threading.Thread):
    def __init__(self, port: int, client_id: str, profile: str, seed: str, stop_at: float,
                 truth: GroundTruth, campaigns: list[tuple[float, float, str]] | None = None):
        super().__init__(daemon=True)
        self.client_id, self.profile, self.stop_at = client_id, profile, stop_at
        self.rng = random.Random(seed)
        self.truth = truth
        self.campaigns = campaigns or []
        self.failures = 0
        self._port = port
        self._conn = http.client.HTTPConnection(LOOPBACK, port, timeout=10)
        self._count = 0
        self._attack: tuple[str, str] | None = None  # (campaign id, kind) while attacking

    # --- low-level request helper -------------------------------------------------------
    def _send(self, method: str, path: str, payload: dict | None = None) -> None:
        self._count += 1
        request_id = f"{self.client_id}-{self._count:06d}"
        headers = {"X-Lab-Client": self.client_id, "X-Request-Id": request_id}
        if self._attack:
            self.truth.add(request_id, *self._attack)
        try:
            self._conn.request(method, path, json.dumps(payload) if payload else None, headers)
            self._conn.getresponse().read()
        except (OSError, http.client.HTTPException):
            self.failures += 1
            self._conn.close()

    def _login(self, username: str, correct: bool) -> None:
        password = USERS[username] if correct else f"wrong-{self.rng.randrange(10**6)}"
        self._send("POST", "/login", {"username": username, "password": password})

    def _pause(self, mean: float) -> None:
        """Exponential think time, never sleeping past the end of the session."""
        delay = min(self.rng.expovariate(1 / mean), mean * 5)
        time.sleep(max(0.0, min(delay, self.stop_at - time.time())))

    # --- behaviour ----------------------------------------------------------------------
    def run(self) -> None:
        start = time.time()
        time.sleep(self.rng.random() * 2)
        behave = getattr(self, f"_{self.profile}")
        while time.time() < self.stop_at:
            elapsed = time.time() - start
            active = next((c for c in self.campaigns if c[0] <= elapsed < c[1]), None)
            if active:
                self._attack = (f"{self.client_id}@{active[0]:.0f}", active[2])
                getattr(self, f"_attack_{active[2]}")()
            else:
                self._attack = None
                behave()
        self._conn.close()

    def _browser(self) -> None:
        roll = self.rng.random()
        if roll < 0.10:
            user = self.rng.choice(USERNAMES)
            # Most people log in at once; some mistype; a few have really forgotten.
            wrong = self.rng.choices([0, 1, 2, 5], weights=[75, 14, 6, 5])[0]
            for _ in range(wrong):
                self._login(user, correct=False)
                self._pause(2.0)
            self._login(user, correct=True)
        elif roll < 0.13:
            self._send("GET", f"/old-page-{self.rng.randrange(20)}")
        elif roll < 0.18:
            self._send("GET", f"/api/records?page={self.rng.randrange(50)}")
        else:
            self._send("GET", self.rng.choice(PAGES))
        self._pause(2.0)

    def _crawler(self) -> None:
        dead_link = self.rng.random() < 0.15
        path = f"/old-page-{self.rng.randrange(20)}" if dead_link else self.rng.choice(PAGES)
        self._send("GET", path)
        self._pause(0.5)

    def _export_job(self) -> None:
        for page in range(self.rng.randrange(8, 25)):
            self._send("GET", f"/api/records?page={page}")
            self._pause(0.5)
        self._pause(25.0)

    def _office(self) -> None:
        """Many people behind one address: many usernames, a normal mistype rate."""
        if self.rng.random() < 0.35:
            user = self.rng.choice(USERNAMES)
            if self.rng.random() < 0.2:
                self._login(user, correct=False)
                self._pause(1.0)
            self._login(user, correct=True)
        else:
            self._send("GET", self.rng.choice(PAGES))
        self._pause(0.6)

    # --- attacks (only ever aimed at the loopback lab service) ----------------------------
    def _attack_brute_force(self) -> None:
        self._login("user007", correct=False)
        self._pause(0.6)

    def _attack_slow_brute_force(self) -> None:
        self._login("user042", correct=False)
        self._pause(3.0)

    def _attack_password_spray(self) -> None:
        self._login(self.rng.choice(USERNAMES), correct=False)
        self._pause(1.5)

    def _attack_content_discovery(self) -> None:
        self._send("GET", f"/{self.rng.choice(['admin', 'backup', 'config', 'old', 'test'])}"
                          f"-{self.rng.randrange(5000)}")
        self._pause(0.6)

    def _attack_bulk_scraping(self) -> None:
        self._send("GET", f"/api/records?page={self.rng.randrange(5000)}")
        self._pause(0.35)


def plan_session(seed: int, duration: float, attack_kinds: list[str], n_browsers: int,
                 n_attackers: int) -> list[dict]:
    """Decide which clients exist and when each attacker is active. Pure and seeded."""
    rng = random.Random(f"plan-{seed}")
    profiles = ["browser"] * n_browsers + ["crawler"] * 2 + ["export_job"] * 2 + ["office"] * 2
    clients = [{"profile": p, "campaigns": []} for p in profiles]
    for i in range(n_attackers):
        # Attackers browse normally between campaigns, so a client is not simply "bad".
        campaigns, t, turn = [], rng.uniform(10, 60), i
        while t < duration - 20:
            length = rng.uniform(30, 70)
            campaigns.append((t, min(t + length, duration), attack_kinds[turn % len(attack_kinds)]))
            turn += 1
            t += length + rng.uniform(40, 110)
        clients.append({"profile": "browser", "campaigns": campaigns})
    rng.shuffle(clients)
    for index, client in enumerate(clients):
        # Ids are unique per session, so no client can appear in two dataset splits.
        client["client_id"] = f"s{seed}-c{index:02d}"
    return clients
