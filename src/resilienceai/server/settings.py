"""Server settings, read from environment variables. There are no secrets."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    demo: bool = False                       # stricter limits for a public demonstration
    models: Path = Path("models")
    results: Path = Path("results")
    database: Path = Path("live.db")
    static: Path = Path("frontend/dist")
    allowed_hosts: tuple[str, ...] = field(default=("localhost", "127.0.0.1", "testserver"))
    max_minutes: float = 30.0
    requests_per_minute: int = 600
    changes_per_minute: int = 120
    max_streams: int = 20
    max_streams_per_address: int = 6

    @classmethod
    def from_env(cls) -> Settings:
        demo = os.environ.get("RESILIENCEAI_DEMO") == "1"
        hosts = os.environ.get("RESILIENCEAI_HOSTS")
        paths = {name: Path(os.environ[f"RESILIENCEAI_{name.upper()}"])
                 for name in ("models", "results", "database", "static")
                 if f"RESILIENCEAI_{name.upper()}" in os.environ}
        limits = dict(max_minutes=10.0, requests_per_minute=240,
                      changes_per_minute=20, max_streams=40) if demo else {}
        if hosts:
            limits["allowed_hosts"] = tuple(h.strip() for h in hosts.split(",") if h.strip())
        return cls(demo=demo, **paths, **limits)
