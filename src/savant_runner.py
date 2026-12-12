from __future__ import annotations

import json
import os
import re
import time
from typing import Any

from openai import OpenAI

from src.schemas import SavantAssessment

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


def get_client() -> OpenAI:
    api_key = os.environ.get("SUBQ_API_KEY")
    if not api_key:
        raise RuntimeError("Missing SUBQ_API_KEY environment variable.")
    base_url = os.environ.get("SUBQ_BASE_URL", "https://api.subq.ai/v1")
    return OpenAI(api_key=api_key, base_url=base_url)


def _extract_json_payload(raw_text: str) -> dict[str, Any]:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```\s*$", "", cleaned).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start_idx = cleaned.find("{")
        end_idx = cleaned.rfind("}")
        if start_idx == -1 or end_idx == -1 or end_idx <= start_idx:
            raise
        parsed = json.loads(cleaned[start_idx : end_idx + 1])

    if not isinstance(parsed, dict):
        raise ValueError("Top-level model output must be a JSON object.")
    return parsed


def run_savant_packet(packet_text: str, model: str | None = None) -> dict[str, Any]:
    """Execute a single-pass SubQ Savant analysis using the OpenAI-compatible Responses API."""
    client = get_client()
    model_name = model or os.environ.get("SUBQ_MODEL", "subq-savant-1.4")

    prompt = (
        f"{SYSTEM_INSTRUCTIONS}\n\n"
        f"Expected JSON structure:\n{OUTPUT_SCHEMA_HINT}\n\n"
        f"{packet_text}"
    )

    start = time.perf_counter()
    # Note: Savant uses temperature=1 by default; max_output_tokens is kept high (>=16000)
    # so reasoning + structured output are not truncated.
    response = client.responses.create(
        model=model_name,
        input=prompt,
        max_output_tokens=16384,
    )
    elapsed_ms = int((time.perf_counter() - start) * 1000)

    raw_text = getattr(response, "output_text", "") or ""
    parsed_dict = _extract_json_payload(raw_text)
    validated = SavantAssessment.model_validate(parsed_dict)

    usage = getattr(response, "usage", None)
    return {
        "model": model_name,
        "latency_ms": elapsed_ms,
        "usage": usage.model_dump() if hasattr(usage, "model_dump") else str(usage),
        "assessment": validated.model_dump(),
    }
