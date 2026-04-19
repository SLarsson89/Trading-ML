"""Run state: progress + partial results persisted to JSON for resume.

Uses fcntl flock on a sidecar .lock file to serialize writers across
processes (FastAPI worker thread vs. optimizer workers) so that e.g.
a stop_requested flag set by the HTTP handler is not clobbered by a
concurrent result append.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path


_THREAD_LOCK = threading.RLock()


def make_run_id(
    symbols: list[str], interval: str, period: dict, config: dict
) -> str:
    payload = {
        "symbols": sorted(symbols),
        "interval": interval,
        "period": period,
        "provider": config.get("provider"),
        "indicator_param_grid": config.get("indicator_param_grid"),
        "strategy_combo_mode": config.get("strategy_combo_mode"),
        "min_mix_size": config.get("min_mix_size"),
        "max_mix_size": config.get("max_mix_size"),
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
        self.lock_path = self.path.with_suffix(".lock")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # stop_requested() is polled in the optimizer hot loop; cache for
        # ~250ms to avoid N disk reads per combo on slow storage.
        self._stop_cache_ts: float = 0.0
        self._stop_cache_val: bool = False
        with self._locked():
            self._data = self._read_from_disk()

    @contextmanager
    def _locked(self):
        with _THREAD_LOCK:
            fh = open(self.lock_path, "a+")
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                fh.close()

    def _read_from_disk(self) -> dict:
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

    def _write_to_disk(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, default=str))
        tmp.replace(self.path)

    def save(self) -> None:
        with self._locked():
            self._write_to_disk()

    @property
    def data(self) -> dict:
        """Return the cached in-memory snapshot.

        NOTE: this can diverge from disk if another process/thread has
        written since the last read. Call `refresh()` first when you need
        the latest view (e.g. to check stop_requested from a fresh instance).
        """
        return self._data

    def set(self, **kwargs) -> None:
        with self._locked():
            # Re-read so we don't clobber concurrent writers (e.g. stop flag).
            # Only the explicit kwargs override what's on disk.
            latest = self._read_from_disk()
            latest.update(kwargs)
            self._data = latest
            self._write_to_disk()

    def add_result(self, combo_key: str, result: dict) -> None:
        self.add_results([(combo_key, result)])

    def add_results(self, items: list[tuple[str, dict]]) -> None:
        if not items:
            return
        with self._locked():
            latest = self._read_from_disk()
            keys = latest.get("completed_keys", [])
            results = latest.get("partial_results", [])
            for combo_key, result in items:
                keys.append(combo_key)
                results.append(result)
            latest["completed_keys"] = keys
            latest["partial_results"] = results
            # Preserve stop_requested / status written by other processes.
            self._data = latest
            self._write_to_disk()

    def request_stop(self) -> None:
        with self._locked():
            latest = self._read_from_disk()
            latest["stop_requested"] = True
            self._data = latest
            self._write_to_disk()

    def refresh(self) -> None:
        with self._locked():
            self._data = self._read_from_disk()

    _STOP_TTL_S = 0.25

    def stop_requested(self) -> bool:
        now = time.monotonic()
        if self._stop_cache_val:
            # Latched true once observed — never un-latches within this instance.
            return True
        if now - self._stop_cache_ts < self._STOP_TTL_S:
            return self._stop_cache_val
        try:
            on_disk = self._read_from_disk()
        except Exception:
            on_disk = self._data
        self._stop_cache_val = bool(on_disk.get("stop_requested"))
        self._stop_cache_ts = now
        return self._stop_cache_val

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
