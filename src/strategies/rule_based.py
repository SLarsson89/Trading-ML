"""Rule-based strategies built from registered indicators."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict

import numpy as np
import pandas as pd

from ..indicators import registry as ind


@dataclass
class RuleStrategy:
    name: str
    params: dict
    signal_fn: Callable[[pd.DataFrame, dict], pd.Series]

    def generate_signals(self, df: pd.DataFrame) -> pd.Series:
        return self.signal_fn(df, self.params).fillna(0).astype(int)


def _sma_cross_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    fast = ind.get("sma").func(df, period=p["fast"])
    slow = ind.get("sma").func(df, period=p["slow"])
    return (fast > slow).astype(int)


def _ema_cross_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    fast = ind.get("ema").func(df, period=p["fast"])
    slow = ind.get("ema").func(df, period=p["slow"])
    return (fast > slow).astype(int)


def _rsi_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    r = ind.get("rsi").func(df, period=p["period"])
    pos = pd.Series(0, index=df.index)
    holding = False
    oversold = p["oversold"]
    overbought = p["overbought"]
    for i, val in enumerate(r.values):
        if np.isnan(val):
            pos.iloc[i] = 1 if holding else 0
            continue
        if not holding and val < oversold:
            holding = True
        elif holding and val > overbought:
            holding = False
        pos.iloc[i] = 1 if holding else 0
    return pos


def _macd_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    m = ind.get("macd").func(df, fast=p["fast"], slow=p["slow"], signal=p["signal"])
    return (m["macd"] > m["signal"]).astype(int)


def _bollinger_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    b = ind.get("bollinger").func(df, period=p["period"], num_std=p["num_std"])
    close = df["close"]
    pos = pd.Series(0, index=df.index)
    holding = False
    for i in range(len(df)):
        lower = b["lower"].iloc[i]
        mid = b["mid"].iloc[i]
        c = close.iloc[i]
        if np.isnan(lower) or np.isnan(mid):
            pos.iloc[i] = 1 if holding else 0
            continue
        if not holding and c < lower:
            holding = True
        elif holding and c > mid:
            holding = False
        pos.iloc[i] = 1 if holding else 0
    return pos


def _stochastic_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    s = ind.get("stochastic").func(df, k=p["k"], d=p["d"])
    pos = pd.Series(0, index=df.index)
    holding = False
    for i in range(len(df)):
        k_val = s["k"].iloc[i]
        if np.isnan(k_val):
            pos.iloc[i] = 1 if holding else 0
            continue
        if not holding and k_val < p["oversold"]:
            holding = True
        elif holding and k_val > p["overbought"]:
            holding = False
        pos.iloc[i] = 1 if holding else 0
    return pos


def _adx_trend_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    a = ind.get("adx").func(df, period=p["period"])
    bull = (a["adx"] > p["threshold"]) & (a["plus_di"] > a["minus_di"])
    return bull.astype(int)


def _atr_breakout_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    a = ind.get("atr").func(df, period=p["period"])
    level = df["close"].rolling(p["period"]).mean() + p["mult"] * a
    return (df["close"] > level).astype(int)


def _williams_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    w = ind.get("williams_r").func(df, period=p["period"])
    pos = pd.Series(0, index=df.index)
    holding = False
    for i, val in enumerate(w.values):
        if np.isnan(val):
            pos.iloc[i] = 1 if holding else 0
            continue
        if not holding and val < p["oversold"]:
            holding = True
        elif holding and val > p["overbought"]:
            holding = False
        pos.iloc[i] = 1 if holding else 0
    return pos


def _cci_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    c = ind.get("cci").func(df, period=p["period"])
    pos = pd.Series(0, index=df.index)
    holding = False
    for i, val in enumerate(c.values):
        if np.isnan(val):
            pos.iloc[i] = 1 if holding else 0
            continue
        if not holding and val < p["low"]:
            holding = True
        elif holding and val > p["high"]:
            holding = False
        pos.iloc[i] = 1 if holding else 0
    return pos


STRATEGY_FACTORIES: Dict[str, Callable] = {
    "sma_cross": _sma_cross_signals,
    "ema_cross": _ema_cross_signals,
    "rsi": _rsi_signals,
    "macd": _macd_signals,
    "bollinger": _bollinger_signals,
    "stochastic": _stochastic_signals,
    "adx": _adx_trend_signals,
    "atr_breakout": _atr_breakout_signals,
    "williams_r": _williams_signals,
    "cci": _cci_signals,
}


def build_strategy(name: str, params: dict) -> RuleStrategy:
    fn = STRATEGY_FACTORIES[name]
    return RuleStrategy(name=name, params=params, signal_fn=fn)
