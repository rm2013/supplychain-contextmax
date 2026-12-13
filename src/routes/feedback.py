from __future__ import annotations

import time
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from src.storage import append_feedback_record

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
    record = {
        "feedback_id": f"FB-{int(time.time() * 1000)}",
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
