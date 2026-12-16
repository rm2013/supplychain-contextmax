from __future__ import annotations

import argparse
import os
import random
from pathlib import Path

from src.schemas import (
    BomComponent,
    InventoryBalance,
    ItemRecord,
    OperationsDataset,
    OrderRecord,
    SupplierQualityLog,
)


def _estimate_dataset_tokens(ds: OperationsDataset) -> int:
    total_chars = 0
    for section in (ds.items, ds.balances, ds.orders, ds.logs):
        for entry in section:
            total_chars += len(entry.model_dump_json())
    return max(1, total_chars // 4)


def _build_base_dataset(
    seed: int = 42,
    scenario_count: int = 4,
    as_of_date: str = "2026-12-12",
) -> OperationsDataset:
    rng = random.Random(seed)
    scenario_id = f"SCN-SEED-{seed}"

    items = [
        ItemRecord(
            item_id="ITM-FG-100",
            sku="FG-PUMP-PRO",
            item_type="finished_good",
            uom="ea",
            spec_summary="High-pressure industrial pump assembly rated for hydrocarbon service",
            compliance_notes="Requires verified lot traceability and compliant seal elastomer",
            bom_components=[
                BomComponent(
                    child_sku="RAW-WIRE-99",
                    qty_per_parent=2.0,
                    uom="spool",
                    alternate_skus=[],
                ),
                BomComponent(
                    child_sku="RAW-SEAL-09",
                    qty_per_parent=1.0,
                    uom="ea",
                    alternate_skus=["RAW-SEAL-11"],
                ),
            ],
        ),
        ItemRecord(
            item_id="ITM-RAW-99",
            sku="RAW-WIRE-99",
            item_type="raw_material",
            uom="spool",
            spec_summary="Specialty winding wire for FG-PUMP-PRO motor subassembly",
            compliance_notes="Lead-time and customs hold sensitive",
            bom_components=[],
        ),
        ItemRecord(
            item_id="ITM-RAW-09",
            sku="RAW-SEAL-09",
            item_type="raw_material",
            uom="ea",
            spec_summary="FKM fluoroelastomer seal approved for hydrocarbon service",
            compliance_notes="Requires signed COA prior to release",
            bom_components=[],
        ),
        ItemRecord(
            item_id="ITM-RAW-11",
            sku="RAW-SEAL-11",
            item_type="raw_material",
            uom="ea",
            spec_summary="EPDM seal — NOT rated for hydrocarbon / solvent exposure",
            compliance_notes="Restricted for hydrocarbon service due to swelling/degradation",
            bom_components=[],
        ),
    ]

    balances = [
        InventoryBalance(
            balance_id="BAL-001",
            sku="RAW-SEAL-09",
            location_id="WH-NORTH",
            lot_id="LOT-N01-A",
            on_hand_qty=25.0,
            reserved_qty=20.0,
            inbound_qty=0.0,
            expiry_or_review_date="2027-06-30",
        ),
        InventoryBalance(
            balance_id="BAL-002",
            sku="RAW-SEAL-09",
            location_id="WH-SOUTH",
            lot_id="LOT-S09-B",
            on_hand_qty=40.0,
            reserved_qty=5.0,
            inbound_qty=15.0,
            expiry_or_review_date="2027-03-15",
        ),
        InventoryBalance(
            balance_id="BAL-003",
            sku="RAW-WIRE-99",
            location_id="WH-NORTH",
            lot_id="LOT-W03-A",
            on_hand_qty=18.0,
            reserved_qty=18.0,
            inbound_qty=10.0,
            expiry_or_review_date="2027-09-01",
        ),
    ]

    orders = [
        OrderRecord(
            order_id="ORD-CUST-9001",
            order_type="customer_fulfillment",
            sku="FG-PUMP-PRO",
            counterparty_or_facility="FAC-PLANT-01",
            status="at_risk",
            quantity=30.0,
            due_or_eta_date="2026-12-20",
            notes="Customer shipment tied to build work order ORD-WO-7001",
        ),
        OrderRecord(
            order_id="ORD-WO-7001",
            order_type="build_work_order",
            sku="FG-PUMP-PRO",
            counterparty_or_facility="FAC-PLANT-01",
            status="scheduled",
            quantity=30.0,
            due_or_eta_date="2026-12-18",
            notes="Requires 60 spools of RAW-WIRE-99 and 30 units of RAW-SEAL-09",
        ),
        OrderRecord(
            order_id="ORD-CUST-9099",
            order_type="customer_fulfillment",
            sku="FG-PUMP-PRO",
            counterparty_or_facility="FAC-PLANT-02",
            status="delayed",
            quantity=12.0,
            due_or_eta_date="2026-12-27",
            notes="Impacted by late-stream supplier delay referenced in LOG-TAIL-999",
        ),
    ]

    logs = [
        SupplierQualityLog(
            log_id="LOG-EXP-000",
            supplier_id="SUP-WIRE-01",
            sku="RAW-WIRE-99",
            log_type="lead_time_update",
            recorded_at="2026-12-05T10:00:00Z",
            details="Initial expedite notice indicating RAW-WIRE-99 arrival by 2026-12-18.",
        ),
        SupplierQualityLog(
            log_id="LOG-WIRE-001",
            supplier_id="SUP-WIRE-01",
            sku="RAW-WIRE-99",
            log_type="incident_note",
            recorded_at="2026-12-09T16:15:00Z",
            details="Supersedes LOG-EXP-000: customs and mill hold pushed revised ETA to 2026-12-29.",
            supplier_email_thread=(
                "From: ops@sup-wire-01.example\n"
                "To: planner@plant.example\n"
                "Subject: Revised ETA 2026-12-29 for RAW-WIRE-99 (Customs/Mill Hold)\n"
                "Thread: Mill line maintenance + port customs clearance pushed delivery from 2026-12-18 to 2026-12-29."
            ),
        ),
        SupplierQualityLog(
            log_id="LOG-RFQ-002",
            supplier_id="SUP-SEAL-04",
            sku="RAW-SEAL-11",
            log_type="rfq_quote",
            recorded_at="2026-12-08T11:20:00Z",
            details="Quoted lower-cost substitution RAW-SEAL-11 (EPDM) for hydrocarbon pump build.",
        ),
        SupplierQualityLog(
            log_id="LOG-INC-003",
            supplier_id="SUP-SEAL-02",
            sku="RAW-SEAL-09",
            log_type="inspection_result",
            recorded_at="2026-12-11T08:45:00Z",
            details="OCR scan for LOT-S09-B received; signature field blank/unverified.",
            ocr_extracted_cert="COA SCAN | LOT: L0T-S09-B | HARDNESS: PASS | CHEM: PASS | SIG: [MISSING]",
        ),
    ]

    injected_scenarios = [
        {
            "id": "SCEN-1-BOM-CASCADE",
            "expected_category": "bom_cascade",
            "expected_status": "conflict_confirmed",
            "expected_ids": [
                "ORD-CUST-9001",
                "ORD-WO-7001",
                "RAW-WIRE-99",
                "BAL-003",
                "LOG-WIRE-001",
            ],
        },
        {
            "id": "SCEN-2-RFQ-SPEC-CONFLICT",
            "expected_category": "rfq_spec_conflict",
            "expected_status": "conflict_confirmed",
            "expected_ids": ["LOG-RFQ-002", "RAW-SEAL-11", "RAW-SEAL-09"],
        },
        {
            "id": "SCEN-3-STOCK-IMBALANCE",
            "expected_category": "stock_imbalance",
            "expected_status": "conflict_confirmed",
            "expected_ids": ["BAL-001", "BAL-002", "RAW-SEAL-09"],
        },
        {
            "id": "SCEN-4-MISSING-INSPECTION",
            "expected_category": "compliance_risk",
            "expected_status": "insufficient_data",
            "expected_ids": ["LOG-INC-003", "BAL-002", "RAW-SEAL-09"],
        },
    ]

    if scenario_count >= 5:
        injected_scenarios.append(
            {
                "id": "SCEN-5-TAIL-DELAY",
                "expected_category": "bom_cascade",
                "expected_status": "conflict_confirmed",
                "expected_ids": ["LOG-TAIL-999", "ORD-CUST-9099", "FG-PUMP-PRO"],
            }
        )

    # Generate deterministic operational history logs
    _ = rng
    return OperationsDataset(
        scenario_id=scenario_id,
        as_of_date=as_of_date,
        items=items,
        balances=balances,
        orders=orders,
        logs=logs,
        injected_scenarios=injected_scenarios[: max(0, scenario_count)],
    )


def _make_filler_log(
    idx: int, rng: random.Random, is_tail_needle: bool = False
) -> SupplierQualityLog:
    skus = [
        "FG-PUMP-PRO",
        "RAW-WIRE-99",
        "RAW-SEAL-09",
        "RAW-SEAL-11",
        "SUB-MOTOR-10",
        "RAW-GASKET-04",
    ]
    suppliers = ["SUP-WIRE-01", "SUP-SEAL-02", "SUP-SEAL-04", "SUP-LOG-09", "SUP-QA-03"]
    log_types = [
        "lead_time_update",
        "inspection_result",
        "compliance_check",
        "incident_note",
        "rfq_quote",
    ]

    sku = "FG-PUMP-PRO" if is_tail_needle else rng.choice(skus)
    supplier_id = "SUP-LOG-09" if is_tail_needle else rng.choice(suppliers)
    log_type = "incident_note" if is_tail_needle else rng.choice(log_types)
    log_id = "LOG-TAIL-999" if is_tail_needle else f"LOG-HIST-{idx:07d}"
    day = 1 + (idx % 28)
    recorded_at = f"2026-11-{day:02d}T{(idx % 24):02d}:{(idx % 60):02d}:00Z"

    # ~1,600 chars (~400 tokens) per filler entry so scaling to 3.5M tokens stays fast
    context_block = (
        "Shift audit note: cross-checked dock receiving manifest, lot quarantine tag, "
        "supplier dispatch telemetry, carrier transit milestone, and QA release checklist. "
    ) * 10

    if is_tail_needle:
        details = (
            "Deep-tail delay notice impacting ORD-CUST-9099 on FG-PUMP-PRO due to carrier "
            "rerouting and secondary inspection hold. " + context_block
        )
    else:
        details = (
            f"Routine ERP/QMS audit entry #{idx} for SKU {sku} at facility WH-{(idx % 4) + 1}: "
            f"batch variance={round(rng.uniform(0.0, 4.5), 2)}%, status=logged. " + context_block
        )

    return SupplierQualityLog(
        log_id=log_id,
        supplier_id=supplier_id,
        sku=sku,
        log_type=log_type,  # type: ignore[arg-type]
        recorded_at=recorded_at,
        details=details,
    )


def generate_synthetic_dataset(
    seed: int = 42,
    extra_logs: int = 400,
    scenario_count: int = 4,
    target_input_tokens: int | None = None,
    output_path: str | Path | None = "data/synthetic_dataset.json",
    as_of_date: str | None = None,
) -> OperationsDataset:
    ds = _build_base_dataset(
        seed=seed,
        scenario_count=scenario_count,
        as_of_date=as_of_date or "2026-12-12",
    )
    rng = random.Random(seed + 1000)

    if target_input_tokens is not None and target_input_tokens > 0:
        # Target ~88% of target_input_tokens across dataset JSON/packet so serialized
        # size and packet size stay close to the requested token budget without overshooting.
        desired_chars = int(target_input_tokens * 4 * 0.88)
        current_chars = sum(
            len(x.model_dump_json()) for x in (*ds.items, *ds.balances, *ds.orders, *ds.logs)
        )
        sample_log = _make_filler_log(1, rng, is_tail_needle=False)
        per_log_chars = max(200, len(sample_log.model_dump_json()))
        # Honor the requested size target; extra_logs is only a fallback for
        # callers that do not ask for a token budget.
        needed_logs = max(0, (desired_chars - current_chars) // per_log_chars)

        new_logs = list(ds.logs)
        for i in range(1, needed_logs + 1):
            is_tail = i == needed_logs
            new_logs.append(_make_filler_log(i, rng, is_tail_needle=is_tail))
        ds.logs = new_logs
    else:
        new_logs = list(ds.logs)
        for i in range(1, max(0, extra_logs) + 1):
            new_logs.append(_make_filler_log(i, rng, is_tail_needle=(i == max(0, extra_logs))))
        ds.logs = new_logs

    if output_path is not None:
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(ds.model_dump_json(indent=2), encoding="utf-8")

    return ds


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate synthetic supply chain operations dataset."
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--extra-logs", type=int, default=400)
    parser.add_argument("--scenario-count", type=int, default=4)
    parser.add_argument(
        "--target-input-tokens",
        "--target-tokens",
        dest="target_input_tokens",
        type=int,
        default=None,
    )
    parser.add_argument(
        "--out",
        "--output-path",
        dest="output_path",
        type=str,
        default="data/synthetic_dataset.json",
    )
    parser.add_argument("--as-of-date", dest="as_of_date", type=str, default=None)
    args = parser.parse_args()

    ds = generate_synthetic_dataset(
        seed=args.seed,
        extra_logs=args.extra_logs,
        scenario_count=args.scenario_count,
        target_input_tokens=args.target_input_tokens,
        output_path=args.output_path,
        as_of_date=args.as_of_date,
    )
    est_tokens = _estimate_dataset_tokens(ds)
    size_mb = Path(args.output_path).stat().st_size / (1024 * 1024) if args.output_path else 0.0
    print(
        f"Generated {args.output_path} ({size_mb:.2f} MB) | scenario_id={ds.scenario_id} | "
        f"logs={len(ds.logs)} | est_tokens={est_tokens:,}"
    )


if __name__ == "__main__":
    if os.environ.get("PYTEST_CURRENT_TEST") is None:
        main()
