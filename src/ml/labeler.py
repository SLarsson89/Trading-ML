"""Label = 1 if forward N-bar return exceeds threshold, else 0."""
from __future__ import annotations

import pandas as pd


def forward_return_label(
    df: pd.DataFrame, horizon: int = 5, threshold: float = 0.01
) -> pd.Series:
    fwd_ret = df["close"].shift(-horizon) / df["close"] - 1
    return (fwd_ret > threshold).astype(int)
