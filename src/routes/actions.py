from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src.storage import get_action, list_actions, update_action_status

router = APIRouter(tags=["actions"])


class ActionDecision(BaseModel):
    approved_by: str = "operator"
    note: str | None = None


@router.get("/api/actions")
def api_list_actions():
    return {"actions": list_actions()}


@router.get("/api/actions/{proposal_id}")
def api_get_action(proposal_id: str):
    action = get_action(proposal_id)
    if not action:
        raise HTTPException(status_code=404, detail=f"Action '{proposal_id}' not found.")
    return action


def _decide(proposal_id: str, status: str, req: ActionDecision) -> dict[str, Any]:
    try:
        action = update_action_status(
            proposal_id, status, approved_by=req.approved_by, note=req.note
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not action:
        raise HTTPException(status_code=404, detail=f"Action '{proposal_id}' not found.")
    return {
        **action,
        "decision_note": req.note,
        # Proposals are drafts only; real ERP writes stay behind an external system.
        "executed": False,
        "execution_note": (
            "Decision recorded. No ERP write was performed by this demo; "
            "execution would be delegated to the downstream system of record."
        ),
    }


@router.post("/api/actions/{proposal_id}/approve")
def api_approve_action(proposal_id: str, req: ActionDecision | None = None):
    return _decide(proposal_id, "approved", req or ActionDecision())


@router.post("/api/actions/{proposal_id}/reject")
def api_reject_action(proposal_id: str, req: ActionDecision | None = None):
    return _decide(proposal_id, "rejected", req or ActionDecision())
