from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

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
DATASET_SNAPSHOT_DIR = DATA_DIR / "dataset_snapshots"
DATASET_SNAPSHOT_LIMIT = 3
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
DATASET_LOCK = threading.Lock()
QUARANTINE_LOCK = threading.Lock()


def _write_text_atomic(path: Path, text: str) -> None:
    """Writes via a temp file + rename so readers never observe partial JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # A per-writer temp name prevents concurrent writers from clobbering each
    # other's temp file before the atomic rename.
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp_path.write_text(text, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _quarantine_corrupt(path: Path) -> None:
    """Preserves a corrupt store instead of silently overwriting it later.

    The file is re-read under a dedicated lock: another process may have
    rewritten it with valid JSON between the failed read and this call, in
    which case quarantining would destroy good data.
    """
    if not path.exists():
        return
    with _store_lock(QUARANTINE_LOCK, path.with_name(f".{path.name}.quarantine")):
        try:
            if not path.exists():
                return
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - still corrupt, so quarantine it
                os.replace(path, path.with_name(f"{path.name}.corrupt"))
        except OSError:
            pass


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
            _quarantine_corrupt(RUNS_STORE_PATH)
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


def get_feedback_records(run_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    """Returns newest-first operator feedback, optionally for one run."""
    records = list(load_runs_store().get("feedback_records", []))
    if run_id is not None:
        records = [r for r in records if str(r.get("run_id")) == str(run_id)]
    records.reverse()
    return records[:limit] if limit is not None else records


def list_run_summaries(limit: int = 20, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    """Returns compact run summaries (newest first) plus the total run count."""
    store = load_runs_store()
    runs = list(store.get("runs", []))
    feedback_counts: dict[str, int] = {}
    for feedback in store.get("feedback_records", []):
        key = str(feedback.get("run_id"))
        feedback_counts[key] = feedback_counts.get(key, 0) + 1

    ordered = sorted(runs, key=lambda r: str(r.get("timestamp") or ""), reverse=True)
    page = ordered[offset : offset + limit] if limit else ordered[offset:]
    summaries = []
    for run in page:
        investigation = run.get("investigation") or {}
        report = investigation.get("report") or {}
        summaries.append(
            {
                "run_id": run.get("run_id"),
                "timestamp": run.get("timestamp"),
                "scenario_id": run.get("scenario_id"),
                "parent_run_id": run.get("parent_run_id"),
                "hitl_required": bool(run.get("hitl_required")),
                "hitl_reason": run.get("hitl_reason"),
                "confidence": run.get("confidence"),
                "status": report.get("status"),
                "summary": str(report.get("summary") or "")[:300],
                "feedback_count": feedback_counts.get(str(run.get("run_id")), 0),
            }
        )
    return summaries, len(runs)


def load_jobs_store() -> dict[str, Any]:
    if JOBS_STORE_PATH.exists():
        try:
            parsed = json.loads(JOBS_STORE_PATH.read_text(encoding="utf-8"))
            if isinstance(parsed, dict) and isinstance(parsed.get("jobs"), list):
                return parsed
        except Exception:
            _quarantine_corrupt(JOBS_STORE_PATH)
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


def patch_job(job_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
    """Atomically merges fields into a job record under the store lock."""
    with _store_lock(JOBS_LOCK, JOBS_STORE_PATH):
        store = load_jobs_store()
        for idx, job in enumerate(store.get("jobs", [])):
            if job.get("job_id") != job_id:
                continue
            updated = {
                **job,
                **patch,
                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            store["jobs"][idx] = updated
            save_jobs_store(store)
            return updated
    return None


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


def reconcile_interrupted_jobs(lease_seconds: float | None = None) -> int:
    """Marks only running jobs whose lease expired as failed after restart.

    Jobs owned by another worker keep a fresh heartbeat, so starting a second
    worker no longer kills its siblings' in-flight jobs. Legacy records without
    a heartbeat are treated as stale.
    """
    if lease_seconds is None:
        try:
            lease_seconds = float(os.environ.get("CONSOLE_JOB_LEASE_SECONDS", "900"))
        except (TypeError, ValueError):
            lease_seconds = 900.0
    now = time.time()

    with _store_lock(JOBS_LOCK, JOBS_STORE_PATH):
        store = load_jobs_store()
        stale = []
        for job in store.get("jobs", []):
            if job.get("status") != "running":
                continue
            heartbeat = job.get("heartbeat_at")
            if heartbeat is None:
                stale.append(job)
                continue
            try:
                expired = now - float(heartbeat) > lease_seconds
            except (TypeError, ValueError):
                expired = True
            if expired:
                stale.append(job)
        if not stale:
            return 0
        for job in stale:
            job["status"] = "failed"
            job["phase"] = "interrupted"
            job["error"] = "Server restarted before the background job finished."
            job["progress_note"] = "Background job was interrupted by a server restart."
            job["completed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        save_jobs_store(store)
        return len(stale)


def write_dataset(ds: OperationsDataset) -> None:
    with _store_lock(DATASET_LOCK, DATASET_PATH):
        _write_text_atomic(DATASET_PATH, ds.model_dump_json(indent=2))


def get_current_dataset() -> OperationsDataset:
    # Serialize generate-on-first-use so concurrent requests cannot produce
    # duplicate datasets or race on the file.
    with _store_lock(DATASET_LOCK, DATASET_PATH):
        if DATASET_PATH.exists():
            try:
                return OperationsDataset.model_validate_json(
                    DATASET_PATH.read_text(encoding="utf-8")
                )
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(
                    f"Dataset file {DATASET_PATH} is unreadable ({type(exc).__name__}: {exc}). "
                    "Regenerate it or restore a backup."
                ) from exc

        ds = call_generate_dataset(seed=42, extra_logs=400, scenario_count=4)
        _write_text_atomic(DATASET_PATH, ds.model_dump_json(indent=2))
        return ds


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def snapshot_dataset(dataset: OperationsDataset) -> str:
    """Persists a bounded, content-addressed dataset copy so old runs stay auditable."""
    sha = dataset_sha256(dataset)
    target = DATASET_SNAPSHOT_DIR / f"{sha}.json"
    if target.exists():
        return sha
    with _store_lock(DATASET_LOCK, DATASET_SNAPSHOT_DIR / ".snapshots"):
        if not target.exists():
            _write_text_atomic(target, dataset.model_dump_json(indent=2))
        _prune_dataset_snapshots()
    return sha


def _prune_dataset_snapshots() -> None:
    try:
        files = sorted(
            DATASET_SNAPSHOT_DIR.glob("*.json"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return
    for stale in files[DATASET_SNAPSHOT_LIMIT:]:
        try:
            stale.unlink()
        except OSError:
            pass


def load_dataset_snapshot(sha: str) -> OperationsDataset | None:
    """Loads a previously snapshotted dataset by SHA-256, or None if unavailable."""
    if not sha or not _SHA256_RE.match(str(sha)):
        return None
    path = DATASET_SNAPSHOT_DIR / f"{sha}.json"
    if not path.exists():
        return None
    try:
        return OperationsDataset.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - unreadable snapshot degrades to "not found"
        return None


_SUMMARY_CACHE: dict[str, tuple[tuple[int, int], dict[str, int]]] = {}
_SUMMARY_LOCK = threading.Lock()


def _cached_summary(path: Path, summarize) -> dict[str, int]:
    """Parses a JSON store once per file version to keep /api/health cheap."""
    try:
        stat = path.stat()
        signature = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return summarize({})

    key = str(path)
    with _SUMMARY_LOCK:
        cached = _SUMMARY_CACHE.get(key)
        if cached and cached[0] == signature:
            return dict(cached[1])

    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        _quarantine_corrupt(path)
        parsed = {}
    summary = summarize(parsed if isinstance(parsed, dict) else {})
    with _SUMMARY_LOCK:
        _SUMMARY_CACHE[key] = (signature, summary)
    return dict(summary)


def job_store_summary() -> dict[str, int]:
    def summarize(data: dict[str, Any]) -> dict[str, int]:
        jobs = [j for j in (data.get("jobs") or []) if isinstance(j, dict)]
        return {
            "total": len(jobs),
            "running": sum(1 for j in jobs if j.get("status") == "running"),
        }

    return _cached_summary(JOBS_STORE_PATH, summarize)


def run_store_summary() -> dict[str, int]:
    def summarize(data: dict[str, Any]) -> dict[str, int]:
        return {
            "total": len(data.get("runs") or []),
            "feedback": len(data.get("feedback_records") or []),
        }

    return _cached_summary(RUNS_STORE_PATH, summarize)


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
            _quarantine_corrupt(path)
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


_ACTION_TRANSITIONS: dict[str, set[str]] = {
    "pending_approval": {"approved", "rejected"},
    "approved": set(),
    "rejected": set(),
}


def update_action_status(
    proposal_id: str,
    status: str,
    approved_by: str | None = None,
    note: str | None = None,
) -> dict[str, Any] | None:
    if status not in {"approved", "rejected"}:
        raise ValueError(f"Unsupported action status '{status}'.")
    with _store_lock(ACTIONS_LOCK, ACTIONS_STORE_PATH):
        store = load_actions_store()
        for idx, action in enumerate(store.get("actions", [])):
            if action.get("proposal_id") != proposal_id:
                continue
            current = str(action.get("status") or "pending_approval")
            if status not in _ACTION_TRANSITIONS.get(current, set()):
                raise ValueError(
                    f"Cannot transition action '{proposal_id}' from '{current}' to '{status}'."
                )
            decided_at = _now_string()
            updated = {
                **action,
                "status": status,
                "approved_by": approved_by,
                "approved_at": decided_at,
                "decided_at": decided_at,
                "decision_note": note,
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
