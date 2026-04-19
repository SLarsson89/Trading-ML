"""FastAPI web UI server.

Endpoints:
  GET  /                        → index.html
  GET  /api/config              → current default config
  PUT  /api/config              → save config overrides as new default
  POST /api/secrets/alpaca      → save Alpaca API key/secret
  GET  /api/indicators          → list registered indicators (for dynamic UI)
  POST /api/runs                → start new optimization (body = config)
  GET  /api/runs                → list all runs (from state/ dir)
  GET  /api/runs/{id}           → full JSON summary (from results/ or state/)
  GET  /api/runs/{id}/download  → download results JSON
  POST /api/runs/{id}/stop      → request graceful stop
  POST /api/runs/{id}/resume    → start a new worker that resumes the run
  GET  /api/runs/{id}/events    → Server-Sent Events stream (progress, top, status)
"""
from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.indicators import list_indicators
from src.optimizer.ranking import rank_results
from src.optimizer.search import estimate_workload, run_optimization
from src.utils.events import BUS
from src.utils.logger import setup as setup_logging
from src.utils.state import RunState, make_run_id
from src.data.symbol_map import normalize_list


setup_logging()
log = logging.getLogger("server")


BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config" / "default_config.json"
SECRETS_PATH = BASE_DIR / "config" / "secrets.json"
RESULTS_DIR = BASE_DIR / "results"
STATE_DIR = BASE_DIR / "state"

_VALID_INTERVALS = {"1m", "5m", "15m", "30m", "1h", "1d"}
_VALID_PROVIDERS = {"yfinance", "alpaca"}


app = FastAPI(title="Trading-ML")


# --- optional HTTP Basic Auth -------------------------------------------
# Enabled when BOTH UI_AUTH_USER and UI_AUTH_PASS are set in the
# environment. Intended for VPS deployments where the UI is exposed.
# Constant-time comparison via hmac.compare_digest.
_AUTH_USER = os.environ.get("UI_AUTH_USER", "")
_AUTH_PASS = os.environ.get("UI_AUTH_PASS", "")


def _basic_auth_ok(header: str | None) -> bool:
    if not header or not header.lower().startswith("basic "):
        return False
    try:
        raw = base64.b64decode(header[6:].strip()).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return False
    if ":" not in raw:
        return False
    user, _, pwd = raw.partition(":")
    return (
        hmac.compare_digest(user, _AUTH_USER)
        and hmac.compare_digest(pwd, _AUTH_PASS)
    )


@app.middleware("http")
async def _basic_auth_middleware(request: Request, call_next):
    if not (_AUTH_USER and _AUTH_PASS):
        return await call_next(request)
    if _basic_auth_ok(request.headers.get("authorization")):
        return await call_next(request)
    return Response(
        status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="Trading-ML"'},
        content="auth required",
    )


static_dir = BASE_DIR / "webui" / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "webui" / "templates"))


_workers: dict[str, threading.Thread] = {}
_workers_lock = threading.Lock()


def _summarize_candidate(candidate: dict) -> dict:
    return {
        "rank": candidate.get("rank"),
        "combo_key": candidate.get("combo_key"),
        "strategy": candidate.get("strategy"),
        "strategy_label": candidate.get("strategy_label"),
        "symbol_count": candidate.get("symbol_count"),
        "symbols_tested": candidate.get("symbols_tested"),
        "aggregate_metrics": candidate.get("aggregate_metrics", {}),
        "score": candidate.get("score"),
    }


def _summarize_top_list(items: list[dict] | None, limit: int | None = None) -> list[dict]:
    rows = items or []
    if limit is not None:
        rows = rows[:limit]
    return [_summarize_candidate(item) for item in rows]


def _load_run_payload(run_id: str) -> dict:
    state = RunState(run_id, state_dir=STATE_DIR)
    data = state.data
    if data.get("results_path") and Path(data["results_path"]).exists():
        return json.loads(Path(data["results_path"]).read_text())
    return data


def _summarize_run_payload(data: dict) -> dict:
    return {
        "run_id": data.get("run_id"),
        "status": data.get("status"),
        "started_at": data.get("started_at"),
        "finished_at": data.get("finished_at"),
        "symbols": data.get("symbols"),
        "interval": data.get("interval"),
        "period": data.get("period"),
        "total_combinations_tested": data.get("total_combinations_tested", 0),
        "total_combinations_planned": data.get("total_combinations_planned", 0),
        "qualified_strategies_count": data.get("qualified_strategies_count", 0),
        "data_summary": data.get("data_summary", {}),
        "data_integrity": data.get("data_integrity", {}),
        "top_by_score": _summarize_top_list(data.get("top_by_score")),
        "top_by_return": _summarize_top_list(data.get("top_by_return")),
        "top_by_win_rate": _summarize_top_list(data.get("top_by_win_rate")),
        "top_by_drawdown": _summarize_top_list(data.get("top_by_drawdown")),
        "results_path": data.get("results_path"),
    }


