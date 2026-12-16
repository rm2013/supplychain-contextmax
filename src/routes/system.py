from __future__ import annotations

import time

from fastapi import APIRouter

from src.env_loader import is_offline, resolve_confidence_threshold, resolve_model
from src.metrics import METRICS
from src.security import security_snapshot
from src.storage import (
    DATASET_PATH,
    job_store_summary,
    load_eval_history,
    load_latest_eval_report,
    run_store_summary,
)

router = APIRouter(tags=["system"])

_STARTED_AT = time.time()


@router.get("/api/health")
def api_health():
    jobs = job_store_summary()
    runs = run_store_summary()
    return {
        "status": "ok",
        "offline_mode": is_offline(),
        "model": resolve_model(),
        "confidence_threshold": resolve_confidence_threshold(),
        "dataset_present": DATASET_PATH.exists(),
        "jobs_count": jobs["total"],
        "active_jobs": jobs["running"],
        "runs_count": runs["total"],
        "feedback_count": runs["feedback"],
        "uptime_seconds": round(time.time() - _STARTED_AT, 1),
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


@router.get("/api/eval/history")
def api_eval_history():
    return load_eval_history()


@router.get("/api/eval/report")
def api_eval_report():
    return {"report": load_latest_eval_report()}


@router.get("/api/metrics")
def api_metrics():
    """In-process request metrics plus the effective security configuration."""
    return {"metrics": METRICS.snapshot(), "security": security_snapshot()}
