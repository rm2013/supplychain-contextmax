from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.schemas import (
    InventoryBalance,
    OperationsDataset,
    OrderRecord,
    SupplierQualityLog,
)


def test_non_iso_dates_are_rejected():
    with pytest.raises(ValidationError):
        OperationsDataset(
            scenario_id="S",
            as_of_date="12/12/2026",
            items=[],
            balances=[],
            orders=[],
            logs=[],
        )
    with pytest.raises(ValidationError):
        InventoryBalance(
            balance_id="B",
            sku="X",
            location_id="L",
            lot_id="LOT",
            on_hand_qty=1,
            reserved_qty=0,
            inbound_qty=0,
            expiry_or_review_date="June 2027",
        )
    with pytest.raises(ValidationError):
        OrderRecord(
            order_id="O",
            order_type="purchase_order",
            sku="X",
            counterparty_or_facility="V",
            status="open",
            quantity=1,
            due_or_eta_date="next Friday",
            notes="",
        )
    with pytest.raises(ValidationError):
        SupplierQualityLog(
            log_id="L",
            supplier_id="S",
            log_type="incident_note",
            recorded_at="yesterday",
            details="",
        )


def test_iso_dates_and_timestamps_are_accepted():
    dataset = OperationsDataset(
        scenario_id="S",
        as_of_date="2026-12-12",
        items=[],
        balances=[],
        orders=[],
        logs=[
            SupplierQualityLog(
                log_id="L1",
                supplier_id="S",
                log_type="incident_note",
                recorded_at="2026-12-11T08:45:00Z",
                details="timestamp form",
            ),
            SupplierQualityLog(
                log_id="L2",
                supplier_id="S",
                log_type="incident_note",
                recorded_at="2026-12-11",
                details="date form",
            ),
        ],
    )
    assert dataset.logs[0].recorded_at == "2026-12-11T08:45:00Z"
