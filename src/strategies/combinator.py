"""Build (strategy, params, exits) combinations from a config grid."""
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


def build_combinations(
    indicator_grid: dict,
    exits_grid: dict,
    max_combinations: Optional[int] = None,
    seed: int = 42,
) -> list[dict]:
    """Cartesian product of (strategy × indicator params × exits).

    If total exceeds `max_combinations`, sample randomly with fixed seed.
    Each combination gets a stable `key` (hash) so resume can skip it.
    """
    exits_combos = _product(exits_grid)
    combos: list[dict] = []
    for strat_name, params_grid in indicator_grid.items():
        for p in _product(params_grid):
            if not _is_valid_cross(p):
                continue
            for e in exits_combos:
                combo = {"strategy": strat_name, "params": p, "exits": e}
                combo["key"] = _key(combo)
                combos.append(combo)

    if max_combinations and len(combos) > max_combinations:
        rng = random.Random(seed)
        combos = rng.sample(combos, max_combinations)
    return combos


def _key(combo: dict) -> str:
    payload = json.dumps(
        {"s": combo["strategy"], "p": combo["params"], "e": combo["exits"]},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha1(payload.encode()).hexdigest()[:16]


def iter_combinations(
    indicator_grid: dict, exits_grid: dict
) -> Iterator[dict]:
    exits_combos = _product(exits_grid)
    for strat_name, params_grid in indicator_grid.items():
        for p in _product(params_grid):
            if not _is_valid_cross(p):
                continue
            for e in exits_combos:
                combo = {"strategy": strat_name, "params": p, "exits": e}
                combo["key"] = _key(combo)
                yield combo
