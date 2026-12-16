"""Long-context packet benchmark.

Measures packet assembly and (optionally) a single-pass call at increasing
context sizes, so the headline 4M-context claim is backed by numbers instead
of an untested badge. Full-size runs are intentionally not part of CI; use a
small size there.
"""

from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.generate_dataset import generate_synthetic_dataset
from src.env_loader import is_offline
from src.packet_builder import build_context_packet
from src.savant_runner import run_savant_packet


def _max_rss_mb() -> float | None:
    try:
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except (AttributeError, OSError):
        return None


def benchmark_sizes(
    sizes: list[int],
    seed: int = 42,
    scenario_count: int = 5,
    single_pass: bool = False,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for size in sizes:
        started = time.perf_counter()
        dataset = generate_synthetic_dataset(
            seed=seed,
            scenario_count=scenario_count,
            target_input_tokens=size,
            output_path=None,
        )
        generation_ms = round((time.perf_counter() - started) * 1000, 2)

        started = time.perf_counter()
        packet = build_context_packet(dataset)
        packet_ms = round((time.perf_counter() - started) * 1000, 2)

        entry: dict[str, Any] = {
            "requested_tokens": size,
            "logs": len(dataset.logs),
            "records": (
                len(dataset.items) + len(dataset.balances) + len(dataset.orders) + len(dataset.logs)
            ),
            "generation_ms": generation_ms,
            "packet_ms": packet_ms,
            "packet_chars": len(packet),
            "packet_estimated_tokens": max(1, len(packet) // 4),
            "max_rss_mb": _max_rss_mb(),
        }
        if single_pass:
            started = time.perf_counter()
            output = run_savant_packet(packet)
            entry["single_pass_ms"] = round((time.perf_counter() - started) * 1000, 2)
            entry["single_pass_model"] = output.get("model")
            entry["single_pass_findings"] = len(
                (output.get("assessment") or {}).get("findings") or []
            )
        results.append(entry)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark long-context packet assembly.")
    parser.add_argument("--sizes", type=str, default="10000,100000,1000000")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scenario-count", type=int, default=5)
    parser.add_argument(
        "--single-pass",
        action="store_true",
        help="Also run one single-pass analysis per size (offline mode is free).",
    )
    parser.add_argument("--report-out", type=str, default="data/benchmark_report.json")
    args = parser.parse_args()

    sizes = [int(value) for value in args.sizes.split(",") if value.strip()]
    results = benchmark_sizes(
        sizes, seed=args.seed, scenario_count=args.scenario_count, single_pass=args.single_pass
    )

    report = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "offline_backend": is_offline(),
        "results": results,
    }
    out_path = Path(args.report_out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    for entry in results:
        line = (
            f"requested={entry['requested_tokens']:>9,} "
            f"logs={entry['logs']:>7,} packet~{entry['packet_estimated_tokens']:>9,} tok "
            f"build={entry['packet_ms']:>8.0f}ms rss={entry['max_rss_mb']}MB"
        )
        if "single_pass_ms" in entry:
            line += (
                f" single_pass={entry['single_pass_ms']:.0f}ms "
                f"findings={entry['single_pass_findings']}"
            )
        print(line)
    print(f"Report written to {out_path}")


if __name__ == "__main__":
    main()
