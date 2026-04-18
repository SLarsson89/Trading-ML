"""Tests for yfinance chunking — uses a monkeypatched yfinance module."""
from __future__ import annotations

import sys
import types

import pandas as pd
import pytest


def _install_fake_yf(monkeypatch, calls: list):
    """Install a fake `yfinance` module whose download() records calls."""
    fake = types.ModuleType("yfinance")

    def download(symbol, start=None, end=None, interval=None,
                 auto_adjust=True, progress=False, threads=False, **kwargs):
        calls.append({"start": start, "end": end, "interval": interval, "symbol": symbol})
        idx = pd.date_range(start, end, freq="D", inclusive="left")
        if len(idx) == 0:
            return pd.DataFrame()
        return pd.DataFrame(
            {"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1},
            index=idx,
        )

    fake.download = download
    monkeypatch.setitem(sys.modules, "yfinance", fake)


def test_1m_interval_chunked_into_seven_day_windows(monkeypatch):
    calls: list = []
    _install_fake_yf(monkeypatch, calls)
    from src.data.providers.yfinance_provider import YFinanceProvider

    YFinanceProvider().fetch("AAPL", "2024-01-01", "2024-01-29", "1m")
    # 28 days / 7 per request → 4 chunks
    assert len(calls) == 4
    assert calls[0]["start"] == "2024-01-01" and calls[0]["end"] == "2024-01-08"
    assert calls[-1]["end"] == "2024-01-29"


def test_5m_interval_respects_60_day_cap(monkeypatch):
    calls: list = []
    _install_fake_yf(monkeypatch, calls)
    from src.data.providers.yfinance_provider import YFinanceProvider

    # 120 days = exactly two 60-day chunks
    YFinanceProvider().fetch("AAPL", "2024-01-01", "2024-04-30", "5m")
    assert len(calls) == 2
    # and every chunk honours the 60-day cap
    import pandas as pd
    for c in calls:
        span = (pd.Timestamp(c["end"]) - pd.Timestamp(c["start"])).days
        assert span <= 60


def test_1d_interval_unchunked(monkeypatch):
    calls: list = []
    _install_fake_yf(monkeypatch, calls)
    from src.data.providers.yfinance_provider import YFinanceProvider

    YFinanceProvider().fetch("AAPL", "2024-01-01", "2025-01-01", "1d")
    assert len(calls) == 1


def test_short_range_not_chunked_even_for_1m(monkeypatch):
    calls: list = []
    _install_fake_yf(monkeypatch, calls)
    from src.data.providers.yfinance_provider import YFinanceProvider

    YFinanceProvider().fetch("AAPL", "2024-01-01", "2024-01-05", "1m")
    assert len(calls) == 1
