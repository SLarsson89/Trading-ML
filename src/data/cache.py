"""Local cache for downloaded OHLCV data.

Keyed by (symbol, interval, provider). Parquet on disk + index.json with
the date range covered so we can serve from cache without re-hitting the API.

All timestamps are normalized to tz-naive UTC on both save and load so
downstream code can compare against naive config strings like "2025-01-01"
without TypeError.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import pandas as pd


_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def _safe(name: str) -> str:
    return _SAFE_NAME.sub("_", name)


def _to_naive_utc(ts) -> pd.Timestamp:
    ts = pd.Timestamp(ts)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    return ts


def _naive_utc_index(idx: pd.DatetimeIndex) -> pd.DatetimeIndex:
    if idx.tz is not None:
        return idx.tz_convert("UTC").tz_localize(None)
    return idx


class DataCache:
    def __init__(self, cache_dir: str | Path = "data_cache"):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.cache_dir / "index.json"
        self._index = self._load_index()

    def _load_index(self) -> dict:
        if self.index_path.exists():
            try:
                return json.loads(self.index_path.read_text())
            except json.JSONDecodeError:
                return {}
        return {}

    def _save_index(self) -> None:
        self.index_path.write_text(json.dumps(self._index, indent=2, default=str))

    def _key(self, symbol: str, interval: str, provider: str) -> str:
        return f"{_safe(symbol)}__{_safe(interval)}__{_safe(provider)}"

    def _path(self, symbol: str, interval: str, provider: str) -> Path:
        return self.cache_dir / f"{self._key(symbol, interval, provider)}.parquet"

    def has_range(
        self, symbol: str, interval: str, provider: str, start: str, end: str
    ) -> bool:
        meta = self.get_metadata(symbol, interval, provider)
        if not meta:
            return False
        cached_start = _to_naive_utc(meta["start"])
        cached_end = _to_naive_utc(meta["end"])
        req_start = _to_naive_utc(start)
        req_end = _to_naive_utc(end)
        return cached_start <= req_start and cached_end >= req_end

    def get_metadata(self, symbol: str, interval: str, provider: str) -> Optional[dict]:
        return self._index.get(self._key(symbol, interval, provider))

    def is_fresh(
        self,
        symbol: str,
        interval: str,
        provider: str,
        ttl_days: int = 90,
    ) -> bool:
        meta = self.get_metadata(symbol, interval, provider)
        if not meta:
            return False
        updated_at = meta.get("updated_at")
        if not updated_at:
            return False
        try:
            updated = datetime.fromisoformat(str(updated_at).replace("Z", "+00:00"))
        except ValueError:
            return False
        return updated >= datetime.now(timezone.utc) - timedelta(days=max(int(ttl_days), 0))

    def touch(self, symbol: str, interval: str, provider: str) -> None:
        meta = self.get_metadata(symbol, interval, provider)
        if not meta:
            return
        meta["updated_at"] = datetime.now(timezone.utc).isoformat()
        self._index[self._key(symbol, interval, provider)] = meta
        self._save_index()

    def prune_expired(self, ttl_days: int = 90) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(days=max(int(ttl_days), 0))
        removed = 0
        for key, meta in list(self._index.items()):
            updated_at = meta.get("updated_at")
            try:
                updated = datetime.fromisoformat(str(updated_at).replace("Z", "+00:00"))
            except (TypeError, ValueError):
                updated = None
            if updated is not None and updated >= cutoff:
                continue
            path = self.cache_dir / f"{key}.parquet"
            if path.exists():
                path.unlink(missing_ok=True)
            self._index.pop(key, None)
            removed += 1
        if removed:
            self._save_index()
        return removed

    def load(
        self,
        symbol: str,
        interval: str,
        provider: str,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> Optional[pd.DataFrame]:
        path = self._path(symbol, interval, provider)
        if not path.exists():
            return None
        df = pd.read_parquet(path)
        if df.empty:
            return df
        df.index = _naive_utc_index(pd.DatetimeIndex(df.index))
        if start is not None:
            df = df[df.index >= _to_naive_utc(start)]
        if end is not None:
            df = df[df.index <= _to_naive_utc(end)]
        return df

    def save(
        self, symbol: str, interval: str, provider: str, df: pd.DataFrame
    ) -> None:
        if df is None or df.empty:
            return
        df = df.copy()
        df.index = _naive_utc_index(pd.DatetimeIndex(df.index))
        path = self._path(symbol, interval, provider)
        if path.exists():
            existing = pd.read_parquet(path)
            if not existing.empty:
                existing.index = _naive_utc_index(pd.DatetimeIndex(existing.index))
                combined = pd.concat([existing, df])
                combined = combined[~combined.index.duplicated(keep="last")].sort_index()
            else:
                combined = df.sort_index()
        else:
            combined = df.sort_index()
        combined.to_parquet(path)

        self._index[self._key(symbol, interval, provider)] = {
            "symbol": symbol,
            "interval": interval,
            "provider": provider,
            "start": str(combined.index.min()),
            "end": str(combined.index.max()),
            "rows": int(len(combined)),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self._save_index()
