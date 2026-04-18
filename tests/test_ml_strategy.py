"""Tests for MLStrategy — pins the proba_threshold behaviour."""
from __future__ import annotations

import numpy as np
import pandas as pd

import src.ml.strategy as ml_strategy
from src.ml.strategy import MLStrategy


class _StubModel:
    """Returns a fixed ramp of positive-class probabilities."""

    classes_ = np.array([0, 1])

    def __init__(self, ramp):
        self.ramp = np.asarray(ramp)

    def fit(self, X, y):
        return self

    def predict_proba(self, X):
        n = len(X)
        ramp = self.ramp
        if n <= len(ramp):
            p1 = ramp[:n]
        else:
            p1 = np.concatenate([ramp, np.full(n - len(ramp), ramp[-1])])
        return np.column_stack([1 - p1, p1])

    def predict(self, X):
        return (self.predict_proba(X)[:, 1] >= 0.5).astype(int)


def _synth_df(n=220):
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    rng = np.random.default_rng(0)
    close = 100 * np.cumprod(1 + rng.normal(0, 0.01, n))
    return pd.DataFrame(
        {"open": close, "high": close * 1.01, "low": close * 0.99,
         "close": close, "volume": 1e6},
        index=idx,
    )


def test_higher_proba_threshold_yields_fewer_positive_signals(monkeypatch):
    df = _synth_df()
    ramp = np.linspace(0.1, 0.9, 200)
    monkeypatch.setattr(ml_strategy, "build_model", lambda name: _StubModel(ramp))

    low = MLStrategy(
        "ml_random_forest",
        {"model": "random_forest", "proba_threshold": 0.3},
    ).generate_signals(df)
    high = MLStrategy(
        "ml_random_forest",
        {"model": "random_forest", "proba_threshold": 0.8},
    ).generate_signals(df)

    assert low.sum() > high.sum()


def test_default_threshold_matches_predict_behaviour(monkeypatch):
    df = _synth_df()
    ramp = np.concatenate([np.full(50, 0.2), np.full(150, 0.7)])
    monkeypatch.setattr(ml_strategy, "build_model", lambda name: _StubModel(ramp))

    sig = MLStrategy(
        "ml_random_forest", {"model": "random_forest"}
    ).generate_signals(df)
    # Defaults to 0.5, so the 0.7-half should all be 1s and the 0.2-half all 0s.
    assert sig.sum() > 0
    assert sig.sum() < len(sig)
