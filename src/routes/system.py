from __future__ import annotations

import time

from fastapi import APIRouter

from src.env_loader import is_offline, resolve_confidence_threshold, resolve_model
from src.storage import (
    DATASET_PATH,
    list_jobs,
    load_eval_history,
    load_latest_eval_report,
    load_runs_store,
)

router = APIRouter(tags=["system"])

_STARTED_AT = time.time()


@router.get("/api/health")
def api_health():
    jobs = list_jobs()
    runs = load_runs_store().get("runs", [])
    return {
        "status": "ok",
        "offline_mode": is_offline(),
        "model": resolve_model(),
        "confidence_threshold": resolve_confidence_threshold(),
        "dataset_present": DATASET_PATH.exists(),
        "jobs_count": len(jobs),
        "active_jobs": len([j for j in jobs if j.get("status") == "running"]),
        "runs_count": len(runs),
        "uptime_seconds": round(time.time() - _STARTED_AT, 1),
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


@router.get("/api/eval/history")
def api_eval_history():
    return load_eval_history()


@router.get("/api/eval/report")
def api_eval_report():
    return {"report": load_latest_eval_report()}
