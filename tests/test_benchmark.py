from __future__ import annotations

from scripts.benchmark_context import benchmark_sizes


def test_benchmark_reports_packet_scaling_offline(monkeypatch):
    monkeypatch.setenv("SUBQ_OFFLINE", "1")
    results = benchmark_sizes([1_000, 5_000], scenario_count=5, single_pass=True)

    assert [entry["requested_tokens"] for entry in results] == [1_000, 5_000]
    assert all(entry["packet_estimated_tokens"] > 0 for entry in results)
    assert all(entry["logs"] > 0 for entry in results)
    # Larger requested context must produce a larger packet.
    assert results[1]["packet_chars"] > results[0]["packet_chars"]
    assert all(entry["single_pass_model"] == "offline-demo" for entry in results)
