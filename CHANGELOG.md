# Changelog

## 0.2.0: Phase 2, live security reliability lab

**Added**
- Streaming engine used by both the live laboratory and the experiments.
- Hybrid decisions: one-log backup models, a borderline band, and client-level evidence checks.
- Source incidents that group widespread telemetry failures.
- Live laboratory: continuous traffic, adjustable faults, predefined suspicious activity, pause and reset.
- FastAPI backend with Server-Sent Events, and a six-page React and TypeScript interface.
- Six newly recorded sessions and a separate Phase 2 evaluation, including combined faults.
- Limits and configuration for a public demonstration (container files untested).
- Tests for the engine, incidents, live sessions, API and interface, plus a browser test.

**Corrected**
- Evaluation no longer tells the detector which clients were active.
- A missing score can no longer become a normal verdict in the new approach.

**Tried and rejected**
- A Random Forest trained on damaged data: lower recall on both clean and damaged validation data.

**Not changed**
- Phase 1 data, configuration, results and tests. `LabService` gained an optional clock and a `drain()` method; its default behaviour is the same.

## 0.1.0: Phase 1

- Recorded dataset, three detectors, five fault types, telemetry health, reliability-aware layer, controlled evaluation.
