"""Optimizer: iterates all (symbol, strategy, params, exits) combinations,
runs backtest, publishes progress events, supports resume + stop.

Parallelization: if config['workers'] > 1, combos are dispatched to a
ProcessPoolExecutor whose workers share the symbol→DataFrame map via an
initializer (avoids per-task pickling of large frames).
"""
from __future__ import annotations

import json
import logging
import os
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import pandas as pd

from ..backtest import BacktestEngine, ExitConfig
from ..data import DataCache, DataFetcher
from ..data.symbol_map import normalize_list
from ..ml.features import _DEFAULT_FEATURES
from ..ml.strategy import MLStrategy, build_ml_combinations
from ..strategies.combinator import build_combinations
from ..strategies.rule_based import build_strategy
from ..utils.events import BUS
from ..utils.state import RunState, make_run_id
from .ranking import rank_results


log = logging.getLogger(__name__)


# Per-process globals populated by the pool initializer.
_WORKER_DATA: dict[str, pd.DataFrame] = {}
_WORKER_ENGINE_PARAMS: dict = {}
LIVE_TOP_PUBLISH_INTERVAL_S = 5.0
STATE_FLUSH_INTERVAL_S = 5.0
STATE_FLUSH_BATCH_SIZE = 50


def _summarize_candidate(candidate: dict) -> dict:
    return {
        "rank": candidate.get("rank"),
        "combo_key": candidate.get("combo_key"),
        "strategy": candidate.get("strategy"),
        "strategy_label": candidate.get("strategy_label"),
        "symbol_count": candidate.get("symbol_count"),
        "symbols_tested": candidate.get("symbols_tested"),
        "aggregate_metrics": candidate.get("aggregate_metrics", {}),
        "score": candidate.get("score"),
    }


def _load_data(config: dict) -> tuple[dict[str, pd.DataFrame], dict[str, dict], dict]:
    cache = DataCache()
    cache.prune_expired(int(config.get("cache_ttl_days", 90) or 90))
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
        cache_ttl_days=int(config.get("cache_ttl_days", 90) or 90),
    )
    period = config.get("period", {})
    interval = config.get("interval", "1d")
    symbols = normalize_list(config["symbols"])
    data: dict[str, pd.DataFrame] = {}
    data_meta: dict[str, dict] = {}
    # Fetches are IO-bound (HTTP to yfinance/Alpaca). Run them concurrently
    # with a small pool; the fetcher's shared throttle lock keeps the
    # per-minute request cap intact across threads.
    max_fetch = min(len(symbols), max(1, config.get("fetch_workers", 4)))
    if max_fetch <= 1 or len(symbols) <= 1:
        for s in symbols:
            df, meta = fetcher.get_with_meta(s, period.get("start"), period.get("end"), interval)
            data[s] = df
            data_meta[s] = meta
        return data, data_meta, _build_data_integrity(data_meta)
    with ThreadPoolExecutor(max_workers=max_fetch) as pool:
        futs = {
            pool.submit(fetcher.get_with_meta, s, period.get("start"), period.get("end"), interval): s
            for s in symbols
        }
        for f in as_completed(futs):
            s = futs[f]
            try:
                df, meta = f.result()
                data[s] = df
                data_meta[s] = meta
            except Exception as err:  # noqa: BLE001
                log.exception("fetch failed for %s: %s", s, err)
                data[s] = pd.DataFrame()
                data_meta[s] = {
                    "symbol": s,
                    "source": "error",
                    "is_full_coverage": False,
                    "warning": str(err),
                    "rows": 0,
                }
    return data, data_meta, _build_data_integrity(data_meta)


def _build_exits(exits_cfg: dict) -> dict:
    return {
        "stop_loss_pct": exits_cfg.get("stop_loss_pct", [None]),
        "take_profit_pct": exits_cfg.get("take_profit_pct", [None]),
        "trailing_stop_pct": exits_cfg.get("trailing_stop_pct", [None]),
        "dynamic_trailing_stop": exits_cfg.get("dynamic_trailing_stop", [None]),
    }


def _make_engine(engine_params: dict) -> BacktestEngine:
    return BacktestEngine(
        initial_capital=engine_params.get("initial_capital", 10000),
        commission_pct=engine_params.get("commission_pct", 0.0005),
        slippage_pct=engine_params.get("slippage_pct", 0.0002),
    )


