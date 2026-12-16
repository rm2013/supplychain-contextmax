# Evaluation

This document describes what the evaluation harness measures, what it does
*not* measure, and how to reproduce a run. `scripts/run_eval.py` is the
authoritative implementation; this page explains how to read it.

The guiding rule: a number is only evidence if the system under test could
have failed. Modes that cannot fail are labeled as harness self-tests.

## 1. Evaluation modes

| Mode | Command | What actually runs | What it proves |
| --- | --- | --- | --- |
| **Fixture smoke** (default) | `python -m scripts.run_eval` | `_fixture_probe_report()` echoes the expected status but cites only one expected ID plus `UNKNOWN-ID`; no model or tool is called. `harness_self_test` is `true` and the mode is `fixture-smoke`. | Only that the metric math, matching, aggregation, and report writing are wired up. It cannot produce a perfect score by construction. |
| **Live agent** | `python -m scripts.run_eval --live` (needs a key) or `SUBQ_OFFLINE=1 ... --live` | Stage 2: the bounded LangGraph investigation runs once per planted scenario. The prompt is neutral: no expected IDs, category, or status are passed in. | Tool use, ID grounding, reported status, hop count, tokens, latency, cost, and HITL gating for the verification stage. |
| **Stage 1 single-pass** | add `--stage1` (optionally with `--live`) | One full-context packet assessment over the whole dataset. | Category coverage, cited-ID precision/recall, missing-evidence detection, packet size, and single-pass latency. |
| **Long-context benchmark** | `python scripts/benchmark_context.py --sizes 10000,100000,1000000` | Dataset generation plus packet assembly at each requested size (optionally one single-pass call per size). | Scaling behavior of the plumbing, not model quality. |

Fixture smoke is a harness unit test, not evidence of model quality.

## 2. Metrics

`evaluate_pipeline` in `scripts/run_eval.py` reports:

| Metric | Definition | Caveat |
| --- | --- | --- |
| `pass_rate` | Fraction of scenarios with correct status **and** ID precision >= 0.60 **and** ID recall >= 0.75. | Thresholds are heuristics, not statistically validated. |
| `status_accuracy` | Fraction where reported `status` equals `expected_status`. | Statuses are model self-reports. |
| `avg_id_precision` | Matched expected IDs / all cited IDs. | Penalizes over-citing; a report with no citations scores 0 when IDs were expected. |
| `avg_id_recall` | Matched expected IDs / expected IDs. | Expected IDs are never shown to the agent. |
| `avg_id_f1` | Harmonic mean of precision and recall. | Small samples make it noisy. |
| `avg_confidence` | Mean self-reported confidence. | Not calibrated by itself. |
| `brier_score` | Mean squared error of confidence vs. `passed`. | `passed` mixes status and evidence quality. |
| `brier_status` | Mean squared error of confidence vs. `status_ok`. | A cleaner, single-event calibration view. |
| `hitl_expected_count` | Scenarios whose expected status implies human review (`insufficient_data`, `conflict_confirmed`). | Proxy for "should review", not a human judgment. |
| `hitl_required_count` | Investigations the gate actually routed to review. | Includes false alerts. |
| `hitl_false_clear_count` | Expected-review scenarios the gate auto-cleared. | The safety-critical number; should be 0. |
| `hitl_unexpected_review_count` | Non-review scenarios the gate routed to review. | Not necessarily a false alert: gaps or low confidence can justify review; it is a cost/variance signal. |
| `hitl_false_clear_rate` | `false_clear / expected_review`, or `null` if none expected. | |
| `total_steps_executed` | Tool hops across scenarios. | Bounded by `--max-steps`. |
| `total_prompt_tokens`, `total_completion_tokens` | Provider-reported usage (offline estimates are synthetic). | |
| `total_cost_usd` | Tokens x `SUBQ_COST_PER_1M_*` pricing. | Zero unless pricing is configured. |
| `avg_latency_ms` | Wall time per investigation, including tools. | |
| `per_category` | Count, pass rate, average F1 and confidence per planted category. | One scenario is a large fraction of a small run. |

`evaluate_single_pass` reports `packet_estimated_tokens`, `findings_count`,
`category_recall`, `missing_gap_recall`, `id_precision`, `id_recall`, `id_f1`,
`missing_expected_ids`, token usage, and latency. ID scoring is computed on the
union of cited IDs across findings, not per finding, so it measures coverage
rather than finding-level precision.

