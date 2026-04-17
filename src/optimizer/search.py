"""Optimizer: iterates all (symbol, strategy, params, exits) combinations,
runs backtest, publishes progress events, supports resume + stop."""
from __future__ import annotations

import json
import logging
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import pandas as pd

from ..backtest import BacktestEngine, ExitConfig
from ..data import DataCache, DataFetcher
from ..data.symbol_map import normalize_list
from ..ml.strategy import MLStrategy, build_ml_combinations
from ..strategies.combinator import build_combinations
from ..strategies.rule_based import build_strategy
from ..utils.events import BUS
from ..utils.state import RunState, make_run_id
from .ranking import rank_results


log = logging.getLogger(__name__)


def _load_data(config: dict) -> dict[str, pd.DataFrame]:
    cache = DataCache()
    rl = config.get("rate_limit", {})
    fetcher = DataFetcher(
        cache=cache,
        provider=config.get("provider", "yfinance"),
        provider_kwargs=(
            {"symbol_map": config.get("alpaca", {}).get("symbol_map")}
            if config.get("provider") == "alpaca"
            else None
        ),
        requests_per_minute=rl.get("requests_per_minute", 30),
        initial_backoff_seconds=rl.get("initial_backoff_seconds", 5),
        max_backoff_seconds=rl.get("max_backoff_seconds", 300),
        max_retries=rl.get("max_retries", 6),
    )
    period = config.get("period", {})
    interval = config.get("interval", "1d")
    symbols = normalize_list(config["symbols"])
    data: dict[str, pd.DataFrame] = {}
    for s in symbols:
        df = fetcher.get(s, period.get("start"), period.get("end"), interval)
        data[s] = df
    return data


def _build_exits(exits_cfg: dict) -> dict:
    return {
        "stop_loss_pct": exits_cfg.get("stop_loss_pct", [None]),
        "take_profit_pct": exits_cfg.get("take_profit_pct", [None]),
        "trailing_stop_pct": exits_cfg.get("trailing_stop_pct", [None]),
    }


def _make_engine(config: dict) -> BacktestEngine:
    return BacktestEngine(
        initial_capital=config.get("initial_capital", 10000),
        commission_pct=config.get("commission_pct", 0.0005),
        slippage_pct=config.get("slippage_pct", 0.0002),
    )


def _strategy_for(combo: dict) -> Callable:
    strat_name = combo["strategy"]
    if strat_name.startswith("ml_"):
        return MLStrategy(name=strat_name, params=combo["params"])
    return build_strategy(strat_name, combo["params"])


def _summarize_data(data: dict[str, pd.DataFrame]) -> dict:
    out: dict = {}
    for s, df in data.items():
        if df is None or df.empty:
            out[s] = {"rows": 0}
            continue
        out[s] = {
            "rows": int(len(df)),
            "first": str(df.index.min()),
            "last": str(df.index.max()),
        }
    return out


