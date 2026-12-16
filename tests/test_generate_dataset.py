from __future__ import annotations

from scripts.generate_dataset import generate_synthetic_dataset


def _estimated_tokens(dataset) -> int:
    chars = sum(
        len(entry.model_dump_json())
        for section in (dataset.items, dataset.balances, dataset.orders, dataset.logs)
        for entry in section
    )
    return max(1, chars // 4)


def test_small_token_target_is_respected():
    dataset = generate_synthetic_dataset(
        seed=42, extra_logs=400, target_input_tokens=5_000, output_path=None
    )
    estimate = _estimated_tokens(dataset)
    assert estimate < 10_000


def test_scenario_count_is_exact_with_token_target():
    dataset = generate_synthetic_dataset(
        seed=42, scenario_count=2, target_input_tokens=5_000, output_path=None
    )
    assert len(dataset.injected_scenarios) == 2


def test_as_of_date_is_configurable():
    dataset = generate_synthetic_dataset(
        seed=42, extra_logs=1, output_path=None, as_of_date="2027-03-01"
    )
    assert dataset.as_of_date == "2027-03-01"
    assert (
        generate_synthetic_dataset(seed=42, extra_logs=1, output_path=None).as_of_date
        == "2026-12-12"
    )


def test_generation_is_deterministic_for_a_seed():
    first = generate_synthetic_dataset(seed=7, extra_logs=5, output_path=None)
    second = generate_synthetic_dataset(seed=7, extra_logs=5, output_path=None)
    assert first.model_dump() == second.model_dump()
