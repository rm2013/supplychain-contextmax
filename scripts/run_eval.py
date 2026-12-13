from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import agent_tools
from src.agent_runner import run_agent_investigation
from src.env_loader import is_offline, load_env_file
from src.schemas import OperationsDataset
from src.storage import append_eval_history, to_serializable

from scripts.generate_dataset import generate_synthetic_dataset


def _load_dataset(path: str | None, seed: int, scenario_count: int, target_input_tokens: int | None) -> OperationsDataset:
    if path:
        return OperationsDataset.model_validate_json(Path(path).read_text(encoding="utf-8"))
    return generate_synthetic_dataset(
        seed=seed,
        scenario_count=scenario_count,
        target_input_tokens=target_input_tokens,
        output_path=None,
    )


def _mock_report(scenario: dict[str, Any]) -> dict[str, Any]:
    """Deterministic stand-in report so the eval harness can run offline without API keys."""
    expected_status = scenario.get("expected_status", "verified")
    gaps = ["Mock mode: no live verification performed."]
    if expected_status == "insufficient_data":
        gaps.append("Missing/unverified certificate evidence for planted scenario.")
    return {
        "status": expected_status,
        "summary": f"Mock report for {scenario.get('id')} ({scenario.get('expected_category')}).",
        "findings_check": "Mock mode: tool hops were not executed.",
        "recommended_plan": [f"Remediate {scenario.get('id')}"],
        "remaining_gaps": gaps,
        "verified_cited_ids": list(scenario.get("expected_ids", [])),
        "confidence": 0.5,
    }


def _extract_cited_ids(report: dict[str, Any]) -> list[str]:
    cited: list[str] = []
    for value in (report.get("verified_cited_ids") or []):
        if value and str(value) not in cited:
            cited.append(str(value))
    for finding in report.get("findings") or []:
        for value in (finding.get("cited_ids") or []) if isinstance(finding, dict) else []:
            if value and str(value) not in cited:
                cited.append(str(value))
    return cited


def _safe_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _usage_tokens(usage: dict[str, Any]) -> tuple[int, int]:
    prompt = int(_safe_float(usage.get("prompt_tokens"), 0))
    completion = int(_safe_float(usage.get("completion_tokens"), 0))
    return prompt, completion


def _cost_usd(prompt_tokens: int, completion_tokens: int) -> float:
    in_price = _safe_float(os.environ.get("SUBQ_COST_PER_1M_INPUT"), 0.0)
    out_price = _safe_float(os.environ.get("SUBQ_COST_PER_1M_OUTPUT"), 0.0)
    return round((prompt_tokens / 1_000_000) * in_price + (completion_tokens / 1_000_000) * out_price, 6)


