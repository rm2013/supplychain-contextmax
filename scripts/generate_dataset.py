from __future__ import annotations

import json
import os
from src.schemas import (
    BomComponent,
    InventoryBalance,
    ItemRecord,
    OperationsDataset,
    OrderRecord,
    SupplierQualityLog,
)


def generate_synthetic_dataset(output_path: str = "data/synthetic_dataset.json") -> OperationsDataset:
    as_of_date = "2026-12-12"

    items = [
        ItemRecord(
            item_id="ITEM-FG-001",
            sku="FG-PUMP-PRO",
            item_type="finished_good",
            uom="EA",
            spec_summary="High-pressure industrial liquid pump unit.",
            compliance_notes="Requires ISO-9001 assembly check and pressure leak certificate.",
            bom_components=[
                BomComponent(child_sku="SUB-MOTOR-20", qty_per_parent=1.0, uom="EA"),
                BomComponent(child_sku="RAW-WIRE-99", qty_per_parent=15.0, uom="FT"),
            ],
        ),
        ItemRecord(
            item_id="ITEM-SUB-020",
            sku="SUB-MOTOR-20",
            item_type="subassembly",
            uom="EA",
            spec_summary="24V Brushless Electric Motor Subassembly.",
            compliance_notes="Must comply with EPDM seal heat rating specs.",
            bom_components=[
                BomComponent(child_sku="RAW-WIRE-99", qty_per_parent=10.0, uom="FT"),
            ],
        ),
        ItemRecord(
            item_id="ITEM-RAW-099",
            sku="RAW-WIRE-99",
            item_type="raw_material",
            uom="FT",
            spec_summary="10-AWG Copper Wiring Spool - Marine Grade.",
            compliance_notes="Must include RoHS compliance certificate and lot hardness test.",
            bom_components=[],
        ),
        ItemRecord(
            item_id="ITEM-RAW-050",
            sku="RAW-SEAL-EPDM",
            item_type="raw_material",
            uom="EA",
            spec_summary="EPDM Gasket Seal - Shore A Hardness 70.",
            compliance_notes="Critical temperature rating >= 150C required in RFQ.",
            bom_components=[],
        ),
    ]

    balances = [
        InventoryBalance(balance_id="BAL-001", sku="FG-PUMP-PRO", location_id="WH-MAIN-A1", lot_id="LOT-PUMP-88", on_hand_qty=5.0, reserved_qty=5.0, inbound_qty=0.0),
        InventoryBalance(balance_id="BAL-002", sku="SUB-MOTOR-20", location_id="WH-MAIN-B2", lot_id="LOT-MOT-102", on_hand_qty=2.0, reserved_qty=4.0, inbound_qty=10.0),
        InventoryBalance(balance_id="BAL-003", sku="RAW-WIRE-99", location_id="WH-RAW-C3", lot_id="LOT-WIRE-99A", on_hand_qty=100.0, reserved_qty=250.0, inbound_qty=0.0),
        InventoryBalance(balance_id="BAL-004", sku="RAW-SEAL-EPDM", location_id="WH-RAW-C4", lot_id="LOT-SEAL-01", on_hand_qty=500.0, reserved_qty=100.0, inbound_qty=0.0),
    ]

    orders = [
        OrderRecord(order_id="ORD-CUST-9001", order_type="customer_fulfillment", sku="FG-PUMP-PRO", counterparty_or_facility="Acme Industrial Corp", status="open", quantity=10.0, due_or_eta_date="2026-12-18", notes="Expedited customer order with strict delivery penalty."),
        OrderRecord(order_id="ORD-WO-7001", order_type="build_work_order", sku="SUB-MOTOR-20", counterparty_or_facility="Shop Floor Line 2", status="in_progress", quantity=10.0, due_or_eta_date="2026-12-15", notes="Waiting on raw copper wire spool release."),
        OrderRecord(order_id="ORD-PO-3005", order_type="purchase_order", sku="RAW-WIRE-99", counterparty_or_facility="Apex Metal Works", status="open", quantity=500.0, due_or_eta_date="2026-12-22", notes="Original PO confirmation promised delivery on Dec 14."),
    ]

    logs = [
        SupplierQualityLog(
            log_id="LOG-WIRE-001",
            supplier_id="SUPP-APEX-01",
            sku="RAW-WIRE-99",
            log_type="lead_time_update",
            recorded_at="2026-12-11T16:30:00Z",
            details="Supplier notified shipment delayed due to raw copper customs hold.",
            supplier_email_thread="From: sales@apexmetal.com\nDate: Dec 11\nSubject: PO 3005 Delay\nShipment delayed by 8 days due to port customs inspection. Revised ETA is Dec 22.",
        ),
        SupplierQualityLog(
            log_id="LOG-SEAL-002",
            supplier_id="SUPP-RUBBER-02",
            sku="RAW-SEAL-EPDM",
            log_type="rfq_quote",
            recorded_at="2026-12-10T09:15:00Z",
            details="Quoted spec indicates max temperature rating of 120C, conflicting with RFQ spec requirement of 150C.",
            ocr_extracted_cert="CERTIFICATE OF ANALYSIS: EPDM GASKET BATCH 9942\nTest Temp Max: 120 C (FAIL SPEC RFQ-150C)",
        ),
        SupplierQualityLog(
            log_id="LOG-INC-003",
            supplier_id="SUPP-APEX-01",
            sku="RAW-WIRE-99",
            log_type="inspection_result",
            recorded_at="2026-12-08T11:00:00Z",
            details="Incoming receiving batch LOT-WIRE-99A passed visual check, but certificate of analysis hardness test report is missing from system.",
        ),
    ]

    injected_scenarios = [
        {
            "id": "SCEN-1-BOM-CASCADE",
            "title": "Raw Material Delay Cascades to Customer Order",
            "expected_category": "bom_cascade",
            "expected_ids": ["ORD-CUST-9001", "ORD-WO-7001", "LOG-WIRE-001", "RAW-WIRE-99"],
            "expected_tools": ["trace_bom_and_stock", "get_record_by_id", "search_logs"],
            "expected_status": "conflict_confirmed",
            "description": "Customs delay on RAW-WIRE-99 causes SUB-MOTOR-20 build delay, missing customer order ORD-CUST-9001 due date.",
        },
        {
            "id": "SCEN-2-SPEC-CONFLICT",
            "title": "Supplier Quote Spec Conflicts with Engineering RFQ",
            "expected_category": "rfq_spec_conflict",
            "expected_ids": ["LOG-SEAL-002", "RAW-SEAL-EPDM"],
            "expected_tools": ["get_record_by_id", "search_logs"],
            "expected_status": "conflict_confirmed",
            "description": "Supplier spec 120C fails required engineering specification of 150C.",
        },
        {
            "id": "SCEN-3-STOCK-IMBALANCE",
            "title": "Negative Available Stock on Reserved Inventory",
            "expected_category": "stock_imbalance",
            "expected_ids": ["BAL-003", "RAW-WIRE-99"],
            "expected_tools": ["trace_bom_and_stock", "run_deterministic_check"],
            "expected_status": "verified",
            "description": "Reserved quantity (250) exceeds on-hand stock (100) causing net negative available balance (-150).",
        },
        {
            "id": "SCEN-4-MISSING-INSPECTION",
            "title": "Missing Quality Certificate of Analysis",
            "expected_category": "insufficient_data",
            "expected_ids": ["LOG-INC-003", "RAW-WIRE-99"],
            "expected_tools": ["get_record_by_id", "search_logs"],
            "expected_status": "insufficient_data",
            "description": "Batch LOT-WIRE-99A lacks required hardness Certificate of Analysis.",
        },
    ]

    dataset = OperationsDataset(
        scenario_id="SUBQ-OPERATIONS-DATASET-V1",
        as_of_date=as_of_date,
        items=items,
        balances=balances,
        orders=orders,
        logs=logs,
        injected_scenarios=injected_scenarios,
    )

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(dataset.model_dump_json(indent=2))

    return dataset


if __name__ == "__main__":
    ds = generate_synthetic_dataset()
    print(f"Successfully generated synthetic dataset at data/synthetic_dataset.json with {len(ds.items)} items, {len(ds.balances)} balances, {len(ds.orders)} orders, and {len(ds.logs)} logs.")
