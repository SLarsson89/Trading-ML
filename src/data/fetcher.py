"""OHLCV fetcher fac,ade: cache-aware + provider-agnostic + rate-limit safe."""
from __future__ import annotations

import logging
import random
import threading
import time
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
        provider_name = self.provider.name
        if not force_refresh and self.cache.has_range(
            symbol, interval, provider_name, start, end
        ):
            cached = self.cache.load(symbol, interval, provider_name, start, end)
            if cached is not None and not cached.empty:
                log.info(
                    "cache hit: %s %s %s %s..%s (%d rows)",
                    provider_name, symbol, interval, start, end, len(cached),
                )
                return cached

        df = self._fetch_with_retry(symbol, start, end, interval)
        if df is None or df.empty:
            log.warning(
                "empty response: %s %s %s %s..%s",
                provider_name, symbol, interval, start, end,
            )
            return pd.DataFrame()

        self.cache.save(symbol, interval, provider_name, df)
        result = self.cache.load(symbol, interval, provider_name, start, end)
        return result if result is not None else df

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