def _find_candidate_detail(run_id: str, combo_key: str) -> dict | None:
    data = _load_run_payload(run_id)
    for list_name in ("top_by_score", "top_by_return", "top_by_win_rate", "top_by_drawdown"):
        for candidate in data.get(list_name) or []:
            if candidate.get("combo_key") == combo_key:
                return candidate

    partial_results = data.get("partial_results") or []
    symbols = data.get("symbols") or []
    config = data.get("config") or data.get("config_used") or {}
    if partial_results and symbols:
        ranked = rank_results(
            partial_results,
            symbols=symbols,
            weights=config.get("ranking_weights", {}),
            top_n=int(config.get("top_n_results", 10) or 10),
        )
        for list_name in ("top_by_score", "top_by_return", "top_by_win_rate", "top_by_drawdown"):
            for candidate in ranked.get(list_name) or []:
                if candidate.get("combo_key") == combo_key:
                    return candidate
    return None


class Period(BaseModel):
    start: str = Field(..., min_length=8, max_length=32)
    end: str = Field(..., min_length=8, max_length=32)


class _ConfigBase(BaseModel):
    """Shared validation for run / saved-default payloads."""
    model_config = ConfigDict(extra="allow")

    symbols: list[str] = Field(..., min_length=1, max_length=50)
    provider: str
    interval: str
    period: Period

    @field_validator("symbols")
    @classmethod
    def _symbols_nonempty(cls, v: list[str]) -> list[str]:
        cleaned = [s.strip() for s in v if s and s.strip()]
        if not cleaned:
            raise ValueError("symbols must contain at least one non-empty value")
        return cleaned

    @field_validator("provider")
    @classmethod
    def _valid_provider(cls, v: str) -> str:
        if v not in _VALID_PROVIDERS:
            raise ValueError(f"provider must be one of {sorted(_VALID_PROVIDERS)}")
        return v

    @field_validator("interval")
    @classmethod
    def _valid_interval(cls, v: str) -> str:
        if v not in _VALID_INTERVALS:
            raise ValueError(f"interval must be one of {sorted(_VALID_INTERVALS)}")
        return v


class RunRequest(_ConfigBase):
    """Body of POST /api/runs — unknown keys pass through."""


class ConfigPayload(_ConfigBase):
    """Body of PUT /api/config — unknown keys pass through."""


class AlpacaSecrets(BaseModel):
    api_key: str = Field(..., min_length=1, max_length=200)
    api_secret: str = Field(..., min_length=1, max_length=400)


def _strategy_complexity_factor(config: dict, workload: dict) -> float:
    mode = config.get("strategy_combo_mode", "single")
    min_mix = max(2, int(config.get("min_mix_size", 2) or 2))
    max_mix = max(min_mix, int(config.get("max_mix_size", min_mix) or min_mix))
    avg_mix = (min_mix + max_mix) / 2

    rule_factor = 1.0 if mode != "mixed" else 1.0 + 0.6 * max(avg_mix - 1, 0)
    ml_cfg = config.get("ml", {}) or {}
    retrain_every = max(1, int(ml_cfg.get("walk_forward_retrain_every_bars", ml_cfg.get("label_horizon_bars", 5)) or 1))
    min_train_bars = max(20, int(ml_cfg.get("walk_forward_min_train_bars", 60) or 20))
    walk_forward_factor = 1.0 + (6.0 / retrain_every) + (60.0 / min_train_bars)
    ml_factor = walk_forward_factor if workload.get("ml_combos", 0) else 0.0
    weighted_combos = (
        workload.get("rule_combos", 0) * rule_factor
        + workload.get("ml_combos", 0) * ml_factor
    )
    raw_combos = max(workload.get("combos", 0), 1)
    return max(weighted_combos / raw_combos, 1.0)


