"""Long-only, single-position, bar-based backtest engine.

Entry: signal goes 0→1 at bar close, entered at next bar open (no look-ahead).
Exits, priority order within a bar:
  1. Stop loss (pct below entry)    — triggered if bar low <= stop
  2. Take profit (pct above entry)  — triggered if bar high >= target
  3. Trailing stop                  — updated each bar on high, exit if low hits
  4. Dynamic trailing stop          — tightens the trail after profit milestones
  5. Signal→0                       — close at next bar open

Commission and slippage applied on entry and exit.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from .metrics import compute_metrics


@dataclass
class ExitConfig:
    stop_loss_pct: Optional[float] = None
    take_profit_pct: Optional[float] = None
    trailing_stop_pct: Optional[float] = None
    dynamic_trailing_stop: Optional[dict] = None


@dataclass
class BacktestEngine:
    initial_capital: float = 10000.0
    commission_pct: float = 0.0005
    slippage_pct: float = 0.0002

    @staticmethod
    def _dynamic_trail_pct(dynamic_cfg: dict | None, entry_price: float, highest_since_entry: float) -> float | None:
        if not dynamic_cfg or not entry_price or highest_since_entry <= 0:
            return None
        base = dynamic_cfg.get("base_trail_pct")
        if base is None:
            return None
        active = float(base)
        profit_pct = (highest_since_entry / entry_price) - 1
        for rule in sorted(dynamic_cfg.get("rules") or [], key=lambda r: r.get("profit_pct", 0)):
            trigger = rule.get("profit_pct")
            trail_pct = rule.get("trail_pct")
            if trigger is None or trail_pct is None:
                continue
            if profit_pct >= float(trigger):
                active = min(active, float(trail_pct))
        return active

    def run(
        self,
        df: pd.DataFrame,
        signals: pd.Series,
        exits: ExitConfig,
    ) -> dict:
        if df.empty or signals.empty or len(df) < 2:
            return self._empty_result()

        opens = df["open"].to_numpy()
        highs = df["high"].to_numpy()
        lows = df["low"].to_numpy()
        closes = df["close"].to_numpy()
        sigs = signals.reindex(df.index).fillna(0).astype(int).to_numpy()

        n = len(df)
        cash = self.initial_capital
        position = 0.0  # shares
        entry_price = 0.0
        entry_idx = 0
        highest_since_entry = 0.0

        trades: list[dict] = []
        equity = np.zeros(n)

        sl = exits.stop_loss_pct
        tp = exits.take_profit_pct
        ts = exits.trailing_stop_pct
        dts = exits.dynamic_trailing_stop

        for i in range(n):
            # mark-to-market equity at bar close
            equity[i] = cash + position * closes[i]

            # decide to exit at this bar if in a position
            if position > 0:
                highest_since_entry = max(highest_since_entry, highs[i])
                exit_price = None
                exit_reason = None

                if sl is not None:
                    stop_px = entry_price * (1 - sl)
                    if lows[i] <= stop_px:
                        exit_price = stop_px
                        exit_reason = "stop_loss"

                if exit_price is None and tp is not None:
                    target_px = entry_price * (1 + tp)
                    if highs[i] >= target_px:
                        exit_price = target_px
                        exit_reason = "take_profit"

                if exit_price is None and ts is not None:
                    trail_px = highest_since_entry * (1 - ts)
                    if lows[i] <= trail_px:
                        exit_price = trail_px
                        exit_reason = "trailing_stop"

                if exit_price is None and dts is not None:
                    dynamic_ts = self._dynamic_trail_pct(dts, entry_price, highest_since_entry)
                    if dynamic_ts is not None:
                        trail_px = highest_since_entry * (1 - dynamic_ts)
                        if lows[i] <= trail_px:
                            exit_price = trail_px
                            exit_reason = "dynamic_trailing_stop"

                if exit_price is None and i + 1 < n and sigs[i] == 0:
                    exit_price = opens[i + 1] * (1 - self.slippage_pct)
                    exit_reason = "signal"

                if exit_price is not None:
                    proceeds = position * exit_price * (1 - self.commission_pct)
                    cash += proceeds
                    trades.append({
                        "entry_idx": entry_idx,
                        "exit_idx": i,
                        "entry_time": str(df.index[entry_idx]),
                        "exit_time": str(df.index[i]),
                        "entry_price": entry_price,
                        "exit_price": exit_price,
                        "shares": position,
                        "entry_reason": "signal_on",
                        "reason": exit_reason,
                        "return_pct": (exit_price / entry_price) - 1,
                    })
                    position = 0.0
                    entry_price = 0.0
                    equity[i] = cash

            # decide to enter at next bar open if flat and signal on
            if position == 0 and sigs[i] == 1 and i + 1 < n:
                fill_price = opens[i + 1] * (1 + self.slippage_pct)
                if fill_price > 0:
                    shares = (cash * (1 - self.commission_pct)) / fill_price
                    if shares > 0:
                        position = shares
                        entry_price = fill_price
                        entry_idx = i + 1
                        highest_since_entry = highs[i + 1] if i + 1 < n else highs[i]
                        cash = 0.0

        # force-close at end
        if position > 0:
            final_px = closes[-1] * (1 - self.slippage_pct)
            proceeds = position * final_px * (1 - self.commission_pct)
            cash += proceeds
            trades.append({
                "entry_idx": entry_idx,
                "exit_idx": n - 1,
                "entry_time": str(df.index[entry_idx]),
                "exit_time": str(df.index[n - 1]),
                "entry_price": entry_price,
                "exit_price": final_px,
                "shares": position,
                "entry_reason": "signal_on",
                "reason": "eod",
                "return_pct": (final_px / entry_price) - 1,
            })
            position = 0.0
            equity[-1] = cash

        equity_series = pd.Series(equity, index=df.index)
        metrics = compute_metrics(
            equity_series, trades, initial_capital=self.initial_capital
        )
        return {
            "metrics": metrics,
            "equity_curve": equity_series.tolist(),
            "trades": trades,
        }

    def _empty_result(self) -> dict:
        return {
            "metrics": compute_metrics(
                pd.Series([self.initial_capital]),
                [],
                initial_capital=self.initial_capital,
            ),
            "equity_curve": [self.initial_capital],
            "trades": [],
        }
