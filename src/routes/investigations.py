from __future__ import annotations

import json
import time
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src import agent_tools
from src.agent_runner import PROMPT_VERSION as AGENT_PROMPT_VERSION, run_agent_investigation
from src.env_loader import is_offline, load_env_file, resolve_confidence_threshold, resolve_model
from src.storage import (
    append_action_record,
    append_run_record,
    dataset_sha256,
    estimate_packet_tokens,
    get_current_dataset,
    get_run_record,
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

    # A missing confidence is treated as fully confident so legacy reports keep
    # auto-clearing; only an explicitly low confidence triggers the gate.
    raw_confidence = report_obj.get("confidence", 1.0)
    try:
        confidence = max(0.0, min(1.0, float(raw_confidence)))
    except (TypeError, ValueError):
        confidence = 1.0
    threshold = resolve_confidence_threshold()
    if confidence < threshold:
        return (
            True,
            f"HITL Required: Model confidence {confidence:.2f} is below the {threshold:.2f} threshold — human review of evidence recommended.",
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
    load_env_file()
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
    run_id = f"RUN-{int(time.time() * 1000)}-{uuid.uuid4().hex[:4]}"
    proposed_actions = _extract_action_proposals(inv_serial, run_id)

    run_record = {
        "run_id": run_id,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "scenario_id": req.scenario_id or (target_scen or {}).get("id"),
        "finding": finding_data,
        "investigation": inv_serial,
        "hitl_required": hitl_required,
        "hitl_reason": hitl_reason,
        "confidence": (inv_serial.get("report") or {}).get("confidence"),
        "proposed_actions": proposed_actions,
        "provenance": _run_provenance(ds),
        "latency_ms": latency_ms,
    }

    append_run_record(run_record)
    return run_record


_EVIDENCE_COMPARE_FIELDS = (
    "status",
    "on_hand_qty",
    "reserved_qty",
    "inbound_qty",
    "quantity",
    "expiry_or_review_date",
    "due_or_eta_date",
    "cert_status",
)


def _record_identifier(record: dict[str, Any], record_type: str | None) -> str | None:
    for key in (f"{record_type}_id", "balance_id", "order_id", "item_id", "log_id", "id"):
        value = record.get(key)
        if value:
            return str(value)
    return None


def _collect_conflicts(matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_field: dict[str, list[dict[str, Any]]] = {}
    for match in matches:
        record = match.get("record") or {}
        record_type = match.get("record_type")
        for field in _EVIDENCE_COMPARE_FIELDS:
            if field not in record or record[field] is None:
                continue
            by_field.setdefault(field, []).append(
                {
                    "record_type": record_type,
                    "record_id": _record_identifier(record, record_type),
                    "value": record[field],
                }
            )
    conflicts = []
    for field, entries in by_field.items():
        if len({str(entry["value"]) for entry in entries}) > 1:
            conflicts.append({"field": field, "values": entries})
    return conflicts


@router.get("/api/records/{record_id}")
def api_get_record_evidence(record_id: str):
    """Evidence viewer: every record matching an ID plus related logs and conflicts."""
    ds = get_current_dataset()
    lookup = agent_tools.get_record_by_id(ds, record_id)
    matches: list[dict[str, Any]] = []
    if lookup.get("matches"):
        matches = list(lookup.get("matches") or [])
    elif lookup.get("record"):
        matches = [{"record_type": lookup.get("record_type"), "record": lookup.get("record")}]

    skus = sorted(
        {
            str((match.get("record") or {}).get("sku"))
            for match in matches
            if (match.get("record") or {}).get("sku")
        }
    )
    related_skus = {
        sku: agent_tools.trace_bom_and_stock(ds, sku) for sku in skus
    }
    logs = [
        log
        for log in ds.logs
        if record_id in json.dumps(to_serializable(log), default=str)
        or any(sku in json.dumps(to_serializable(log), default=str) for sku in skus)
    ]
    return {
        "record_id": record_id,
        "found": bool(matches),
        "matches": matches,
        "related_skus": related_skus,
        "logs": [to_serializable(log) for log in logs[:20]],
        "conflicts": _collect_conflicts(matches),
    }


def _extract_action_proposals(inv_serial: dict[str, Any], run_id: str) -> list[dict[str, Any]]:
    proposals: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in inv_serial.get("tool_results") or []:
        if item.get("tool") != "propose_action":
            continue
        proposal = (item.get("result") or {}).get("proposal")
        if not isinstance(proposal, dict):
            continue
        proposal_id = str(proposal.get("proposal_id") or "")
        if not proposal_id or proposal_id in seen:
            continue
        seen.add(proposal_id)
        record = {
            **proposal,
            "run_id": run_id,
            "step": item.get("step"),
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        append_action_record(record)
        proposals.append(record)
    return proposals


def _run_provenance(ds: Any) -> dict[str, Any]:
    return {
        "dataset_sha256": dataset_sha256(ds),
        "prompt_version": AGENT_PROMPT_VERSION,
        "model": resolve_model(),
        "offline_mode": is_offline(),
        "engine": "langgraph",
    }


class FollowupRequest(BaseModel):
    question: str
    max_steps: int = 4


@router.post("/api/runs/{run_id}/followup")
def api_followup_run(run_id: str, req: FollowupRequest):
    """Continue an investigation with the prior report as bounded context."""
    parent = get_run_record(run_id)
    if not parent:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    question = (req.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="question must not be empty.")

    load_env_file()
    ds = get_current_dataset()
    prior_investigation = parent.get("investigation") or {}
    prior_report = prior_investigation.get("report") or {}
    context_hint = json.dumps(
        {
            "parent_run_id": run_id,
            "prior_report": prior_report,
            "prior_finding": parent.get("finding"),
            "followup_question": question,
        },
        default=str,
    )
    bounded_steps = max(1, min(int(req.max_steps), 10))
    start_time = time.time()
    result = run_agent_investigation(
        dataset=ds,
        agent_tools_module=agent_tools,
        target_query=f"Follow-up on run {run_id}: {question}",
        context_hint=context_hint,
        max_steps=bounded_steps,
    )
    latency_ms = round((time.time() - start_time) * 1000, 2)
    inv_serial = to_serializable(result)
    hitl_required, hitl_reason = _evaluate_hitl_gate(inv_serial)
    new_run_id = f"RUN-{int(time.time() * 1000)}-{uuid.uuid4().hex[:4]}"
    proposed_actions = _extract_action_proposals(inv_serial, new_run_id)
    run_record = {
        "run_id": new_run_id,
        "parent_run_id": run_id,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "scenario_id": parent.get("scenario_id"),
        "finding": parent.get("finding"),
        "followup_question": question,
        "investigation": inv_serial,
        "hitl_required": hitl_required,
        "hitl_reason": hitl_reason,
        "confidence": (inv_serial.get("report") or {}).get("confidence"),
        "proposed_actions": proposed_actions,
        "provenance": _run_provenance(ds),
        "latency_ms": latency_ms,
    }
    append_run_record(run_record)
    return run_record
