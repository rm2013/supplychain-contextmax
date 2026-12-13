from __future__ import annotations

import json

import pytest

storage = pytest.importorskip("src.storage")


@pytest.fixture
def store_paths(monkeypatch, tmp_path):
    jobs_path = tmp_path / "jobs_store.json"
    runs_path = tmp_path / "runs_store.json"
    monkeypatch.setattr(storage, "JOBS_STORE_PATH", jobs_path)
    monkeypatch.setattr(storage, "RUNS_STORE_PATH", runs_path)
    return jobs_path, runs_path


def test_run_store_is_bounded_and_valid_json(store_paths, monkeypatch):
    _, runs_path = store_paths
    monkeypatch.setattr(storage, "RUNS_STORE_MAX_RECORDS", 3)

    for idx in range(5):
        storage.append_run_record({"run_id": f"RUN-{idx}"})

    stored = json.loads(runs_path.read_text(encoding="utf-8"))
    assert [r["run_id"] for r in stored["runs"]] == ["RUN-2", "RUN-3", "RUN-4"]
    assert not runs_path.with_name(f".{runs_path.name}.tmp").exists()


def test_feedback_records_share_bounded_store(store_paths, monkeypatch):
    _, runs_path = store_paths
    monkeypatch.setattr(storage, "FEEDBACK_STORE_MAX_RECORDS", 2)

    for idx in range(4):
        storage.append_feedback_record({"feedback_id": f"FB-{idx}"})

    stored = json.loads(runs_path.read_text(encoding="utf-8"))
    assert [r["feedback_id"] for r in stored["feedback_records"]] == ["FB-2", "FB-3"]
    assert stored["runs"] == []


def test_jobs_store_is_bounded(store_paths, monkeypatch):
    jobs_path, _ = store_paths
    monkeypatch.setattr(storage, "JOBS_STORE_MAX_RECORDS", 2)

    for idx in range(4):
        storage.upsert_job({"job_id": f"JOB-{idx}", "status": "completed"})

    stored = json.loads(jobs_path.read_text(encoding="utf-8"))
    assert [j["job_id"] for j in stored["jobs"]] == ["JOB-2", "JOB-3"]


def test_reconcile_interrupted_jobs_marks_running_as_failed(store_paths):
    storage.upsert_job({"job_id": "JOB-LIVE", "status": "running", "phase": "queued"})
    storage.upsert_job({"job_id": "JOB-DONE", "status": "completed"})

    assert storage.reconcile_interrupted_jobs() == 1

    live = storage.get_job("JOB-LIVE")
    assert live["status"] == "failed"
    assert live["phase"] == "interrupted"
    assert storage.get_job("JOB-DONE")["status"] == "completed"
    assert storage.reconcile_interrupted_jobs() == 0