def _estimate_rate_from_history(config: dict, workload: dict) -> dict:
    runs = RunState.list_all(state_dir=STATE_DIR)

    buckets = {
        "exact": [],
        "mode": [],
        "ml": [],
        "all": [],
    }

    current_mode = config.get("strategy_combo_mode", "single")
    current_ml = bool(config.get("ml", {}).get("enabled"))

    for run in runs:
        started = run.get("started_at")
        finished = run.get("finished_at")
        tested = run.get("total_combinations_tested", 0)
        if not (started and finished and tested):
            continue
        try:
            start_ts = datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp()
            finish_ts = datetime.fromisoformat(finished.replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        elapsed = finish_ts - start_ts
        if elapsed <= 0:
            continue

        hist_config = run.get("config") or {}
        hist_workload = estimate_workload(hist_config) if hist_config else {
            "rule_combos": tested,
            "ml_combos": 0,
            "combos": tested,
        }
        hist_complexity = _strategy_complexity_factor(hist_config or {}, hist_workload)
        hist_units = max(tested * hist_complexity, 1.0)
        rate = hist_units / elapsed

        hist_mode = hist_config.get("strategy_combo_mode", "single")
        hist_ml = bool(hist_config.get("ml", {}).get("enabled"))
        buckets["all"].append(rate)
        if hist_mode == current_mode:
            buckets["mode"].append(rate)
        if hist_ml == current_ml:
            buckets["ml"].append(rate)
        if hist_mode == current_mode and hist_ml == current_ml:
            buckets["exact"].append(rate)

    for label in ("exact", "mode", "ml", "all"):
        rates = buckets[label]
        if rates:
            rates.sort()
            median = rates[len(rates) // 2]
            return {"unit_rate_per_s": float(median), "source": label}

    return {"unit_rate_per_s": 6.0, "source": "fallback"}


def load_default_config() -> dict:
    return json.loads(CONFIG_PATH.read_text())


def save_default_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, default=str))


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"request": request},
    )


@app.get("/api/config")
async def api_get_config() -> dict:
    return load_default_config()


@app.put("/api/config")
async def api_put_config(payload: ConfigPayload) -> dict:
    save_default_config(payload.model_dump())
    return {"ok": True}


@app.post("/api/secrets/alpaca")
async def api_save_alpaca(payload: AlpacaSecrets) -> dict:
    existing: dict = {}
    if SECRETS_PATH.exists():
        try:
            existing = json.loads(SECRETS_PATH.read_text())
        except json.JSONDecodeError:
            existing = {}
    existing["alpaca_api_key"] = payload.api_key
    existing["alpaca_api_secret"] = payload.api_secret
    SECRETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SECRETS_PATH.write_text(json.dumps(existing, indent=2))
    return {"ok": True}


@app.get("/api/indicators")
async def api_indicators() -> dict:
    return {"indicators": list_indicators()}


@app.post("/api/runs")
async def api_start_run(payload: RunRequest) -> dict:
    config = payload.model_dump()
    symbols = normalize_list(config["symbols"])
    run_id = make_run_id(symbols, config["interval"], config["period"], config)

    with _workers_lock:
        if run_id in _workers and _workers[run_id].is_alive():
            return {"run_id": run_id, "status": "already_running"}

        def _worker():
            try:
                run_optimization(config, run_id=run_id,
                                 results_dir=RESULTS_DIR, state_dir=STATE_DIR)
            except Exception:  # noqa: BLE001
                log.exception("run %s crashed", run_id)
                BUS.publish(run_id, {"type": "status", "status": "error"})
                BUS.close(run_id)

        t = threading.Thread(target=_worker, name=f"run-{run_id}", daemon=True)
        _workers[run_id] = t
        t.start()

    return {"run_id": run_id, "status": "started"}


@app.post("/api/estimate")
async def api_estimate_run(payload: RunRequest) -> dict:
    config = payload.model_dump()
    workload = estimate_workload(config)
    rate_info = _estimate_rate_from_history(config, workload)
    complexity_factor = _strategy_complexity_factor(config, workload)
    weighted_tasks = workload["tasks"] * complexity_factor
    unit_rate_per_s = rate_info["unit_rate_per_s"]
    estimated_seconds = (weighted_tasks / unit_rate_per_s) if unit_rate_per_s > 0 else None
    estimated_rate_per_s = (workload["tasks"] / estimated_seconds) if estimated_seconds else None
    return {
        **workload,
        "estimated_rate_per_s": estimated_rate_per_s,
        "estimated_duration_s": estimated_seconds,
        "estimated_weighted_tasks": weighted_tasks,
        "complexity_factor": complexity_factor,
        "estimate_source": rate_info["source"],
    }


@app.get("/api/runs")
async def api_list_runs() -> dict:
    runs = RunState.list_all(state_dir=STATE_DIR)
    out = []
    for r in runs:
        out.append({
            "run_id": r.get("run_id"),
            "status": r.get("status"),
            "started_at": r.get("started_at"),
            "finished_at": r.get("finished_at"),
            "symbols": r.get("symbols"),
            "interval": r.get("interval"),
            "period": r.get("period"),
            "total_combinations_tested": r.get("total_combinations_tested", 0),
            "total_combinations_planned": r.get("total_combinations_planned", 0),
            "qualified_strategies_count": r.get("qualified_strategies_count", 0),
            "top_by_score": _summarize_top_list(r.get("top_by_score"), limit=3),
            "top_by_return": _summarize_top_list(r.get("top_by_return"), limit=3),
            "top_by_win_rate": _summarize_top_list(r.get("top_by_win_rate"), limit=3),
            "top_by_drawdown": _summarize_top_list(r.get("top_by_drawdown"), limit=3),
            "results_path": r.get("results_path"),
        })
    return {"runs": out}


