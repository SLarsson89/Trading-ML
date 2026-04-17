from .base import Provider
from .yfinance_provider import YFinanceProvider
from .alpaca_provider import AlpacaProvider


def get_provider(name: str, **kwargs) -> Provider:
    name = (name or "yfinance").lower()
    if name == "yfinance":
        return YFinanceProvider()
    if name == "alpaca":
        return AlpacaProvider(**kwargs)
    raise ValueError(f"unknown provider: {name}")


__all__ = ["Provider", "YFinanceProvider", "AlpacaProvider", "get_provider"]
