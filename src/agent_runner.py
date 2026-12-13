from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, TypedDict

import httpx
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field

try:
    from src.schemas import AgentInvestigationReport as _SchemaReport  # type: ignore
except Exception:  # noqa: BLE001
    _SchemaReport = None


class AgentInvestigationReport(BaseModel):
    status: Literal["verified", "insufficient_data", "conflict_confirmed"] = "insufficient_data"
    summary: str = ""
    findings_check: str = ""
    recommended_plan: List[str] = Field(default_factory=list)
    remaining_gaps: List[str] = Field(default_factory=list)
    verified_cited_ids: List[str] = Field(default_factory=list)


class InvestigationState(TypedDict):
    target_query: str
    context_hint: str
    max_steps: int
    steps_used: int
    messages: List[Dict[str, Any]]
    tool_trace: List[Dict[str, Any]]
    observed_ids: List[str]
    final_report: Optional[Dict[str, Any]]


TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_record_by_id",
            "description": "Retrieve a single record by ID across items, balances, orders, or logs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "record_id": {"type": "string", "description": "Exact record, SKU, order, or log ID."},
                },
                "required": ["record_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trace_bom_and_stock",
            "description": "Trace multi-level BOM components and inventory balances for a SKU.",
            "parameters": {
                "type": "object",
                "properties": {
                    "sku": {"type": "string", "description": "SKU or assembly identifier."},
                },
                "required": ["sku"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_logs",
            "description": "Search operational logs, supplier emails, and notes with optional filters.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search keyword or identifier."},
                    "sku": {"type": "string", "description": "Optional SKU filter."},
                    "supplier_id": {"type": "string", "description": "Optional supplier ID filter."},
                    "after_date": {"type": "string", "description": "Optional ISO date filter."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_deterministic_check",
            "description": "Run deterministic shortage, lead-time, and compliance checks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "sku": {"type": "string", "description": "Optional SKU to focus deterministic checks on."},
                },
                "required": [],
            },
        },
    },
]

ALLOWED_TOOL_NAMES = {item["function"]["name"] for item in TOOLS_SCHEMA}


def _load_dotenv_if_present() -> None:
    """Loads KEY=VALUE pairs from a local .env file if not already set in the environment."""
    env_path = Path(".env")
    if not env_path.exists():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and os.getenv(key) is None:
                os.environ[key] = val
    except OSError:
        return


def _resolve_api_key() -> str:
    _load_dotenv_if_present()
    for env_name in ("SUBQ_API_KEY", "subq_API_KEY", "OPENAI_API_KEY"):
        raw = os.getenv(env_name)
        if raw and raw.strip():
            return raw.strip()
    raise RuntimeError("Missing API key: set SUBQ_API_KEY in .env or environment.")


def _resolve_base_url() -> str:
    _load_dotenv_if_present()
    raw = (
        os.getenv("SUBQ_API_BASE")
        or os.getenv("SUBQ_BASE_URL")
        or "https://api.subq.ai/v1"
    ).strip()
    return raw.rstrip("/")


def _resolve_model() -> str:
    _load_dotenv_if_present()
    raw = (os.getenv("SUBQ_MODEL") or "subq-savant-1.4").strip()
    return raw or "subq-savant-1.4"


def call_chat_completions(messages: List[Dict[str, Any]], use_tools: bool = True) -> Dict[str, Any]:
    api_key = _resolve_api_key()
    base_url = _resolve_base_url()
    model_name = _resolve_model()

    payload: Dict[str, Any] = {
        "model": model_name,
        "messages": messages,
        "temperature": 1,
        "max_tokens": 16384,
    }
    if use_tools:
        payload["tools"] = TOOLS_SCHEMA
        payload["tool_choice"] = "auto"

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    with httpx.Client(timeout=180.0) as client:
        resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"SubQ API {resp.status_code}: {resp.text}")
        return resp.json()


def _extract_json_block(text: str) -> Dict[str, Any]:
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Empty response content")

    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if fenced:
        cleaned = fenced.group(1).strip()

    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        obj = json.loads(cleaned[start : end + 1])
        if isinstance(obj, dict):
            return obj

    raise ValueError("No valid JSON object found in model output")


