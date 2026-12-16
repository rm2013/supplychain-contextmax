from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.generate_dataset import generate_synthetic_dataset
from src import agent_tools
from src.agent_runner import run_agent_investigation
from src.env_loader import is_offline, load_env_file
from src.hitl import evaluate_hitl_gate
from src.packet_builder import build_context_packet
from src.savant_runner import run_savant_packet
from src.schemas import OperationsDataset
from src.storage import append_eval_history, to_serializable

# A scenario only counts as passed when the status is right and the cited
# evidence is both sufficiently complete and not padded with unrelated IDs.
MIN_ID_PRECISION = 0.6
MIN_ID_RECALL = 0.75

# Statuses that a human must sign off on, regardless of model confidence.
HITL_EXPECTED_STATUSES = {"insufficient_data", "conflict_confirmed"}
MAX_SWEEP_SEEDS = 10


def _load_dataset(
    path: str | None, seed: int, scenario_count: int, target_input_tokens: int | None
) -> OperationsDataset:
    if path:
        return OperationsDataset.model_validate_json(Path(path).read_text(encoding="utf-8"))
    return generate_synthetic_dataset(
        seed=seed,
        scenario_count=scenario_count,
        target_input_tokens=target_input_tokens,
        output_path=None,
    )


def _fixture_probe_report(scenario: dict[str, Any]) -> dict[str, Any]:
    """Deliberately imperfect report used by fixture-smoke mode.

    This mode exists to exercise the metric math without an API key. It echoes
    the expected status but cites only one expected ID plus a bogus one, so a
    perfect score is impossible and the harness cannot mistake itself for the
    system under test.
    """
    expected_status = scenario.get("expected_status", "verified")
    expected_ids = [str(i) for i in scenario.get("expected_ids", [])]
    cited = expected_ids[:1] + (["UNKNOWN-ID"] if expected_ids else [])
    return {
        "status": expected_status,
        "summary": f"Fixture probe for {scenario.get('id')} ({scenario.get('expected_category')}).",
        "findings_check": "Fixture-smoke mode: tools were not executed; this is not model output.",
        "recommended_plan": [
            f"Replace fixture probe with a live investigation for {scenario.get('id')}"
        ],
        "remaining_gaps": ["Fixture-smoke mode: no live verification performed."],
        "verified_cited_ids": cited,
        "confidence": 0.5,
    }


def _extract_cited_ids(report: dict[str, Any]) -> list[str]:
    cited: list[str] = []
    for value in report.get("verified_cited_ids") or []:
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
    """Accepts both chat-completions (prompt/completion) and Responses (input/output) usage."""
    prompt = int(_safe_float(usage.get("prompt_tokens", usage.get("input_tokens")), 0))
    completion = int(_safe_float(usage.get("completion_tokens", usage.get("output_tokens")), 0))
    return prompt, completion


def _cost_usd(prompt_tokens: int, completion_tokens: int) -> float:
    in_price = _safe_float(os.environ.get("SUBQ_COST_PER_1M_INPUT"), 0.0)
    out_price = _safe_float(os.environ.get("SUBQ_COST_PER_1M_OUTPUT"), 0.0)
    return round(
        (prompt_tokens / 1_000_000) * in_price + (completion_tokens / 1_000_000) * out_price,
        6,
    )


def _ratio(numerator: int, denominator: int, empty: float = 1.0) -> float:
    return (numerator / denominator) if denominator else empty