def _strategy_for(combo: dict):
    strat_name = combo["strategy"]
    if strat_name.startswith("ml_"):
        return MLStrategy(name=strat_name, params=combo["params"])
    return build_strategy(strat_name, combo["params"])


def _build_data_integrity(data_meta: dict[str, dict]) -> dict:
    incomplete = [meta for meta in data_meta.values() if not meta.get("is_full_coverage")]
    warnings = [meta.get("warning") for meta in incomplete if meta.get("warning")]
    return {
        "is_full_coverage": len(incomplete) == 0,
        "incomplete_symbols": [meta.get("symbol") for meta in incomplete],
        "warnings": warnings,
    }


def _summarize_data(data: dict[str, pd.DataFrame], data_meta: dict[str, dict] | None = None) -> dict:
    out: dict = {}
    for s, df in data.items():
        meta = (data_meta or {}).get(s, {})
        if df is None or df.empty:
            out[s] = {
                "rows": 0,
                "source": meta.get("source", "empty"),
                "is_full_coverage": bool(meta.get("is_full_coverage", False)),
                "warning": meta.get("warning"),
                "requested_start": meta.get("requested_start"),
                "requested_end": meta.get("requested_end"),
                "served_start": meta.get("served_start"),
                "served_end": meta.get("served_end"),
            }
            continue
        out[s] = {
            "rows": int(len(df)),
            "first": str(df.index.min()),
            "last": str(df.index.max()),
            "source": meta.get("source", "unknown"),
            "is_full_coverage": bool(meta.get("is_full_coverage", False)),
            "warning": meta.get("warning"),
            "requested_start": meta.get("requested_start"),
            "requested_end": meta.get("requested_end"),
            "served_start": meta.get("served_start"),
            "served_end": meta.get("served_end"),
        }
    return out


def _build_setup(combo: dict) -> dict:
    if combo["strategy"].startswith("ml_"):
        model = combo["params"].get("model")
        return {
            "strategy": combo["strategy"],
            "strategy_label": _strategy_label(combo["strategy"], model=model),
            "strategy_mode": "ml_walk_forward",
            "params": combo["params"],
            "exits": combo["exits"],
            "indicators_used": {
                "mode": "ml",
                "feature_indicators": list(_DEFAULT_FEATURES),
                "feature_transforms": ["ret_1", "ret_5", "vol_ratio"],
                "model": model,
                "training_params": {
                    "train_fraction": combo["params"].get("train_fraction"),
                    "label_horizon_bars": combo["params"].get("label_horizon_bars"),
                    "label_threshold_pct": combo["params"].get("label_threshold_pct"),
                    "proba_threshold": combo["params"].get("proba_threshold", 0.5),
                },
            },
        }
    return {
        "strategy": combo["strategy"],
        "strategy_label": _strategy_label(combo["strategy"]),
        "strategy_mode": "rule_based",
        "params": combo["params"],
        "exits": combo["exits"],
        "indicators_used": combo.get("components") or [
            {
                "name": combo["strategy"],
                "params": combo["params"],
            }
        ],
    }


def _strategy_label(strategy_name: str, model: str | None = None) -> str:
    if strategy_name.startswith("ml_"):
        model_name = model or strategy_name.removeprefix("ml_")
        return f"ML-WF {model_name.replace('_', ' ').title()}"
    return strategy_name


def _count_test_days(index: pd.Index) -> int:
    if index is None or len(index) == 0:
        return 0
    return int(pd.Index(pd.to_datetime(index)).normalize().nunique())


