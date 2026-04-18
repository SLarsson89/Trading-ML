from __future__ import annotations

import json

from src.utils.state import RunState, make_run_id


def test_make_run_id_is_deterministic():
    cfg = {"provider": "yfinance", "indicator_param_grid": {"sma_cross": {"fast": [10]}}}
    a = make_run_id(["AAPL", "TSLA"], "1d", {"start": "2025-01-01", "end": "2025-12-31"}, cfg)
    b = make_run_id(["TSLA", "AAPL"], "1d", {"start": "2025-01-01", "end": "2025-12-31"}, cfg)
    assert a == b  # symbol order independent


def test_runstate_persists_results(tmp_path):
    state = RunState("abc123", state_dir=tmp_path)
    state.add_result("k1", {"symbol": "A", "metrics": {}})
    state.add_result("k2", {"symbol": "B", "metrics": {}})
    reloaded = RunState("abc123", state_dir=tmp_path)
    assert reloaded.completed_keys() == {"k1", "k2"}
    assert len(reloaded.data["partial_results"]) == 2


def test_runstate_stop_request_survives_reload(tmp_path):
    state = RunState("xyz", state_dir=tmp_path)
    state.request_stop()
    assert RunState("xyz", state_dir=tmp_path).stop_requested() is True


def test_runstate_set_merges_with_disk(tmp_path):
    """Simulate a second process updating the same state file."""
    a = RunState("run", state_dir=tmp_path)
    b = RunState("run", state_dir=tmp_path)
    a.set(status="running", started_at="t0")
    b.request_stop()
    # A re-reads before writing, so stop flag persists after a.set(...)
    a.set(phase="backtesting")
    final = json.loads((tmp_path / "run.json").read_text())
    assert final["stop_requested"] is True
    assert final["phase"] == "backtesting"
    assert final["status"] == "running"
