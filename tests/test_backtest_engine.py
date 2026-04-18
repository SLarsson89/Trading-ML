"""Tests for the bar-based backtest engine."""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.backtest import BacktestEngine, ExitConfig


def _rising_df(n: int = 20, start: float = 100.0, step: float = 1.0) -> pd.DataFrame:
    closes = np.arange(n) * step + start
    return pd.DataFrame(
        {
            "open": closes,
            "high": closes * 1.01,
            "low": closes * 0.99,
            "close": closes,
            "volume": np.ones(n) * 1000,
        },
        index=pd.date_range("2024-01-01", periods=n, freq="D"),
    )


def test_no_signals_no_trades():
    df = _rising_df(10)
    sig = pd.Series(0, index=df.index)
    result = BacktestEngine().run(df, sig, ExitConfig())
    assert result["trades"] == []
    assert result["metrics"]["trade_count"] == 0


def test_full_long_run_turns_profit_on_rising_prices():
    df = _rising_df(30)
    sig = pd.Series(1, index=df.index)
    result = BacktestEngine(commission_pct=0, slippage_pct=0).run(df, sig, ExitConfig())
    assert result["metrics"]["trade_count"] == 1
    assert result["trades"][0]["reason"] == "eod"
    assert result["metrics"]["total_return"] > 0


def test_stop_loss_triggers_on_bar_low():
    # fixed high-low so we can assert the stop fires
    n = 10
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    closes = np.full(n, 100.0)
    highs = np.full(n, 101.0)
    lows = np.full(n, 99.0)
    lows[3] = 94.0  # breach stop at bar 3
    df = pd.DataFrame({"open": closes, "high": highs, "low": lows, "close": closes,
                       "volume": np.ones(n)}, index=idx)
    sig = pd.Series(1, index=idx)  # stay long so exits must come from SL/TP/trail
    result = BacktestEngine(commission_pct=0, slippage_pct=0).run(
        df, sig, ExitConfig(stop_loss_pct=0.05)
    )
    assert result["trades"][0]["reason"] == "stop_loss"


def test_take_profit_triggers_on_bar_high():
    n = 10
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    closes = np.full(n, 100.0)
    highs = np.full(n, 101.0)
    lows = np.full(n, 99.0)
    highs[3] = 110.0  # hits +10% target
    df = pd.DataFrame({"open": closes, "high": highs, "low": lows, "close": closes,
                       "volume": np.ones(n)}, index=idx)
    sig = pd.Series(1, index=idx)
    result = BacktestEngine(commission_pct=0, slippage_pct=0).run(
        df, sig, ExitConfig(take_profit_pct=0.08)
    )
    assert result["trades"][0]["reason"] == "take_profit"


def test_trailing_stop_triggers_after_run_up():
    n = 12
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    # price rises, peaks, then drops through trailing stop
    closes = np.array([100, 100, 105, 110, 115, 120, 118, 110, 105, 100, 98, 95], dtype=float)
    highs = closes + 1
    lows = closes - 1
    lows[8] = 107.0  # first bar that actually breaches 120*(1-0.10)=108
    df = pd.DataFrame({"open": closes, "high": highs, "low": lows, "close": closes,
                       "volume": np.ones(n)}, index=idx)
    sig = pd.Series(1, index=idx)
    result = BacktestEngine(commission_pct=0, slippage_pct=0).run(
        df, sig, ExitConfig(trailing_stop_pct=0.10)
    )
    assert result["trades"][0]["reason"] == "trailing_stop"


def test_empty_dataframe_returns_empty_result():
    df = pd.DataFrame()
    sig = pd.Series(dtype=int)
    result = BacktestEngine().run(df, sig, ExitConfig())
    assert result["trades"] == []
    assert result["metrics"]["trade_count"] == 0
