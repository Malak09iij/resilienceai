# Architecture

Part 1 covers the whole Phase 2 system. Part 2 covers the pipeline parts from Phase 1 that it still uses.

# Part 1: the live system

## Data flow

```mermaid
flowchart LR
  subgraph lab[Isolated laboratory, 127.0.0.1 only]
    C[30 simulated clients] -->|real HTTP| S[Lab service]
    S --> G[Gateway log]
    S --> A[Auth log]
  end
  G --> K[Collector]
  A --> K
  K --> F[Fault gate]
  F --> E[Streaming engine]
  E --> D[(SQLite)]
  D --> API[FastAPI]
  E -->|status every second| API
  API -->|Server-Sent Events| W[Web interface]
  W -->|faults, start, pause| API
  API -.settings.-> F
  C -.what really happened.-> T[Scorekeeper]
  E -.finished verdicts.-> T
  T -.metrics.-> API
```

Dotted lines never enter the engine. It learns about a fault only through missing or damaged events, and never learns the truth about a client.

## One window, step by step

```mermaid
flowchart TD
  A[Window closes, plus 2 s grace] --> B[Measure each log]
  B --> C{Any log silent?}
  C -->|no| D[Score with main model]
  C -->|one| E[Score with main model and backup model]
  D --> F{Score at or above threshold?}
  E --> F
  F -->|yes| S[SUSPICIOUS]
  F -->|no| G{Steady client with no events?}
  G -->|yes| I[INSUFFICIENT, grouped]
  G -->|no| H{Score near threshold?}
  H -->|yes| R[INSUFFICIENT, individual review]
  H -->|no| J{Evidence in a silent log, or a needed field never present?}
  J -->|yes| I
  J -->|no| N[NORMAL]
```

## Components added in Phase 2

| Component | Module | Job |
|---|---|---|
| Streaming engine | `engine.py` | Turns events and a clock into verdicts; used live and in experiments |
| Incidents | `incidents.py` | Opens one incident per failing log instead of one review per client |
| Model training | `phase2.py` | Trains backup models; computes every limit from validation data |
| Evaluation | `evaluate_phase2.py` | Replays recordings, then joins labels |
| Fault gate | `live/gate.py` | Applies your fault settings to live events |
| Session | `live/session.py` | Runs traffic, collector and engine; start, pause, reset |
| Scorekeeper | `live/scorekeeper.py` | Keeps ground truth away from the engine |
| Live storage | `live/store.py` | SQLite tables for events, decisions and windows |
| API | `server/app.py` | Checks input, serves data, streams status |
| Protection | `server/protection.py` | Rate limits, origin check, security headers |
| Interface | `frontend/src/` | Six pages; every number comes from the API |

## Key decisions

**One engine for live use and research.** In Phase 1 the evaluation started from the true list of active clients, which a live system cannot have. The engine now works out whom to judge: clients it sees, plus clients that were active in all of the last three healthy windows but have vanished during a fault. A test checks that it gives the same features and health readings as the Phase 1 batch code.

**Backup models instead of filled-in values.** With the gateway log silent, the main model sees zeros and concludes "quiet client". The auth-only model never expected gateway data, so a burst of failed logins still stands out.

**Only relevant clients are withheld.** The auth log only holds logins. During an auth outage the gateway log still shows who used `/login`, so other clients can still be judged.

**A missing score is never normal.** If no model could score a client, the verdict is INSUFFICIENT_EVIDENCE. The conventional baseline keeps its original flaw so the two can be compared.

**Incidents need confirmation.** A silent log opens an incident at once. A degraded one must stay degraded for two windows, because single noisy windows are common.

**Server-Sent Events, not WebSockets.** Updates only flow from server to browser, and browsers reconnect automatically. Commands use ordinary requests, which are easier to validate and limit.

**Pausing stops laboratory time.** Traffic and window deadlines follow one clock, so a pause does not look like an outage.

**Window length is fixed by training.** It is a setting (`window_seconds`), but models learn what is normal *per 10 seconds*. Change it and you must retrain.

# Part 2: the detection pipeline

| Component | Module | Job |
|---|---|---|
| Lab service and traffic | `lab/` | Produce real HTTP events on 127.0.0.1 |
| Schema | `schema.py` | Define the two sources and which fields are required |
| Ingestion | `ingest.py` | Validate, quarantine, de-duplicate |
| Persistence | `store.py` | Save events and rejects in SQLite |
| Features | `features.py` | Build 11 features per client and window; build ground truth for scoring |
| Detectors | `detectors.py` | Score, set alert thresholds, explain |
| Fault injection | `faults.py` | Damage a *copy* of recorded events |
| Health | `health.py` | Measure telemetry quality and apply limits |
| Decision | `decision.py` | Combine score and health |
| Training | `training.py` | Fit models and choose limits |
| Experiments | `experiment.py`, `metrics.py`, `report.py` | Run, measure, report |

## Key decisions from Phase 1

**Two log sources.** The gateway logs every request and the auth service logs every login. One can fail while the other keeps working, which is how real outages look.

**A missing field is kept; a missing identity is rejected.** An event without a `status` still proves a request happened. An event without a `client_id` cannot be assigned to anyone, so it goes to quarantine with a reason.

**Decisions use only the past.** Window *w* is decided at `(w + 1) × 10 s + 2 s`. Later arrivals are not used for features, and health readings use only events that had arrived by then. `test_assessment_uses_only_past_arrivals` checks this.

**Sources are expected, not discovered.** `health.expected_sources` lists what must be heard from. Every window gets a reading for every expected source, so total silence shows up as `volume_drop = 1` and rising `silence_seconds` rather than as missing data.

**Health and detection are separate.** `health.py` never receives scores, labels or fault settings. Otherwise "the health check works" could just mean "it was told the answer".

## Health measurements

| Measurement | Meaning | Limit |
|---|---|---|
| `missing_field_rate` | Share of expected values that are blank | Calibrated |
| `late_rate` | Share of arrivals that came after their window was decided | Calibrated |
| `duplicate_rate` | Share of arrivals already seen | Calibrated |
| `volume_drop` | How far below its typical volume the source is | Calibrated |
| `silence_seconds` | Time since the source was last heard | Fixed: 1.5 × longest clean silence |

*Calibrated* means the validation session is damaged step by step until the detector misses over 5 percentage points more attacks. The limit sits halfway between the last harmless and the first harmful reading, and never below normal clean variation. If no tested level did harm (duplicates), it is the highest level tested. Silence is never relaxed this way: a dead source is always a breach.

## Phase 1 decision table

| | Telemetry healthy | Telemetry degraded |
|---|---|---|
| Score at or above threshold | SUSPICIOUS | SUSPICIOUS |
| Score below threshold | NORMAL | INSUFFICIENT_EVIDENCE |
| Client not seen | NORMAL | INSUFFICIENT_EVIDENCE |

The conventional detector always uses the left column.
