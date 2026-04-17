"""Symbol aliases and normalization."""
from __future__ import annotations


_ALIASES = {
    "S&P500": "^GSPC",
    "SP500": "^GSPC",
    "SPX": "^GSPC",
    "DOW": "^DJI",
    "NASDAQ": "^IXIC",
}


def normalize(symbol: str) -> str:
    s = symbol.strip().upper()
    return _ALIASES.get(s, s)


def normalize_list(symbols: list[str]) -> list[str]:
    seen = set()
    out: list[str] = []
    for s in symbols:
        n = normalize(s)
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out