def _collect_valid_dataset_ids(dataset: Any) -> set[str]:
    ids: set[str] = set()
    if dataset is None:
        return ids

    collections = [
        getattr(dataset, "items", None),
        getattr(dataset, "balances", None),
        getattr(dataset, "orders", None),
        getattr(dataset, "logs", None),
        getattr(dataset, "suppliers", None),
        getattr(dataset, "shipments", None),
    ]
    id_keys = ("id", "sku", "balance_id", "order_id", "log_id", "supplier_id", "shipment_id", "lot_id")

    for col in collections:
        if not isinstance(col, list):
            continue
        for entry in col:
            if isinstance(entry, dict):
                for key in id_keys:
                    val = entry.get(key)
                    if isinstance(val, str) and val.strip():
                        ids.add(val.strip())
            else:
                for key in id_keys:
                    val = getattr(entry, key, None)
                    if isinstance(val, str) and val.strip():
                        ids.add(val.strip())
    return ids


def _extract_ids_from_obj(obj: Any, valid_ids: set[str], out: List[str]) -> None:
    seen = set(out)
    if isinstance(obj, str):
        for token in re.findall(r"[A-Za-z0-9_-]{3,}", obj):
            if token in valid_ids and token not in seen:
                seen.add(token)
                out.append(token)
    elif isinstance(obj, dict):
        for v in obj.values():
            _extract_ids_from_obj(v, valid_ids, out)
    elif isinstance(obj, list):
        for item in obj:
            _extract_ids_from_obj(item, valid_ids, out)


