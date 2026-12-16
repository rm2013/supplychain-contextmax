from __future__ import annotations

import os
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

from src.env_loader import is_offline, load_env_file, resolve_model
from src.packet_builder import build_context_packet
from src.savant_runner import PROMPT_VERSION, run_savant_packet
from src.storage import (
    DATASET_PATH,
    append_run_record,
    call_generate_dataset,
    dataset_sha256,
    estimate_packet_tokens,
    get_current_dataset,
    get_job,
    patch_job,
    to_serializable,
    upsert_job,
    write_dataset,
)

TERMINAL_JOB_STATUSES = {"completed", "failed", "cancelled"}

_POOL: ThreadPoolExecutor | None = None
_POOL_LOCK = threading.Lock()
_FUTURES: dict[str, Future] = {}
_FUTURES_LOCK = threading.Lock()
_CANCELLED: set[str] = set()


class JobCancelled(Exception):
    """Raised at a cancellation checkpoint inside a background job."""


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _get_pool() -> ThreadPoolExecutor:
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            workers = max(1, int(_env_float("CONSOLE_JOB_WORKERS", 2)))
            _POOL = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="single-pass-job")
        return _POOL


def shutdown_jobs() -> None:
    """Stops accepting work at app shutdown; running jobs are reconciled by lease later."""
    global _POOL
    with _POOL_LOCK:
        pool, _POOL = _POOL, None
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)


def active_job_count() -> int:
    with _FUTURES_LOCK:
        return len(_FUTURES)


def _forget_job(job_id: str) -> None:
    with _FUTURES_LOCK:
        _FUTURES.pop(job_id, None)
        _CANCELLED.discard(job_id)


def _is_cancel_requested(job_id: str) -> bool:
    with _FUTURES_LOCK:
        if job_id in _CANCELLED:
            return True
    job = get_job(job_id) or {}
    return bool(job.get("cancel_requested"))


def _raise_if_cancelled(job_id: str) -> None:
    if _is_cancel_requested(job_id):
        raise JobCancelled(job_id)


def _heartbeat_loop(job_id: str, stop_event: threading.Event) -> None:
    """Keeps the job lease alive during long model calls."""
    lease = _env_float("CONSOLE_JOB_LEASE_SECONDS", 900.0)
    interval = max(5.0, min(60.0, lease / 3.0))
    while not stop_event.wait(interval):
        try:
            patch_job(job_id, {"heartbeat_at": time.time()})
        except Exception:  # noqa: BLE001 - a heartbeat must never kill the job
            return