def _run_single(
    sym: str,
    combo: dict,
    df: pd.DataFrame,
    engine: BacktestEngine,
    initial_capital: float,
) -> dict:
    try:
        strat = _strategy_for(combo)
        signals = strat.generate_signals(df)
        exits = ExitConfig(
            stop_loss_pct=combo["exits"].get("stop_loss_pct"),
            take_profit_pct=combo["exits"].get("take_profit_pct"),
            trailing_stop_pct=combo["exits"].get("trailing_stop_pct"),
            dynamic_trailing_stop=combo["exits"].get("dynamic_trailing_stop"),
        )
        bt = engine.run(df, signals, exits)
        metrics = dict(bt["metrics"])
        metadata = getattr(strat, "last_metadata", {}) or {}
        if combo["strategy"].startswith("ml_"):
            metrics["tested_days"] = int(metadata.get("tested_days", 0) or 0)
            metrics["tested_bars"] = int(metadata.get("tested_bars", 0) or 0)
        else:
            metrics["tested_days"] = _count_test_days(df.index)
            metrics["tested_bars"] = int(len(df))
        return {
            "symbol": sym,
            "strategy": combo["strategy"],
            "strategy_label": _strategy_label(
                combo["strategy"],
                model=combo["params"].get("model"),
            ),
            "params": combo["params"],
            "exits": combo["exits"],
            "combo_key": combo["key"],
            "setup": _build_setup(combo),
            "metrics": metrics,
            "trades": bt.get("trades", []),
        }
    except Exception as err:  # noqa: BLE001
        log.exception("backtest failed for %s %s", sym, combo["key"])
        return {
            "symbol": sym,
            "strategy": combo["strategy"],
            "strategy_label": _strategy_label(
                combo["strategy"],
                model=combo["params"].get("model"),
            ),
            "params": combo["params"],
            "exits": combo["exits"],
            "combo_key": combo["key"],
            "setup": _build_setup(combo),
            "metrics": _empty_metrics(initial_capital),
            "trades": [],
            "error": str(err),
        }


def _worker_init(data: dict[str, pd.DataFrame], engine_params: dict) -> None:
    global _WORKER_DATA, _WORKER_ENGINE_PARAMS
    _WORKER_DATA = data
    _WORKER_ENGINE_PARAMS = engine_params


def _worker_run(sym: str, combo: dict) -> dict:
    engine = _make_engine(_WORKER_ENGINE_PARAMS)
    return _run_single(
        sym, combo, _WORKER_DATA[sym], engine,
        _WORKER_ENGINE_PARAMS.get("initial_capital", 10000),
    )


