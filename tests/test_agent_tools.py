from __future__ import annotations

from src.agent_tools import get_record_by_id, run_deterministic_check, trace_bom_and_stock
from src.packet_builder import compute_deterministic_flags
from src.schemas import (
    BomComponent,
    InventoryBalance,
    ItemRecord,
    OperationsDataset,
    OrderRecord,
    SupplierQualityLog,
)


def _dataset() -> OperationsDataset:
    return OperationsDataset(
        scenario_id="SCN-TOOLS-01",
        as_of_date="2026-12-12",
        items=[
            ItemRecord(
                item_id="ITM-FG-100",
                sku="FG-PUMP-PRO",
                item_type="finished_good",
                uom="ea",
                spec_summary="Pump assembly",
                compliance_notes="Seal elastomer must be hydrocarbon rated",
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
                item_id="ITM-RAW-09",
                sku="RAW-SEAL-09",
                item_type="raw_material",
                uom="ea",
                spec_summary="FKM seal",
                compliance_notes="Requires signed COA",
            ),
        ],
        balances=[
            InventoryBalance(
                balance_id="BAL-001",
                sku="RAW-SEAL-09",
                location_id="WH-NORTH",
                lot_id="LOT-N01-A",
                on_hand_qty=25.0,
                reserved_qty=20.0,
                inbound_qty=0.0,
            )
        ],
        orders=[
            OrderRecord(
                order_id="ORD-CUST-9001",
                order_type="customer_fulfillment",
                sku="RAW-SEAL-09",
                counterparty_or_facility="FAC-PLANT-01",
                status="at_risk",
                quantity=30.0,
                due_or_eta_date="2026-12-20",
                notes="Requires seals",
            )
        ],
        logs=[
            SupplierQualityLog(
                log_id="LOG-INC-003",
                supplier_id="SUP-SEAL-02",
                sku="RAW-SEAL-09",
                log_type="inspection_result",
                recorded_at="2026-12-11T08:45:00Z",
                details="OCR scan received; signature unverified.",
            )
        ],
    )


def test_trace_bom_uses_schema_field_names():
    trace = trace_bom_and_stock(_dataset(), "FG-PUMP-PRO")

    assert trace["items"], "parent item should match by SKU"
    child_skus = {
        child.get("child_sku") for child in trace["bom_children"] if isinstance(child, dict)
    }
    assert {"RAW-WIRE-99", "RAW-SEAL-09"} <= child_skus
    assert trace["balances"] == [], "parent SKU has no lot balances in the fixture"

    child_trace = trace_bom_and_stock(_dataset(), "RAW-SEAL-09")
    assert child_trace["balances"], "balance lookup should join on Balance.sku"
    assert child_trace["balances"][0]["balance_id"] == "BAL-001"


def test_trace_bom_detects_parent_via_alternate_sku():
    trace = trace_bom_and_stock(_dataset(), "RAW-SEAL-11")
    assert "FG-PUMP-PRO" in trace["parent_assemblies"]


def test_deterministic_check_uses_on_hand_and_order_quantity():
    result = run_deterministic_check(_dataset(), sku="RAW-SEAL-09")

    deficits = [f for f in result["flags"] if f["code"] == "STOCK_DEFICIT"]
    assert deficits, "30 ordered vs 5 available should flag a deficit"
    assert deficits[0]["available_qty"] == 5.0
    assert deficits[0]["ordered_qty"] == 30.0
    assert any(f["code"] == "LOG_RISK_SIGNAL" for f in result["flags"])


def test_get_record_by_id_matches_item_id_and_balance_id():
    ds = _dataset()

    item_hit = get_record_by_id(ds, "ITM-RAW-09")
    assert item_hit["found"] is True
    assert item_hit["record"]["sku"] == "RAW-SEAL-09"

    balance_hit = get_record_by_id(ds, "BAL-001")
    assert balance_hit["found"] is True
    assert balance_hit["record_type"] == "balance"


def _base_dataset(**overrides) -> OperationsDataset:
    fields = dict(
        scenario_id="SCN-CHECKS",
        as_of_date="2026-12-12",
        items=[],
        balances=[],
        orders=[],
        logs=[],
    )
    fields.update(overrides)
    return OperationsDataset(**fields)


def test_deterministic_check_ignores_closed_orders():
    ds = _base_dataset(
        balances=[
            InventoryBalance(
                balance_id="BAL-1",
                sku="RAW-1",
                location_id="LOC-A",
                lot_id="LOT-1",
                on_hand_qty=10,
                reserved_qty=0,
                inbound_qty=0,
            )
        ],
        orders=[
            OrderRecord(
                order_id="ORD-CANCELLED",
                order_type="purchase_order",
                sku="RAW-1",
                counterparty_or_facility="SUP-1",
                status="cancelled",
                quantity=999,
                due_or_eta_date="2026-12-20",
                notes="",
            )
        ],
    )
    codes = {flag["code"] for flag in run_deterministic_check(ds, sku="RAW-1")["flags"]}
    assert "STOCK_DEFICIT" not in codes


def test_deterministic_check_flags_expired_lot():
    ds = _base_dataset(
        balances=[
            InventoryBalance(
                balance_id="BAL-EXP",
                sku="RAW-1",
                location_id="LOC-A",
                lot_id="LOT-OLD",
                on_hand_qty=4,
                reserved_qty=0,
                inbound_qty=0,
                expiry_or_review_date="2026-01-01",
            )
        ]
    )
    flags = run_deterministic_check(ds)["flags"]
    expiry = [flag for flag in flags if flag["code"] == "EXPIRY_RISK"]
    assert expiry and expiry[0]["balance_id"] == "BAL-EXP"
    assert any(
        flag["type"] == "expired_or_review_overdue" for flag in compute_deterministic_flags(ds)
    )


def test_trace_bom_traverses_multiple_levels():
    ds = _base_dataset(
        items=[
            ItemRecord(
                item_id="ITM-A",
                sku="A",
                item_type="finished_good",
                uom="ea",
                spec_summary="",
                compliance_notes="",
                bom_components=[BomComponent(child_sku="B", qty_per_parent=1, uom="ea")],
            ),
            ItemRecord(
                item_id="ITM-B",
                sku="B",
                item_type="subassembly",
                uom="ea",
                spec_summary="",
                compliance_notes="",
                bom_components=[BomComponent(child_sku="C", qty_per_parent=1, uom="ea")],
            ),
            ItemRecord(
                item_id="ITM-C",
                sku="C",
                item_type="raw_material",
                uom="ea",
                spec_summary="",
                compliance_notes="",
            ),
        ]
    )
    down = trace_bom_and_stock(ds, "A")
    assert down["bom_depth_by_sku"]["B"] == 1
    assert down["bom_depth_by_sku"]["C"] == 2
    assert {child.get("child_sku") for child in down["bom_children"]} == {"B", "C"}

    up = trace_bom_and_stock(ds, "C")
    assert set(up["parent_assemblies"]) == {"A", "B"}


def test_trace_bom_order_match_is_exact():
    ds = _base_dataset(
        orders=[
            OrderRecord(
                order_id="ORD-10",
                order_type="purchase_order",
                sku="RAW-10",
                counterparty_or_facility="SUP-1",
                status="open",
                quantity=1,
                due_or_eta_date="2026-12-20",
                notes="",
            )
        ]
    )
    assert trace_bom_and_stock(ds, "RAW-1")["orders"] == []
    assert trace_bom_and_stock(ds, "RAW-10")["orders"][0]["order_id"] == "ORD-10"
