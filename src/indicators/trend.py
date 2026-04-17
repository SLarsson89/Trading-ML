"""Trend indicators: SMA, EMA, WMA, MACD, ADX, PSAR."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .registry import register


@register("sma", default_params={"period": 20}, description="Simple moving average")
def sma(df: pd.DataFrame, period: int = 20) -> pd.Series:
    return df["close"].rolling(period, min_periods=period).mean()


@register("ema", default_params={"period": 20}, description="Exponential moving average")
def ema(df: pd.DataFrame, period: int = 20) -> pd.Series:
    return df["close"].ewm(span=period, adjust=False).mean()


@register("wma", default_params={"period": 20}, description="Weighted moving average")
def wma(df: pd.DataFrame, period: int = 20) -> pd.Series:
    weights = np.arange(1, period + 1)
    return df["close"].rolling(period).apply(
        lambda x: np.dot(x, weights) / weights.sum(), raw=True
    )


@register(
    "macd",
    default_params={"fast": 12, "slow": 26, "signal": 9},
    description="MACD line, signal, histogram",
)
def macd(df: pd.DataFrame, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    ef = df["close"].ewm(span=fast, adjust=False).mean()
    es = df["close"].ewm(span=slow, adjust=False).mean()
    line = ef - es
    sig = line.ewm(span=signal, adjust=False).mean()
    hist = line - sig
    return pd.DataFrame({"macd": line, "signal": sig, "hist": hist}, index=df.index)


@register("adx", default_params={"period": 14}, description="Average Directional Index")
def adx(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    high, low, close = df["high"], df["low"], df["close"]
    up = high.diff()
    down = -low.diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = pd.concat(
        [
            (high - low),
            (high - close.shift()).abs(),
            (low - close.shift()).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr = tr.ewm(alpha=1 / period, adjust=False).mean()
    plus_di = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / period, adjust=False).mean() / atr
    minus_di = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / period, adjust=False).mean() / atr
    dx = (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan) * 100
    adx_val = dx.ewm(alpha=1 / period, adjust=False).mean()
    return pd.DataFrame(
        {"plus_di": plus_di, "minus_di": minus_di, "adx": adx_val}, index=df.index
    )


@register(
    "psar",
    default_params={"af_start": 0.02, "af_step": 0.02, "af_max": 0.2},
    description="Parabolic SAR",
)
def psar(
    df: pd.DataFrame,
    af_start: float = 0.02,
    af_step: float = 0.02,
    af_max: float = 0.2,
) -> pd.Series:
    high = df["high"].to_numpy()
    low = df["low"].to_numpy()
    n = len(df)
    if n == 0:
        return pd.Series(dtype=float, index=df.index)
    sar = np.zeros(n)
    trend = 1
    ep = high[0]
    af = af_start
    sar[0] = low[0]
    for i in range(1, n):
        sar[i] = sar[i - 1] + af * (ep - sar[i - 1])
        if trend == 1:
            if low[i] < sar[i]:
                trend = -1
                sar[i] = ep
                ep = low[i]
                af = af_start
            elif high[i] > ep:
                ep = high[i]
                af = min(af + af_step, af_max)
        else:
            if high[i] > sar[i]:
                trend = 1
                sar[i] = ep
                ep = high[i]
                af = af_start
            elif low[i] < ep:
                ep = low[i]
                af = min(af + af_step, af_max)
    return pd.Series(sar, index=df.index)
