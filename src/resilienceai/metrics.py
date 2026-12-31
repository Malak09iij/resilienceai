"""Metrics that keep abstention visible.

An abstaining system can look better simply by refusing hard cases, so every result reports
both views:

  strict     abstained attacks count as *not detected*            (cannot be gamed)
  selective  only decided units count; always read next to coverage

``silent_miss_rate`` is the headline: attacks labelled NORMAL with no warning at all.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .decision import INSUFFICIENT, NORMAL, SUSPICIOUS


def _div(top: float, bottom: float) -> float:
    return float(top / bottom) if bottom else float("nan")


def _f1(precision: float, recall: float) -> float:
    if np.isnan(precision) or np.isnan(recall):
        return float("nan")
    return _div(2 * precision * recall, precision + recall) if precision + recall else 0.0


def evaluate(is_attack: pd.Series, decisions: pd.Series,
             hours: float = float("nan")) -> dict[str, float]:
    """``hours`` is the length of the evaluated period, needed only for workload rates."""
    if not is_attack.index.equals(decisions.index):
        raise ValueError("labels and decisions must describe the same units")
    attack = is_attack.to_numpy(dtype=bool)
    d = decisions.to_numpy()
    tp, fp = int((attack & (d == SUSPICIOUS)).sum()), int((~attack & (d == SUSPICIOUS)).sum())
    silent, tn = int((attack & (d == NORMAL)).sum()), int((~attack & (d == NORMAL)).sum())
    held_attack = int((attack & (d == INSUFFICIENT)).sum())
    held_benign = int((~attack & (d == INSUFFICIENT)).sum())
    n, n_attack = len(attack), int(attack.sum())
    precision, recall = _div(tp, tp + fp), _div(tp, n_attack)
    selective_recall = _div(tp, tp + silent)
    return {
        "units": n, "attacks": n_attack,
        "tp": tp, "fp": fp, "tn": tn, "silent_misses": silent,
        "attacks_withheld": held_attack, "benign_withheld": held_benign,
        "precision": precision,
        "recall": recall,
        "f1": _f1(precision, recall),
        "false_positive_rate": _div(fp, n - n_attack),
        "false_negative_rate": _div(n_attack - tp, n_attack),
        "silent_miss_rate": _div(silent, n_attack),
        "selective_recall": selective_recall,
        "selective_f1": _f1(precision, selective_recall),
        # Cost of abstaining: who is affected, and how much an analyst would have to look at.
        "benign_abstention_rate": _div(held_benign, n - n_attack),
        "withheld_per_hour": _div(held_attack + held_benign, hours),
        "alerts_per_hour": _div(tp + fp, hours),
        "withheld_attack_share": _div(held_attack, held_attack + held_benign),
        "abstention_rate": _div(held_attack + held_benign, n),
        "coverage": 1 - _div(held_attack + held_benign, n),
    }


def random_control_silent_miss_rate(silent_conventional: int, negatives: int, withheld: int,
                                    attacks: int) -> float:
    """Expected silent-miss rate if the same number of NORMAL verdicts were withheld at random.
    Computed exactly, so there is no sampling noise in this control."""
    return _div(silent_conventional * (1 - _div(withheld, negatives)), attacks)


def confidence_control(scores: pd.Series, threshold: float, withheld: int) -> pd.Series:
    """Same number of withheld verdicts, but chosen by closeness to the alert threshold.

    This control picks its cases with the whole session in view, which a live system could
    not do. That makes it a generous (hard to beat) comparison.
    """
    alert = (scores >= threshold).to_numpy()
    decisions = np.where(alert, SUSPICIOUS, NORMAL).astype(object)
    ranked = np.argsort(-scores.fillna(-np.inf).to_numpy(), kind="stable")
    decisions[ranked[~alert[ranked]][:withheld]] = INSUFFICIENT
    return pd.Series(decisions, index=scores.index)


def matched_coverage(is_attack: pd.Series, scores: pd.Series, severity: pd.Series,
                     threshold: float, coverages: list[float]) -> list[dict]:
    """Compare abstention strategies that withhold exactly the same number of verdicts.

    Every strategy keeps the same alerts and may only withhold NORMAL verdicts; they differ
    solely in *which* ones:
      health             windows with the worst telemetry first
      confidence         scores closest to the alert threshold first
      health+confidence  worst telemetry first, closest score as tie-break
      random             no information

    All clients in a window share one health severity. Ties are resolved by exact expectation
    (as if the order inside the tie were random), so no strategy gains from row order.
    """
    normal = ~(scores >= threshold).to_numpy()
    attack = is_attack.to_numpy(dtype=bool)
    sev, score = severity.to_numpy(dtype=float), scores.fillna(-np.inf).to_numpy()
    ranks = {
        "health": pd.Series(-sev[normal]).rank(method="dense"),
        "confidence": pd.Series(-score[normal]).rank(method="dense"),
        "health+confidence": pd.Series(
            list(zip(-sev[normal], -score[normal], strict=True))).map(
                {k: i for i, k in enumerate(sorted(set(zip(-sev[normal], -score[normal],
                                                          strict=True))))}),
        "random": pd.Series(np.zeros(int(normal.sum()))),
    }
    missed = attack[normal]
    rows = []
    for coverage in coverages:
        withheld = round((1 - coverage) * len(attack))
        if withheld > normal.sum():
            continue  # cannot reach this coverage without withholding alerts
        for strategy, rank in ranks.items():
            groups = pd.DataFrame({"rank": rank.to_numpy(), "missed": missed}).groupby("rank")
            size, hits = groups.size().to_numpy(), groups["missed"].sum().to_numpy()
            taken = np.clip(withheld - (np.cumsum(size) - size), 0, size)
            caught = float((hits * taken / size).sum())
            rows.append({"strategy": strategy, "target_coverage": coverage,
                         "coverage": 1 - withheld / len(attack), "withheld": withheld,
                         "recall": _div((attack & ~normal).sum(), attack.sum()),
                         "silent_miss_rate": _div(missed.sum() - caught, attack.sum()),
                         "benign_abstention_rate": _div(withheld - caught, (~attack).sum()),
                         "withheld_attack_share": _div(caught, withheld)})
    return rows


def campaign_latency(units: pd.DataFrame, decisions: pd.Series, window: float, grace: float,
                     start: float, end: float) -> dict[str, float]:
    """Time from a campaign's first request to the first alert on that client.

    Undetected campaigns have no latency, so the detected share is reported beside the median.
    """
    attacks = units[units["is_attack"]].assign(decision=decisions[units["is_attack"]])
    latencies, total = [], 0
    for _, group in attacks.groupby("campaign"):
        began = group["first_attack"].min()
        if not start <= began < end:
            continue
        total += 1
        alerts = group.index.get_level_values("window")[group["decision"] == SUSPICIOUS]
        if len(alerts):
            latencies.append((alerts.min() + 1) * window + grace - began)
    return {"campaigns": total, "campaigns_detected": _div(len(latencies), total),
            "median_latency_s": float(np.median(latencies)) if latencies else float("nan")}


def health_timing(degraded: pd.Series, window: float, grace: float, start: float,
                  end: float) -> dict[str, float]:
    """How long until the monitor noticed the fault, and until it trusted the data again."""
    decided_at = (degraded.index.to_numpy() + 1) * window + grace
    flags = degraded.to_numpy(dtype=bool)
    during = flags & (decided_at > start) & (decided_at <= end + grace)
    healthy_after = ~flags & (decided_at >= end)
    return {
        "time_to_notice_s": float(decided_at[during][0] - start) if during.any() else float("nan"),
        "recovery_s": float(decided_at[healthy_after][0] - end)
        if during.any() and healthy_after.any() else float("nan"),
    }
