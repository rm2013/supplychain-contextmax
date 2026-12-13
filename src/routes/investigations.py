from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src import agent_tools
from src.agent_runner import run_agent_investigation
from src.savant_runner import _load_env_file
from src.storage import (
    append_run_record,
    estimate_packet_tokens,
    get_current_dataset,
    to_serializable,
)

router = APIRouter(tags=["investigations"])


class InvestigateRequest(BaseModel):
    scenario_id: str | None = None
    finding: dict[str, Any] | None = None
    target_query: str | None = None
    context_hint: str | None = None
    max_steps: int = 5


def _evaluate_hitl_gate(inv_serial: Any) -> tuple[bool, str]:
    report_obj = (inv_serial.get("report") or {}) if isinstance(inv_serial, dict) else {}
    report_status = str(report_obj.get("status") or "insufficient_data")
    gaps = report_obj.get("remaining_gaps") or report_obj.get("remaining_data_gaps") or []
    has_gaps = isinstance(gaps, list) and len(gaps) > 0

    if report_status == "insufficient_data" or has_gaps:
        return (
            True,
            "HITL Required: Missing or unverified records/certificates detected — human verification needed before action.",
        )
    if report_status == "conflict_confirmed":
        return (
            True,
            "HITL Required: Confirmed cross-record or chronological conflict — human sign-off recommended on remediation plan.",
        )
    return (
        False,
        "HITL Optional (Auto-Clear Eligible): Evidence verified with no remaining gaps — fast-track possible or log optional note.",
    )


@router.get("/api/dataset")
def api_get_dataset():
    ds = get_current_dataset()
    scenarios = getattr(ds, "injected_scenarios", None) or []
    return {
        "scenario_id": ds.scenario_id,
        "as_of_date": ds.as_of_date,
        "items_count": len(ds.items),
        "balances_count": len(ds.balances),
        "orders_count": len(ds.orders),
        "logs_count": len(ds.logs),
        "estimated_packet_tokens": estimate_packet_tokens(ds),
        "injected_scenarios": scenarios,
    }


@router.post("/api/runs/investigate")
def api_investigate_finding(req: InvestigateRequest):
    _load_env_file()
    ds = get_current_dataset()
    scenarios = getattr(ds, "injected_scenarios", None) or []

    target_scen = None
    if req.scenario_id:
        target_scen = next((s for s in scenarios if s.get("id") == req.scenario_id), None)
        if target_scen is None and not req.finding and not req.target_query:
            raise HTTPException(status_code=404, detail=f"Unknown scenario_id '{req.scenario_id}'.")

    finding_data = req.finding
    if not finding_data and target_scen:
        finding_data = {
            "finding_id": f"FIND-{target_scen['id']}",
            "category": target_scen.get("expected_category", "bom_cascade"),
            "summary": f"Investigate scenario {target_scen['id']} across orders, BOM/stock balances, and logs.",
            "cited_ids": target_scen.get("expected_ids", []),
        }

    target_query = (
        (req.target_query or "").strip()
        or (finding_data or {}).get("summary")
        or (f"Investigate scenario {req.scenario_id}" if req.scenario_id else "Investigate operations dataset")
    )
    context_hint = (
        (req.context_hint or "").strip()
        or json.dumps(finding_data or target_scen or {}, default=str)
    )

    bounded_steps = max(1, min(int(req.max_steps), 10))
    start_time = time.time()
    result = run_agent_investigation(
        dataset=ds,
        agent_tools_module=agent_tools,
        target_query=target_query,
        context_hint=context_hint,
        max_steps=bounded_steps,
    )
    latency_ms = round((time.time() - start_time) * 1000, 2)
    inv_serial = to_serializable(result)
    hitl_required, hitl_reason = _evaluate_hitl_gate(inv_serial)

    run_record = {
        "run_id": f"RUN-{int(time.time() * 1000)}",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "scenario_id": req.scenario_id or (target_scen or {}).get("id"),
        "finding": finding_data,
        "investigation": inv_serial,
        "hitl_required": hitl_required,
        "hitl_reason": hitl_reason,
        "latency_ms": latency_ms,
    }

    append_run_record(run_record)
    return run_record