def estimate_workload(config: dict) -> dict:
    symbols = normalize_list(config.get("symbols", []))
    exits_grid = _build_exits(config.get("exits", {}))
    rule_combos = build_combinations(
        config.get("indicator_param_grid", {}),
        exits_grid,
        max_combinations=config.get("max_combinations"),
        strategy_combo_mode=config.get("strategy_combo_mode", "single"),
        min_mix_size=int(config.get("min_mix_size", 2) or 2),
        max_mix_size=int(config.get("max_mix_size", 2) or 2),
    )
    ml_combos = build_ml_combinations(config.get("ml", {}), exits_grid)
    combos = rule_combos + ml_combos
    return {
        "symbols": len(symbols),
        "rule_combos": len(rule_combos),
        "ml_combos": len(ml_combos),
        "combos": len(combos),
        "tasks": len(symbols) * len(combos),
        "strategy_combo_mode": config.get("strategy_combo_mode", "single"),
        "ml_enabled": bool(config.get("ml", {}).get("enabled")),
    }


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
    data, data_meta, data_integrity = _load_data(config)
    data_summary = _summarize_data(data, data_meta)
    publish(run_id, {"type": "data_summary", "data_summary": data_summary})
    publish(run_id, {"type": "data_integrity", "data_integrity": data_integrity})

    # 2) combinations
    publish(run_id, {"type": "phase", "phase": "building_combinations"})
    exits_grid = _build_exits(config.get("exits", {}))
    rule_combos = build_combinations(
        config.get("indicator_param_grid", {}),
        exits_grid,
        max_combinations=config.get("max_combinations"),
        strategy_combo_mode=config.get("strategy_combo_mode", "single"),
        min_mix_size=int(config.get("min_mix_size", 2) or 2),
        max_mix_size=int(config.get("max_mix_size", 2) or 2),
    )
    ml_combos = build_ml_combinations(config.get("ml", {}), exits_grid)
    combos = rule_combos + ml_combos

    tasks: list[tuple[str, dict]] = [
        (s, c) for s in symbols for c in combos if not data.get(s, pd.DataFrame()).empty
    ]
    total = len(tasks)
    publish(run_id, {"type": "total", "total": total, "combos": len(combos), "symbols": len(symbols)})

    completed = state.completed_keys()

    engine_params = {
        "initial_capital": config.get("initial_capital", 10000),
        "commission_pct": config.get("commission_pct", 0.0005),
        "slippage_pct": config.get("slippage_pct", 0.0002),
    }
    results: list[dict] = list(state.data.get("partial_results", []))
    top_n = config.get("top_n_results", 10)
    weights = config.get("ranking_weights", {})

    pending: list[tuple[str, dict]] = [
        (s, c) for (s, c) in tasks if f"{s}:{c['key']}" not in completed
    ]

    publish(run_id, {"type": "phase", "phase": "backtesting"})
    started = time.time()
    done = len(completed)
    last_top_emit = 0.0
    last_state_flush = time.time()
    pending_state_results: list[tuple[str, dict]] = []

    workers = int(config.get("workers", 0) or 0)
    if workers <= 0:
        workers = max(1, (os.cpu_count() or 2) - 1)
    # Small grids: sequential is faster (avoids process startup).
    use_pool = workers > 1 and len(pending) >= 32

    def _flush_state(force: bool = False) -> None:
        nonlocal last_state_flush
        if not pending_state_results:
            return
        now = time.time()
        if not force and len(pending_state_results) < STATE_FLUSH_BATCH_SIZE and (now - last_state_flush) < STATE_FLUSH_INTERVAL_S:
            return
        state.add_results(pending_state_results.copy())
        pending_state_results.clear()
        last_state_flush = now

    def _emit_progress(row: dict) -> None:
        nonlocal done, last_top_emit
        results.append(row)
        pending_state_results.append((f"{row['symbol']}:{row['combo_key']}", row))
        _flush_state()
        done += 1
        now = time.time()
        if now - last_top_emit >= LIVE_TOP_PUBLISH_INTERVAL_S or done == total:
            elapsed = now - started
            processed = done - len(completed)
            rate = processed / elapsed if elapsed > 0 else 0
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
            tops = rank_results(results, symbols=symbols, weights=weights, top_n=top_n)
            publish(
                run_id,
                {
                    "type": "top",
                    "qualified_count": tops["qualified_count"],
                    "top_by_score": [_summarize_candidate(c) for c in tops["top_by_score"]],
                    "top_by_win_rate": [_summarize_candidate(c) for c in tops["top_by_win_rate"]],
                    "top_by_return": [_summarize_candidate(c) for c in tops["top_by_return"]],
                    "top_by_drawdown": [_summarize_candidate(c) for c in tops["top_by_drawdown"]],
                },
            )
            last_top_emit = now

    stopped_early = False
    if use_pool:
        with ProcessPoolExecutor(
            max_workers=workers,
            initializer=_worker_init,
            initargs=(data, engine_params),
        ) as pool:
            futures = {}
            for sym, combo in pending:
                if state.stop_requested():
                    stopped_early = True
                    break
                fut = pool.submit(_worker_run, sym, combo)
                futures[fut] = (sym, combo)
            if stopped_early:
                publish(run_id, {"type": "status", "status": "stopping"})
            for fut in as_completed(futures):
                if state.stop_requested() and not stopped_early:
                    stopped_early = True
                    publish(run_id, {"type": "status", "status": "stopping"})
                try:
                    row = fut.result()
                except Exception as err:  # noqa: BLE001
                    sym, combo = futures[fut]
                    log.exception("worker failed for %s %s", sym, combo["key"])
                    row = {
                        "symbol": sym,
                        "strategy": combo["strategy"],
                        "params": combo["params"],
                        "exits": combo["exits"],
                        "combo_key": combo["key"],
                        "metrics": _empty_metrics(engine_params["initial_capital"]),
                        "error": str(err),
                    }
                _emit_progress(row)
    else:
        engine = _make_engine(engine_params)
        for sym, combo in pending:
            if state.stop_requested():
                stopped_early = True
                publish(run_id, {"type": "status", "status": "stopping"})
                break
            row = _run_single(
                sym, combo, data[sym], engine, engine_params["initial_capital"]
            )
            _emit_progress(row)

    _flush_state(force=True)
    final_rank = rank_results(results, symbols=symbols, weights=weights, top_n=top_n)
    status = "stopped" if (stopped_early or state.stop_requested()) else "completed"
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
        "data_integrity": data_integrity,
        "total_combinations_tested": done,
        "total_combinations_planned": total,
        "qualified_strategies_count": final_rank["qualified_count"],
        "qualification_rules": {
            "must_have_all_symbols": True,
            "must_have_positive_return_per_symbol": True,
            "must_have_at_least_one_trade_per_symbol": True,
            "errors_disqualify": True,
        },
        **final_rank,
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
        top_by_win_rate=final_rank["top_by_win_rate"],
        top_by_return=final_rank["top_by_return"],
        top_by_drawdown=final_rank["top_by_drawdown"],
        qualified_strategies_count=final_rank["qualified_count"],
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
        "tested_days": 0,
        "tested_bars": 0,
        "avg_hold_bars": 0.0,
    }
