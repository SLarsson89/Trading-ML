"""Performance metrics."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def compute_metrics(
    equity: pd.Series, trades: list[dict], initial_capital: float
) -> dict:
    if equity is None or len(equity) == 0:
        equity = pd.Series([initial_capital])

    final = float(equity.iloc[-1])
    total_return = (final / initial_capital) - 1 if initial_capital else 0.0

    returns = equity.pct_change().dropna()
    if len(returns) > 1 and returns.std() > 0:
        sharpe = float(np.sqrt(252) * returns.mean() / returns.std())
    else:
        sharpe = 0.0

    downside = returns[returns < 0]
    if len(downside) > 1 and downside.std() > 0:
        sortino = float(np.sqrt(252) * returns.mean() / downside.std())
    else:
        sortino = 0.0

    running_max = equity.cummax()
    drawdown = (equity - running_max) / running_max.replace(0, np.nan)
    max_dd = float(drawdown.min()) if len(drawdown) else 0.0
    if math.isnan(max_dd):
        max_dd = 0.0

    wins = [t for t in trades if t["return_pct"] > 0]
    losses = [t for t in trades if t["return_pct"] <= 0]
    win_rate = (len(wins) / len(trades)) if trades else 0.0
    total_win = sum(t["return_pct"] for t in wins)
    total_loss = -sum(t["return_pct"] for t in losses)
    profit_factor = (total_win / total_loss) if total_loss > 0 else (
        float("inf") if total_win > 0 else 0.0
    )
    avg_win = float(np.mean([t["return_pct"] for t in wins])) if wins else 0.0
    avg_loss = float(np.mean([t["return_pct"] for t in losses])) if losses else 0.0
    avg_hold = (
        float(np.mean([t["exit_idx"] - t["entry_idx"] for t in trades])) if trades else 0.0
    )

    if not math.isfinite(profit_factor):
        profit_factor = 999.0 if profit_factor > 0 else 0.0

    return {
        "total_return": total_return,
        "final_equity": final,
        "win_rate": win_rate,
        "profit_factor": profit_factor,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "max_drawdown": max_dd,
        "sharpe": sharpe,
        "sortino": sortino,
        "trade_count": len(trades),
        "tested_days": 0,
        "tested_bars": 0,
        "avg_hold_bars": avg_hold,
    }
