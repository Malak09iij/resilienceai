"""The telemetry event schema shared by every component.

Two independent log sources describe the same service:

* ``gateway`` - one record per HTTP request (like an nginx access log)
* ``auth``    - one record per login attempt (like an identity-provider log)

Fields are split into two groups because their absence means different things:

* IDENTITY fields say *which* event this is. Without them an event cannot be placed in a
  window, so it is rejected.
* MEASUREMENT fields say *what* was observed. Without them the event still proves that
  something happened, so it is kept and the gap is counted by the health monitor.
"""

GATEWAY = "gateway"
AUTH = "auth"
SOURCES = (GATEWAY, AUTH)

IDENTITY_FIELDS = ["event_id", "source", "event_time", "arrival_time", "client_id"]

MEASUREMENT_FIELDS = {
    GATEWAY: ["path", "status", "bytes_out", "latency_ms"],
    AUTH: ["username", "outcome"],
}

NUMERIC_FIELDS = ["event_time", "arrival_time", "status", "bytes_out", "latency_ms"]

COLUMNS = IDENTITY_FIELDS + MEASUREMENT_FIELDS[GATEWAY] + MEASUREMENT_FIELDS[AUTH]
