from __future__ import annotations

import pandas as pd

from src.backtest.metrics import compute_metrics


def test_empty_equity_uses_initial_capital():
    m = compute_metrics(pd.Series([], dtype=float), [], initial_capital=10000)
    assert m["final_equity"] == 10000
    assert m["total_return"] == 0.0
    assert m["trade_count"] == 0


def test_win_rate_and_profit_factor():
    trades = [
        {"return_pct": 0.10, "entry_idx": 0, "exit_idx": 5},
        {"return_pct": -0.05, "entry_idx": 6, "exit_idx": 8},
        {"return_pct": 0.02, "entry_idx": 10, "exit_idx": 14},
    ]
    eq = pd.Series([10000, 11000, 10450, 10659])
    m = compute_metrics(eq, trades, initial_capital=10000)
    assert m["trade_count"] == 3
    assert abs(m["win_rate"] - 2 / 3) < 1e-9
    # profit factor = (0.10 + 0.02) / 0.05 = 2.4
    assert abs(m["profit_factor"] - 2.4) < 1e-9


def test_all_losses_profit_factor_zero():
    trades = [{"return_pct": -0.01, "entry_idx": 0, "exit_idx": 1}]
    eq = pd.Series([10000, 9900])
    m = compute_metrics(eq, trades, initial_capital=10000)
    assert m["profit_factor"] == 0.0


def test_max_drawdown_is_negative_or_zero():
    eq = pd.Series([10000, 11000, 9000, 9500, 12000])
    m = compute_metrics(eq, [], initial_capital=10000)
    assert m["max_drawdown"] <= 0
    # Peak 11000 → trough 9000 = -18.18%
    assert abs(m["max_drawdown"] + (2000 / 11000)) < 1e-6
