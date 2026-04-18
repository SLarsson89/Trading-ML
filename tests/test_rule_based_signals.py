"""Signal function tests — focus on the vectorized hysteresis helper."""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.strategies.rule_based import _hysteresis, build_strategy


def test_hysteresis_holds_state_until_exit():
    idx = pd.RangeIndex(10)
    enter = pd.Series([False, True, False, False, False, False, False, False, False, False], index=idx)
    exit_ = pd.Series([False, False, False, False, True, False, False, False, False, False], index=idx)
    state = _hysteresis(enter, exit_, idx)
    assert state.tolist() == [0, 1, 1, 1, 0, 0, 0, 0, 0, 0]


def test_hysteresis_multiple_cycles():
    idx = pd.RangeIndex(8)
    enter = pd.Series([False, True, False, False, False, True, False, False], index=idx)
    exit_ = pd.Series([False, False, False, True, False, False, False, True], index=idx)
    state = _hysteresis(enter, exit_, idx)
    assert state.tolist() == [0, 1, 1, 0, 0, 1, 1, 0]


def test_hysteresis_exit_wins_if_same_bar():
    idx = pd.RangeIndex(3)
    enter = pd.Series([False, True, False], index=idx)
    exit_ = pd.Series([False, True, False], index=idx)
    state = _hysteresis(enter, exit_, idx)
    # pandas assignment applies exit after enter, so exit wins within a bar
    assert state.iloc[1] == 0


def test_sma_cross_strategy_outputs_binary(synth_ohlcv):
    strat = build_strategy("sma_cross", {"fast": 10, "slow": 30})
    sig = strat.generate_signals(synth_ohlcv)
    assert set(sig.unique()).issubset({0, 1})
    assert len(sig) == len(synth_ohlcv)


def test_rsi_strategy_toggles(synth_ohlcv):
    strat = build_strategy("rsi", {"period": 14, "oversold": 30, "overbought": 70})
    sig = strat.generate_signals(synth_ohlcv)
    assert set(sig.unique()).issubset({0, 1})
    # should have at least one toggle on 300 bars of noise
    assert sig.diff().abs().sum() >= 1
