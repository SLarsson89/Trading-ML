"""OHLCV fetcher fac,ade: cache-aware + provider-agnostic + rate-limit safe."""
from __future__ import annotations

import logging
import random
import threading
import time
from datetime import timedelta
from typing import Optional

import pandas as pd

from .cache import DataCache
from .providers import Provider, get_provider


log = logging.getLogger(__name__)


_RATE_LIMIT_MARKERS = (
    "rate limit",
    "too many requests",
    "429",
    "temporarily unavailable",
)


def _is_rate_limit_error(err: Exception) -> bool:
    msg = str(err).lower()
    return any(marker in msg for marker in _RATE_LIMIT_MARKERS)


class DataFetcher:
    def __init__(
        self,
        cache: DataCache,
        provider: Provider | str = "yfinance",
        provider_kwargs: Optional[dict] = None,
        requests_per_minute: int = 30,
        initial_backoff_seconds: float = 5.0,
        max_backoff_seconds: float = 300.0,
        max_retries: int = 6,
        cache_ttl_days: int = 90,
    ):
        self.cache = cache
        if isinstance(provider, str):
            self.provider = get_provider(provider, **(provider_kwargs or {}))
        else:
            self.provider = provider
        self.min_interval = 60.0 / max(requests_per_minute, 1)
        self.initial_backoff = initial_backoff_seconds
        self.max_backoff = max_backoff_seconds
        self.max_retries = max_retries
        self.cache_ttl_days = max(int(cache_ttl_days), 0)
        self._last_request = 0.0
        # Serializes throttle+fetch-issue so concurrent callers honour the
        # per-minute cap. Network waits outside the critical section still
        # overlap across threads.
        self._throttle_lock = threading.Lock()

    def _throttle(self) -> None:
        with self._throttle_lock:
            elapsed = time.time() - self._last_request
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
            self._last_request = time.time()

    def validate(self, symbol: str, start: str, end: str, interval: str) -> list[str]:
        return self.provider.validate(symbol, start, end, interval)

    def get(
        self,
        symbol: str,
        start: str,
        end: str,
        interval: str = "1d",
        force_refresh: bool = False,
    ) -> pd.DataFrame:
        df, _ = self.get_with_meta(
            symbol, start, end, interval, force_refresh=force_refresh
        )
        return df

    def get_with_meta(
        self,
        symbol: str,
        start: str,
        end: str,
        interval: str = "1d",
        force_refresh: bool = False,
    ) -> tuple[pd.DataFrame, dict]:
        provider_name = self.provider.name
        cached = self.cache.load(symbol, interval, provider_name, start, end)
        has_full_range = self.cache.has_range(symbol, interval, provider_name, start, end)
        is_fresh = self.cache.is_fresh(symbol, interval, provider_name, self.cache_ttl_days)
        meta = {
            "symbol": symbol,
            "provider": provider_name,
            "interval": interval,
            "requested_start": start,
            "requested_end": end,
        }
        if not force_refresh and has_full_range and cached is not None and not cached.empty and is_fresh:
            self.cache.touch(symbol, interval, provider_name)
            log.info(
                "cache hit: %s %s %s %s..%s (%d rows, ttl=%dd)",
                provider_name, symbol, interval, start, end, len(cached), self.cache_ttl_days,
            )
            return cached, {
                **meta,
                "source": "cache",
                "is_full_coverage": True,
                "warning": None,
                "served_start": str(cached.index.min()),
                "served_end": str(cached.index.max()),
                "rows": int(len(cached)),
            }

        missing_ranges = []
        if not force_refresh:
            missing_ranges = self._missing_ranges(symbol, interval, provider_name, start, end)

        ranges_to_fetch = missing_ranges or [(start, end)]
        fetched_any = False
        for fetch_start, fetch_end in ranges_to_fetch:
            try:
                df = self._fetch_with_retry(symbol, fetch_start, fetch_end, interval)
            except Exception as err:  # noqa: BLE001
                if has_full_range and cached is not None and not cached.empty:
                    self.cache.touch(symbol, interval, provider_name)
                    log.warning(
                        "fetch failed for %s %s %s..%s, using cached data instead: %s",
                        symbol, interval, start, end, err,
                    )
                    return cached, {
                        **meta,
                        "source": "cache_fallback",
                        "is_full_coverage": True,
                        "warning": "Live fetch misslyckades men full lokal cache användes.",
                        "served_start": str(cached.index.min()),
                        "served_end": str(cached.index.max()),
                        "rows": int(len(cached)),
                    }
                if cached is not None and not cached.empty:
                    self.cache.touch(symbol, interval, provider_name)
                    return cached, {
                        **meta,
                        "source": "partial_cache_fallback",
                        "is_full_coverage": False,
                        "warning": "Körningen använder ofullständig lokal cache eftersom live fetch misslyckades.",
                        "served_start": str(cached.index.min()),
                        "served_end": str(cached.index.max()),
                        "rows": int(len(cached)),
                    }
                raise
            if df is None or df.empty:
                log.warning(
                    "empty response: %s %s %s %s..%s",
                    provider_name, symbol, interval, fetch_start, fetch_end,
                )
                continue
            self.cache.save(symbol, interval, provider_name, df)
            fetched_any = True

        result = self.cache.load(symbol, interval, provider_name, start, end)
        if result is not None and not result.empty:
            full_coverage = self.cache.has_range(symbol, interval, provider_name, start, end)
            self.cache.touch(symbol, interval, provider_name)
            return result, {
                **meta,
                "source": "remote_fetch" if fetched_any else "cache",
                "is_full_coverage": bool(full_coverage),
                "warning": None if full_coverage else "Data saknas fortfarande för delar av perioden.",
                "served_start": str(result.index.min()),
                "served_end": str(result.index.max()),
                "rows": int(len(result)),
            }
        if cached is not None and not cached.empty:
            self.cache.touch(symbol, interval, provider_name)
            return cached, {
                **meta,
                "source": "partial_cache",
                "is_full_coverage": False,
                "warning": "Körningen använder ofullständig lokal cache eftersom full täckning inte kunde hämtas.",
                "served_start": str(cached.index.min()),
                "served_end": str(cached.index.max()),
                "rows": int(len(cached)),
            }
        return pd.DataFrame(), {
            **meta,
            "source": "empty",
            "is_full_coverage": False,
            "warning": "Ingen data kunde hämtas för symbolen.",
            "served_start": None,
            "served_end": None,
            "rows": 0,
        }

    def _missing_ranges(
        self,
        symbol: str,
        interval: str,
        provider_name: str,
        start: str,
        end: str,
    ) -> list[tuple[str, str]]:
        meta = self.cache.get_metadata(symbol, interval, provider_name)
        if not meta:
            return [(start, end)]

        req_start = pd.Timestamp(start)
        req_end = pd.Timestamp(end)
        cached_start = pd.Timestamp(meta["start"])
        cached_end = pd.Timestamp(meta["end"])
        ranges: list[tuple[str, str]] = []

        if cached_start > req_start:
            left_end = min(cached_start, req_end)
            if req_start < left_end:
                ranges.append((req_start.strftime("%Y-%m-%d"), left_end.strftime("%Y-%m-%d")))

        if cached_end < req_end:
            right_start = max(cached_end + timedelta(days=1), req_start)
            if right_start < req_end:
                ranges.append((right_start.strftime("%Y-%m-%d"), req_end.strftime("%Y-%m-%d")))

        return ranges

    def _fetch_with_retry(
        self, symbol: str, start: str, end: str, interval: str
    ) -> Optional[pd.DataFrame]:
        backoff = self.initial_backoff
        for attempt in range(1, self.max_retries + 1):
            self._throttle()
            try:
                log.info(
                    "[%s] fetching %s %s %s..%s (attempt %d)",
                    self.provider.name, symbol, interval, start, end, attempt,
                )
                return self.provider.fetch(symbol, start, end, interval)
            except Exception as err:  # noqa: BLE001
                if _is_rate_limit_error(err) and attempt < self.max_retries:
                    jitter = random.uniform(0, backoff * 0.25)
                    sleep_for = min(backoff + jitter, self.max_backoff)
                    log.warning(
                        "rate limited on %s, sleeping %.1fs before retry %d/%d",
                        symbol, sleep_for, attempt + 1, self.max_retries,
                    )
                    time.sleep(sleep_for)
                    backoff = min(backoff * 2, self.max_backoff)
                    continue
                if attempt < self.max_retries:
                    log.warning(
                        "error fetching %s: %s (retry %d/%d)",
                        symbol, err, attempt + 1, self.max_retries,
                    )
                    time.sleep(min(backoff, self.max_backoff))
                    backoff = min(backoff * 2, self.max_backoff)
                    continue
                log.error("giving up on %s after %d attempts: %s", symbol, attempt, err)
                raise
        return None
