"""yfinance provider.

Free, no API key. Intraday history is limited:
  1m  : 30 days total, max 7 days per request
  5m/15m/30m : 60 days total
  1h  : 730 days total
  1d  : unlimited

Long ranges are split into chunks that respect the per-request window.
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

# Max days per request (yfinance limit).
_PER_REQUEST_DAYS = {
    "1m": 7,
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

        start_ts = pd.Timestamp(start)
        end_ts = pd.Timestamp(end)
        chunk_days = _PER_REQUEST_DAYS.get(interval)
        if chunk_days is None or (end_ts - start_ts).days <= chunk_days:
            windows = [(start_ts, end_ts)]
        else:
            windows = []
            cur = start_ts
            step = pd.Timedelta(days=chunk_days)
            while cur < end_ts:
                nxt = min(cur + step, end_ts)
                windows.append((cur, nxt))
                cur = nxt

        frames: list[pd.DataFrame] = []
        for w_start, w_end in windows:
            # yfinance only accepts date-granularity bounds; sub-day precision
            # in callers' start/end is intentionally truncated.
            df = yf.download(
                symbol,
                start=w_start.strftime("%Y-%m-%d"),
                end=w_end.strftime("%Y-%m-%d"),
                interval=interval,
                auto_adjust=True,
                progress=False,
                threads=False,
            )
            if df is None or df.empty:
                continue
            frames.append(self._normalize(df))

        if not frames:
            return pd.DataFrame()
        out = pd.concat(frames)
        out = out[~out.index.duplicated(keep="first")].sort_index()
        return out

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
