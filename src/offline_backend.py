"""Deterministic offline model backend for demos, tests, and the no-API-key mode.

When ``SUBQ_OFFLINE=1`` the runners use this module instead of calling the live
SubQ API. The agent path replays a small scripted policy over the read-only
tools so the full LangGraph loop, grounding, HITL gate, and UI still work.
"""

from __future__ import annotations

import json
import re
from typing import Any

_ID_RE = re.compile(r"\b(?:ORD|BAL|LOG|ITM|LOT|RAW|FG|SUB|SUP)-[A-Z0-9-]{2,}\b")
_OBSERVATION_LIMIT = 4000


def _completion(
    content: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    prompt_chars: int = 0,
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    prompt_tokens = max(1, prompt_chars // 4)
    completion_tokens = max(20, len(content) // 4)
    return {
        "choices": [{"message": message}],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
        "model": "offline-demo",
    }


def _tool_call(call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def _first_id(text: str) -> str | None:
    match = _ID_RE.search(text or "")
    return match.group(0) if match else None


def _all_ids(text: str) -> list[str]:
    return list(dict.fromkeys(_ID_RE.findall(text or "")))


def _first_sku(text: str) -> str | None:
    match = re.search(r"\b(?:RAW|FG|SUB)-[A-Z0-9-]{2,}\b", text or "")
    return match.group(0) if match else None


def _tool_payloads(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for message in messages:
        if message.get("role") != "tool":
            continue
        try:
            parsed = json.loads(message.get("content") or "{}")
        except json.JSONDecodeError:
            parsed = {"raw": message.get("content")}
        payloads.append(parsed if isinstance(parsed, dict) else {"raw": parsed})
    return payloads


def _offline_report(messages: list[dict[str, Any]]) -> dict[str, Any]:
    payloads = _tool_payloads(messages)
    cited: list[str] = []
    flags: list[dict[str, Any]] = []
    gaps: list[str] = []

    for payload in payloads:
        for flag in payload.get("flags") or []:
            if isinstance(flag, dict):
                flags.append(flag)
        if payload.get("found") and payload.get("record_id"):
            cited.append(str(payload["record_id"]))
        records = list(payload.get("matches") or [])
        if isinstance(payload.get("record"), dict):
            records.append({"record": payload["record"]})
        for match in records:
            if isinstance(match, dict):
                record = match.get("record") if isinstance(match.get("record"), dict) else match
                for key in ("log_id", "sku", "balance_id", "order_id", "item_id", "record_id"):
                    value = record.get(key)
                    if isinstance(value, str) and value:
                        cited.append(value)
        text = json.dumps(payload).lower()
        if any(term in text for term in ("missing", "unverified", "unsigned")):
            gaps.append("Missing or unverified certificate/signature evidence in supplier records.")

    for flag in flags:
        for key in ("sku", "log_id", "balance_id", "order_id"):
            value = flag.get(key)
            if isinstance(value, str) and value:
                cited.append(value)

    deficit = any(flag.get("code") == "STOCK_DEFICIT" for flag in flags)
    risk = any(flag.get("code") == "LOG_RISK_SIGNAL" for flag in flags)
    if gaps or any("error" in json.dumps(p).lower() for p in payloads):
        status = "insufficient_data"
    elif deficit or risk or len(flags) > 0:
        status = "conflict_confirmed"
    else:
        status = "verified"

    cited = list(dict.fromkeys(cited))[:8]
    if not cited:
        cited = [i for i in (_first_id(str(m.get("content") or "")) for m in messages) if i][:4]

    summary = (
        f"Offline demo: {len(payloads)} tool observation(s), {len(flags)} deterministic flag(s)"
        f" -> {status}."
    )
    return {
        "status": status,
        "summary": summary,
        "findings_check": "Deterministic offline policy; no live model reasoning was used.",
        "recommended_plan": [
            "Review flagged records in the evidence viewer.",
            "Approve or reject any drafted action through the HITL gate.",
        ],
        "remaining_gaps": list(dict.fromkeys(gaps))[:5],
        "verified_cited_ids": cited,
        "confidence": 0.72,
    }


def offline_chat_completions(
    messages: list[dict[str, Any]], use_tools: bool = True
) -> dict[str, Any]:
    """Scripted stand-in for the chat-completions endpoint used by the agent loop."""
    tool_messages = [m for m in messages if m.get("role") == "tool"]
    user_text = " ".join(
        str(m.get("content") or "") for m in messages if m.get("role") == "user"
    )

    prompt_chars = sum(len(json.dumps(m, default=str)) for m in messages)

    if not use_tools:
        return _completion(content=json.dumps(_offline_report(messages)), prompt_chars=prompt_chars)

    if not tool_messages:
        calls = [_tool_call("offline-call-1", "run_deterministic_check", {})]
        sku = _first_sku(user_text)
        if sku:
            calls.append(_tool_call("offline-call-2", "trace_bom_and_stock", {"sku": sku}))
        return _completion(tool_calls=calls, prompt_chars=prompt_chars)

    payloads = _tool_payloads(messages)
    looked_up = {
        str(payload.get("record_id"))
        for payload in payloads
        if payload.get("record_id")
    }
    has_proposal = any(isinstance(payload.get("proposal"), dict) for payload in payloads)
    deficit_sku = next(
        (
            flag.get("sku")
            for payload in payloads
            for flag in payload.get("flags") or []
            if isinstance(flag, dict)
            and flag.get("code") == "STOCK_DEFICIT"
            and flag.get("sku")
        ),
        None,
    )
    if deficit_sku and not has_proposal and len(tool_messages) <= 8:
        return _completion(
            tool_calls=[
                _tool_call(
                    "offline-proposal",
                    "propose_action",
                    {
                        "action_type": "create_purchase_order",
                        "sku": deficit_sku,
                        "quantity": 10,
                        "rationale": "Offline demo: deterministic stock deficit detected.",
                    },
                )
            ],
            prompt_chars=prompt_chars,
        )

    remaining_ids = [rid for rid in _all_ids(user_text) if rid not in looked_up]
    if remaining_ids and len(tool_messages) <= 6:
        return _completion(
            tool_calls=[
                _tool_call(f"offline-lookup-{rid}", "get_record_by_id", {"record_id": rid})
                for rid in remaining_ids[:4]
            ],
            prompt_chars=prompt_chars,
        )

    return _completion(content=json.dumps(_offline_report(messages)), prompt_chars=prompt_chars)
