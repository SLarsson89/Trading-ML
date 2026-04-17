"""Volatility indicators: Bollinger, ATR, Keltner, Donchian."""
from __future__ import annotations

import pandas as pd

from .registry import register


@register(
    "bollinger",
    default_params={"period": 20, "num_std": 2.0},
    description="Bollinger Bands (upper, mid, lower)",
)
def bollinger(df: pd.DataFrame, period: int = 20, num_std: float = 2.0) -> pd.DataFrame:
    mid = df["close"].rolling(period).mean()
    std = df["close"].rolling(period).std()
    return pd.DataFrame(
        {"mid": mid, "upper": mid + num_std * std, "lower": mid - num_std * std},
        index=df.index,
    )


@register("atr", default_params={"period": 14}, description="Average True Range")
def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high, low, close = df["high"], df["low"], df["close"]
    tr = pd.concat(
        [
            (high - low),
            (high - close.shift()).abs(),
            (low - close.shift()).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


@register(
    "keltner",
    default_params={"period": 20, "mult": 2.0},
    description="Keltner Channels (upper, mid, lower)",
)
def keltner(df: pd.DataFrame, period: int = 20, mult: float = 2.0) -> pd.DataFrame:
    mid = df["close"].ewm(span=period, adjust=False).mean()
    # reuse ATR
    from .volatility import atr as _atr

    a = _atr(df, period=period)
    return pd.DataFrame(
        {"mid": mid, "upper": mid + mult * a, "lower": mid - mult * a}, index=df.index
    )


@register(
    "donchian",
    default_params={"period": 20},
    description="Donchian Channels",
)
def donchian(df: pd.DataFrame, period: int = 20) -> pd.DataFrame:
    upper = df["high"].rolling(period).max()
    lower = df["low"].rolling(period).min()
    mid = (upper + lower) / 2
    return pd.DataFrame({"upper": upper, "mid": mid, "lower": lower}, index=df.index)
