from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from openai import OpenAI

from src.schemas import SavantAssessment

try:
    from dotenv import load_dotenv as _load_dotenv
except ImportError:  # noqa: BLE001
    _load_dotenv = None

SYSTEM_INSTRUCTIONS = """You are an Operations & Supply Chain Co-Pilot reasoning over a full multi-record operational packet in a single pass.
Rules:
1. Cross-reference BOMs, inventory balances/lots, open orders, supplier/quality logs, unstructured emails/OCR extracts, and spec/compliance notes together.
2. When logs conflict over time, treat the latest chronological record (by recorded_at) as current truth while explicitly noting the superseded earlier entry.
3. Cite exact record IDs (e.g., item_id, balance_id, order_id, log_id, sku) for every finding.
4. Never invent facts or assume missing records exist. If critical evidence is missing or unverified (such as an unverified OCR scan or missing signed certificate), add a finding with category "insufficient_data" and list the gap in missing_data_gaps.
5. Return ONLY valid JSON matching the requested schema.
"""

OUTPUT_SCHEMA_HINT = """{
  "executive_brief": "string",
  "findings": [
    {
      "finding_id": "string",
      "category": "bom_cascade | rfq_spec_conflict | stock_imbalance | compliance_risk | insufficient_data",
      "severity": "low | medium | high | critical",
      "summary": "string",
      "cited_ids": ["string"],
      "recommended_action": "string"
    }
  ],
  "missing_data_gaps": ["string"]
}"""


def _load_env_file() -> None:
    """Loads .env from current working directory or project root without requiring shell export."""
    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parent.parent / ".env",
    ]
    env_path = next((p for p in candidates if p.is_file()), None)
    if env_path is None:
        return

    if _load_dotenv is not None:
        _load_dotenv(dotenv_path=env_path, override=False)

    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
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
    except OSError:
        return


def _escape_newlines_in_json_strings(text: str) -> str:
    """Escapes raw newlines/tabs inside JSON string literals so json.loads succeeds."""
    out: list[str] = []
    in_string = False
    escaped = False

    for ch in text:
        if escaped:
            out.append(ch)
            escaped = False
            continue
        if ch == "\\":
            out.append(ch)
            escaped = True
            continue
        if ch == '"':
            in_string = not in_string
            out.append(ch)
            continue
        if in_string and ch == "\n":
            out.append("\\n")
            continue
        if in_string and ch == "\r":
            out.append("\\r")
            continue
        if in_string and ch == "\t":
            out.append("\\t")
            continue
        out.append(ch)

    return "".join(out)


def _extract_json_payload(raw_text: str) -> dict[str, Any]:
    cleaned = (raw_text or "").strip()
    if not cleaned:
        raise ValueError("Empty response text from Savant single-pass call.")

    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if fenced:
        cleaned = fenced.group(1).strip()

    start_idx = cleaned.find("{")
    end_idx = cleaned.rfind("}")
    if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
        cleaned = cleaned[start_idx : end_idx + 1]

    candidates = [
        cleaned,
        re.sub(r",\s*([}\]])", r"\1", cleaned),
        _escape_newlines_in_json_strings(cleaned),
        re.sub(r",\s*([}\]])", r"\1", _escape_newlines_in_json_strings(cleaned)),
    ]

    last_err: Exception | None = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except Exception as exc:  # noqa: BLE001
            last_err = exc

    raise last_err or ValueError("Could not parse Savant output as JSON object.")


def get_client() -> OpenAI:
    _load_env_file()
    api_key = (
        os.environ.get("SUBQ_API_KEY")
        or os.environ.get("subq_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or ""
    ).strip()
    if not api_key:
        raise RuntimeError("Missing SUBQ_API_KEY in .env or environment.")
    base_url = (os.environ.get("SUBQ_BASE_URL") or "https://api.subq.ai/v1").strip()
    return OpenAI(api_key=api_key, base_url=base_url)


def run_savant_packet(packet_text: str, model: str | None = None) -> dict[str, Any]:
    """Execute a single-pass SubQ Savant analysis using the OpenAI-compatible Responses API."""
    client = get_client()
    model_name = (model or os.environ.get("SUBQ_MODEL") or "subq-savant-1.4").strip()

    prompt = (
        f"{SYSTEM_INSTRUCTIONS}\n\n"
        f"Expected JSON structure:\n{OUTPUT_SCHEMA_HINT}\n\n"
        f"{packet_text}"
    )

    start = time.perf_counter()
    # Savant uses temperature=1 by default; keep max_output_tokens high (>=16000)
    # so reasoning + structured JSON output are not truncated.
    response = client.responses.create(
        model=model_name,
        input=prompt,
        max_output_tokens=16384,
    )
    elapsed_ms = int((time.perf_counter() - start) * 1000)

    raw_text = getattr(response, "output_text", "") or ""
    try:
        parsed_dict = _extract_json_payload(raw_text)
        validated = SavantAssessment.model_validate(parsed_dict)
        assessment_dict = validated.model_dump()
    except Exception as exc:  # noqa: BLE001
        snippet = raw_text[:600].strip() if raw_text else "(empty output)"
        fallback = SavantAssessment(
            executive_brief=(
                f"Single-pass model returned non-JSON text ({type(exc).__name__}: {exc}). "
                f"Preview: {snippet}"
            ),
            findings=[],
            missing_data_gaps=[
                f"JSON parse fallback triggered ({type(exc).__name__}: {exc}); inspect raw model output."
            ],
        )
        assessment_dict = fallback.model_dump()

    usage = getattr(response, "usage", None)
    return {
        "model": model_name,
        "latency_ms": elapsed_ms,
        "usage": usage.model_dump() if hasattr(usage, "model_dump") else str(usage),
        "assessment": assessment_dict,
    }
