"""ML-based strategy: trains on first `train_fraction` of the data and
generates 0/1 signals on the remaining out-of-sample tail."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .features import build_features
from .labeler import forward_return_label
from .models import build_model, MODEL_NAMES


@dataclass
class MLStrategy:
    name: str
    params: dict

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        model_name = self.params["model"]
        train_fraction = self.params.get("train_fraction", 0.7)
        horizon = self.params.get("label_horizon_bars", 5)
        threshold = self.params.get("label_threshold_pct", 0.01)
        # Probability threshold for taking a long signal. 0.5 matches
        # predict()'s default; tune higher for higher-conviction trades.
        proba_threshold = self.params.get("proba_threshold", 0.5)

        features = build_features(df)
        labels = forward_return_label(df, horizon=horizon, threshold=threshold)

        combined = pd.concat([features, labels.rename("y")], axis=1).dropna()
        if len(combined) < 50:
            return pd.Series(0, index=df.index)

        split = int(len(combined) * train_fraction)
        if split < 20 or split >= len(combined) - 5:
            return pd.Series(0, index=df.index)

        X_train = combined.iloc[:split].drop(columns=["y"]).values
        y_train = combined.iloc[:split]["y"].values
        X_test = combined.iloc[split:].drop(columns=["y"]).values

        if len(np.unique(y_train)) < 2:
            return pd.Series(0, index=df.index)

        model = build_model(model_name)
        model.fit(X_train, y_train)

        if hasattr(model, "predict_proba"):
            proba = model.predict_proba(X_test)
            # Locate the index of the positive class (label == 1). If the
            # model only saw one class in training we already returned above.
            classes = list(getattr(model, "classes_", [0, 1]))
            pos_idx = classes.index(1) if 1 in classes else len(classes) - 1
            preds = (proba[:, pos_idx] >= proba_threshold).astype(int)
        else:
            preds = model.predict(X_test).astype(int)

        out = pd.Series(0, index=df.index)
        out.loc[combined.iloc[split:].index] = preds
        return out.astype(int)


def build_ml_combinations(
    ml_cfg: dict, exits_grid: dict
) -> list[dict]:
    import hashlib
    import itertools
    import json

    if not ml_cfg.get("enabled"):
        return []

    models = ml_cfg.get("models") or MODEL_NAMES
    train_fractions = ml_cfg.get("train_fractions") or [ml_cfg.get("train_fraction", 0.7)]
    horizons = ml_cfg.get("horizons") or [ml_cfg.get("label_horizon_bars", 5)]
    thresholds = ml_cfg.get("thresholds") or [ml_cfg.get("label_threshold_pct", 0.01)]

    exit_keys = list(exits_grid.keys())
    exit_values = [exits_grid[k] for k in exit_keys]

    combos: list[dict] = []
    for model, tf, h, th in itertools.product(models, train_fractions, horizons, thresholds):
        for exit_combo in itertools.product(*exit_values):
            params = {
                "model": model,
                "train_fraction": tf,
                "label_horizon_bars": h,
                "label_threshold_pct": th,
            }
            exits = dict(zip(exit_keys, exit_combo))
            combo = {
                "strategy": f"ml_{model}",
                "params": params,
                "exits": exits,
            }
            payload = json.dumps(
                {"s": combo["strategy"], "p": combo["params"], "e": combo["exits"]},
                sort_keys=True,
                default=str,
            )
            combo["key"] = hashlib.sha1(payload.encode()).hexdigest()[:16]
            combos.append(combo)
    return combos
