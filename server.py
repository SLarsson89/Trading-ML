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

import json
import logging
import threading
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from src.indicators import list_indicators
from src.optimizer.search import run_optimization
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


app = FastAPI(title="Trading-ML")

static_dir = BASE_DIR / "webui" / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "webui" / "templates"))


_workers: dict[str, threading.Thread] = {}
_workers_lock = threading.Lock()


def load_default_config() -> dict:
    return json.loads(CONFIG_PATH.read_text())


def save_default_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, default=str))


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/api/config")
async def api_get_config() -> dict:
    return load_default_config()


@app.put("/api/config")
async def api_put_config(payload: dict) -> dict:
    save_default_config(payload)
    return {"ok": True}


@app.post("/api/secrets/alpaca")
async def api_save_alpaca(payload: dict) -> dict:
    existing: dict = {}
    if SECRETS_PATH.exists():
        try:
            existing = json.loads(SECRETS_PATH.read_text())
        except json.JSONDecodeError:
            existing = {}
    existing["alpaca_api_key"] = payload.get("api_key", "")
    existing["alpaca_api_secret"] = payload.get("api_secret", "")
    SECRETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SECRETS_PATH.write_text(json.dumps(existing, indent=2))
    return {"ok": True}


@app.get("/api/indicators")
async def api_indicators() -> dict:
    return {"indicators": list_indicators()}


@app.post("/api/runs")
async def api_start_run(payload: dict) -> dict:
    symbols = normalize_list(payload["symbols"])
    run_id = make_run_id(symbols, payload["interval"], payload["period"], payload)

    with _workers_lock:
        if run_id in _workers and _workers[run_id].is_alive():
            return {"run_id": run_id, "status": "already_running"}

        def _worker():
            try:
                run_optimization(payload, run_id=run_id,
                                 results_dir=RESULTS_DIR, state_dir=STATE_DIR)
            except Exception:  # noqa: BLE001
                log.exception("run %s crashed", run_id)
                BUS.publish(run_id, {"type": "status", "status": "error"})
                BUS.close(run_id)

        t = threading.Thread(target=_worker, name=f"run-{run_id}", daemon=True)
        _workers[run_id] = t
        t.start()

    return {"run_id": run_id, "status": "started"}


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
            "top_by_score": (r.get("top_by_score") or [])[:3],
            "results_path": r.get("results_path"),
        })
    return {"runs": out}


@app.get("/api/runs/{run_id}")
async def api_get_run(run_id: str) -> dict:
    state = RunState(run_id, state_dir=STATE_DIR)
    data = state.data
    if data.get("results_path") and Path(data["results_path"]).exists():
        return json.loads(Path(data["results_path"]).read_text())
    return data


@app.get("/api/runs/{run_id}/download")
async def api_download_run(run_id: str):
    state = RunState(run_id, state_dir=STATE_DIR)
    rp = state.data.get("results_path")
    if rp and Path(rp).exists():
        return FileResponse(rp, filename=Path(rp).name, media_type="application/json")
    # fall back: dump current state
    return JSONResponse(state.data)


@app.post("/api/runs/{run_id}/stop")
async def api_stop_run(run_id: str) -> dict:
    state = RunState(run_id, state_dir=STATE_DIR)
    state.request_stop()
    BUS.publish(run_id, {"type": "status", "status": "stop_requested"})
    return {"ok": True}


@app.post("/api/runs/{run_id}/resume")
async def api_resume_run(run_id: str) -> dict:
    state = RunState(run_id, state_dir=STATE_DIR)
    config = state.data.get("config")
    if not config:
        raise HTTPException(404, "run not found")
    # clear stop flag so the worker continues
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


@app.get("/api/runs/{run_id}/events")
async def api_events(run_id: str) -> StreamingResponse:
    sub = BUS.subscribe(run_id)

    def gen():
        try:
            for ev in sub.iter_events(timeout=15.0):
                yield f"data: {json.dumps(ev, default=str)}\n\n"
        finally:
            sub.close()

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    })
