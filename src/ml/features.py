"""Build a feature matrix from all registered indicators."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..indicators import registry as ind


_DEFAULT_FEATURES = [
    "sma", "ema", "rsi", "macd", "bollinger", "stochastic", "adx",
    "atr", "williams_r", "cci", "roc", "obv", "cmf",
]


def build_features(df: pd.DataFrame, feature_names: list[str] | None = None) -> pd.DataFrame:
    feature_names = feature_names or _DEFAULT_FEATURES
    out = pd.DataFrame(index=df.index)
    out["ret_1"] = df["close"].pct_change()
    out["ret_5"] = df["close"].pct_change(5)
    out["vol_ratio"] = df["volume"] / df["volume"].rolling(20).mean()

    for name in feature_names:
        if name not in ind.REGISTRY:
            continue
        spec = ind.get(name)
        try:
            val = spec.func(df, **spec.default_params)
        except Exception:
            continue
        if isinstance(val, pd.DataFrame):
            for col in val.columns:
                out[f"{name}_{col}"] = val[col]
        else:
            out[name] = val

    out = out.replace([np.inf, -np.inf], np.nan)
    return out