def cancel_job(job_id: str) -> dict[str, Any] | None:
    """Requests cancellation; returns the updated job or None if unknown."""
    job = get_job(job_id)
    if job is None:
        return None
    if job.get("status") in TERMINAL_JOB_STATUSES:
        return job

    with _FUTURES_LOCK:
        future = _FUTURES.get(job_id)
        cancelled_before_start = bool(future is not None and future.cancel())
        _CANCELLED.add(job_id)

    if cancelled_before_start:
        return patch_job(
            job_id,
            {
                "status": "cancelled",
                "phase": "cancelled",
                "cancel_requested": True,
                "progress_note": "Cancelled before the worker started.",
                "completed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            },
        )
    return patch_job(
        job_id,
        {
            "cancel_requested": True,
            "progress_note": (
                "Cancellation requested; the worker will stop at its next checkpoint."
            ),
        },
    )


def _run_background_single_pass_job(
    job_id: str,
    seed: int,
    extra_logs: int,
    scenario_count: int,
    target_input_tokens: int | None,
    regenerate_dataset: bool,
) -> None:
    load_env_file()
    started_perf = time.perf_counter()
    stop_heartbeat = threading.Event()
    heartbeat = threading.Thread(target=_heartbeat_loop, args=(job_id, stop_heartbeat), daemon=True)
    heartbeat.start()

    try:
        _raise_if_cancelled(job_id)
        if regenerate_dataset or not DATASET_PATH.exists():
            patch_job(
                job_id,
                {
                    "status": "running",
                    "phase": "generating_dataset",
                    "heartbeat_at": time.time(),
                    "progress_note": "Generating synthetic operations dataset on disk...",
                },
            )
            ds = call_generate_dataset(
                seed=seed,
                extra_logs=extra_logs,
                scenario_count=scenario_count,
                target_input_tokens=target_input_tokens,
            )
            write_dataset(ds)
        else:
            ds = get_current_dataset()

        _raise_if_cancelled(job_id)
        provenance = {
            "dataset_sha256": dataset_sha256(ds),
            "prompt_version": PROMPT_VERSION,
            "model": resolve_model(),
            "offline_mode": is_offline(),
        }
        patch_job(
            job_id,
            {
                "status": "running",
                "phase": "building_packet",
                "heartbeat_at": time.time(),
                "progress_note": "Assembling full context packet (no chunking or RAG)...",
                "scenario_id": ds.scenario_id,
                "estimated_packet_tokens": estimate_packet_tokens(ds),
                "provenance": provenance,
            },
        )
        packet = build_context_packet(ds)
        est_tokens = max(1, len(packet) // 4)

        _raise_if_cancelled(job_id)
        patch_job(
            job_id,
            {
                "status": "running",
                "phase": "running_savant_single_pass",
                "heartbeat_at": time.time(),
                "progress_note": (
                    f"Single-pass subq-savant-1.4 call in progress (~{est_tokens:,} est. input tokens). "
                    "You can close or disconnect from the UI and check back later."
                ),
                "estimated_packet_tokens": est_tokens,
            },
        )

        savant_out = run_savant_packet(packet)
        _raise_if_cancelled(job_id)

        elapsed_s = round(time.perf_counter() - started_perf, 2)
        assessment = to_serializable(savant_out.get("assessment") or {})
        patch_job(
            job_id,
            {
                "status": "completed",
                "phase": "completed",
                "heartbeat_at": time.time(),
                "progress_note": f"Single-pass discovery completed in {elapsed_s}s.",
                "elapsed_seconds": elapsed_s,
                "model": savant_out.get("model"),
                "latency_ms": savant_out.get("latency_ms"),
                "usage": to_serializable(savant_out.get("usage") or {}),
                "assessment": assessment,
                "provenance": provenance,
                "completed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            },
        )
        append_run_record(
            {
                "run_id": f"SINGLE-{job_id}",
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "kind": "single_pass_discovery",
                "scenario_id": ds.scenario_id,
                "model": savant_out.get("model"),
                "latency_ms": savant_out.get("latency_ms"),
                "usage": to_serializable(savant_out.get("usage") or {}),
                "assessment": assessment,
                "provenance": provenance,
            }
        )

    except JobCancelled:
        elapsed_s = round(time.perf_counter() - started_perf, 2)
        patch_job(
            job_id,
            {
                "status": "cancelled",
                "phase": "cancelled",
                "cancel_requested": True,
                "elapsed_seconds": elapsed_s,
                "progress_note": "Background single-pass job was cancelled by the operator.",
                "completed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            },
        )
        append_run_record(
            {
                "run_id": f"SINGLE-{job_id}",
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "kind": "single_pass_discovery",
                "status": "cancelled",
                "scenario_id": (get_job(job_id) or {}).get("scenario_id"),
                "elapsed_seconds": elapsed_s,
            }
        )
    except Exception as exc:  # noqa: BLE001
        elapsed_s = round(time.perf_counter() - started_perf, 2)
        error_text = f"{type(exc).__name__}: {exc}"
        patch_job(
            job_id,
            {
                "status": "failed",
                "phase": "failed",
                "elapsed_seconds": elapsed_s,
                "error": error_text,
                "progress_note": f"Background single-pass job failed: {error_text}",
                "completed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            },
        )
        append_run_record(
            {
                "run_id": f"SINGLE-{job_id}",
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "kind": "single_pass_discovery",
                "status": "failed",
                "scenario_id": (get_job(job_id) or {}).get("scenario_id"),
                "error": error_text,
                "elapsed_seconds": elapsed_s,
            }
        )
    finally:
        stop_heartbeat.set()
        heartbeat.join(timeout=2)


def start_single_pass_job(config: dict[str, Any]) -> dict[str, Any]:
    load_env_file()
    job_id = f"JOB-{uuid.uuid4().hex[:8]}"
    job_obj = {
        "job_id": job_id,
        "status": "queued",
        "phase": "queued",
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "heartbeat_at": time.time(),
        "owner_pid": os.getpid(),
        "config": config,
        "progress_note": "Queued detached background job for dataset generation & single-pass audit.",
    }
    upsert_job(job_obj)

    future = _get_pool().submit(
        _run_background_single_pass_job,
        job_id,
        int(config.get("seed", 42)),
        int(config.get("extra_logs", 400)),
        int(config.get("scenario_count", 4)),
        config.get("target_input_tokens"),
        bool(config.get("regenerate_dataset", True)),
    )
    with _FUTURES_LOCK:
        _FUTURES[job_id] = future

    def _on_job_done(_future: Future) -> None:
        _forget_job(job_id)

    future.add_done_callback(_on_job_done)
    return job_obj