@app.get("/api/runs/{run_id}")
async def api_get_run(run_id: str) -> dict:
    state_path = STATE_DIR / f"{run_id}.json"
    if not state_path.exists():
        raise HTTPException(404, "run not found")
    return _summarize_run_payload(_load_run_payload(run_id))


@app.get("/api/runs/{run_id}/candidates/{combo_key}")
async def api_get_run_candidate(run_id: str, combo_key: str) -> dict:
    state_path = STATE_DIR / f"{run_id}.json"
    if not state_path.exists():
        raise HTTPException(404, "run not found")
    candidate = _find_candidate_detail(run_id, combo_key)
    if not candidate:
        raise HTTPException(404, "candidate not found")
    return candidate


@app.get("/api/runs/{run_id}/download")
async def api_download_run(run_id: str):
    state_path = STATE_DIR / f"{run_id}.json"
    if not state_path.exists():
        raise HTTPException(404, "run not found")
    state = RunState(run_id, state_dir=STATE_DIR)
    rp = state.data.get("results_path")
    if rp and Path(rp).exists():
        return FileResponse(rp, filename=Path(rp).name, media_type="application/json")
    return JSONResponse(state.data)


@app.post("/api/runs/{run_id}/stop")
async def api_stop_run(run_id: str) -> dict:
    state_path = STATE_DIR / f"{run_id}.json"
    if not state_path.exists():
        raise HTTPException(404, "run not found")
    state = RunState(run_id, state_dir=STATE_DIR)
    state.request_stop()
    BUS.publish(run_id, {"type": "status", "status": "stop_requested"})
    return {"ok": True}


@app.post("/api/runs/{run_id}/resume")
async def api_resume_run(run_id: str) -> dict:
    state_path = STATE_DIR / f"{run_id}.json"
    if not state_path.exists():
        raise HTTPException(404, "run not found")
    state = RunState(run_id, state_dir=STATE_DIR)
    config = state.data.get("config")
    if not config:
        raise HTTPException(404, "run has no saved config")
    state.set(stop_requested=False)

    with _workers_lock:
        if run_id in _workers and _workers[run_id].is_alive():
            return {"run_id": run_id, "status": "already_running"}

        def _worker():
            try:
                run_optimization(config, run_id=run_id,
                                 results_dir=RESULTS_DIR, state_dir=STATE_DIR)
            except Exception:  # noqa: BLE001
                log.exception("resume %s crashed", run_id)
                BUS.publish(run_id, {"type": "status", "status": "error"})
                BUS.close(run_id)

        t = threading.Thread(target=_worker, name=f"resume-{run_id}", daemon=True)
        _workers[run_id] = t
        t.start()

    return {"run_id": run_id, "status": "resumed"}


def _run_is_active(run_id: str) -> bool:
    with _workers_lock:
        t = _workers.get(run_id)
        return bool(t and t.is_alive())


@app.get("/api/runs/{run_id}/events")
async def api_events(run_id: str) -> StreamingResponse:
    state_path = STATE_DIR / f"{run_id}.json"
    state_exists = state_path.exists()
    active = _run_is_active(run_id)

    # Unknown run AND no worker: 404.
    if not state_exists and not active:
        raise HTTPException(404, "run not found")

    sub = BUS.subscribe(run_id)

    def gen():
        try:
            # If the run is already terminal, emit a synthetic final status
            # (only if the bus history doesn't already carry a terminal event
            # — subscribe() already replayed history).
            if state_exists and not active:
                try:
                    data = json.loads(state_path.read_text())
                    status = data.get("status") or "completed"
                    history_types = {e.get("type") for e in BUS.history(run_id)}
                    if "status" not in history_types:
                        yield (
                            "data: "
                            + json.dumps({"type": "status", "status": status},
                                         default=str)
                            + "\n\n"
                        )
                    yield "data: " + json.dumps({"type": "_terminal"}) + "\n\n"
                    return
                except json.JSONDecodeError:
                    pass

            for ev in sub.iter_events(timeout=15.0):
                yield f"data: {json.dumps(ev, default=str)}\n\n"
        finally:
            sub.close()

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    })
