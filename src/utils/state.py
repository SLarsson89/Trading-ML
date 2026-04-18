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
        with self._locked():
            latest = self._read_from_disk()
            keys = latest.get("completed_keys", [])
            keys.append(combo_key)
            results = latest.get("partial_results", [])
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

    def stop_requested(self) -> bool:
        # Cheap re-read: workers poll this between combos.
        try:
            on_disk = self._read_from_disk()
        except Exception:
            on_disk = self._data
        return bool(on_disk.get("stop_requested"))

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
