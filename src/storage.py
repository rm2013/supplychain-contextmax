from __future__ import annotations

import inspect
import json
import threading
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from src.schemas import OperationsDataset

try:
    from scripts.generate_dataset import generate_synthetic_dataset
except ImportError:
    generate_synthetic_dataset = None  # type: ignore

RUNS_STORE_PATH = Path("data/runs_store.json")
JOBS_STORE_PATH = Path("data/jobs_store.json")
DATASET_PATH = Path("data/synthetic_dataset.json")

JOBS_LOCK = threading.Lock()
RUNS_LOCK = threading.Lock()


def to_serializable(obj: Any) -> Any:
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, dict):
        return {str(k): to_serializable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_serializable(v) for v in obj]
    if hasattr(obj, "model_dump") and callable(obj.model_dump):
        return to_serializable(obj.model_dump())
    if is_dataclass(obj) and not isinstance(obj, type):
        return to_serializable(asdict(obj))
    if hasattr(obj, "__dict__"):
        return to_serializable(vars(obj))
    return str(obj)


def call_generate_dataset(
    seed: int = 42,
    extra_logs: int = 400,
    scenario_count: int = 4,
    target_input_tokens: int | None = None,
) -> OperationsDataset:
    if generate_synthetic_dataset is None:
        raise RuntimeError("scripts.generate_dataset.generate_synthetic_dataset is unavailable.")
    sig = inspect.signature(generate_synthetic_dataset)
    kwargs: dict[str, Any] = {}

    if "seed" in sig.parameters:
        kwargs["seed"] = seed

    if target_input_tokens is not None and "target_input_tokens" in sig.parameters:
        kwargs["target_input_tokens"] = target_input_tokens
    else:
        for param_name in ("extra_logs", "num_extra_logs", "extra_log_entries", "log_count"):
            if param_name in sig.parameters:
                kwargs[param_name] = extra_logs
                break

    for param_name in ("scenario_count", "num_scenarios", "scenarios_count"):
        if param_name in sig.parameters:
            kwargs[param_name] = scenario_count
            break

    return generate_synthetic_dataset(**kwargs)


def normalize_runs_store(raw: Any) -> dict[str, Any]:
    if isinstance(raw, list):
        return {"runs": raw, "feedback_records": []}
    if not isinstance(raw, dict):
        return {"runs": [], "feedback_records": []}

    runs = raw.get("runs")
    if not isinstance(runs, list):
        runs = []

    feedback_records = raw.get("feedback_records")
    if not isinstance(feedback_records, list):
        feedback_records = []

    normalized = dict(raw)
    normalized["runs"] = runs
    normalized["feedback_records"] = feedback_records
    return normalized


def load_runs_store() -> dict[str, Any]:
    if RUNS_STORE_PATH.exists():
        try:
            parsed = json.loads(RUNS_STORE_PATH.read_text(encoding="utf-8"))
            return normalize_runs_store(parsed)
        except Exception:
            pass
    return {"runs": [], "feedback_records": []}


def save_runs_store(data: dict[str, Any]) -> None:
    RUNS_STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    normalized = normalize_runs_store(data)
    RUNS_STORE_PATH.write_text(json.dumps(normalized, indent=2), encoding="utf-8")


def append_run_record(record: dict[str, Any]) -> None:
    with RUNS_LOCK:
        store = load_runs_store()
        store.setdefault("runs", []).append(record)
        save_runs_store(store)


def append_feedback_record(record: dict[str, Any]) -> None:
    with RUNS_LOCK:
        store = load_runs_store()
        store.setdefault("feedback_records", []).append(record)
        save_runs_store(store)


def load_jobs_store() -> dict[str, Any]:
    if JOBS_STORE_PATH.exists():
        try:
            parsed = json.loads(JOBS_STORE_PATH.read_text(encoding="utf-8"))
            if isinstance(parsed, dict) and isinstance(parsed.get("jobs"), list):
                return parsed
        except Exception:
            pass
    return {"jobs": []}


def save_jobs_store(data: dict[str, Any]) -> None:
    JOBS_STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    JOBS_STORE_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def upsert_job(job_obj: dict[str, Any]) -> None:
    with JOBS_LOCK:
        store = load_jobs_store()
        jobs = store.setdefault("jobs", [])
        for idx, existing in enumerate(jobs):
            if existing.get("job_id") == job_obj.get("job_id"):
                jobs[idx] = job_obj
                save_jobs_store(store)
                return
        jobs.append(job_obj)
        save_jobs_store(store)


def get_job(job_id: str) -> dict[str, Any] | None:
    with JOBS_LOCK:
        store = load_jobs_store()
        for job in store.get("jobs", []):
            if job.get("job_id") == job_id:
                return job
    return None


def list_jobs() -> list[dict[str, Any]]:
    with JOBS_LOCK:
        store = load_jobs_store()
        jobs = list(store.get("jobs", []))
    jobs.sort(key=lambda j: j.get("created_at", ""), reverse=True)
    return jobs


def write_dataset(ds: OperationsDataset) -> None:
    DATASET_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATASET_PATH.write_text(ds.model_dump_json(indent=2), encoding="utf-8")


def get_current_dataset() -> OperationsDataset:
    if DATASET_PATH.exists():
        return OperationsDataset.model_validate_json(DATASET_PATH.read_text(encoding="utf-8"))

    ds = call_generate_dataset(seed=42, extra_logs=400, scenario_count=4)
    write_dataset(ds)
    return ds


def estimate_packet_tokens(ds: OperationsDataset) -> int:
    total_chars = 0
    for section in (ds.items, ds.balances, ds.orders, ds.logs):
        if isinstance(section, list):
            for entry in section:
                total_chars += len(str(to_serializable(entry)))
    return max(1, total_chars // 4)
