from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import src.app as app_module
from src import agent_tools, storage
from src.schemas import InventoryBalance, OperationsDataset


@pytest.fixture
def isolated_stores(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "RUNS_STORE_PATH", tmp_path / "runs.json")
    monkeypatch.setattr(storage, "ACTIONS_STORE_PATH", tmp_path / "actions.json")
    return tmp_path


def _dataset() -> OperationsDataset:
    return OperationsDataset(
        scenario_id="SCN-ACT-01",
        as_of_date="2026-12-12",
        items=[],
        balances=[
            InventoryBalance(
                balance_id="BAL-1",
                sku="RAW-1",
                location_id="LOC-A",
                lot_id="LOT-1",
                on_hand_qty=5,
                reserved_qty=1,
                inbound_qty=0,
            )
        ],
        orders=[],
        logs=[],
    )


def test_propose_action_ids_are_unique():
    first = agent_tools.propose_action(_dataset(), "create_purchase_order", "RAW-1", 2)
    second = agent_tools.propose_action(_dataset(), "create_purchase_order", "RAW-1", 2)
    assert first["proposal"]["proposal_id"] != second["proposal"]["proposal_id"]


def test_action_transition_and_note_are_persisted(isolated_stores):
    storage.append_action_record({"proposal_id": "ACT-1", "status": "pending_approval"})
    updated = storage.update_action_status(
        "ACT-1", "approved", approved_by="op-1", note="checked the dry run"
    )
    assert updated["status"] == "approved"
    assert updated["decision_note"] == "checked the dry run"
    assert updated["decided_at"]

    with pytest.raises(ValueError):
        storage.update_action_status("ACT-1", "rejected", approved_by="op-2")


def test_action_decision_conflict_returns_409(isolated_stores):
    storage.append_action_record({"proposal_id": "ACT-2", "status": "pending_approval"})
    client = TestClient(app_module.app)

    first = client.post("/api/actions/ACT-2/approve", json={"approved_by": "op-1", "note": "ok"})
    assert first.status_code == 200
    assert first.json()["decision_note"] == "ok"

    second = client.post("/api/actions/ACT-2/reject", json={"approved_by": "op-2"})
    assert second.status_code == 409


def test_runs_list_and_detail_with_feedback(isolated_stores):
    storage.append_run_record(
        {
            "run_id": "RUN-1",
            "timestamp": "2026-12-12 10:00:00",
            "scenario_id": "SCN-1",
            "investigation": {"report": {"status": "verified", "summary": "first"}},
            "hitl_required": False,
            "hitl_reason": "clear",
            "confidence": 0.9,
        }
    )
    storage.append_run_record(
        {
            "run_id": "RUN-2",
            "timestamp": "2026-12-12 11:00:00",
            "scenario_id": "SCN-2",
            "investigation": {"report": {"status": "insufficient_data", "summary": "second"}},
            "hitl_required": True,
            "hitl_reason": "gaps",
            "confidence": 0.3,
        }
    )
    storage.append_feedback_record(
        {"feedback_id": "FB-1", "run_id": "RUN-2", "verdict": "insufficient_data"}
    )

    client = TestClient(app_module.app)
    listing = client.get("/api/runs?limit=1&offset=0").json()
    assert listing["total"] == 2
    assert [r["run_id"] for r in listing["runs"]] == ["RUN-2"]
    assert listing["runs"][0]["feedback_count"] == 1

    detail = client.get("/api/runs/RUN-2").json()
    assert detail["run_id"] == "RUN-2"
    assert detail["feedback"][0]["feedback_id"] == "FB-1"
    assert client.get("/api/runs/RUN-MISSING").status_code == 404

    feedback = client.get("/api/feedback?run_id=RUN-2").json()["feedback"]
    assert [f["feedback_id"] for f in feedback] == ["FB-1"]


def test_feedback_for_unknown_run_is_rejected(isolated_stores):
    client = TestClient(app_module.app)
    response = client.post(
        "/api/feedback", json={"run_id": "RUN-MISSING", "verdict": "true_positive"}
    )
    assert response.status_code == 404
