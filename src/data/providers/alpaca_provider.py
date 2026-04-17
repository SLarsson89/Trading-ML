"""Alpaca Markets provider.

Free tier (paper account) gives full historical minute data back to 2016 for
US stocks/ETFs. Requires API key + secret in config/secrets.json or env vars
ALPACA_API_KEY / ALPACA_API_SECRET.

S&P 500 is not tradable directly on Alpaca; symbols like ^GSPC are mapped to
SPY (ETF proxy) via config.alpaca.symbol_map.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

import pandas as pd


_INTERVAL_TO_TIMEFRAME = {
    "1m": ("Minute", 1),
    "5m": ("Minute", 5),
    "15m": ("Minute", 15),
    "30m": ("Minute", 30),
    "1h": ("Hour", 1),
    "1d": ("Day", 1),
}


def _load_secrets(path: str | Path = "config/secrets.json") -> dict:
    p = Path(path)
    if p.exists():
        try:
            return json.loads(p.read_text())
        except json.JSONDecodeError:
            return {}
    return {}


class AlpacaProvider:
    name = "alpaca"

    def __init__(
        self,
        api_key: Optional[str] = None,
        api_secret: Optional[str] = None,
        symbol_map: Optional[dict] = None,
        secrets_path: str | Path = "config/secrets.json",
    ):
        secrets = _load_secrets(secrets_path)
        self.api_key = (
            api_key
            or os.environ.get("ALPACA_API_KEY")
            or secrets.get("alpaca_api_key")
        )
        self.api_secret = (
            api_secret
            or os.environ.get("ALPACA_API_SECRET")
            or secrets.get("alpaca_api_secret")
        )
        self.symbol_map = symbol_map or {"^GSPC": "SPY", "^DJI": "DIA", "^IXIC": "QQQ"}
        self._client = None

    def _ensure_client(self):
        if self._client is not None:
            return
        if not self.api_key or not self.api_secret:
            raise RuntimeError(
                "Alpaca API credentials missing. Save in config/secrets.json "
                "as {\"alpaca_api_key\": \"...\", \"alpaca_api_secret\": \"...\"} "
                "or set ALPACA_API_KEY / ALPACA_API_SECRET env vars."
            )
        try:
            from alpaca.data.historical import StockHistoricalDataClient
        except ImportError as exc:  # pragma: no cover
            raise ImportError(
                "alpaca-py required: pip install -r requirements.txt"
            ) from exc
        self._client = StockHistoricalDataClient(self.api_key, self.api_secret)

    def _map_symbol(self, symbol: str) -> str:
        return self.symbol_map.get(symbol, symbol)

    def fetch(
        self, symbol: str, start: str, end: str, interval: str
    ) -> pd.DataFrame:
        self._ensure_client()
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

        tf_unit_name, tf_amount = _INTERVAL_TO_TIMEFRAME[interval]
        tf = TimeFrame(amount=tf_amount, unit=TimeFrameUnit(tf_unit_name))

        req = StockBarsRequest(
            symbol_or_symbols=self._map_symbol(symbol),
            timeframe=tf,
            start=pd.Timestamp(start).to_pydatetime(),
            end=pd.Timestamp(end).to_pydatetime(),
        )
        bars = self._client.get_stock_bars(req).df
        if bars is None or bars.empty:
            return pd.DataFrame()

        if isinstance(bars.index, pd.MultiIndex):
            bars = bars.reset_index(level=0, drop=True)

        df = bars.rename(columns=str.lower)
        for col in ["open", "high", "low", "close", "volume"]:
            if col not in df.columns:
                df[col] = pd.NA
        df = df[["open", "high", "low", "close", "volume"]].dropna(subset=["close"])
        df.index = pd.to_datetime(df.index)
        if df.index.tz is not None:
            df.index = df.index.tz_convert("UTC").tz_localize(None)
        return df

    def validate(self, symbol: str, start: str, end: str, interval: str) -> list[str]:
        warnings: list[str] = []
        if not self.api_key or not self.api_secret:
            warnings.append(
                "Alpaca API credentials not configured. Add them in the UI."
            )
        mapped = self._map_symbol(symbol)
        if mapped != symbol:
            warnings.append(
                f"Alpaca doesn't list {symbol}; using {mapped} as proxy."
            )
        if pd.Timestamp(start) < pd.Timestamp("2016-01-01"):
            warnings.append("Alpaca minute data starts around 2016.")
        return warnings
