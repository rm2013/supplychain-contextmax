from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, List, Literal, Optional, TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field
from pathlib import Path

def _load_dotenv_if_present() -> None:
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)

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
    messages: List[Dict[str, Any]]
    steps_used: int
    max_steps: int
    tool_trace: List[Dict[str, Any]]
    observed_ids: List[str]
    final_report: Optional[Dict[str, Any]]


TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_record_by_id",
            "description": "Fetch full item, BOM, balance, order, or log details (including email threads or OCR text) by exact record ID.",
            "parameters": {
                "type": "object",
                "properties": {"record_id": {"type": "string"}},
                "required": ["record_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trace_bom_and_stock",
            "description": "Trace parent/child BOM relationships and inventory balances across locations for a SKU.",
            "parameters": {
                "type": "object",
                "properties": {"sku": {"type": "string"}},
                "required": ["sku"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_logs",
            "description": "Search operational/supplier/quality logs by keyword, SKU, supplier_id, or after_date (YYYY-MM-DD).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "sku": {"type": "string"},
                    "supplier_id": {"type": "string"},
                    "after_date": {"type": "string"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_deterministic_check",
            "description": "Run deterministic stock/reservation and date/ETA checks for a SKU or across the dataset.",
            "parameters": {
                "type": "object",
                "properties": {"sku": {"type": "string"}},
            },
        },
    },
]


def _collect_valid_ids(dataset: Any) -> set[str]:
    valid: set[str] = set()
    for attr in ("items", "balances", "orders", "logs"):
        records = getattr(dataset, attr, None) or []
        for rec in records:
            if isinstance(rec, dict):
                for key in ("id", "item_id", "balance_id", "order_id", "log_id", "lot_id", "sku"):
                    if rec.get(key):
                        valid.add(str(rec[key]))
            else:
                for key in ("id", "item_id", "balance_id", "order_id", "log_id", "lot_id", "sku"):
                    val = getattr(rec, key, None)
                    if val:
                        valid.add(str(val))
    return valid


def _extract_json_block(text: str) -> Dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = [line for line in cleaned.splitlines() if not line.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(cleaned[start : end + 1])
    return json.loads(cleaned)


def build_investigation_graph(
    dataset: Any,
    agent_tools_module: Any,
    model: str = "subq-savant-1.4",
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
):
    _load_dotenv_if_present()
    resolved_key = api_key or os.getenv("SUBQ_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
    resolved_base = (
        base_url
        or os.getenv("SUBQ_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or "https://api.subq.ai/v1"
    ).rstrip("/")
    valid_ids = _collect_valid_ids(dataset)

    tool_dispatch: Dict[str, Callable[..., Any]] = {
        "get_record_by_id": lambda args: agent_tools_module.get_record_by_id(dataset, **args),
        "trace_bom_and_stock": lambda args: agent_tools_module.trace_bom_and_stock(dataset, **args),
        "search_logs": lambda args: agent_tools_module.search_logs(dataset, **args),
        "run_deterministic_check": lambda args: agent_tools_module.run_deterministic_check(
            dataset, **(args or {})
        ),
    }

    def call_chat_completions(messages: list[dict[str, Any]], use_tools: bool = True) -> dict[str, Any]:
      payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": 1,
        "max_tokens": 16384,
      }
      if use_tools:
        payload["tools"] = TOOLS_SCHEMA
        payload["tool_choice"] = "auto"

      headers = {
        "Authorization": f"Bearer {resolved_key}",
        "Content-Type": "application/json",
      }
      with httpx.Client(timeout=180.0) as client:
        resp = client.post(f"{resolved_base}/chat/completions", headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"SubQ API {resp.status_code}: {resp.text}")
        return resp.json()

    def agent_step(state: InvestigationState) -> Dict[str, Any]:
        step_num = state["steps_used"] + 1
        data = call_chat_completions(state["messages"], use_tools=True)
        choice = data["choices"][0]
        msg = choice.get("message") or {}

        assistant_msg: Dict[str, Any] = {
            "role": "assistant",
            "content": msg.get("content") or "",
        }
        if msg.get("tool_calls"):
            assistant_msg["tool_calls"] = msg["tool_calls"]

        return {
            "messages": [*state["messages"], assistant_msg],
            "steps_used": step_num,
        }

    def run_tools(state: InvestigationState) -> Dict[str, Any]:
        last_msg = state["messages"][-1]
        tool_calls = last_msg.get("tool_calls") or []
        new_messages: List[Dict[str, Any]] = []
        new_traces: List[Dict[str, Any]] = []
        discovered_ids: List[str] = []

        for tc in tool_calls:
            tc_id = tc.get("id") or f"call_{state['steps_used']}"
            fn_info = tc.get("function") or {}
            fn_name = fn_info.get("name", "")
            raw_args = fn_info.get("arguments") or "{}"

            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                parsed_args = {}

            handler = tool_dispatch.get(fn_name)
            if handler is None:
                result_obj = {"error": f"Unknown tool: {fn_name}"}
            else:
                try:
                    result_obj = handler(parsed_args)
                except Exception as exc:  # noqa: BLE001
                    result_obj = {"error": str(exc)}

            serialized = json.dumps(result_obj, default=str)
            for candidate in valid_ids:
                if candidate in serialized:
                    discovered_ids.append(candidate)

            new_traces.append(
                {
                    "step": state["steps_used"],
                    "tool": fn_name,
                    "arguments": parsed_args,
                    "result_preview": serialized[:600],
                }
            )
            new_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc_id,
                    "content": serialized[:8000],
                }
            )

        merged_ids = list(dict.fromkeys([*state["observed_ids"], *discovered_ids]))
        return {
            "messages": [*state["messages"], *new_messages],
            "tool_trace": [*state["tool_trace"], *new_traces],
            "observed_ids": merged_ids,
        }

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
        data = call_chat_completions(synth_messages, use_tools=False)
        raw_content = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""

        try:
            parsed = _extract_json_block(raw_content)
            report = AgentInvestigationReport.model_validate(parsed)
        except Exception:  # noqa: BLE001
            report = AgentInvestigationReport(
                status="insufficient_data",
                summary=raw_content[:500] or "Investigation completed with unparsed response.",
                findings_check="Could not parse structured JSON cleanly; review tool trace.",
                recommended_plan=["Inspect raw tool trace and verify missing records manually."],
                remaining_gaps=[state["target_query"]],
                verified_cited_ids=[],
            )

        # Ground cited IDs strictly against real dataset IDs
        grounded_ids = [
            cid for cid in dict.fromkeys(report.verified_cited_ids) if cid in valid_ids
        ]
        if not grounded_ids and state["observed_ids"]:
            grounded_ids = state["observed_ids"][:8]
        report.verified_cited_ids = grounded_ids

        return {"final_report": report.model_dump()}

    def route_after_agent(state: InvestigationState) -> Literal["run_tools", "finalize_report"]:
        last_msg = state["messages"][-1]
        has_tools = bool(last_msg.get("tool_calls"))
        if has_tools and state["steps_used"] < state["max_steps"]:
            return "run_tools"
        return "finalize_report"

    graph = StateGraph(InvestigationState)
    graph.add_node("agent_step", agent_step)
    graph.add_node("run_tools", run_tools)
    graph.add_node("finalize_report", finalize_report)

    graph.add_edge(START, "agent_step")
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

    return graph.compile()


def run_agent_investigation(
    dataset: Any,
    agent_tools_module: Any,
    target_query: str,
    context_hint: str = "",
    max_steps: int = 5,
    model: str = "subq-savant-1.4",
) -> Dict[str, Any]:
    compiled = build_investigation_graph(
        dataset=dataset,
        agent_tools_module=agent_tools_module,
        model=model,
    )
    system_prompt = (
        "You are a bounded operations verification agent. Use read-only tools to check "
        "records, BOMs/stock balances, timestamps, email threads, and OCR logs. "
        "Resolve date conflicts using the latest timestamp, and mark status as "
        "'insufficient_data' if required proof (like a missing signature or COA) is absent."
    )
    user_prompt = f"Target to verify: {target_query}"
    if context_hint:
        user_prompt += f"\nContext from audit: {context_hint}"

    initial_state: InvestigationState = {
        "target_query": target_query,
        "context_hint": context_hint,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "steps_used": 0,
        "max_steps": max_steps,
        "tool_trace": [],
        "observed_ids": [],
        "final_report": None,
    }

    result_state = compiled.invoke(
        initial_state,
        config={"recursion_limit": max_steps * 3 + 5},
    )
    return {
        "engine": "langgraph",
        "steps_used": result_state["steps_used"],
        "max_steps": max_steps,
        "tool_trace": result_state["tool_trace"],
        "report": result_state["final_report"],
    }
