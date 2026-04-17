"""yfinance provider.

Free, no API key. Intraday history is limited:
  1m  : 30 days total, max 7 days per request
  5m/15m/30m : 60 days total
  1h  : 730 days total
  1d  : unlimited
"""
from __future__ import annotations

import pandas as pd


_HISTORY_LIMIT_DAYS = {
    "1m": 30,
    "5m": 60,
    "15m": 60,
    "30m": 60,
    "1h": 730,
}


class YFinanceProvider:
    name = "yfinance"

    def fetch(
        self, symbol: str, start: str, end: str, interval: str
    ) -> pd.DataFrame:
        try:
            import yfinance as yf
        except ImportError as exc:  # pragma: no cover
            raise ImportError(
                "yfinance required: pip install -r requirements.txt"
            ) from exc
        df = yf.download(
            symbol,
            start=start,
            end=end,
            interval=interval,
            auto_adjust=True,
            progress=False,
            threads=False,
        )
        if df is None or df.empty:
            return pd.DataFrame()
        return self._normalize(df)

    def validate(self, symbol: str, start: str, end: str, interval: str) -> list[str]:
        warnings: list[str] = []
        limit = _HISTORY_LIMIT_DAYS.get(interval)
        if limit is not None:
            req_days = (pd.Timestamp(end) - pd.Timestamp(start)).days
            if req_days > limit:
                warnings.append(
                    f"yfinance only serves {limit} days of {interval} data; "
                    f"requested {req_days} days. Switch to Alpaca for full history."
                )
            max_age = (pd.Timestamp.utcnow().tz_localize(None) - pd.Timestamp(start)).days
            if max_age > limit:
                warnings.append(
                    f"start={start} is older than yfinance's {limit}-day {interval} "
                    f"history window."
                )
        return warnings

    @staticmethod
    def _normalize(df: pd.DataFrame) -> pd.DataFrame:
        if isinstance(df.columns, pd.MultiIndex):
            df = df.copy()
            df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
        df = df.rename(columns=str.lower)
        expected = ["open", "high", "low", "close", "volume"]
        for col in expected:
            if col not in df.columns:
                df[col] = pd.NA
        df = df[expected].dropna(subset=["close"])
        df.index = pd.to_datetime(df.index)
        if df.index.tz is not None:
            df.index = df.index.tz_convert("UTC").tz_localize(None)
        return df
