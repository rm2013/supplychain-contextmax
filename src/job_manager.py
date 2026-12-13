from __future__ import annotations

import threading
import time
import uuid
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
    to_serializable,
    upsert_job,
    write_dataset,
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
    job = get_job(job_id) or {"job_id": job_id}
    started_perf = time.perf_counter()

    try:
        if regenerate_dataset or not DATASET_PATH.exists():
            job.update(
                {
                    "status": "running",
                    "phase": "generating_dataset",
                    "progress_note": "Generating synthetic operations dataset on disk...",
                }
            )
            upsert_job(job)
            ds = call_generate_dataset(
                seed=seed,
                extra_logs=extra_logs,
                scenario_count=scenario_count,
                target_input_tokens=target_input_tokens,
            )
            write_dataset(ds)
        else:
            ds = get_current_dataset()

        provenance = {
            "dataset_sha256": dataset_sha256(ds),
            "prompt_version": PROMPT_VERSION,
            "model": resolve_model(),
            "offline_mode": is_offline(),
        }
        job.update(
            {
                "status": "running",
                "phase": "building_packet",
                "progress_note": "Assembling full context packet (no chunking or RAG)...",
                "scenario_id": ds.scenario_id,
                "estimated_packet_tokens": estimate_packet_tokens(ds),
                "provenance": provenance,
            }
        )
        upsert_job(job)
        packet = build_context_packet(ds)
        est_tokens = max(1, len(packet) // 4)

        job.update(
            {
                "status": "running",
                "phase": "running_savant_single_pass",
                "progress_note": (
                    f"Single-pass subq-savant-1.4 call in progress (~{est_tokens:,} est. input tokens). "
                    "You can close or disconnect from the UI and check back later."
                ),
                "estimated_packet_tokens": est_tokens,
            }
        )
        upsert_job(job)

        savant_out = run_savant_packet(packet)
        elapsed_s = round(time.perf_counter() - started_perf, 2)
        assessment = to_serializable(savant_out.get("assessment") or {})

        job.update(
            {
                "status": "completed",
                "phase": "completed",
                "progress_note": f"Single-pass discovery completed in {elapsed_s}s.",
                "elapsed_seconds": elapsed_s,
                "model": savant_out.get("model"),
                "latency_ms": savant_out.get("latency_ms"),
                "usage": to_serializable(savant_out.get("usage") or {}),
                "assessment": assessment,
                "provenance": provenance,
                "completed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
        upsert_job(job)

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

    except Exception as exc:  # noqa: BLE001
        elapsed_s = round(time.perf_counter() - started_perf, 2)
        error_text = f"{type(exc).__name__}: {exc}"
        job.update(
            {
                "status": "failed",
                "phase": "failed",
                "elapsed_seconds": elapsed_s,
                "error": error_text,
                "progress_note": f"Background single-pass job failed: {error_text}",
                "completed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
        upsert_job(job)
        append_run_record(
            {
                "run_id": f"SINGLE-{job_id}",
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "kind": "single_pass_discovery",
                "status": "failed",
                "scenario_id": job.get("scenario_id"),
                "error": error_text,
                "elapsed_seconds": elapsed_s,
            }
        )


def start_single_pass_job(config: dict[str, Any]) -> dict[str, Any]:
    load_env_file()
    job_id = f"JOB-{uuid.uuid4().hex[:8]}"
    job_obj = {
        "job_id": job_id,
        "status": "running",
        "phase": "queued",
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "config": config,
        "progress_note": "Queued detached background job for dataset generation & single-pass audit.",
    }
    upsert_job(job_obj)

    worker = threading.Thread(
        target=_run_background_single_pass_job,
        kwargs={
            "job_id": job_id,
            "seed": int(config.get("seed", 42)),
            "extra_logs": int(config.get("extra_logs", 400)),
            "scenario_count": int(config.get("scenario_count", 4)),
            "target_input_tokens": config.get("target_input_tokens"),
            "regenerate_dataset": bool(config.get("regenerate_dataset", True)),
        },
        daemon=True,
    )
    worker.start()
    return job_obj
