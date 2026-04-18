from __future__ import annotations

from src.optimizer.ranking import rank_results


def _row(tr, wr, pf, dd, sh):
    return {
        "symbol": "T",
        "strategy": "x",
        "params": {},
        "exits": {},
        "combo_key": "k",
        "metrics": {
            "total_return": tr,
            "win_rate": wr,
            "profit_factor": pf,
            "max_drawdown": dd,
            "sharpe": sh,
        },
    }


WEIGHTS = {
    "total_return": 0.3,
    "win_rate": 0.25,
    "profit_factor": 0.2,
    "max_drawdown": 0.15,
    "sharpe": 0.10,
}


def test_empty_results():
    out = rank_results([], WEIGHTS, top_n=10)
    assert out["top_by_score"] == []
    assert out["top_by_win_rate"] == []


def test_higher_return_ranks_higher_by_return():
    rows = [_row(0.05, 0.4, 1.2, -0.1, 0.5), _row(0.20, 0.5, 1.5, -0.1, 1.0)]
    out = rank_results(rows, WEIGHTS, top_n=2)
    assert out["top_by_return"][0]["metrics"]["total_return"] == 0.20
    assert out["top_by_return"][0]["rank"] == 1


def test_drawdown_closer_to_zero_ranks_best():
    # max_drawdown is negative; -0.05 is "better" than -0.30
    rows = [_row(0.1, 0.5, 1.5, -0.30, 0.5), _row(0.1, 0.5, 1.5, -0.05, 0.5)]
    out = rank_results(rows, WEIGHTS, top_n=2)
    assert out["top_by_min_drawdown"][0]["metrics"]["max_drawdown"] == -0.05


def test_composite_score_awards_overall_best():
    weak = _row(0.01, 0.30, 1.05, -0.40, 0.1)
    strong = _row(0.30, 0.65, 2.50, -0.05, 2.0)
    out = rank_results([weak, strong], WEIGHTS, top_n=2)
    assert out["top_by_score"][0]["metrics"]["total_return"] == 0.30
