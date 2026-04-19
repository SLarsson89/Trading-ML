"""ML-based strategy with walk-forward retraining metadata."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .features import build_features
from .labeler import forward_return_label
from .models import build_model, MODEL_NAMES


@dataclass
class MLStrategy:
    name: str
    params: dict
    last_metadata: dict = field(default_factory=dict, init=False)

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        model_name = self.params["model"]
        train_fraction = self.params.get("train_fraction", 0.7)
        horizon = self.params.get("label_horizon_bars", 5)
        threshold = self.params.get("label_threshold_pct", 0.01)
        # Probability threshold for taking a long signal. 0.5 matches
        # predict()'s default; tune higher for higher-conviction trades.
        proba_threshold = self.params.get("proba_threshold", 0.5)
        retrain_every = int(self.params.get("walk_forward_retrain_every_bars", max(1, horizon)))
        min_train_bars = int(self.params.get("walk_forward_min_train_bars", max(50, horizon * 10)))

        features = build_features(df)
        labels = forward_return_label(df, horizon=horizon, threshold=threshold)

        combined = pd.concat([features, labels.rename("y")], axis=1).dropna()
        self.last_metadata = {
            "mode": "ml_walk_forward",
            "label": f"ML-WF {model_name.replace('_', ' ').title()}",
            "model": model_name,
            "tested_bars": 0,
            "tested_days": 0,
            "prediction_rows": 0,
        }
        if len(combined) < max(min_train_bars + 1, 50):
            return pd.Series(0, index=df.index)
        out = pd.Series(0, index=df.index)
        model = None
        next_retrain_at = 0
        feature_cols = [c for c in combined.columns if c != "y"]
        tested_index: list[pd.Timestamp] = []

        for pred_pos in range(len(combined)):
            # Labels for rows closer than `horizon` to the prediction point are
            # not yet known at that point in time, so they must not be used.
            available_train_rows = pred_pos - horizon + 1
            if available_train_rows < min_train_bars:
                continue

            if model is None or pred_pos >= next_retrain_at:
                train_size = max(min_train_bars, int(available_train_rows * train_fraction))
                train_start = max(0, available_train_rows - train_size)
                train_df = combined.iloc[train_start:available_train_rows]
                X_train = train_df[feature_cols].values
                y_train = train_df["y"].values
                if len(np.unique(y_train)) < 2:
                    continue
                model = build_model(model_name)
                model.fit(X_train, y_train)
                next_retrain_at = pred_pos + max(1, retrain_every)

            X_pred = combined.iloc[[pred_pos]][feature_cols].values
            if hasattr(model, "predict_proba"):
                proba = model.predict_proba(X_pred)
                classes = list(model.classes_)
                pos_idx = classes.index(1)
                pred = int(proba[:, pos_idx][0] >= proba_threshold)
            else:
                pred = int(model.predict(X_pred)[0])
            out.loc[combined.index[pred_pos]] = pred
            tested_index.append(pd.Timestamp(combined.index[pred_pos]))

        if tested_index:
            tested_days = pd.Index(tested_index).normalize().nunique()
            self.last_metadata.update({
                "tested_bars": len(tested_index),
                "tested_days": int(tested_days),
                "prediction_rows": len(tested_index),
                "first_test_index": str(tested_index[0]),
                "last_test_index": str(tested_index[-1]),
            })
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
    retrain_every_values = ml_cfg.get("walk_forward_retrain_every_bars_values") or [
        ml_cfg.get("walk_forward_retrain_every_bars", ml_cfg.get("label_horizon_bars", 5))
    ]
    min_train_values = ml_cfg.get("walk_forward_min_train_bars_values") or [
        ml_cfg.get("walk_forward_min_train_bars", 60)
    ]

    exit_keys = list(exits_grid.keys())
    exit_values = [exits_grid[k] for k in exit_keys]

    combos: list[dict] = []
    for model, tf, h, th, retrain_every, min_train in itertools.product(
        models, train_fractions, horizons, thresholds, retrain_every_values, min_train_values
    ):
        for exit_combo in itertools.product(*exit_values):
            params = {
                "model": model,
                "train_fraction": tf,
                "label_horizon_bars": h,
                "label_threshold_pct": th,
                "walk_forward_retrain_every_bars": retrain_every,
                "walk_forward_min_train_bars": min_train,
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