def evaluate_pipeline(
    dataset: OperationsDataset,
    live: bool = False,
    max_steps: int = 5,
) -> dict[str, Any]:
    """Scores bounded agent investigations against planted scenarios.

    The agent is never told the planted scenario's expected IDs, status, or
    category: those are used only for scoring after the investigation finishes.
    """
    scenario_results: list[dict[str, Any]] = []
    total_steps = 0
    total_prompt_tokens = 0
    total_completion_tokens = 0
    started = time.time()

    for index, scen in enumerate(dataset.injected_scenarios):
        scen_id = str(scen.get("id"))
        expected_ids = [str(i) for i in scen.get("expected_ids", [])]
        expected_status = scen.get("expected_status", "verified")
        expected_hitl = expected_status in HITL_EXPECTED_STATUSES
        usage: dict[str, Any] = {}
        tool_results: list[dict[str, Any]] = []
        hitl_required: bool | None = None
        hitl_reason = ""

        scenario_started = time.perf_counter()
        if live:
            # Neutral target: no IDs, category, or expected status.
            target_query = (
                f"Investigate operational anomaly #{index + 1} in the current dataset. "
                "Cross-check BOMs, balances, orders, and supplier/quality logs, then "
                "report what is verified and what evidence is missing."
            )
            result = to_serializable(
                run_agent_investigation(
                    dataset=dataset,
                    agent_tools_module=agent_tools,
                    target_query=target_query,
                    context_hint="",
                    max_steps=max_steps,
                )
            )
            report = result.get("report") or {}
            steps = int(result.get("steps_used") or 0)
            usage = result.get("usage") or {}
            tool_results = result.get("tool_results") or []
            hitl_required, hitl_reason = evaluate_hitl_gate(result)
        else:
            report = _fixture_probe_report(scen)
            steps = 0
            hitl_required, hitl_reason = evaluate_hitl_gate(
                {"report": report, "steps_used": 1, "tool_results": []}
            )
        latency_ms = round((time.perf_counter() - scenario_started) * 1000, 2)

        prompt_tokens, completion_tokens = _usage_tokens(usage)
        total_prompt_tokens += prompt_tokens
        total_completion_tokens += completion_tokens
        total_steps += steps

        cited_ids = _extract_cited_ids(report)
        matched_ids = [cid for cid in expected_ids if cid in cited_ids]
        recall = _ratio(len(matched_ids), len(expected_ids))
        precision = _ratio(
            len(matched_ids),
            len(cited_ids),
            empty=1.0 if not expected_ids else 0.0,
        )
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        status_ok = report.get("status") == expected_status
        passed = status_ok and precision >= MIN_ID_PRECISION and recall >= MIN_ID_RECALL
        confidence = max(0.0, min(1.0, _safe_float(report.get("confidence", 0.5), 0.5)))

        action_records: list[dict[str, Any]] = []
        for item in tool_results:
            if not isinstance(item, dict) or item.get("tool") != "propose_action":
                continue
            proposal = (item.get("result") or {}).get("proposal")
            action_records.append(proposal if isinstance(proposal, dict) else {})
        seen_proposals: set[str] = set()
        invalid_actions = 0
        duplicate_actions = 0
        for proposal in action_records:
            proposal_id = str(proposal.get("proposal_id") or "")
            if proposal_id and proposal_id in seen_proposals:
                duplicate_actions += 1
            if proposal_id:
                seen_proposals.add(proposal_id)
            try:
                quantity = float(proposal.get("quantity") or 0)
            except (TypeError, ValueError):
                quantity = 0.0
            if (
                proposal.get("action_type") not in set(agent_tools.ACTION_TYPES)
                or not str(proposal.get("sku") or "").strip()
                or quantity <= 0
                or not proposal_id
            ):
                invalid_actions += 1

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
                "hitl_expected": expected_hitl,
                "hitl_required": bool(hitl_required),
                "hitl_reason": hitl_reason,
                "action_proposals_count": len(action_records),
                "action_proposals_invalid": invalid_actions,
                "action_proposals_duplicate": duplicate_actions,
                "passed": passed,
            }
        )

    total = len(scenario_results)
    passed_count = sum(1 for r in scenario_results if r["passed"])
    brier = (
        round(
            sum((r["confidence"] - (1.0 if r["passed"] else 0.0)) ** 2 for r in scenario_results)
            / total,
            4,
        )
        if total
        else 0.0
    )
    brier_status = (
        round(
            sum((r["confidence"] - (1.0 if r["status_ok"] else 0.0)) ** 2 for r in scenario_results)
            / total,
            4,
        )
        if total
        else 0.0
    )

    hitl_expected_count = sum(1 for r in scenario_results if r["hitl_expected"])
    hitl_required_count = sum(1 for r in scenario_results if r["hitl_required"])
    hitl_false_clear = sum(
        1 for r in scenario_results if r["hitl_expected"] and not r["hitl_required"]
    )
    hitl_unexpected_review = sum(
        1 for r in scenario_results if not r["hitl_expected"] and r["hitl_required"]
    )
    action_proposals_total = sum(r["action_proposals_count"] for r in scenario_results)
    action_proposals_invalid = sum(r["action_proposals_invalid"] for r in scenario_results)
    action_proposals_duplicate = sum(r["action_proposals_duplicate"] for r in scenario_results)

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
        "mode": "live-agent" if live else "fixture-smoke",
        "harness_self_test": not live,
        "offline_backend": is_offline(),
        "scenario_id": dataset.scenario_id,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_scenarios": total,
        "passed_scenarios": passed_count,
        "pass_rate": round(passed_count / total, 4) if total else 0.0,
        "min_id_precision": MIN_ID_PRECISION,
        "min_id_recall": MIN_ID_RECALL,
        "status_accuracy": round(sum(1 for r in scenario_results if r["status_ok"]) / total, 4)
        if total
        else 0.0,
        "avg_id_precision": round(sum(r["id_precision"] for r in scenario_results) / total, 4)
        if total
        else 0.0,
        "avg_id_recall": round(sum(r["id_recall"] for r in scenario_results) / total, 4)
        if total
        else 0.0,
        "avg_id_f1": round(sum(r["id_f1"] for r in scenario_results) / total, 4) if total else 0.0,
        "avg_confidence": round(sum(r["confidence"] for r in scenario_results) / total, 4)
        if total
        else 0.0,
        "brier_score": brier,
        "brier_status": brier_status,
        "hitl_expected_count": hitl_expected_count,
        "hitl_required_count": hitl_required_count,
        "hitl_false_clear_count": hitl_false_clear,
        # Reviews outside the expected-status set are not necessarily wrong
        # (gaps or low confidence can justify them), so this is not called a
        # "false alert" - it is a cost/variance signal.
        "hitl_unexpected_review_count": hitl_unexpected_review,
        "hitl_false_clear_rate": round(hitl_false_clear / hitl_expected_count, 4)
        if hitl_expected_count
        else None,
        "action_proposals_total": action_proposals_total,
        "action_proposals_invalid": action_proposals_invalid,
        "action_proposals_duplicate": action_proposals_duplicate,
        "total_steps_executed": total_steps,
        "total_prompt_tokens": total_prompt_tokens,
        "total_completion_tokens": total_completion_tokens,
        "total_cost_usd": _cost_usd(total_prompt_tokens, total_completion_tokens),
        "avg_latency_ms": round(sum(r["latency_ms"] for r in scenario_results) / total, 2)
        if total
        else 0.0,
        "execution_time_seconds": round(time.time() - started, 2),
        "per_category": per_category,
        "scenario_details": scenario_results,
    }


