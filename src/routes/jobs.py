from __future__ import annotations

import asyncio
import json
import os
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from src.job_manager import cancel_job, start_single_pass_job
from src.storage import (
    call_generate_dataset,
    estimate_packet_tokens,
    get_job,
    list_jobs,
    write_dataset,
)

router = APIRouter(tags=["jobs"])


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


class SinglePassJobRequest(BaseModel):
    seed: int = 42
    extra_logs: int = 400
    scenario_count: int = 4
    target_input_tokens: int | None = None
    regenerate_dataset: bool = True


def _validate_generation_request(req: SinglePassJobRequest) -> None:
    """Rejects unbounded dataset-generation work before it is scheduled."""
    max_target = _env_int("CONSOLE_MAX_TARGET_INPUT_TOKENS", 4_000_000)
    max_extra_logs = _env_int("CONSOLE_MAX_EXTRA_LOGS", 100_000)
    max_scenarios = _env_int("CONSOLE_MAX_SCENARIO_COUNT", 50)

    if req.target_input_tokens is not None:
        if req.target_input_tokens <= 0:
            raise HTTPException(status_code=422, detail="target_input_tokens must be positive.")
        if max_target > 0 and req.target_input_tokens > max_target:
            raise HTTPException(
                status_code=422,
                detail=f"target_input_tokens exceeds the {max_target} configured maximum.",
            )
    if req.extra_logs < 0 or (max_extra_logs > 0 and req.extra_logs > max_extra_logs):
        raise HTTPException(
            status_code=422,
            detail=f"extra_logs must be between 0 and {max_extra_logs}.",
        )
    if req.scenario_count < 0 or (max_scenarios > 0 and req.scenario_count > max_scenarios):
        raise HTTPException(
            status_code=422,
            detail=f"scenario_count must be between 0 and {max_scenarios}.",
        )


@router.post("/api/runs/generate")
def api_generate_run(req: SinglePassJobRequest | None = None):
    cfg = req or SinglePassJobRequest()
    _validate_generation_request(cfg)
    ds = call_generate_dataset(
        seed=cfg.seed,
        extra_logs=cfg.extra_logs,
        scenario_count=cfg.scenario_count,
        target_input_tokens=cfg.target_input_tokens,
    )
    write_dataset(ds)
    return {
        "status": "success",
        "message": "Synthetic dataset refreshed.",
        "scenario_id": ds.scenario_id,
        "estimated_packet_tokens": estimate_packet_tokens(ds),
    }


@router.post("/api/jobs/single-pass")
def api_start_single_pass_job(req: SinglePassJobRequest):
    _validate_generation_request(req)
    return start_single_pass_job(req.model_dump())


@router.get("/api/jobs")
def api_list_jobs():
    return {"jobs": list_jobs()}


@router.get("/api/jobs/{job_id}")
def api_get_job(job_id: str):
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    return job


@router.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(job_id: str):
    job = cancel_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    return job


@router.get("/api/jobs/{job_id}/stream")
async def api_stream_job(job_id: str, request: Request):
    """Server-sent events for live job progress (UI falls back to polling)."""
    if not get_job(job_id):
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")

    poll_seconds = max(0.2, _env_float("CONSOLE_SSE_POLL_SECONDS", 1.0))
    heartbeat_seconds = max(2.0, _env_float("CONSOLE_SSE_HEARTBEAT_SECONDS", 15.0))

    async def event_stream():
        last_payload: str | None = None
        last_heartbeat = time.monotonic()
        yield "retry: 3000\n\n"
        while True:
            if await request.is_disconnected():
                return
            job = get_job(job_id)
            if job is None:
                yield 'event: error\ndata: {"detail": "Job disappeared"}\n\n'
                return
            payload = json.dumps(job, default=str)
            if payload != last_payload:
                event_id = job.get("updated_at") or job.get("job_id") or ""
                yield f"id: {event_id}\nevent: job\ndata: {payload}\n\n"
                last_payload = payload
            if job.get("status") in {"completed", "failed", "cancelled"}:
                yield "event: done\ndata: {}\n\n"
                return
            if time.monotonic() - last_heartbeat >= heartbeat_seconds:
                yield ": keep-alive\n\n"
                last_heartbeat = time.monotonic()
            await asyncio.sleep(poll_seconds)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
