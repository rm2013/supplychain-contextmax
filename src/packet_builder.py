from __future__ import annotations

import json
from src.schemas import OperationsDataset, SupplierQualityLog


def compute_deterministic_flags(dataset: OperationsDataset) -> list[dict]:
    """Fast deterministic pre-check for exact math and overdue dates."""
    flags: list[dict] = []

    for bal in dataset.balances:
        available = bal.on_hand_qty - bal.reserved_qty
        if available < 0:
            flags.append(
                {
                    "type": "negative_available_stock",
                    "balance_id": bal.balance_id,
                    "sku": bal.sku,
                    "location_id": bal.location_id,
                    "available_qty": available,
                }
            )

    for order in dataset.orders:
        if (
            order.status in {"open", "in_progress", "pending"}
            and order.due_or_eta_date < dataset.as_of_date
        ):
            flags.append(
                {
                    "type": "past_due_or_eta",
                    "order_id": order.order_id,
                    "order_type": order.order_type,
                    "sku": order.sku,
                    "due_or_eta_date": order.due_or_eta_date,
                }
            )

    return flags


def _format_log_entry(log: SupplierQualityLog) -> str:
    """Render a log record, including any unstructured email thread or OCR cert attachment."""
    base = log.model_dump(exclude={"supplier_email_thread", "ocr_extracted_cert"})
    parts = [json.dumps(base)]
    if log.supplier_email_thread:
        parts.append(
            f"[ATTACHED SUPPLIER EMAIL THREAD | log_id={log.log_id}]\n{log.supplier_email_thread.strip()}"
        )
    if log.ocr_extracted_cert:
        parts.append(
            f"[ATTACHED OCR CERT EXTRACT | log_id={log.log_id}]\n{log.ocr_extracted_cert.strip()}"
        )
    return "\n".join(parts)


def build_context_packet(dataset: OperationsDataset) -> str:
    """Assemble all operational records into a single-pass long-context prompt packet."""
    det_flags = compute_deterministic_flags(dataset)

    sections = [
        f"# OPERATIONS LONGITUDINAL CONTEXT PACKET\nAs-Of Date: {dataset.as_of_date}\nScenario: {dataset.scenario_id}",
        "## 1. DETERMINISTIC PRE-CHECKS\n" + json.dumps(det_flags, indent=2),
        "## 2. ITEMS, SPECS, COMPLIANCE NOTES & MULTI-LEVEL BOMs\n"
        + "\n".join(item.model_dump_json() for item in dataset.items),
        "## 3. INVENTORY BALANCES & LOTS\n"
        + "\n".join(bal.model_dump_json() for bal in dataset.balances),
        "## 4. PURCHASE, BUILD, TRANSFER & CUSTOMER ORDERS\n"
        + "\n".join(order.model_dump_json() for order in dataset.orders),
        "## 5. SUPPLIER RFQs, LEAD TIMES, INSPECTIONS & INCIDENT LOGS\n"
        + "\n\n".join(_format_log_entry(log) for log in dataset.logs),
    ]
    return "\n\n".join(sections)
