from __future__ import annotations

import json
import os
import time

import pytest

import src.storage as storage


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
    storage.upsert_job({"job_id": "JOB-FRESH", "status": "running", "heartbeat_at": time.time()})
    storage.upsert_job({"job_id": "JOB-DONE", "status": "completed"})

    assert storage.reconcile_interrupted_jobs() == 1

    live = storage.get_job("JOB-LIVE")
    assert live["status"] == "failed"
    assert live["phase"] == "interrupted"
    assert storage.get_job("JOB-FRESH")["status"] == "running"
    assert storage.get_job("JOB-DONE")["status"] == "completed"
    assert storage.reconcile_interrupted_jobs() == 0


def test_corrupt_store_is_quarantined_not_overwritten(store_paths):
    _, runs_path = store_paths
    runs_path.write_text("{not valid json", encoding="utf-8")

    assert storage.load_runs_store() == {"runs": [], "feedback_records": []}
    assert runs_path.with_name(f"{runs_path.name}.corrupt").exists()
    assert not runs_path.exists()

    storage.append_run_record({"run_id": "RUN-AFTER-REPAIR"})
    stored = json.loads(runs_path.read_text(encoding="utf-8"))
    assert stored["runs"][0]["run_id"] == "RUN-AFTER-REPAIR"


def test_store_summaries_refresh_when_file_changes(store_paths):
    jobs_path, runs_path = store_paths
    storage.upsert_job({"job_id": "JOB-1", "status": "running"})
    storage.append_run_record({"run_id": "RUN-1"})
    storage.append_feedback_record({"feedback_id": "FB-1", "run_id": "RUN-1"})

    assert storage.job_store_summary() == {"total": 1, "running": 1}
    assert storage.run_store_summary() == {"total": 1, "feedback": 1}

    storage.upsert_job({"job_id": "JOB-1", "status": "completed"})
    assert storage.job_store_summary() == {"total": 1, "running": 0}
    assert jobs_path.exists() and runs_path.exists()


def test_dataset_write_and_read_are_serialized(monkeypatch, tmp_path):
    from src.schemas import OperationsDataset

    dataset_path = tmp_path / "dataset.json"
    monkeypatch.setattr(storage, "DATASET_PATH", dataset_path)

    ds = OperationsDataset(
        scenario_id="SCN-STORAGE",
        as_of_date="2026-12-12",
        items=[],
        balances=[],
        orders=[],
        logs=[],
    )
    storage.write_dataset(ds)
    assert storage.get_current_dataset().scenario_id == "SCN-STORAGE"
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]


def test_dataset_snapshots_are_content_addressed_and_bounded(monkeypatch, tmp_path):
    from src.schemas import OperationsDataset

    snapshot_dir = tmp_path / "snapshots"
    monkeypatch.setattr(storage, "DATASET_SNAPSHOT_DIR", snapshot_dir)
    monkeypatch.setattr(storage, "DATASET_SNAPSHOT_LIMIT", 2)

    def make(name: str) -> OperationsDataset:
        return OperationsDataset(
            scenario_id=name,
            as_of_date="2026-12-12",
            items=[],
            balances=[],
            orders=[],
            logs=[],
        )

    sha_a = storage.snapshot_dataset(make("A"))
    assert storage.snapshot_dataset(make("A")) == sha_a
    assert storage.load_dataset_snapshot(sha_a).scenario_id == "A"

    os.utime(snapshot_dir / f"{sha_a}.json", (1_000, 1_000))
    sha_b = storage.snapshot_dataset(make("B"))
    os.utime(snapshot_dir / f"{sha_b}.json", (2_000, 2_000))
    sha_c = storage.snapshot_dataset(make("C"))

    assert len(list(snapshot_dir.glob("*.json"))) == 2
    assert storage.load_dataset_snapshot(sha_a) is None
    assert storage.load_dataset_snapshot(sha_b) is not None
    assert storage.load_dataset_snapshot(sha_c) is not None
    assert storage.load_dataset_snapshot("not-a-sha") is None


def test_quarantine_never_moves_a_valid_store(tmp_path):
    path = tmp_path / "store.json"
    path.write_text('{"ok": true}', encoding="utf-8")

    storage._quarantine_corrupt(path)
    assert path.exists()
    assert not path.with_name("store.json.corrupt").exists()

    path.write_text("{not json", encoding="utf-8")
    storage._quarantine_corrupt(path)
    assert not path.exists()
    assert path.with_name("store.json.corrupt").exists()