def run_optimization(
    config: dict,
    run_id: Optional[str] = None,
    results_dir: str | Path = "results",
    state_dir: str | Path = "state",
    publish: Callable[[str, dict], None] | None = None,
) -> dict:
    publish = publish or BUS.publish
    symbols = normalize_list(config["symbols"])
    run_id = run_id or make_run_id(symbols, config["interval"], config["period"], config)

    state = RunState(run_id, state_dir=state_dir)
    state.set(
        config=config,
        symbols=symbols,
        interval=config["interval"],
        period=config["period"],
        status="running",
        started_at=state.data.get("started_at") or datetime.now(timezone.utc).isoformat(),
    )
    publish(run_id, {"type": "status", "status": "running", "run_id": run_id})

    # 1) data
    publish(run_id, {"type": "phase", "phase": "fetching_data"})
    data = _load_data(config)
    data_summary = _summarize_data(data)
    publish(run_id, {"type": "data_summary", "data_summary": data_summary})

    # 2) combinations
    publish(run_id, {"type": "phase", "phase": "building_combinations"})
    exits_grid = _build_exits(config.get("exits", {}))
    rule_combos = build_combinations(
        config.get("indicator_param_grid", {}),
        exits_grid,
        max_combinations=config.get("max_combinations"),
    )
    ml_combos = build_ml_combinations(config.get("ml", {}), exits_grid)
    combos = rule_combos + ml_combos

    # Cartesian with symbols
    tasks: list[tuple[str, dict]] = [
        (s, c) for s in symbols for c in combos if not data.get(s, pd.DataFrame()).empty
    ]
    total = len(tasks)
    publish(run_id, {"type": "total", "total": total, "combos": len(combos), "symbols": len(symbols)})

    # 3) resume skip
    completed = state.completed_keys()

    # 4) run
    engine = _make_engine(config)
    results: list[dict] = list(state.data.get("partial_results", []))
    top_n = config.get("top_n_results", 10)
    weights = config.get("ranking_weights", {})

    publish(run_id, {"type": "phase", "phase": "backtesting"})
    started = time.time()
    done = len(completed)
    last_top_emit = 0.0

    for sym, combo in tasks:
        if state.stop_requested():
            publish(run_id, {"type": "status", "status": "stopping"})
            break

        task_key = f"{sym}:{combo['key']}"
        if task_key in completed:
            continue

        df = data[sym]
        try:
            strat = _strategy_for(combo)
            signals = strat.generate_signals(df)
            exits = ExitConfig(
                stop_loss_pct=combo["exits"].get("stop_loss_pct"),
                take_profit_pct=combo["exits"].get("take_profit_pct"),
                trailing_stop_pct=combo["exits"].get("trailing_stop_pct"),
            )
            bt = engine.run(df, signals, exits)
            row = {
                "symbol": sym,
                "strategy": combo["strategy"],
                "params": combo["params"],
                "exits": combo["exits"],
                "combo_key": combo["key"],
                "metrics": bt["metrics"],
            }
        except Exception as err:  # noqa: BLE001
            log.exception("backtest failed for %s %s", sym, combo["key"])
            row = {
                "symbol": sym,
                "strategy": combo["strategy"],
                "params": combo["params"],
                "exits": combo["exits"],
                "combo_key": combo["key"],
                "metrics": _empty_metrics(config.get("initial_capital", 10000)),
                "error": str(err),
            }

        results.append(row)
        state.add_result(task_key, row)
        done += 1

        # emit periodic progress
        now = time.time()
        if now - last_top_emit > 0.75 or done == total or done % 25 == 0:
            elapsed = now - started
            rate = (done - len(completed)) / elapsed if elapsed > 0 else 0
            remaining = max(total - done, 0)
            eta = remaining / rate if rate > 0 else None
            publish(run_id, {
                "type": "progress",
                "done": done,
                "total": total,
                "elapsed_s": elapsed,
                "rate_per_s": rate,
                "eta_s": eta,
            })
            # live top-10
            tops = rank_results(results, weights=weights, top_n=top_n)
            publish(run_id, {"type": "top", "top": tops["top_by_score"]})
            last_top_emit = now

    # 5) finalize
    final_rank = rank_results(results, weights=weights, top_n=top_n)
    status = "stopped" if state.stop_requested() else "completed"
    finished_at = datetime.now(timezone.utc).isoformat()

    summary = {
        "run_id": run_id,
        "status": status,
        "started_at": state.data.get("started_at"),
        "finished_at": finished_at,
        "config_used": config,
        "symbols": symbols,
        "interval": config["interval"],
        "period": config["period"],
        "data_summary": data_summary,
        "total_combinations_tested": done,
        "total_combinations_planned": total,
        **final_rank,
        "all_results": results,
    }

    results_dir_p = Path(results_dir)
    results_dir_p.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = results_dir_p / f"{run_id}_{stamp}.json"
    out_path.write_text(json.dumps(summary, indent=2, default=str))

    state.set(
        status=status,
        finished_at=finished_at,
        results_path=str(out_path),
        top_by_score=final_rank["top_by_score"],
        total_combinations_tested=done,
        total_combinations_planned=total,
    )

    publish(run_id, {"type": "status", "status": status, "results_path": str(out_path)})
    BUS.close(run_id)

    return summary


def _empty_metrics(initial_capital: float) -> dict:
    return {
        "total_return": 0.0,
        "final_equity": initial_capital,
        "win_rate": 0.0,
        "profit_factor": 0.0,
        "avg_win": 0.0,
        "avg_loss": 0.0,
        "max_drawdown": 0.0,
        "sharpe": 0.0,
        "sortino": 0.0,
        "trade_count": 0,
        "avg_hold_bars": 0.0,
    }
