"""The reliability-aware decision layer.

Principle: evidence of an attack is still evidence when some telemetry is missing, but the
*absence* of evidence means nothing when the telemetry that would show it is broken.

                     telemetry healthy     telemetry degraded
  score >= threshold SUSPICIOUS            SUSPICIOUS (flagged as degraded)
  score <  threshold NORMAL                INSUFFICIENT_EVIDENCE
  client not seen    NORMAL                INSUFFICIENT_EVIDENCE

The conventional detector uses only the left column, always.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

NORMAL = "NORMAL"
SUSPICIOUS = "SUSPICIOUS"
INSUFFICIENT = "INSUFFICIENT_EVIDENCE"


def decide_conventional(scores: pd.Series, threshold: float) -> pd.Series:
    """NaN means "no telemetry for this client". No data, no alert: silently NORMAL."""
    return pd.Series(np.where(scores >= threshold, SUSPICIOUS, NORMAL), index=scores.index)


def decide_reliability_aware(scores: pd.Series, threshold: float,
                             degraded: pd.Series) -> pd.Series:
    """``degraded`` must be aligned with ``scores``. An unknown health state counts as degraded."""
    if not scores.index.equals(degraded.index):
        raise ValueError("scores and degraded must describe the same units")
    unreliable = degraded.astype("boolean").fillna(True).to_numpy(dtype=bool)
    alert = (scores >= threshold).to_numpy()
    return pd.Series(np.select([alert, unreliable], [SUSPICIOUS, INSUFFICIENT], NORMAL),
                     index=scores.index)
