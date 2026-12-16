from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


def _validate_iso_date(value: str | None) -> str | None:
    """Dates are compared lexicographically downstream, so they must be ISO."""
    if value is None or str(value).strip() == "":
        return value
    try:
        date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValueError(f"expected an ISO date (YYYY-MM-DD), got {value!r}") from exc
    return value


def _validate_iso_timestamp(value: str | None) -> str | None:
    if value is None or str(value).strip() == "":
        return value
    text = str(value)
    try:
        if "T" in text or " " in text:
            datetime.fromisoformat(text.replace("Z", "+00:00"))
        else:
            date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f"expected an ISO date or timestamp (YYYY-MM-DD[THH:MM:SSZ]), got {value!r}"
        ) from exc
    return value


class BomComponent(BaseModel):
    child_sku: str
    qty_per_parent: float
    uom: str
    alternate_skus: list[str] = Field(default_factory=list)


class ItemRecord(BaseModel):
    item_id: str
    sku: str
    item_type: Literal["raw_material", "subassembly", "finished_good", "consumable"]
    uom: str
    spec_summary: str
    compliance_notes: str
    bom_components: list[BomComponent] = Field(default_factory=list)


class InventoryBalance(BaseModel):
    balance_id: str
    sku: str
    location_id: str
    lot_id: str
    on_hand_qty: float
    reserved_qty: float
    inbound_qty: float
    expiry_or_review_date: str | None = None

    _check_expiry = field_validator("expiry_or_review_date")(_validate_iso_date)


class OrderRecord(BaseModel):
    order_id: str
    order_type: Literal[
        "purchase_order",
        "build_work_order",
        "transfer_order",
        "customer_fulfillment",
    ]
    sku: str
    counterparty_or_facility: str
    status: str
    quantity: float
    due_or_eta_date: str
    notes: str

    _check_due_date = field_validator("due_or_eta_date")(_validate_iso_date)


class SupplierQualityLog(BaseModel):
    log_id: str
    supplier_id: str
    sku: str | None = None
    log_type: Literal[
        "rfq_quote",
        "lead_time_update",
        "inspection_result",
        "compliance_check",
        "incident_note",
    ]
    recorded_at: str
    details: str
    supplier_email_thread: str | None = None
    ocr_extracted_cert: str | None = None

    _check_recorded_at = field_validator("recorded_at")(_validate_iso_timestamp)


class OperationsDataset(BaseModel):
    scenario_id: str
    as_of_date: str
    items: list[ItemRecord]
    balances: list[InventoryBalance]
    orders: list[OrderRecord]
    logs: list[SupplierQualityLog]
    injected_scenarios: list[dict[str, Any]] = Field(default_factory=list)

    _check_as_of_date = field_validator("as_of_date")(_validate_iso_date)


class Finding(BaseModel):
    finding_id: str
    category: Literal[
        "bom_cascade",
        "rfq_spec_conflict",
        "stock_imbalance",
        "compliance_risk",
        "insufficient_data",
    ]
    severity: Literal["low", "medium", "high", "critical"]
    summary: str
    cited_ids: list[str] = Field(default_factory=list)
    recommended_action: str
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


class SavantAssessment(BaseModel):
    executive_brief: str
    findings: list[Finding]
    missing_data_gaps: list[str] = Field(default_factory=list)


class AgentStep(BaseModel):
    step: int
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    observation_summary: str
    raw_observation: dict[str, Any] = Field(default_factory=dict)


class AgentInvestigationReport(BaseModel):
    status: Literal["verified", "insufficient_data", "conflict_confirmed"] = "insufficient_data"
    summary: str = ""
    findings_check: str = ""
    recommended_plan: list[str] = Field(default_factory=list)
    remaining_gaps: list[str] = Field(default_factory=list)
    verified_cited_ids: list[str] = Field(default_factory=list)
    # IDs actually returned by tools; recorded by the harness, never a
    # substitute for the model's own verified citations.
    observed_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


class ActionProposal(BaseModel):
    proposal_id: str
    action_type: Literal["create_purchase_order", "expedite_shipment", "transfer_stock"]
    sku: str
    quantity: float
    rationale: str = ""
    dry_run: dict[str, Any] = Field(default_factory=dict)
    status: Literal["pending_approval", "approved", "rejected"] = "pending_approval"
    created_at: str = ""
    run_id: str | None = None
    approved_by: str | None = None
    approved_at: str | None = None
