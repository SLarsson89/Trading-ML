"""Provider protocol for OHLCV data sources."""
from __future__ import annotations

from typing import Protocol

import pandas as pd


class Provider(Protocol):
    name: str

    def fetch(
        self, symbol: str, start: str, end: str, interval: str
    ) -> pd.DataFrame:
        """Return OHLCV DataFrame indexed by timestamp with columns
        open, high, low, close, volume."""
        ...

    def validate(self, symbol: str, start: str, end: str, interval: str) -> list[str]:
        """Return list of warnings (empty if all good)."""
        ...
