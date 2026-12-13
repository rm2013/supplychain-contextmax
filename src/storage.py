from __future__ import annotations

import hashlib
import inspect
import json
import os
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Iterator

from src.schemas import OperationsDataset

try:
    from scripts.generate_dataset import generate_synthetic_dataset
except ImportError:
    generate_synthetic_dataset = None  # type: ignore

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX platforms
    fcntl = None  # type: ignore

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"

RUNS_STORE_PATH = DATA_DIR / "runs_store.json"
JOBS_STORE_PATH = DATA_DIR / "jobs_store.json"
DATASET_PATH = DATA_DIR / "synthetic_dataset.json"
ACTIONS_STORE_PATH = DATA_DIR / "actions_store.json"
EVAL_HISTORY_PATH = DATA_DIR / "eval_history.json"
EVAL_REPORT_PATH = DATA_DIR / "eval_report.json"

# Bounded stores keep long-running sessions from growing without limit.
JOBS_STORE_MAX_RECORDS = 500
RUNS_STORE_MAX_RECORDS = 500
FEEDBACK_STORE_MAX_RECORDS = 500
ACTIONS_STORE_MAX_RECORDS = 200
EVAL_HISTORY_MAX_RECORDS = 100

JOBS_LOCK = threading.Lock()
RUNS_LOCK = threading.Lock()
ACTIONS_LOCK = threading.Lock()
EVAL_LOCK = threading.Lock()


