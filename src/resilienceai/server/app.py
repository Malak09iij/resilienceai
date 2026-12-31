"""HTTP API for the live laboratory. Interactive documentation is at /api/docs locally."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..engine import REASONS, usable_by_fallback
from ..features import FEATURE_NAMES, FEATURES
from ..live.gate import FaultSettings
from ..live.session import LabError, LiveSession
from ..live.store import LiveStore
from ..phase2 import load_phase2, load_phase2_config
from ..schema import AUTH, GATEWAY
from . import protection
from .settings import Settings

Share = Annotated[float, Field(ge=0, le=0.9)]
ClientId = Annotated[str, Path(pattern=r"^s\d{1,6}-c\d{2,3}$")]
AttackKind = Literal["brute_force", "slow_brute_force", "content_discovery", "bulk_scraping",
                     "password_spray"]
Verdict = Literal["NORMAL", "SUSPICIOUS", "INSUFFICIENT_EVIDENCE"]


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suspicious_background: bool = True


class FaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    missing_records: Share = 0.0
    missing_fields: Share = 0.0
    delayed_events: Share = 0.0
    duplicates: Share = 0.0
    auth_outage: bool = False
    gateway_outage: bool = False


class ActivityRequest(BaseModel):
    """Only predefined activity against the built-in service. There is no target to choose."""
    model_config = ConfigDict(extra="forbid")
    kind: AttackKind
    seconds: Annotated[int, Field(ge=10, le=120)] = 40


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    lab: dict = {"session": None, "models": None, "problem": None}
    streams: Counter[str] = Counter()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            config = load_phase2_config()
            lab["models"] = load_phase2(settings.models)
            lab["session"] = LiveSession(lab["models"], config, LiveStore(settings.database),
                                         settings.max_minutes)
        except (OSError, ValueError) as error:
            lab["problem"] = str(error)
        yield
        if lab["session"]:
            await asyncio.to_thread(lab["session"].reset)

    app = FastAPI(title="ResilienceAI laboratory", version="0.2.0", lifespan=lifespan,
                  docs_url=None if settings.demo else "/api/docs", redoc_url=None,
                  openapi_url=None if settings.demo else "/api/openapi.json")
    app.state.lab = lab
    protection.install(app, settings.requests_per_minute, settings.changes_per_minute)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))

    @app.exception_handler(LabError)
    async def lab_error(_: Request, error: LabError):
        return JSONResponse({"detail": str(error)}, 409)

    def session() -> LiveSession:
        if lab["session"] is None:
            raise HTTPException(503, lab["problem"] or "The laboratory is not ready.")
        return lab["session"]

    def store() -> LiveStore:
        return session()._store

    def status_body() -> dict:
        if lab["session"] is None:
            return {"state": "unavailable", "error": lab["problem"], "demo": settings.demo}
        return {**lab["session"].snapshot(), "demo": settings.demo}

    # --- laboratory controls ---------------------------------------------------------------
    @app.get("/api/status")
    def status() -> dict:
        return status_body()

    @app.post("/api/session/start")
    def start(body: StartRequest) -> dict:
        session().start(body.suspicious_background)
        return status_body()

    @app.post("/api/session/pause")
    def pause() -> dict:
        session().pause()
        return status_body()

    @app.post("/api/session/resume")
    def resume() -> dict:
        session().resume()
        return status_body()

    @app.post("/api/session/reset")
    def reset() -> dict:
        session().reset()
        return status_body()

    @app.put("/api/faults")
    def set_faults(body: FaultRequest) -> dict:
        session().set_faults(FaultSettings(**body.model_dump()))
        return status_body()

    @app.delete("/api/faults")
    def restore_telemetry() -> dict:
        session().set_faults(FaultSettings())
        return status_body()

    @app.post("/api/activity")
    def activity(body: ActivityRequest) -> dict:
        return session().launch_attack(body.kind, body.seconds)

    # --- live data -------------------------------------------------------------------------
    @app.get("/api/stream")
    async def stream(request: Request) -> StreamingResponse:
        address = request.client.host if request.client else "unknown"
        if (sum(streams.values()) >= settings.max_streams
                or streams[address] >= settings.max_streams_per_address):
            raise HTTPException(429, "Too many open live connections.")

        async def updates():
            streams[address] += 1
            try:
                while not await request.is_disconnected():
                    yield f"event: status\ndata: {json.dumps(status_body())}\n\n"
                    await asyncio.sleep(1.0)
            finally:
                streams[address] -= 1

        return StreamingResponse(updates(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/windows")
    def windows(limit: Annotated[int, Query(ge=1, le=360)] = 60) -> list[dict]:
        return store().windows(limit)

    @app.get("/api/events")
    def events(source: Literal["gateway", "auth"] | None = None, verdict: Verdict | None = None,
               search: Annotated[str | None, Query(max_length=60)] = None,
               decided: bool = False,
               before_row: Annotated[int | None, Query(ge=1)] = None,
               limit: Annotated[int, Query(ge=1, le=200)] = 100) -> list[dict]:
        return store().events(source=source, verdict=verdict, search=search,
                              before_row=before_row, limit=limit, decided=decided)

    @app.get("/api/decisions")
    def decisions(verdict: Verdict | None = None, reviewable: bool = False,
                  limit: Annotated[int, Query(ge=1, le=200)] = 100) -> list[dict]:
        return store().decisions(verdict=verdict, reviewable=reviewable, limit=limit)

    @app.get("/api/decisions/{client_id}/{window}")
    def decision(client_id: ClientId, window: Annotated[int, Path(ge=0, le=100_000)]) -> dict:
        found = store().decision(client_id, window)
        if not found:
            raise HTTPException(404, "No decision was stored for this client and window.")
        return {"decision": found, "reason_text": REASONS[found["reason"]],
                "factors": _factors(lab["models"], found),
                "window": store().window(window),
                "events": store().related_events(client_id, window),
                "lab_truth": session().scorekeeper.truth_for(client_id, window)}

    @app.get("/api/incidents")
    def incidents() -> list[dict]:
        return session().incidents()

    @app.get("/api/performance")
    def performance() -> list[dict]:
        return session().scorekeeper.report()

    # --- recorded experiment results ---------------------------------------------------------
    @app.get("/api/results")
    def results() -> dict:
        folder = settings.results / "phase2"
        try:
            return {name: _records(pd.read_csv(folder / f"{name}.csv"))
                    for name in ("summary", "matched_summary", "attacks_summary",
                                 "incidents_summary", "selection")}
        except FileNotFoundError as error:
            raise HTTPException(404, "No Phase 2 results found. Run "
                                     "'resilienceai experiment-phase2' first.") from error

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"],
                   include_in_schema=False)
    def unknown(rest: str):
        raise HTTPException(404, "Unknown API address.")

    if (settings.static / "index.html").is_file():
        app.mount("/", StaticFiles(directory=settings.static, html=True))
    return app


def _factors(models, found: dict) -> list[dict]:
    """Which features pushed the score up, using the same method as Phase 1."""
    if not found["observed"] or found["score_hybrid"] is None:
        return []
    row = pd.DataFrame([{k: np.nan if v is None else v for k, v in found["features"].items()}],
                       columns=FEATURE_NAMES).astype(float)
    model = models.main
    if found["model"] != "full":
        lost = GATEWAY if found["model"] == "auth_only" else AUTH
        model, row = models.fallback[lost], usable_by_fallback(row, lost)
    return [{"feature": name, "label": FEATURES[name], "value": value, "effect": effect}
            for name, value, effect in model.explain(row, top=5)]


def _records(frame: pd.DataFrame) -> list[dict]:
    return frame.astype(object).where(frame.notna(), None).to_dict("records")
