"""Run state: progress + partial results persisted to JSON for resume."""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Optional


_LOCK = threading.RLock()


def make_run_id(
    symbols: list[str], interval: str, period: dict, config: dict
) -> str:
    # Only hash the fields that actually change behavior
    payload = {
        "symbols": sorted(symbols),
        "interval": interval,
        "period": period,
        "provider": config.get("provider"),
        "indicator_param_grid": config.get("indicator_param_grid"),
        "exits": config.get("exits"),
        "ml": config.get("ml"),
        "max_combinations": config.get("max_combinations"),
        "initial_capital": config.get("initial_capital"),
        "commission_pct": config.get("commission_pct"),
        "slippage_pct": config.get("slippage_pct"),
    }
    return hashlib.sha1(
        json.dumps(payload, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]


class RunState:
    def __init__(self, run_id: str, state_dir: str | Path = "state"):
        self.run_id = run_id
        self.path = Path(state_dir) / f"{run_id}.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text())
            except json.JSONDecodeError:
                pass
        return {
            "run_id": self.run_id,
            "completed_keys": [],
            "partial_results": [],
            "status": "pending",
            "stop_requested": False,
        }

    def save(self) -> None:
        with _LOCK:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2, default=str))
            tmp.replace(self.path)

    @property
    def data(self) -> dict:
        return self._data

    def set(self, **kwargs) -> None:
        self._data.update(kwargs)
        self.save()

    def add_result(self, combo_key: str, result: dict) -> None:
        with _LOCK:
            self._data.setdefault("completed_keys", []).append(combo_key)
            self._data.setdefault("partial_results", []).append(result)
            self.save()

    def request_stop(self) -> None:
        self._data["stop_requested"] = True
        self.save()

    def stop_requested(self) -> bool:
        return bool(self._data.get("stop_requested"))

    def completed_keys(self) -> set[str]:
        return set(self._data.get("completed_keys", []))

    @classmethod
    def list_all(cls, state_dir: str | Path = "state") -> list[dict]:
        p = Path(state_dir)
        if not p.exists():
            return []
        runs: list[dict] = []
        for f in sorted(p.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                runs.append(json.loads(f.read_text()))
            except json.JSONDecodeError:
                continue
        return runs
