"""Global indicator registry.

Use:
    @register("sma", default_params={"period": 20})
    def sma(df, period=20):
        return df["close"].rolling(period).mean()

Then `get("sma")(df, period=20)` returns the Series.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict


@dataclass
class IndicatorSpec:
    name: str
    func: Callable
    default_params: dict = field(default_factory=dict)
    description: str = ""


REGISTRY: Dict[str, IndicatorSpec] = {}


def register(name: str, default_params: dict | None = None, description: str = ""):
    def decorator(fn: Callable):
        REGISTRY[name] = IndicatorSpec(
            name=name,
            func=fn,
            default_params=default_params or {},
            description=description or (fn.__doc__ or "").strip().split("\n")[0],
        )
        return fn

    return decorator


def get(name: str) -> IndicatorSpec:
    if name not in REGISTRY:
        raise KeyError(f"indicator not registered: {name}")
    return REGISTRY[name]


def list_indicators() -> list[dict]:
    return [
        {
            "name": spec.name,
            "default_params": spec.default_params,
            "description": spec.description,
        }
        for spec in REGISTRY.values()
    ]
