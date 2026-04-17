"""Ranking: composite score + top-N per metric."""
from __future__ import annotations

import math
from typing import Any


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


def rank_results(results: list[dict], weights: dict, top_n: int = 10) -> dict:
    if not results:
        return {
            "top_by_score": [],
            "top_by_win_rate": [],
            "top_by_return": [],
            "top_by_min_drawdown": [],
            "top_by_sharpe": [],
        }

    returns = [r["metrics"]["total_return"] for r in results]
    winrates = [r["metrics"]["win_rate"] for r in results]
    pfs = [min(r["metrics"]["profit_factor"], 10) for r in results]  # cap for stability
    dds = [r["metrics"]["max_drawdown"] for r in results]
    sharpes = [r["metrics"]["sharpe"] for r in results]

    ret_n = _norm(returns, higher_better=True)
    wr_n = _norm(winrates, higher_better=True)
    pf_n = _norm(pfs, higher_better=True)
    dd_n = _norm(dds, higher_better=True)  # dd is negative, larger (=closer to 0) is better
    sh_n = _norm(sharpes, higher_better=True)

    w = weights
    for i, r in enumerate(results):
        score = (
            w.get("total_return", 0) * ret_n[i]
            + w.get("win_rate", 0) * wr_n[i]
            + w.get("profit_factor", 0) * pf_n[i]
            + w.get("max_drawdown", 0) * dd_n[i]
            + w.get("sharpe", 0) * sh_n[i]
        )
        r["score"] = float(score)

    def pick(key: str, reverse: bool = True) -> list[dict]:
        sorted_ = sorted(
            results,
            key=lambda r: (r["metrics"].get(key, 0)
                           if math.isfinite(r["metrics"].get(key, 0)) else 0),
            reverse=reverse,
        )
        return _rank(sorted_[:top_n])

    return {
        "top_by_score": _rank(sorted(results, key=lambda r: r["score"], reverse=True)[:top_n]),
        "top_by_win_rate": pick("win_rate"),
        "top_by_return": pick("total_return"),
        "top_by_min_drawdown": pick("max_drawdown", reverse=True),  # dd is negative → closer to 0 is better
        "top_by_sharpe": pick("sharpe"),
    }


def _rank(items: list[dict]) -> list[dict]:
    return [{"rank": i + 1, **item} for i, item in enumerate(items)]
