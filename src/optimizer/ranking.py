"""Ranking of strategy setups that qualify across all requested symbols."""
from __future__ import annotations

import math
from typing import Iterable


def _norm(values: list[float], higher_better: bool = True) -> list[float]:
    if not values:
        return []
    lo = min(values)
    hi = max(values)
    if hi == lo:
        return [0.5] * len(values)
    if higher_better:
        return [(v - lo) / (hi - lo) for v in values]
    return [(hi - v) / (hi - lo) for v in values]


def _mean_metric(rows: Iterable[dict], key: str) -> float:
    values: list[float] = []
    for row in rows:
        raw = row.get("metrics", {}).get(key, 0)
        val = float(raw) if math.isfinite(raw) else 0.0
        values.append(val)
    return float(sum(values) / len(values)) if values else 0.0


def _sum_metric(rows: Iterable[dict], key: str) -> float:
    total = 0.0
    for row in rows:
        raw = row.get("metrics", {}).get(key, 0)
        total += float(raw) if math.isfinite(raw) else 0.0
    return float(total)


def _qualifies(rows_by_symbol: dict[str, dict], symbols: list[str]) -> bool:
    if any(sym not in rows_by_symbol for sym in symbols):
        return False
    for sym in symbols:
        row = rows_by_symbol[sym]
        metrics = row.get("metrics", {})
        if row.get("error"):
            return False
        if metrics.get("trade_count", 0) <= 0:
            return False
        if metrics.get("total_return", 0) <= 0:
            return False
    return True


def _build_candidate(rows_by_symbol: dict[str, dict], symbols: list[str]) -> dict:
    ordered_rows = [rows_by_symbol[sym] for sym in symbols]
    sample = ordered_rows[0]
    aggregate_metrics = {
        "average_return": _mean_metric(ordered_rows, "total_return"),
        "total_return": _sum_metric(ordered_rows, "total_return"),
        "win_rate": _mean_metric(ordered_rows, "win_rate"),
        "profit_factor": _mean_metric(ordered_rows, "profit_factor"),
        "max_drawdown": _mean_metric(ordered_rows, "max_drawdown"),
        "sharpe": _mean_metric(ordered_rows, "sharpe"),
        "sortino": _mean_metric(ordered_rows, "sortino"),
        "avg_hold_bars": _mean_metric(ordered_rows, "avg_hold_bars"),
        "trade_count": int(round(_sum_metric(ordered_rows, "trade_count"))),
        "tested_days": int(
            min(float(row.get("metrics", {}).get("tested_days", 0)) for row in ordered_rows)
        ),
        "tested_days_average": _mean_metric(ordered_rows, "tested_days"),
        "min_symbol_return": min(
            float(row.get("metrics", {}).get("total_return", 0)) for row in ordered_rows
        ),
        "max_symbol_return": max(
            float(row.get("metrics", {}).get("total_return", 0)) for row in ordered_rows
        ),
        "min_symbol_win_rate": min(
            float(row.get("metrics", {}).get("win_rate", 0)) for row in ordered_rows
        ),
        "max_symbol_win_rate": max(
            float(row.get("metrics", {}).get("win_rate", 0)) for row in ordered_rows
        ),
    }
    return {
        "combo_key": sample["combo_key"],
        "strategy": sample["strategy"],
        "strategy_label": sample.get("strategy_label") or sample["strategy"],
        "setup": sample.get("setup", {}),
        "symbols_tested": list(symbols),
        "symbol_count": len(symbols),
        "aggregate_metrics": aggregate_metrics,
        "per_symbol": [
            {
                "symbol": row["symbol"],
                "metrics": row["metrics"],
                "params": row["params"],
                "exits": row["exits"],
                "trades": row.get("trades", []),
            }
            for row in ordered_rows
        ],
    }


def rank_results(results: list[dict], symbols: list[str], weights: dict, top_n: int = 10) -> dict:
    if not results:
        return {
            "qualified_count": 0,
            "top_by_score": [],
            "top_by_win_rate": [],
            "top_by_return": [],
            "top_by_drawdown": [],
        }

    grouped: dict[str, dict[str, dict]] = {}
    for row in results:
        combo_key = row.get("combo_key")
        symbol = row.get("symbol")
        if not combo_key or not symbol:
            continue
        grouped.setdefault(combo_key, {})[symbol] = row

    candidates: list[dict] = []
    for rows_by_symbol in grouped.values():
        if _qualifies(rows_by_symbol, symbols):
            candidates.append(_build_candidate(rows_by_symbol, symbols))

    if not candidates:
        return {
            "qualified_count": 0,
            "top_by_score": [],
            "top_by_win_rate": [],
            "top_by_return": [],
            "top_by_drawdown": [],
        }

    returns = [c["aggregate_metrics"]["total_return"] for c in candidates]
    winrates = [c["aggregate_metrics"]["win_rate"] for c in candidates]
    pfs = [min(c["aggregate_metrics"]["profit_factor"], 10) for c in candidates]
    dds = [c["aggregate_metrics"]["max_drawdown"] for c in candidates]
    sharpes = [c["aggregate_metrics"]["sharpe"] for c in candidates]

    ret_n = _norm(returns, higher_better=True)
    wr_n = _norm(winrates, higher_better=True)
    pf_n = _norm(pfs, higher_better=True)
    dd_n = _norm(dds, higher_better=True)
    sh_n = _norm(sharpes, higher_better=True)

    w = weights
    for i, candidate in enumerate(candidates):
        score = (
            w.get("total_return", 0) * ret_n[i]
            + w.get("win_rate", 0) * wr_n[i]
            + w.get("profit_factor", 0) * pf_n[i]
            + w.get("max_drawdown", 0) * dd_n[i]
            + w.get("sharpe", 0) * sh_n[i]
        )
        candidate["score"] = float(score)

    def _safe_metric(candidate: dict, key: str) -> float:
        raw = candidate["aggregate_metrics"].get(key, 0)
        return float(raw) if math.isfinite(raw) else 0.0

    def _rank(items: list[dict]) -> list[dict]:
        return [{"rank": i + 1, **item} for i, item in enumerate(items)]

    top_by_score = _rank(
        sorted(candidates, key=lambda c: c["score"], reverse=True)[:top_n]
    )
    top_by_win_rate = _rank(
        sorted(
            candidates,
            key=lambda c: (
                _safe_metric(c, "win_rate"),
                _safe_metric(c, "total_return"),
            ),
            reverse=True,
        )[:top_n]
    )
    top_by_return = _rank(
        sorted(
            candidates,
            key=lambda c: (
                _safe_metric(c, "total_return"),
                _safe_metric(c, "win_rate"),
            ),
            reverse=True,
        )[:top_n]
    )
    top_by_drawdown = _rank(
        sorted(
            [
                c for c in candidates
                if _safe_metric(c, "trade_count") >= 5
                and _safe_metric(c, "total_return") > 0
            ],
            key=lambda c: (
                _safe_metric(c, "max_drawdown"),
                _safe_metric(c, "total_return"),
            ),
            reverse=True,
        )[:top_n]
    )

    return {
        "qualified_count": len(candidates),
        "top_by_score": top_by_score,
        "top_by_win_rate": top_by_win_rate,
        "top_by_return": top_by_return,
        "top_by_drawdown": top_by_drawdown,
    }
