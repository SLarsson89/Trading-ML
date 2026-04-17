"""Momentum indicators: RSI, Stochastic, CCI, Williams %R, ROC, MFI."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .registry import register


@register("rsi", default_params={"period": 14}, description="Relative Strength Index")
def rsi(df: pd.DataFrame, period: int = 14) -> pd.Series:
    delta = df["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


@register(
    "stochastic",
    default_params={"k": 14, "d": 3},
    description="Stochastic oscillator (%K, %D)",
)
def stochastic(df: pd.DataFrame, k: int = 14, d: int = 3) -> pd.DataFrame:
    lowest = df["low"].rolling(k).min()
    highest = df["high"].rolling(k).max()
    k_line = 100 * (df["close"] - lowest) / (highest - lowest).replace(0, np.nan)
    d_line = k_line.rolling(d).mean()
    return pd.DataFrame({"k": k_line, "d": d_line}, index=df.index)


@register("cci", default_params={"period": 20}, description="Commodity Channel Index")
def cci(df: pd.DataFrame, period: int = 20) -> pd.Series:
    tp = (df["high"] + df["low"] + df["close"]) / 3
    ma = tp.rolling(period).mean()
    md = (tp - ma).abs().rolling(period).mean()
    return (tp - ma) / (0.015 * md.replace(0, np.nan))


@register("williams_r", default_params={"period": 14}, description="Williams %R")
def williams_r(df: pd.DataFrame, period: int = 14) -> pd.Series:
    highest = df["high"].rolling(period).max()
    lowest = df["low"].rolling(period).min()
    return -100 * (highest - df["close"]) / (highest - lowest).replace(0, np.nan)


@register("roc", default_params={"period": 12}, description="Rate of Change %")
def roc(df: pd.DataFrame, period: int = 12) -> pd.Series:
    return 100 * (df["close"] / df["close"].shift(period) - 1)


@register("mfi", default_params={"period": 14}, description="Money Flow Index")
def mfi(df: pd.DataFrame, period: int = 14) -> pd.Series:
    tp = (df["high"] + df["low"] + df["close"]) / 3
    mf = tp * df["volume"]
    delta = tp.diff()
    pos = mf.where(delta > 0, 0.0).rolling(period).sum()
    neg = mf.where(delta < 0, 0.0).rolling(period).sum()
    mr = pos / neg.replace(0, np.nan)
    return 100 - (100 / (1 + mr))
