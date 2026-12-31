"""Turn events into one row of features per (client, 10-second window).

Causality rule: a window is decided at ``window end + grace``. Events that arrive after that
moment are too late to be used, exactly as they would be in a live system.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .schema import AUTH, GATEWAY

FEATURES = {
    "requests": "number of HTTP requests",
    "client_errors": "number of 4xx responses",
    "client_error_rate": "share of responses that were 4xx",
    "not_found": "number of 404 responses",
    "distinct_paths": "number of different URL paths",
    "log_bytes": "log(1 + bytes downloaded)",
    "mean_latency_ms": "average response time",
    "login_attempts": "login attempts",
    "login_failures": "failed logins",
    "login_failure_rate": "share of login attempts that failed",
    "distinct_usernames": "different usernames tried",
}
FEATURE_NAMES = list(FEATURES)


def add_window(events: pd.DataFrame, window: float, grace: float) -> pd.DataFrame:
    """Add the window index, and whether the event arrived in time to be used."""
    out = events.copy()
    out["window"] = np.floor(out["event_time"] / window).astype("int64")
    out["on_time"] = out["arrival_time"] <= (out["window"] + 1) * window + grace
    return out


def extract_features(events: pd.DataFrame, window: float, grace: float) -> pd.DataFrame:
    """Return features indexed by (client_id, window). Clients with no usable events in a
    window have *no row* - nobody can compute features for something that was not seen."""
    frame = add_window(events, window, grace)
    frame = frame[frame["on_time"]]
    key = ["client_id", "window"]

    gw = frame[frame["source"] == GATEWAY]
    gw = gw.assign(
        known=gw["status"].notna(),
        is_4xx=gw["status"].between(400, 499),
        is_404=gw["status"] == 404,
    )
    g = gw.groupby(key, observed=True)
    gateway = pd.DataFrame({
        "requests": g.size(),
        "client_errors": g["is_4xx"].sum(),
        "known": g["known"].sum(),
        "not_found": g["is_404"].sum(),
        "distinct_paths": g["path"].nunique(),
        "log_bytes": np.log1p(g["bytes_out"].sum()),
        "mean_latency_ms": g["latency_ms"].mean(),
    })
    # Rates use only responses whose status is known, so a gap is not counted as success.
    known = gateway.pop("known").replace(0, np.nan)
    gateway["client_error_rate"] = gateway["client_errors"] / known

    au = frame[frame["source"] == AUTH]
    au = au.assign(known=au["outcome"].notna(), failed=(au["outcome"] == "failure").fillna(False))
    a = au.groupby(key, observed=True)
    auth = pd.DataFrame({
        "login_attempts": a.size(),
        "login_failures": a["failed"].sum(),
        "known": a["known"].sum(),
        "distinct_usernames": a["username"].nunique(),
    })
    known = auth.pop("known").replace(0, np.nan)
    auth["login_failure_rate"] = auth["login_failures"] / known

    table = gateway.join(auth, how="outer")
    # Seeing no events of a kind means a count of zero. Averages and rates stay unknown (NaN);
    # the detector imputes those with the training median.
    counts = ["requests", "client_errors", "not_found", "distinct_paths", "log_bytes",
              "login_attempts", "login_failures", "distinct_usernames"]
    table[counts] = table[counts].astype("float64").fillna(0.0)
    return table[FEATURE_NAMES].astype("float64").sort_index()


def ground_truth_units(clean_events: pd.DataFrame, labels: pd.DataFrame,
                       window: float) -> pd.DataFrame:
    """Every (client, window) in which something really happened, with its true label.

    Built from the *undamaged* capture, so a client that vanished because of a fault still
    counts. Used only for scoring, never by the detector or the health monitor.
    """
    frame = clean_events[clean_events["source"] == GATEWAY]
    request_id = frame["event_id"].str.removeprefix("gw-")
    frame = pd.DataFrame({
        "client_id": frame["client_id"],
        "window": np.floor(frame["event_time"] / window).astype("int64"),
        "event_time": frame["event_time"],
        "request_id": request_id,
    }).merge(labels, on="request_id", how="left")
    frame["attack_time"] = frame["event_time"].where(frame["campaign"].notna())
    units = frame.groupby(["client_id", "window"]).agg(
        campaign=("campaign", "first"), attack_kind=("attack_kind", "first"),
        first_attack=("attack_time", "min"),
    )
    units["is_attack"] = units["campaign"].notna()
    return units.sort_index()
