"""Rule-based strategies built from registered indicators.

All signal functions are vectorized using a hysteresis pattern:
    mark +1 where entry condition fires, -1 where exit fires,
    forward-fill the latest event, interpret positive = holding.
"""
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


def _hysteresis(enter: pd.Series, exit_: pd.Series, index) -> pd.Series:
    """Return Series of 1/0 by forward-filling the most recent enter/exit event.

    enter, exit_ are boolean Series aligned to `index`. An enter event sets
    state to 1; an exit event sets state to 0; everything else holds the
    previous state. Handles NaN (treat as no event).
    """
    state = pd.Series(np.nan, index=index, dtype=float)
    state[enter.fillna(False).astype(bool)] = 1.0
    state[exit_.fillna(False).astype(bool)] = 0.0
    state = state.ffill().fillna(0.0)
    return state.astype(int)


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
    return _hysteresis(r < p["oversold"], r > p["overbought"], df.index)


def _macd_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    m = ind.get("macd").func(df, fast=p["fast"], slow=p["slow"], signal=p["signal"])
    return (m["macd"] > m["signal"]).astype(int)


def _bollinger_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    b = ind.get("bollinger").func(df, period=p["period"], num_std=p["num_std"])
    return _hysteresis(df["close"] < b["lower"], df["close"] > b["mid"], df.index)


def _stochastic_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    s = ind.get("stochastic").func(df, k=p["k"], d=p["d"])
    return _hysteresis(s["k"] < p["oversold"], s["k"] > p["overbought"], df.index)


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
    return _hysteresis(w < p["oversold"], w > p["overbought"], df.index)


def _cci_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    c = ind.get("cci").func(df, period=p["period"])
    return _hysteresis(c < p["low"], c > p["high"], df.index)


def _mixed_confluence_signals(df: pd.DataFrame, p: dict) -> pd.Series:
    components = p.get("components") or []
    if not components:
        return pd.Series(0, index=df.index, dtype=int)
    signals = []
    for component in components:
        comp_name = component["name"]
        comp_params = component["params"]
        signals.append(build_strategy(comp_name, comp_params).generate_signals(df))
    merged = pd.concat(signals, axis=1).fillna(0).astype(int)
    return (merged.min(axis=1) > 0).astype(int)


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
    if name.startswith("mix:"):
        return RuleStrategy(name=name, params=params, signal_fn=_mixed_confluence_signals)
    fn = STRATEGY_FACTORIES[name]
    return RuleStrategy(name=name, params=params, signal_fn=fn)
