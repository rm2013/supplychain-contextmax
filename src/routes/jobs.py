from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src.job_manager import start_single_pass_job
from src.storage import (
    call_generate_dataset,
    estimate_packet_tokens,
    get_job,
    list_jobs,
    write_dataset,
)

router = APIRouter(tags=["jobs"])


class SinglePassJobRequest(BaseModel):
    seed: int = 42
    extra_logs: int = 400
    scenario_count: int = 4
    target_input_tokens: int | None = None
    regenerate_dataset: bool = True


@router.post("/api/runs/generate")
def api_generate_run(req: SinglePassJobRequest | None = None):
    cfg = req or SinglePassJobRequest()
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
