"""Three detectors behind one interface: ``score(features) -> higher is more suspicious``.

Scores are rankings, not probabilities. None of them is calibrated, so no score in this
project should be read as "the chance that this is an attack".
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest, RandomForestClassifier

from .features import FEATURE_NAMES


class Detector:
    """Shared plumbing: median imputation, alert threshold, explanations."""

    name = "detector"

    def fit(self, features: pd.DataFrame, is_attack: pd.Series) -> Detector:
        if len(features) == 0:
            raise ValueError("Cannot train on an empty feature table")
        self.medians_ = features[FEATURE_NAMES].median().fillna(0.0)
        x = self._impute(features)
        benign = x[~is_attack.to_numpy()]
        self.benign_reference_ = pd.Series(np.median(benign, axis=0), index=FEATURE_NAMES)
        self._fit(x, is_attack.to_numpy(), benign)
        self.threshold_ = None
        return self

    def _impute(self, features: pd.DataFrame) -> np.ndarray:
        return features[FEATURE_NAMES].fillna(self.medians_).to_numpy(dtype="float64")

    def score(self, features: pd.DataFrame) -> pd.Series:
        if len(features) == 0:
            return pd.Series(dtype="float64", index=features.index)
        return pd.Series(self._score(self._impute(features)), index=features.index)

    def set_threshold(self, benign_validation_scores: pd.Series, false_positive_rate: float):
        """Same rule for every detector: allow this share of benign validation windows."""
        self.threshold_ = float(np.quantile(benign_validation_scores, 1 - false_positive_rate))

    def explain(self, row: pd.DataFrame, top: int = 3) -> list[tuple[str, float, float]]:
        """Replace one feature at a time with its typical benign value and see how far the
        score falls. Returns (feature, observed value, score drop), biggest drop first."""
        x = self._impute(row)
        base = self._score(x)[0]
        variants = np.repeat(x, len(FEATURE_NAMES), axis=0)
        np.fill_diagonal(variants, self.benign_reference_.to_numpy())
        drops = base - self._score(variants)
        order = np.argsort(-drops, kind="stable")[:top]
        return [(FEATURE_NAMES[i], float(x[0, i]), float(drops[i])) for i in order if drops[i] > 0]

    def _fit(self, x, y, benign): raise NotImplementedError
    def _score(self, x): raise NotImplementedError


class StatisticalBaseline(Detector):
    """Largest one-sided z-score: how far above normal is the most unusual feature?"""

    name = "statistical_baseline"

    def _fit(self, x, y, benign):
        self.mean_ = benign.mean(axis=0)
        self.std_ = np.maximum(benign.std(axis=0), 1e-6)

    def _score(self, x):
        return ((x - self.mean_) / self.std_).max(axis=1)

    def explain(self, row, top=3):
        """The score is a maximum, so replacing one feature often just exposes the next one.
        The z-scores themselves are the honest explanation here."""
        x = self._impute(row)[0]
        z = (x - self.mean_) / self.std_
        order = np.argsort(-z, kind="stable")[:top]
        return [(FEATURE_NAMES[i], float(x[i]), float(z[i])) for i in order if z[i] > 0]


class IsolationForestDetector(Detector):
    """Learns only from benign windows; needs no attack examples."""

    name = "isolation_forest"

    def __init__(self, seed: int, **params):
        self.model = IsolationForest(random_state=seed, **params)

    def _fit(self, x, y, benign):
        self.model.fit(benign)

    def _score(self, x):
        return -self.model.score_samples(x)


class RandomForestDetector(Detector):
    """Supervised: learns from labelled benign and attack windows."""

    name = "random_forest"

    def __init__(self, seed: int, **params):
        self.model = RandomForestClassifier(random_state=seed, class_weight="balanced", **params)

    def _fit(self, x, y, benign):
        if len(np.unique(y)) < 2:
            raise ValueError("Random Forest needs both benign and attack examples")
        self.model.fit(x, y)

    def _score(self, x):
        return self.model.predict_proba(x)[:, 1]


def build_detectors(config: dict) -> list[Detector]:
    seed = config["random_seed"]
    return [
        StatisticalBaseline(),
        IsolationForestDetector(seed, **config["isolation_forest"]),
        RandomForestDetector(seed, **config["random_forest"]),
    ]