def evaluate_single_pass(dataset: OperationsDataset) -> dict[str, Any]:
    """Scores Stage 1 (single-pass long-context discovery) against planted scenarios.

    Metrics are computed on the union of cited IDs across findings, plus
    category coverage and missing-evidence detection. This is the only place the
    headline long-context capability is measured.
    """
    packet = build_context_packet(dataset)
    started = time.perf_counter()
    out = run_savant_packet(packet)
    latency_ms = round((time.perf_counter() - started) * 1000, 2)

    assessment = out.get("assessment") or {}
    findings = assessment.get("findings") or []
    missing_gaps = assessment.get("missing_data_gaps") or []

    cited: list[str] = []
    for finding in findings:
        for cid in finding.get("cited_ids") or []:
            text = str(cid)
            if text and text not in cited:
                cited.append(text)

    expected: list[str] = []
    for scen in dataset.injected_scenarios:
        for cid in scen.get("expected_ids", []):
            text = str(cid)
            if text not in expected:
                expected.append(text)

    matched = [cid for cid in expected if cid in cited]
    recall = _ratio(len(matched), len(expected))
    precision = _ratio(len(matched), len(cited), empty=1.0 if not expected else 0.0)
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0

    finding_dicts = [f for f in findings if isinstance(f, dict)]

    scenario_details: list[dict[str, Any]] = []
    category_hits = 0
    missing_gap_hits = 0
    insufficient_scenarios = 0
    scenario_recalls: list[float] = []
    for scen in dataset.injected_scenarios:
        expected_ids = [str(i) for i in scen.get("expected_ids", [])]
        expected_category = str(scen.get("expected_category") or "")
        expected_status = str(scen.get("expected_status") or "")
        # A finding is linked to a scenario only when it cites one of that
        # scenario's expected records - category alone is not enough.
        linked_findings = [
            f
            for f in finding_dicts
            if any(str(cid) in expected_ids for cid in (f.get("cited_ids") or []))
        ]
        scenario_matched = [cid for cid in expected_ids if cid in cited]
        scenario_recall = _ratio(len(scenario_matched), len(expected_ids))
        scenario_recalls.append(scenario_recall)

        category_linked = any(str(f.get("category")) == expected_category for f in linked_findings)
        if category_linked:
            category_hits += 1

        gap_linked: bool | None = None
        if expected_status == "insufficient_data":
            insufficient_scenarios += 1
            gap_linked = bool(
                any(cid in str(gap) for gap in missing_gaps for cid in expected_ids)
                or any(str(f.get("category")) == "insufficient_data" for f in linked_findings)
            )
            if gap_linked:
                missing_gap_hits += 1

        scenario_details.append(
            {
                "scenario_id": scen.get("id"),
                "expected_category": expected_category,
                "expected_status": expected_status,
                "expected_ids_count": len(expected_ids),
                "matched_ids_count": len(scenario_matched),
                "id_recall": round(scenario_recall, 4),
                "category_linked": category_linked,
                "missing_gap_linked": gap_linked,
                "linked_findings": len(linked_findings),
            }
        )

    prompt_tokens, completion_tokens = _usage_tokens(out.get("usage") or {})
    return {
        "mode": "offline" if is_offline() else "live",
        "model": out.get("model"),
        "prompt_version": out.get("prompt_version"),
        "packet_chars": len(packet),
        "packet_estimated_tokens": max(1, len(packet) // 4),
        "latency_ms": latency_ms,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "findings_count": len(findings),
        "expected_scenarios": len(dataset.injected_scenarios),
        "category_hits": category_hits,
        "category_recall": round(
            _ratio(category_hits, len(dataset.injected_scenarios), empty=1.0), 4
        ),
        "missing_gap_expected": insufficient_scenarios,
        "missing_gap_hits": missing_gap_hits,
        "missing_gap_recall": round(_ratio(missing_gap_hits, insufficient_scenarios, empty=1.0), 4),
        "scenario_id_recall_mean": round(_mean(scenario_recalls), 4),
        "scenario_details": scenario_details,
        "expected_ids_count": len(expected),
        "cited_ids_count": len(cited),
        "matched_ids_count": len(matched),
        "id_precision": round(precision, 4),
        "id_recall": round(recall, 4),
        "id_f1": round(f1, 4),
        "missing_expected_ids": [cid for cid in expected if cid not in cited],
        "cited_ids": cited[:50],
        "executive_brief": str(assessment.get("executive_brief") or "")[:500],
    }


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    average = _mean(values)
    return math.sqrt(sum((value - average) ** 2 for value in values) / len(values))


def seed_sweep(
    seeds: list[int],
    scenario_count: int = 4,
    target_input_tokens: int | None = None,
    live: bool = False,
    max_steps: int = 5,
    stage1: bool = False,
) -> dict[str, Any]:
    """Runs the evaluation once per seed and reports mean/std to expose variance."""
    runs: list[dict[str, Any]] = []
    for seed in seeds:
        dataset = _load_dataset(None, seed, scenario_count, target_input_tokens)
        summary = evaluate_pipeline(dataset, live=live, max_steps=max_steps)
        entry: dict[str, Any] = {
            "seed": seed,
            "pass_rate": summary["pass_rate"],
            "avg_id_f1": summary["avg_id_f1"],
            "status_accuracy": summary["status_accuracy"],
            "hitl_false_clear_count": summary["hitl_false_clear_count"],
        }
        if stage1:
            single = evaluate_single_pass(dataset)
            entry["stage1_id_f1"] = single["id_f1"]
            entry["stage1_category_recall"] = single["category_recall"]
        runs.append(entry)

    def values(key: str) -> list[float]:
        return [float(run[key]) for run in runs if key in run]

    return {
        "seeds": seeds,
        "runs": runs,
        "pass_rate_mean": round(_mean(values("pass_rate")), 4),
        "pass_rate_std": round(_std(values("pass_rate")), 4),
        "avg_id_f1_mean": round(_mean(values("avg_id_f1")), 4),
        "avg_id_f1_std": round(_std(values("avg_id_f1")), 4),
        "status_accuracy_mean": round(_mean(values("status_accuracy")), 4),
        "status_accuracy_std": round(_std(values("status_accuracy")), 4),
        "hitl_false_clear_total": int(sum(values("hitl_false_clear_count"))),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Evaluate agent investigations and single-pass discovery against planted scenarios."
    )
    parser.add_argument(
        "--dataset", type=str, default=None, help="Dataset JSON path (generated if omitted)."
    )
    parser.add_argument("--report-out", type=str, default="data/eval_report.json")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--seeds",
        type=str,
        default=None,
        help=(
            "Comma-separated seeds for a variance sweep (generates one dataset per seed; "
            "cannot be combined with --dataset)."
        ),
    )
    parser.add_argument("--scenario-count", type=int, default=4)
    parser.add_argument("--target-input-tokens", type=int, default=None)
    parser.add_argument("--max-steps", type=int, default=5)
    parser.add_argument(
        "--live",
        action="store_true",
        help="Run the agent loop instead of the fixture-smoke self-test.",
    )
    parser.add_argument(
        "--stage1",
        action="store_true",
        help="Also evaluate single-pass long-context discovery (one full packet call).",
    )
    parser.add_argument(
        "--min-pass-rate", type=float, default=None, help="Exit nonzero below this."
    )
    parser.add_argument("--min-id-f1", type=float, default=None, help="Exit nonzero below this.")
    parser.add_argument(
        "--min-status-accuracy", type=float, default=None, help="Exit nonzero below this."
    )
    parser.add_argument(
        "--no-history", action="store_true", help="Do not append to data/eval_history.json."
    )
    args = parser.parse_args()
    sweep_seeds = (
        list(dict.fromkeys(int(value) for value in args.seeds.split(",") if value.strip()))
        if args.seeds
        else []
    )
    if sweep_seeds and args.dataset:
        parser.error("--seeds cannot be combined with --dataset")
    if len(sweep_seeds) > MAX_SWEEP_SEEDS:
        parser.error(f"--seeds accepts at most {MAX_SWEEP_SEEDS} seeds")

    if args.live:
        load_env_file()
        if (
            not is_offline()
            and not os.environ.get("SUBQ_API_KEY")
            and not os.environ.get("OPENAI_API_KEY")
        ):
            raise SystemExit(
                "--live requires SUBQ_API_KEY in .env or environment (or set SUBQ_OFFLINE=1)."
            )
    if args.stage1:
        load_env_file()
        if (
            not is_offline()
            and not os.environ.get("SUBQ_API_KEY")
            and not os.environ.get("OPENAI_API_KEY")
        ):
            raise SystemExit(
                "--stage1 requires SUBQ_API_KEY in .env or environment (or set SUBQ_OFFLINE=1)."
            )

    dataset = _load_dataset(args.dataset, args.seed, args.scenario_count, args.target_input_tokens)
    summary = evaluate_pipeline(dataset, live=args.live, max_steps=args.max_steps)
    if args.stage1:
        summary["single_pass"] = evaluate_single_pass(dataset)
    if sweep_seeds:
        summary["seed_sweep"] = seed_sweep(
            sweep_seeds,
            scenario_count=args.scenario_count,
            target_input_tokens=args.target_input_tokens,
            live=args.live,
            max_steps=args.max_steps,
            stage1=args.stage1,
        )

    out_path = Path(args.report_out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    if not args.no_history:
        history_entry = {
            key: summary[key]
            for key in (
                "timestamp",
                "mode",
                "harness_self_test",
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
                "brier_status",
                "hitl_expected_count",
                "hitl_required_count",
                "hitl_false_clear_count",
                "hitl_false_clear_rate",
                "action_proposals_total",
                "action_proposals_invalid",
                "action_proposals_duplicate",
                "total_steps_executed",
                "total_prompt_tokens",
                "total_completion_tokens",
                "total_cost_usd",
                "avg_latency_ms",
                "execution_time_seconds",
                "per_category",
            )
        }
        if "single_pass" in summary:
            history_entry["single_pass"] = {
                key: summary["single_pass"][key]
                for key in (
                    "mode",
                    "model",
                    "packet_estimated_tokens",
                    "latency_ms",
                    "findings_count",
                    "category_recall",
                    "missing_gap_recall",
                    "id_precision",
                    "id_recall",
                    "id_f1",
                )
            }
        if "seed_sweep" in summary:
            history_entry["seed_sweep"] = {
                key: summary["seed_sweep"][key]
                for key in (
                    "seeds",
                    "pass_rate_mean",
                    "pass_rate_std",
                    "avg_id_f1_mean",
                    "avg_id_f1_std",
                    "status_accuracy_mean",
                    "hitl_false_clear_total",
                )
            }
        append_eval_history(history_entry)

    print(
        f"[{summary['mode']}] scenarios={summary['total_scenarios']} "
        f"pass_rate={summary['pass_rate']:.0%} status_accuracy={summary['status_accuracy']:.0%} "
        f"precision={summary['avg_id_precision']:.0%} recall={summary['avg_id_recall']:.0%} "
        f"f1={summary['avg_id_f1']:.0%} brier={summary['brier_score']:.3f} "
        f"hitl_false_clear={summary['hitl_false_clear_count']}/{summary['hitl_expected_count']} "
        f"steps={summary['total_steps_executed']} "
        f"tokens={summary['total_prompt_tokens'] + summary['total_completion_tokens']} "
        f"cost=${summary['total_cost_usd']:.4f} latency={summary['avg_latency_ms']:.0f}ms"
    )
    if "single_pass" in summary:
        sp = summary["single_pass"]
        print(
            f"[stage1:{sp['mode']}] findings={sp['findings_count']} "
            f"packet_tokens~{sp['packet_estimated_tokens']:,} "
            f"category_recall={sp['category_recall']:.0%} missing_gap_recall={sp['missing_gap_recall']:.0%} "
            f"id_precision={sp['id_precision']:.0%} id_recall={sp['id_recall']:.0%} "
            f"f1={sp['id_f1']:.0%} latency={sp['latency_ms']:.0f}ms"
        )
    if "seed_sweep" in summary:
        sweep = summary["seed_sweep"]
        print(
            f"[seed-sweep] seeds={sweep['seeds']} "
            f"pass_rate={sweep['pass_rate_mean']:.0%}+/-{sweep['pass_rate_std']:.0%} "
            f"f1={sweep['avg_id_f1_mean']:.0%}+/-{sweep['avg_id_f1_std']:.0%} "
            f"hitl_false_clear={sweep['hitl_false_clear_total']}"
        )
    print(f"Report written to {out_path}")

    failures: list[str] = []
    if args.min_pass_rate is not None and summary["pass_rate"] < args.min_pass_rate:
        failures.append(f"pass_rate {summary['pass_rate']} < {args.min_pass_rate}")
    if args.min_id_f1 is not None and summary["avg_id_f1"] < args.min_id_f1:
        failures.append(f"avg_id_f1 {summary['avg_id_f1']} < {args.min_id_f1}")
    if (
        args.min_status_accuracy is not None
        and summary["status_accuracy"] < args.min_status_accuracy
    ):
        failures.append(
            f"status_accuracy {summary['status_accuracy']} < {args.min_status_accuracy}"
        )
    if failures:
        raise SystemExit("Eval thresholds not met: " + "; ".join(failures))


if __name__ == "__main__":
    main()
