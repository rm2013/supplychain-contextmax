from __future__ import annotations

import json

from fastapi.testclient import TestClient

import src.app as app_module
import src.routes.investigations as investigations_route
import src.storage as storage_module


def test_dataset_investigate_and_feedback_flow(monkeypatch, tmp_path, sample_dataset):
    """Tests GET /api/dataset, POST /api/runs/investigate, and POST /api/feedback."""
    runs_store_file = tmp_path / "runs_store.json"
    dataset_file = tmp_path / "synthetic_dataset.json"
    dataset_file.write_text(sample_dataset.model_dump_json(), encoding="utf-8")

    monkeypatch.setattr(storage_module, "RUNS_STORE_PATH", runs_store_file)
    monkeypatch.setattr(storage_module, "DATASET_PATH", dataset_file)
    monkeypatch.setattr(storage_module, "get_current_dataset", lambda: sample_dataset)
    monkeypatch.setattr(investigations_route, "get_current_dataset", lambda: sample_dataset)
    monkeypatch.setattr(investigations_route, "snapshot_dataset", lambda dataset: "test-sha")
    monkeypatch.setattr(
        investigations_route,
        "run_agent_investigation",
        lambda dataset, agent_tools_module, target_query, context_hint="", max_steps=5, deadline_seconds=None: {
            "engine": "langgraph",
            "steps_used": 1,
            "max_steps": max_steps,
            "tool_trace": [
                {
                    "step": 1,
                    "tool": "get_record_by_id",
                    "arguments": {"record_id": "ORD-WO-7001"},
                    "result_preview": '{"found": true}',
                }
            ],
            "report": {
                "status": "conflict_confirmed",
                "summary": f"Verified: {target_query}",
                "findings_check": "OK",
                "recommended_plan": ["Review order"],
                "remaining_gaps": [],
                "verified_cited_ids": ["ORD-WO-7001"],
            },
        },
    )

    client = TestClient(app_module.app)

    ds_resp = client.get("/api/dataset")
    assert ds_resp.status_code == 200
    assert ds_resp.json()["scenario_id"] == "SCN-TEST-01"

    inv_resp = client.post(
        "/api/runs/investigate",
        json={"scenario_id": "SCN-BOM-1", "max_steps": 5},
    )
    assert inv_resp.status_code == 200
    run_payload = inv_resp.json()
    assert run_payload["run_id"].startswith("RUN-")
    assert run_payload["investigation"]["report"]["status"] == "conflict_confirmed"

    saved_store = json.loads(runs_store_file.read_text(encoding="utf-8"))
    assert len(saved_store["runs"]) == 1

    fb_resp = client.post(
        "/api/feedback",
        json={
            "run_id": run_payload["run_id"],
            "scenario_id": "SCN-BOM-1",
            "verdict": "true_positive",
            "notes": "Verified in unit test",
        },
    )
    assert fb_resp.status_code == 200
    assert fb_resp.json()["feedback_id"].startswith("FB-")


def test_token_auth_middleware(monkeypatch):
    monkeypatch.setenv("CONSOLE_API_TOKEN", "secret-token")
    client = TestClient(app_module.app)

    assert client.get("/api/health").status_code == 200
    assert client.get("/api/jobs").status_code == 401
    authorized = client.get("/api/jobs", headers={"X-API-Token": "secret-token"})
    assert authorized.status_code == 200
    assert authorized.headers["X-Request-ID"]
    assert authorized.headers["X-Content-Type-Options"] == "nosniff"


def test_body_size_limit_middleware(monkeypatch):
    monkeypatch.setenv("CONSOLE_MAX_BODY_BYTES", "10")
    client = TestClient(app_module.app)
    response = client.post(
        "/api/feedback",
        content=b'{"run_id": "RUN-X"}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413


def test_metrics_endpoint_reports_requests():
    client = TestClient(app_module.app)
    client.get("/api/health")
    payload = client.get("/api/metrics").json()
    assert payload["metrics"]["requests_total"] >= 1
    assert "token_configured" in payload["security"]