def evaluate_pipeline(
    dataset: OperationsDataset,
    live: bool = False,
    max_steps: int = 5,
) -> dict[str, Any]:
    """Scores agent investigations against every injected scenario's expected status and IDs."""
    scenario_results: list[dict[str, Any]] = []
    total_steps = 0
    total_prompt_tokens = 0
    total_completion_tokens = 0
    started = time.time()

    for scen in dataset.injected_scenarios:
        scen_id = str(scen.get("id"))
        expected_ids = [str(i) for i in scen.get("expected_ids", [])]
        expected_status = scen.get("expected_status", "verified")
        usage: dict[str, Any] = {}

        scenario_started = time.perf_counter()
        if live:
            finding = {
                "finding_id": f"FIND-{scen_id}",
                "category": scen.get("expected_category", "bom_cascade"),
                "summary": f"Investigate planted scenario {scen_id}.",
                "cited_ids": expected_ids[:2],
            }
            result = to_serializable(
                run_agent_investigation(
                    dataset=dataset,
                    agent_tools_module=agent_tools,
                    target_query=finding["summary"],
                    context_hint=json.dumps(finding),
                    max_steps=max_steps,
                )
            )
            report = result.get("report") or {}
            steps = int(result.get("steps_used") or 0)
            usage = result.get("usage") or {}
        else:
            report = _mock_report(scen)
            steps = 0
        latency_ms = round((time.perf_counter() - scenario_started) * 1000, 2)

        prompt_tokens, completion_tokens = _usage_tokens(usage)
        total_prompt_tokens += prompt_tokens
        total_completion_tokens += completion_tokens
        total_steps += steps

        cited_ids = _extract_cited_ids(report)
        matched_ids = [cid for cid in expected_ids if cid in cited_ids]
        recall = len(matched_ids) / len(expected_ids) if expected_ids else 1.0
        if cited_ids:
            precision = len(matched_ids) / len(cited_ids)
        else:
            precision = 1.0 if not expected_ids else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
        status_ok = report.get("status") == expected_status
        passed = status_ok and recall >= 0.75
        confidence = max(0.0, min(1.0, _safe_float(report.get("confidence", 0.5), 0.5)))

        scenario_results.append(
            {
                "scenario_id": scen_id,
                "category": scen.get("expected_category"),
                "expected_status": expected_status,
                "reported_status": report.get("status"),
                "status_ok": status_ok,
                "expected_ids_count": len(expected_ids),
                "cited_ids_count": len(cited_ids),
                "recalled_ids_count": len(matched_ids),
                "id_precision": round(precision, 4),
                "id_recall": round(recall, 4),
                "id_f1": round(f1, 4),
                "confidence": round(confidence, 4),
                "steps_count": steps,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "latency_ms": latency_ms,
                "cost_usd": _cost_usd(prompt_tokens, completion_tokens),
                "passed": passed,
            }
        )

    total = len(scenario_results)
    passed_count = sum(1 for r in scenario_results if r["passed"])
    brier = (
        round(
            sum((r["confidence"] - (1.0 if r["passed"] else 0.0)) ** 2 for r in scenario_results) / total,
            4,
        )
        if total
        else 0.0
    )
    categories: dict[str, dict[str, Any]] = {}
    for result in scenario_results:
        category = str(result.get("category") or "unknown")
        bucket = categories.setdefault(
            category, {"count": 0, "passed": 0, "f1_sum": 0.0, "confidence_sum": 0.0}
        )
        bucket["count"] += 1
        bucket["passed"] += 1 if result["passed"] else 0
        bucket["f1_sum"] += result["id_f1"]
        bucket["confidence_sum"] += result["confidence"]
    per_category = {
        category: {
            "count": bucket["count"],
            "passed": bucket["passed"],
            "pass_rate": round(bucket["passed"] / bucket["count"], 4) if bucket["count"] else 0.0,
            "avg_f1": round(bucket["f1_sum"] / bucket["count"], 4) if bucket["count"] else 0.0,
            "avg_confidence": round(bucket["confidence_sum"] / bucket["count"], 4)
            if bucket["count"]
            else 0.0,
        }
        for category, bucket in sorted(categories.items())
    }

    return {
        "mode": "live" if live else "mock",
        "offline_backend": is_offline(),
        "scenario_id": dataset.scenario_id,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_scenarios": total,
        "passed_scenarios": passed_count,
        "pass_rate": round(passed_count / total, 4) if total else 0.0,
        "status_accuracy": round(sum(1 for r in scenario_results if r["status_ok"]) / total, 4) if total else 0.0,
        "avg_id_precision": round(sum(r["id_precision"] for r in scenario_results) / total, 4) if total else 0.0,
        "avg_id_recall": round(sum(r["id_recall"] for r in scenario_results) / total, 4) if total else 0.0,
        "avg_id_f1": round(sum(r["id_f1"] for r in scenario_results) / total, 4) if total else 0.0,
        "avg_confidence": round(sum(r["confidence"] for r in scenario_results) / total, 4) if total else 0.0,
        "brier_score": brier,
        "total_steps_executed": total_steps,
        "total_prompt_tokens": total_prompt_tokens,
        "total_completion_tokens": total_completion_tokens,
        "total_cost_usd": _cost_usd(total_prompt_tokens, total_completion_tokens),
        "avg_latency_ms": round(sum(r["latency_ms"] for r in scenario_results) / total, 2) if total else 0.0,
        "execution_time_seconds": round(time.time() - started, 2),
        "per_category": per_category,
        "scenario_details": scenario_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate agent investigations against planted scenarios.")
    parser.add_argument("--dataset", type=str, default=None, help="Dataset JSON path (generated if omitted).")
    parser.add_argument("--report-out", type=str, default="data/eval_report.json")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scenario-count", type=int, default=4)
    parser.add_argument("--target-input-tokens", type=int, default=None)
    parser.add_argument("--max-steps", type=int, default=5)
    parser.add_argument("--live", action="store_true", help="Call the model instead of the offline mock.")
    parser.add_argument("--no-history", action="store_true", help="Do not append to data/eval_history.json.")
    args = parser.parse_args()

    if args.live:
        load_env_file()
        if not is_offline() and not os.environ.get("SUBQ_API_KEY") and not os.environ.get("OPENAI_API_KEY"):
            raise SystemExit("--live requires SUBQ_API_KEY in .env or environment (or set SUBQ_OFFLINE=1).")

    dataset = _load_dataset(args.dataset, args.seed, args.scenario_count, args.target_input_tokens)
    summary = evaluate_pipeline(dataset, live=args.live, max_steps=args.max_steps)

    out_path = Path(args.report_out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    if not args.no_history:
        history_entry = {
            key: summary[key]
            for key in (
                "timestamp",
                "mode",
                "offline_backend",
                "scenario_id",
                "total_scenarios",
                "passed_scenarios",
                "pass_rate",
                "status_accuracy",
                "avg_id_precision",
                "avg_id_recall",
                "avg_id_f1",
                "avg_confidence",
                "brier_score",
                "total_steps_executed",
                "total_prompt_tokens",
                "total_completion_tokens",
                "total_cost_usd",
                "avg_latency_ms",
                "execution_time_seconds",
                "per_category",
            )
        }
        append_eval_history(history_entry)

    print(
        f"[{summary['mode']}] scenarios={summary['total_scenarios']} "
        f"pass_rate={summary['pass_rate']:.0%} status_accuracy={summary['status_accuracy']:.0%} "
        f"precision={summary['avg_id_precision']:.0%} recall={summary['avg_id_recall']:.0%} "
        f"f1={summary['avg_id_f1']:.0%} brier={summary['brier_score']:.3f} "
        f"steps={summary['total_steps_executed']} tokens={summary['total_prompt_tokens'] + summary['total_completion_tokens']} "
        f"cost=${summary['total_cost_usd']:.4f} latency={summary['avg_latency_ms']:.0f}ms"
    )
    print(f"Report written to {out_path}")


if __name__ == "__main__":
    main()