def _write_text_atomic(path: Path, text: str) -> None:
    """Writes via a temp file + rename so readers never observe partial JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.tmp")
    tmp_path.write_text(text, encoding="utf-8")
    os.replace(tmp_path, path)


@contextmanager
def _store_lock(thread_lock: threading.Lock, store_path: Path) -> Iterator[None]:
    """Serializes writers within this process and across processes on POSIX."""
    with thread_lock:
        lock_path = store_path.with_name(f".{store_path.name}.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with open(lock_path, "a+", encoding="utf-8") as handle:
            if fcntl is not None:
                fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(handle, fcntl.LOCK_UN)


def _trim_records(records: list[Any], limit: int) -> list[Any]:
    """Keeps only the newest ``limit`` records."""
    if limit <= 0 or len(records) <= limit:
        return records
    return records[-limit:]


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

    # Persist the dataset once via write_dataset; avoid the generator's own side-effect write.
    if "output_path" in sig.parameters:
        kwargs["output_path"] = None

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
    normalized = normalize_runs_store(data)
    _write_text_atomic(RUNS_STORE_PATH, json.dumps(normalized, indent=2))


def append_run_record(record: dict[str, Any]) -> None:
    with _store_lock(RUNS_LOCK, RUNS_STORE_PATH):
        store = load_runs_store()
        store["runs"] = _trim_records([*store.get("runs", []), record], RUNS_STORE_MAX_RECORDS)
        save_runs_store(store)


def append_feedback_record(record: dict[str, Any]) -> None:
    with _store_lock(RUNS_LOCK, RUNS_STORE_PATH):
        store = load_runs_store()
        store["feedback_records"] = _trim_records(
            [*store.get("feedback_records", []), record], FEEDBACK_STORE_MAX_RECORDS
        )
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
    _write_text_atomic(JOBS_STORE_PATH, json.dumps(data, indent=2))


def upsert_job(job_obj: dict[str, Any]) -> None:
    with _store_lock(JOBS_LOCK, JOBS_STORE_PATH):
        store = load_jobs_store()
        jobs = store.setdefault("jobs", [])
        for idx, existing in enumerate(jobs):
            if existing.get("job_id") == job_obj.get("job_id"):
                jobs[idx] = job_obj
                save_jobs_store(store)
                return
        jobs.append(job_obj)
        store["jobs"] = _trim_records(jobs, JOBS_STORE_MAX_RECORDS)
        save_jobs_store(store)


def get_job(job_id: str) -> dict[str, Any] | None:
    store = load_jobs_store()
    for job in store.get("jobs", []):
        if job.get("job_id") == job_id:
            return job
    return None


def list_jobs() -> list[dict[str, Any]]:
    jobs = list(load_jobs_store().get("jobs", []))
    jobs.sort(key=lambda j: j.get("created_at", ""), reverse=True)
    return jobs


def reconcile_interrupted_jobs() -> int:
    """Marks jobs left 'running' by a previous process as failed after restart."""
    with _store_lock(JOBS_LOCK, JOBS_STORE_PATH):
        store = load_jobs_store()
        stale = [
            job
            for job in store.get("jobs", [])
            if job.get("status") == "running"
        ]
        if not stale:
            return 0
        for job in stale:
            job["status"] = "failed"
            job["phase"] = "interrupted"
            job["error"] = "Server restarted before the background job finished."
            job["progress_note"] = "Background job was interrupted by a server restart."
        save_jobs_store(store)
        return len(stale)


def write_dataset(ds: OperationsDataset) -> None:
    _write_text_atomic(DATASET_PATH, ds.model_dump_json(indent=2))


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


def dataset_sha256(dataset: Any) -> str:
    """Stable content hash used as run provenance for the dataset snapshot."""
    if hasattr(dataset, "model_dump_json"):
        try:
            text = dataset.model_dump_json()
        except TypeError:
            text = dataset.model_dump_json(indent=2)
    elif hasattr(dataset, "model_dump"):
        text = json.dumps(dataset.model_dump(), sort_keys=True, default=str)
    else:
        text = json.dumps(to_serializable(dataset), sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_run_record(run_id: str) -> dict[str, Any] | None:
    for run in load_runs_store().get("runs", []):
        if run.get("run_id") == run_id:
            return run
    return None


def update_run_record(run_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
    with _store_lock(RUNS_LOCK, RUNS_STORE_PATH):
        store = load_runs_store()
        for idx, run in enumerate(store.get("runs", [])):
            if run.get("run_id") == run_id:
                updated = {**run, **patch}
                store["runs"][idx] = updated
                save_runs_store(store)
                return updated
    return None


def _load_json_file(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if path.exists():
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                return parsed
        except Exception:  # noqa: BLE001 - corrupt store falls back to default
            pass
    return dict(default)


def load_actions_store() -> dict[str, Any]:
    raw = _load_json_file(ACTIONS_STORE_PATH, {"actions": []})
    if not isinstance(raw.get("actions"), list):
        raw["actions"] = []
    return raw


def save_actions_store(data: dict[str, Any]) -> None:
    _write_text_atomic(ACTIONS_STORE_PATH, json.dumps(data, indent=2))


def append_action_record(record: dict[str, Any]) -> None:
    with _store_lock(ACTIONS_LOCK, ACTIONS_STORE_PATH):
        store = load_actions_store()
        store["actions"] = _trim_records(
            [*store.get("actions", []), record], ACTIONS_STORE_MAX_RECORDS
        )
        save_actions_store(store)


def list_actions() -> list[dict[str, Any]]:
    actions = list(load_actions_store().get("actions", []))
    actions.reverse()
    return actions


def get_action(proposal_id: str) -> dict[str, Any] | None:
    for action in load_actions_store().get("actions", []):
        if action.get("proposal_id") == proposal_id:
            return action
    return None


def update_action_status(
    proposal_id: str,
    status: str,
    approved_by: str | None = None,
) -> dict[str, Any] | None:
    if status not in {"approved", "rejected"}:
        raise ValueError(f"Unsupported action status '{status}'.")
    with _store_lock(ACTIONS_LOCK, ACTIONS_STORE_PATH):
        store = load_actions_store()
        for idx, action in enumerate(store.get("actions", [])):
            if action.get("proposal_id") != proposal_id:
                continue
            updated = {
                **action,
                "status": status,
                "approved_by": approved_by,
                "approved_at": _now_string(),
            }
            store["actions"][idx] = updated
            save_actions_store(store)
            return updated
    return None


def _now_string() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def load_eval_history() -> dict[str, Any]:
    raw = _load_json_file(EVAL_HISTORY_PATH, {"reports": []})
    if not isinstance(raw.get("reports"), list):
        raw["reports"] = []
    return raw


def append_eval_history(report: dict[str, Any]) -> None:
    with _store_lock(EVAL_LOCK, EVAL_HISTORY_PATH):
        store = load_eval_history()
        store["reports"] = _trim_records(
            [*store.get("reports", []), report], EVAL_HISTORY_MAX_RECORDS
        )
        _write_text_atomic(EVAL_HISTORY_PATH, json.dumps(store, indent=2))


def load_latest_eval_report() -> dict[str, Any] | None:
    if not EVAL_REPORT_PATH.exists():
        return None
    try:
        parsed = json.loads(EVAL_REPORT_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    return parsed if isinstance(parsed, dict) else None
