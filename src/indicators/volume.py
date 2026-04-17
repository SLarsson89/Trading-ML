"""Volume indicators: OBV, VWAP, Chaikin Money Flow."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .registry import register


@register("obv", default_params={}, description="On-Balance Volume")
def obv(df: pd.DataFrame) -> pd.Series:
    direction = np.sign(df["close"].diff().fillna(0))
    return (direction * df["volume"]).cumsum()


@register("vwap", default_params={}, description="Cumulative VWAP within series")
def vwap(df: pd.DataFrame) -> pd.Series:
    tp = (df["high"] + df["low"] + df["close"]) / 3
    return (tp * df["volume"]).cumsum() / df["volume"].cumsum().replace(0, np.nan)


@register(
    "cmf",
    default_params={"period": 20},
    description="Chaikin Money Flow",
)
def cmf(df: pd.DataFrame, period: int = 20) -> pd.Series:
    mfm = ((df["close"] - df["low"]) - (df["high"] - df["close"])) / (
        (df["high"] - df["low"]).replace(0, np.nan)
    )
    mfv = mfm * df["volume"]
    return mfv.rolling(period).sum() / df["volume"].rolling(period).sum().replace(0, np.nan)
