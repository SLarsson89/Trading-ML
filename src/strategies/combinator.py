"""Build single- or mixed-indicator strategy combinations from a config grid."""
from __future__ import annotations

import hashlib
import itertools
import json
import random
from typing import Iterator, Optional


def _product(param_grid: dict) -> list[dict]:
    keys = list(param_grid.keys())
    values = [param_grid[k] for k in keys]
    combos: list[dict] = []
    for v in itertools.product(*values):
        combos.append(dict(zip(keys, v)))
    return combos


def _is_valid_cross(params: dict) -> bool:
    if "fast" in params and "slow" in params:
        return params["fast"] < params["slow"]
    return True


def _key(combo: dict) -> str:
    payload = json.dumps(
        {"s": combo["strategy"], "p": combo["params"], "e": combo["exits"]},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha1(payload.encode()).hexdigest()[:16]


def _single_strategy_combos(indicator_grid: dict) -> list[dict]:
    combos: list[dict] = []
    for strat_name, params_grid in indicator_grid.items():
        for p in _product(params_grid):
            if not _is_valid_cross(p):
                continue
            combos.append({
                "strategy": strat_name,
                "params": p,
                "components": [{"name": strat_name, "params": p}],
            })
    return combos


def _mixed_strategy_combos(
    indicator_grid: dict,
    min_mix_size: int = 2,
    max_mix_size: int = 2,
) -> list[dict]:
    per_strategy = {
        strat_name: [
            {"name": strat_name, "params": params}
            for params in _product(params_grid)
            if _is_valid_cross(params)
        ]
        for strat_name, params_grid in indicator_grid.items()
    }
    strategy_names = [name for name, combos in per_strategy.items() if combos]
    out: list[dict] = []
    upper = max(min_mix_size, max_mix_size)
    for size in range(max(2, min_mix_size), upper + 1):
        for names in itertools.combinations(strategy_names, size):
            component_lists = [per_strategy[name] for name in names]
            for selected in itertools.product(*component_lists):
                components = [
                    {"name": item["name"], "params": item["params"]}
                    for item in selected
                ]
                label = "mix:" + " + ".join(item["name"] for item in components)
                out.append({
                    "strategy": label,
                    "params": {"components": components},
                    "components": components,
                })
    return out


def build_combinations(
    indicator_grid: dict,
    exits_grid: dict,
    max_combinations: Optional[int] = None,
    seed: int = 42,
    strategy_combo_mode: str = "single",
    min_mix_size: int = 2,
    max_mix_size: int = 2,
) -> list[dict]:
    """Cartesian product of (strategy setup × exits).

    `strategy_combo_mode` controls whether we test one indicator at a time or
    build mixed confluence strategies from multiple indicators.
    """
    exits_combos = _product(exits_grid)
    if strategy_combo_mode == "mixed":
        strategy_setups = _mixed_strategy_combos(
            indicator_grid,
            min_mix_size=min_mix_size,
            max_mix_size=max_mix_size,
        )
    else:
        strategy_setups = _single_strategy_combos(indicator_grid)

    combos: list[dict] = []
    for setup in strategy_setups:
        for e in exits_combos:
            combo = {
                "strategy": setup["strategy"],
                "params": setup["params"],
                "exits": e,
                "components": setup["components"],
            }
            combo["key"] = _key(combo)
            combos.append(combo)

    if max_combinations and len(combos) > max_combinations:
        rng = random.Random(seed)
        combos = rng.sample(combos, max_combinations)
    return combos


def iter_combinations(
    indicator_grid: dict,
    exits_grid: dict,
    strategy_combo_mode: str = "single",
    min_mix_size: int = 2,
    max_mix_size: int = 2,
) -> Iterator[dict]:
    for combo in build_combinations(
        indicator_grid,
        exits_grid,
        max_combinations=None,
        strategy_combo_mode=strategy_combo_mode,
        min_mix_size=min_mix_size,
        max_mix_size=max_mix_size,
    ):
        yield combo