### HITL false-clear

The gate is evaluated with `src/hitl.py:evaluate_hitl_gate`. The harness treats
`insufficient_data` and `conflict_confirmed` as scenarios that require review,
then records whether the gate agreed. This is an expected-status proxy: a real
false-clear audit would compare against an operator's later judgment. The
related safety question - "did a report claim `verified` with no grounded
evidence?" - is handled inside the gate itself (missing confidence, missing
grounded IDs, failed tool hops, and zero hops all require review).

## 3. Reproducing a run

Use a fixed seed and the same dataset for comparisons:

```bash
# Generate a deterministic fixture.
python -m scripts.generate_dataset --seed 42 --target-input-tokens 1400000 \
  --out data/synthetic_ops.json

# Fixture smoke (metric plumbing only).
python -m scripts.run_eval --dataset data/synthetic_ops.json --no-history

# Live agent with a real model.
python -m scripts.run_eval --dataset data/synthetic_ops.json --live \
  --scenario-count 4 --max-steps 5 --report-out data/eval_report.json

# Deterministic offline backend (no API key), including Stage 1.
SUBQ_OFFLINE=1 python -m scripts.run_eval --dataset data/synthetic_ops.json \
  --live --stage1 --scenario-count 4 --max-steps 5 --no-history

# Context scaling benchmark.
SUBQ_OFFLINE=1 python scripts/benchmark_context.py \
  --sizes 10000,100000,1000000 --single-pass
```

Notes:

- `--no-history` avoids appending to the gitignored `data/eval_history.json`.
- Record `scenario_id`, the dataset hash, seed, scenario count, and `max_steps`
  with any quoted result.
- Cost is only meaningful when pricing variables are set.
- Use `--min-pass-rate`, `--min-id-f1`, and `--min-status-accuracy` to make a
  run exit nonzero below a threshold (for live runs, not for fixture smoke).
- `--seeds 42,43,44` runs a variance sweep and reports mean/std per metric.
  The committed offline baseline lives in `docs/eval_baseline.md`. Live cost
  scales linearly with the number of seeds (at most 10 are accepted), and the
  top-level Stage 1 block still covers only `--seed`; per-seed Stage 1 values
  are inside `seed_sweep.runs`.

## 4. Ground-truth handling

Expected IDs, categories, and statuses are used **only after** a run finishes,
for scoring. The live-agent target is a neutral description of an anomaly;
`injected_scenarios` are not included in the agent prompt. The operator UI
(`GET /api/dataset`) does display planted scenarios so a human can trigger one,
but the model does not receive that payload.

Earlier revisions leaked expected IDs into the prompt; that contamination has
been removed. If you extend the harness, keep the rule: anything derived from
`injected_scenarios` must not enter `target_query` or `context_hint`.

## 5. Known limitations

- **Small sample.** Four or five planted scenarios give coarse, high-variance
  numbers; do not read a 25% difference as significant.
- **Self-reported confidence.** There is no calibration step; Brier scores
  measure the model's own claim.
- **Offline backend is a policy, not a model.** It is deterministic and useful
  for demos and CI, but it says nothing about live model quality.
- **Stage 1 scoring is aggregate.** Union-of-IDs scoring can hide a wrong
  finding that happens to cite the right record.
- History is gitignored; the committed baseline is a point-in-time offline
  reference (`docs/eval_baseline.md`), not a live-model record.
- **No end-to-end prompt-injection scenario** in the harness; the guards have
  unit tests only.
- **No live-model CI.** CI exercises fixture smoke, the offline backend, and a
  small benchmark, because there is no API key in CI.
- **No full 4M-token run in CI.** That is a manual, provider-limit-dependent
  benchmark; use the benchmark script and record the hardware/provider limit.

## 6. Reading the scoreboard

```bash
python -m scripts.run_eval --help
```

The console line prints mode, scenario count, pass rate, status accuracy,
precision/recall/F1, Brier, HITL false-clears, steps, tokens, cost, and latency.
With `--stage1` it prints a second line for the single-pass stage. The JSON
report adds `per_category`, `scenario_details`, and `single_pass`. Start with
`scenario_details` when a number looks wrong.
