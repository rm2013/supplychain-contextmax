from __future__ import annotations

import time
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src.storage import append_feedback_record, get_feedback_records, get_run_record

router = APIRouter(tags=["feedback"])


class FeedbackRequest(BaseModel):
    run_id: str
    scenario_id: str | None = None
    finding_id: str | None = None
    operator_id: str = "op_planner_1"
    verdict: Literal["true_positive", "false_positive", "insufficient_data", "executed"]
    override_reason: str | None = None
    notes: str | None = None


@router.post("/api/feedback")
def api_submit_feedback(fb: FeedbackRequest):
    if not get_run_record(fb.run_id):
        raise HTTPException(status_code=404, detail=f"Run '{fb.run_id}' not found.")
    record = {
        "feedback_id": f"FB-{int(time.time() * 1000)}-{uuid.uuid4().hex[:4]}",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "run_id": fb.run_id,
        "scenario_id": fb.scenario_id,
        "finding_id": fb.finding_id,
        "operator_id": fb.operator_id,
        "verdict": fb.verdict,
        "override_reason": fb.override_reason,
        "notes": fb.notes,
    }
    append_feedback_record(record)
    return {
        "status": "success",
        "message": "HITL operator feedback saved.",
        "feedback_id": record["feedback_id"],
    }


@router.get("/api/feedback")
def api_list_feedback(run_id: str | None = None, limit: int = 50):
    bounded = max(1, min(int(limit), 200))
    return {"feedback": get_feedback_records(run_id=run_id, limit=bounded)}