def run_agent_investigation(
    dataset: Any,
    agent_tools_module: Any,
    target_query: str,
    context_hint: str = "",
    max_steps: int = 5,
) -> Dict[str, Any]:
    """Runs a bounded LangGraph verification loop over read-only dataset tools."""
    effective_max_steps = max(1, int(max_steps))
    valid_ids = _collect_valid_dataset_ids(dataset)

    system_prompt = (
        "You are a deterministic supply-chain operations investigation agent. "
        "Use read-only tools to verify facts, timestamps, BOM/stock balances, and logs before concluding. "
        "Never fabricate IDs or claim missing documents/signatures exist. "
        "When evidence is missing or ambiguous, use status 'insufficient_data' and list remaining gaps."
    )
    user_prompt = f"Investigation Target: {target_query}"
    if context_hint:
        user_prompt += f"\nContext Hint: {context_hint}"

    initial_messages: List[Dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    def agent_step(state: InvestigationState) -> Dict[str, Any]:
        if state["steps_used"] >= state["max_steps"]:
            return {}
        data = call_chat_completions(state["messages"], use_tools=True)
        msg = ((data.get("choices") or [{}])[0].get("message") or {})
        assistant_msg: Dict[str, Any] = {
            "role": "assistant",
            "content": msg.get("content") or "",
        }
        if msg.get("tool_calls"):
            assistant_msg["tool_calls"] = msg["tool_calls"]
        return {"messages": [*state["messages"], assistant_msg]}

    def run_tools(state: InvestigationState) -> Dict[str, Any]:
        last_msg = state["messages"][-1] if state["messages"] else {}
        tool_calls = last_msg.get("tool_calls") or []
        if not tool_calls or state["steps_used"] >= state["max_steps"]:
            return {}

        new_messages = list(state["messages"])
        new_trace = list(state["tool_trace"])
        observed = list(state["observed_ids"])
        steps = state["steps_used"]

        for idx, tc in enumerate(tool_calls):
            if steps >= state["max_steps"]:
                break
            steps += 1
            call_id = tc.get("id") or f"call_{steps}_{idx}"
            fn_block = tc.get("function") or {}
            tool_name = (fn_block.get("name") or tc.get("name") or "").strip()
            raw_args = (
                fn_block.get("arguments")
                if "arguments" in fn_block
                else tc.get("arguments", "{}")
            )

            if not tool_name:
                result_obj: Dict[str, Any] = {
                    "error": "Model returned an empty tool name",
                    "available_tools": sorted(ALLOWED_TOOL_NAMES),
                }
            elif not hasattr(agent_tools_module, tool_name):
                result_obj = {
                    "error": f"Tool '{tool_name}' is not available on agent_tools_module",
                    "available_tools": sorted(ALLOWED_TOOL_NAMES),
                }
            else:
                try:
                    if isinstance(raw_args, dict):
                        parsed_args = raw_args
                    elif isinstance(raw_args, str) and raw_args.strip():
                        parsed_args = json.loads(raw_args)
                    else:
                        parsed_args = {}
                    if not isinstance(parsed_args, dict):
                        parsed_args = {}

                    tool_fn = getattr(agent_tools_module, tool_name)
                    result_obj = tool_fn(dataset, **parsed_args)
                    _extract_ids_from_obj(parsed_args, valid_ids, observed)
                    _extract_ids_from_obj(result_obj, valid_ids, observed)
                except Exception as exc:  # noqa: BLE001
                    result_obj = {"error": f"{type(exc).__name__}: {exc}"}

            serialized = json.dumps(result_obj, default=str)
            new_trace.append(
                {
                    "step": steps,
                    "tool": tool_name or "<empty>",
                    "arguments": raw_args,
                    "result_preview": serialized[:300],
                }
            )
            new_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": serialized[:4000],
                }
            )

        return {
            "steps_used": steps,
            "messages": new_messages,
            "tool_trace": new_trace,
            "observed_ids": observed,
        }

    def route_after_agent(state: InvestigationState) -> str:
        if state["steps_used"] >= state["max_steps"]:
            return "finalize_report"
        last_msg = state["messages"][-1] if state["messages"] else {}
        if last_msg.get("tool_calls"):
            return "run_tools"
        return "finalize_report"

    def finalize_report(state: InvestigationState) -> Dict[str, Any]:
        synth_messages = [
            *state["messages"],
            {
                "role": "user",
                "content": (
                    "Provide your final grounded investigation as a single JSON object matching: "
                    '{"status": "verified" | "insufficient_data" | "conflict_confirmed", '
                    '"summary": "...", "findings_check": "...", '
                    '"recommended_plan": ["..."], "remaining_gaps": ["..."], '
                    '"verified_cited_ids": ["..."]}. '
                    "Never invent record IDs or missing documents/signatures."
                ),
            },
        ]

        raw_content = ""
        report = AgentInvestigationReport(
            status="insufficient_data",
            summary="Investigation completed without structured synthesis.",
            findings_check="No structured synthesis returned.",
            recommended_plan=["Review tool trace and verify dataset records."],
            remaining_gaps=[state["target_query"]],
            verified_cited_ids=[],
        )

        try:
            data = call_chat_completions(synth_messages, use_tools=False)
            raw_content = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            parsed = _extract_json_block(raw_content)
            report = AgentInvestigationReport.model_validate(parsed)
        except Exception:  # noqa: BLE001
            report = AgentInvestigationReport(
                status="insufficient_data",
                summary=(raw_content[:500] if raw_content else "Investigation completed with unparsed response."),
                findings_check="Could not parse structured JSON cleanly; review tool trace.",
                recommended_plan=["Inspect raw tool trace and verify missing records manually."],
                remaining_gaps=[state["target_query"]],
                verified_cited_ids=[],
            )

        grounded_ids = [
            cid for cid in dict.fromkeys(report.verified_cited_ids) if cid in valid_ids
        ]
        if not grounded_ids and state["observed_ids"]:
            grounded_ids = list(dict.fromkeys(state["observed_ids"]))[:8]
        report.verified_cited_ids = grounded_ids

        return {"final_report": report.model_dump()}

    graph = StateGraph(InvestigationState)
    graph.add_node("agent_step", agent_step)
    graph.add_node("run_tools", run_tools)
    graph.add_node("finalize_report", finalize_report)

    graph.set_entry_point("agent_step")
    graph.add_conditional_edges(
        "agent_step",
        route_after_agent,
        {
            "run_tools": "run_tools",
            "finalize_report": "finalize_report",
        },
    )
    graph.add_edge("run_tools", "agent_step")
    graph.add_edge("finalize_report", END)

    compiled = graph.compile()
    final_state = compiled.invoke(
        {
            "target_query": target_query,
            "context_hint": context_hint,
            "max_steps": effective_max_steps,
            "steps_used": 0,
            "messages": initial_messages,
            "tool_trace": [],
            "observed_ids": [],
            "final_report": None,
        }
    )

    return {
        "engine": "langgraph",
        "steps_used": final_state["steps_used"],
        "max_steps": effective_max_steps,
        "tool_trace": final_state["tool_trace"],
        "report": final_state["final_report"],
    }
