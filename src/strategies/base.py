"""Strategy base.

A strategy maps a DataFrame of OHLCV to a Series of positions in {-1, 0, 1}.
We use long-only in v1 so signals end up as {0, 1}. The backtest engine
enters long on rising edges and exits on falling edges (or SL/TP/trailing).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Protocol

import pandas as pd


class Strategy(Protocol):
    name: str
    params: dict

    def generate_signals(self, df: pd.DataFrame) -> pd.Series: ...


@dataclass
class StrategyResult:
    strategy_name: str
    params: dict
    exits: dict
    symbol: str
    metrics: dict
    equity_curve: list = field(default_factory=list)
    trades: list = field(default_factory=list)
