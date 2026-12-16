from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def find_env_file() -> Path | None:
    """Locates .env in the working directory or the project root."""
    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parent.parent / ".env",
    ]
    return next((p for p in candidates if p.is_file()), None)


def load_env_file() -> None:
    """Loads .env KEY=VALUE pairs into os.environ without requiring shell export."""
    env_path = find_env_file()
    if env_path is None:
        return

    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return

    load_dotenv_fn: Any = None
    try:
        from dotenv import load_dotenv as _load_dotenv
    except ImportError:
        pass
    else:
        load_dotenv_fn = _load_dotenv
    if load_dotenv_fn is not None:
        load_dotenv_fn(dotenv_path=env_path, override=False)

    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key and not os.environ.get(key):
            os.environ[key] = val


def resolve_api_key() -> str:
    load_env_file()
    for env_name in ("SUBQ_API_KEY", "subq_API_KEY", "OPENAI_API_KEY"):
        raw = os.environ.get(env_name)
        if raw and raw.strip():
            return raw.strip()
    raise RuntimeError("Missing SUBQ_API_KEY in .env or environment.")


def resolve_base_url() -> str:
    load_env_file()
    raw = (
        os.environ.get("SUBQ_API_BASE")
        or os.environ.get("SUBQ_BASE_URL")
        or "https://api.subq.ai/v1"
    ).strip()
    return raw.rstrip("/")


def resolve_model() -> str:
    load_env_file()
    raw = (os.environ.get("SUBQ_MODEL") or "subq-savant-1.4").strip()
    return raw or "subq-savant-1.4"


def is_offline() -> bool:
    """True when the offline demo backend should replace live model calls."""
    load_env_file()
    raw = (os.environ.get("SUBQ_OFFLINE") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def resolve_confidence_threshold() -> float:
    load_env_file()
    raw = os.environ.get("HITL_CONFIDENCE_THRESHOLD")
    if raw is None or not raw.strip():
        return 0.6
    try:
        return max(0.0, min(1.0, float(raw)))
    except (TypeError, ValueError):
        return 0.6
