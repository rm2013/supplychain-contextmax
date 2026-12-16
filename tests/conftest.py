from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture
def sample_dataset():
    """Minimal in-memory dataset fixture matching expected fields."""
    return SimpleNamespace(
        scenario_id="SCN-TEST-01",
        as_of_date="2026-12-12",
        items=[{"id": "RAW-WIRE-99", "sku": "RAW-WIRE-99"}],
        balances=[{"balance_id": "BAL-101", "sku": "RAW-WIRE-99", "qty": 12}],
        orders=[{"order_id": "ORD-WO-7001", "sku": "RAW-WIRE-99", "qty": 50}],
        logs=[
            {
                "log_id": "LOG-WIRE-001",
                "sku": "RAW-WIRE-99",
                "recorded_at": "2026-12-10T09:00:00Z",
                "note": "Initial wire ETA slip",
            },
            {
                "log_id": "LOG-TAIL-999",
                "sku": "LOT-S09-B",
                "recorded_at": "2026-12-11T14:30:00Z",
                "note": "Missing signed COA attachment",
            },
        ],
        injected_scenarios=[
            {
                "id": "SCN-BOM-1",
                "expected_category": "bom_cascade",
                "expected_status": "conflict_confirmed",
                "expected_ids": ["ORD-WO-7001", "RAW-WIRE-99", "LOG-WIRE-001"],
            },
            {
                "id": "SCN-GAP-2",
                "expected_category": "missing_cert",
                "expected_status": "insufficient_data",
                "expected_ids": ["LOT-S09-B", "LOG-TAIL-999"],
            },
        ],
        model_dump_json=lambda indent=2: (
            '{"scenario_id": "SCN-TEST-01", "as_of_date": "2026-12-12", '
            '"items": [{"id": "RAW-WIRE-99", "sku": "RAW-WIRE-99"}], '
            '"balances": [{"balance_id": "BAL-101", "sku": "RAW-WIRE-99", "qty": 12}], '
            '"orders": [{"order_id": "ORD-WO-7001", "sku": "RAW-WIRE-99", "qty": 50}], '
            '"logs": [{"log_id": "LOG-WIRE-001", "sku": "RAW-WIRE-99"}], '
            '"injected_scenarios": []}'
        ),
    )


@pytest.fixture
def fake_agent_tools():
    """Read-only fake tool module matching agent_tools interface."""
    return SimpleNamespace(
        get_record_by_id=lambda ds, record_id: {
            "found": True,
            "record_id": record_id,
            "record": {"id": record_id, "status": "checked"},
        },
        trace_bom_and_stock=lambda ds, sku: {
            "sku": sku,
            "bom_children": ["RAW-WIRE-99"],
            "balances": [{"balance_id": "BAL-101", "qty": 12}],
        },
        search_logs=lambda ds, query, sku=None, supplier_id=None, after_date=None: {
            "query": query,
            "matches": [{"log_id": "LOG-WIRE-001", "note": query}],
        },
        run_deterministic_check=lambda ds, sku=None: {
            "sku": sku,
            "flag_count": 1,
            "flags": ["SHORTAGE_DETECTED"],
        },
    )
