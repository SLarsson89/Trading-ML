from __future__ import annotations

import numpy as np
import pandas as pd

from src.indicators import REGISTRY, get, list_indicators, register


def test_registry_populated():
    names = {spec["name"] for spec in list_indicators()}
    for expected in {"sma", "ema", "rsi", "macd", "bollinger", "atr", "adx"}:
        assert expected in names


def test_register_decorator_adds_to_registry():
    @register("test_indicator_tmp", default_params={"x": 1})
    def _fn(df, x=1):
        return df["close"] * x

    assert "test_indicator_tmp" in REGISTRY
    assert get("test_indicator_tmp").default_params == {"x": 1}
    # cleanup
    del REGISTRY["test_indicator_tmp"]


def test_sma_matches_rolling_mean(synth_ohlcv):
    out = get("sma").func(synth_ohlcv, period=10)
    expected = synth_ohlcv["close"].rolling(10).mean()
    assert np.allclose(
        out.dropna().values, expected.dropna().values, equal_nan=False
    )


def test_rsi_in_expected_range(synth_ohlcv):
    rsi = get("rsi").func(synth_ohlcv, period=14).dropna()
    assert (rsi >= 0).all()
    assert (rsi <= 100).all()


def test_unknown_indicator_raises():
    import pytest
    with pytest.raises(KeyError):
        get("does_not_exist")
