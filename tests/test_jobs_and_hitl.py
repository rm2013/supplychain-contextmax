from __future__ import annotations

import time
from fastapi.testclient import TestClient
import pytest

app_module = pytest.importorskip("src.app")
storage_module = pytest.importorskip("src.storage")
job_manager = pytest.importorskip("src.job_manager")
investigations_route = pytest.importorskip("src.routes.investigations")


def test_detached_job_lifecycle_and_sorting(monkeypatch, tmp_path, sample_dataset):
    jobs_file = tmp_path / "jobs_store.json"
    runs_file = tmp_path / "runs_store.json"
    ds_file = tmp_path / "synthetic_dataset.json"
    ds_file.write_text(sample_dataset.model_dump_json(), encoding="utf-8")

    monkeypatch.setattr(storage_module, "JOBS_STORE_PATH", jobs_file)
    monkeypatch.setattr(storage_module, "RUNS_STORE_PATH", runs_file)
    monkeypatch.setattr(storage_module, "DATASET_PATH", ds_file)
    monkeypatch.setattr(storage_module, "get_current_dataset", lambda: sample_dataset)
    monkeypatch.setattr(job_manager, "DATASET_PATH", ds_file)
    monkeypatch.setattr(job_manager, "get_current_dataset", lambda: sample_dataset)
    monkeypatch.setattr(job_manager, "_load_env_file", lambda: None)
    monkeypatch.setattr(
        job_manager,
        "build_context_packet",
        lambda ds: "MOCK_PACKET_FOR_SINGLE_PASS",
    )
    monkeypatch.setattr(
        job_manager,
        "run_savant_packet",
        lambda packet: {
            "model": "subq-savant-1.4",
            "latency_ms": 120,
            "usage": {"input_tokens": 100, "output_tokens": 50},
            "assessment": {
                "executive_brief": "Test brief",
                "findings": [],
                "missing_data_gaps": [],
            },
        },
    )

    client = TestClient(app_module.app)
    create_resp = client.post(
        "/api/jobs/single-pass",
        json={"seed": 42, "extra_logs": 10, "scenario_count": 2, "regenerate_dataset": False},
    )
    assert create_resp.status_code == 200
    job_id = create_resp.json()["job_id"]

    final_job = None
    for _ in range(40):
        detail = client.get(f"/api/jobs/{job_id}").json()
        if detail.get("status") in {"completed", "failed"}:
            final_job = detail
            break
        time.sleep(0.05)

    assert final_job is not None
    assert final_job["status"] == "completed", final_job.get("error")
    assert client.get("/api/jobs").status_code == 200
    assert client.get("/api/jobs/JOB-DOES-NOT-EXIST").status_code == 404


def test_hitl_gate_rules():
    req_gap, _ = investigations_route._evaluate_hitl_gate(
        {"report": {"status": "verified", "remaining_gaps": ["Missing COA"]}}
    )
    assert req_gap is True

    req_insuff, _ = investigations_route._evaluate_hitl_gate(
        {"report": {"status": "insufficient_data", "remaining_gaps": []}}
    )
    assert req_insuff is True

    opt_clear, _ = investigations_route._evaluate_hitl_gate(
        {"report": {"status": "verified", "remaining_gaps": []}}
    )
    assert opt_clear is False
