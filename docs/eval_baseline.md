# Offline Evaluation Baseline

This is a **reproducible plumbing/policy baseline**, not evidence of live model
quality. It pins the numbers produced by the deterministic offline backend so a
future change that alters scoring, grounding, or the HITL gate shows up as a
diff instead of being lost in a gitignored history file.

- Captured: 2026-12-15
- Environment: local Linux, Python 3.14.4, `SUBQ_OFFLINE=1`
- Command:

```bash
SUBQ_OFFLINE=1 python scripts/run_eval.py \
  --live --stage1 --seeds 42,43 \
  --scenario-count 2 --max-steps 4 --no-history \
  --report-out /tmp/baseline.json
```

## Agent stage (offline policy)

| Metric | Value |
| --- | --- |
| mode | `live-agent` (offline backend) |
| scenarios | 2 |
| pass rate | 0.00 |
| status accuracy | 1.00 |
| avg ID precision | 0.2500 |
| avg ID recall | 0.3667 |
| avg ID F1 | 0.2929 |
| Brier (vs. pass) | 0.5184 |
| Brier (vs. status) | 0.0784 |
| HITL expected / required | 2 / 2 |
| HITL false clears | 0 |
| HITL reviews outside the expected set | 0 |
| action proposals / invalid / duplicate | 2 / 0 / 0 |
| tool hops | 4 |
| prompt / completion tokens | 2710 / 334 |

Per scenario:

| Scenario | Reported status | Expected | ID F1 | HITL required | Proposals |
| --- | --- | --- | --- | --- | --- |
| `SCEN-1-BOM-CASCADE` | `conflict_confirmed` | `conflict_confirmed` | 0.3636 | yes | 1 |
| `SCEN-2-RFQ-SPEC-CONFLICT` | `conflict_confirmed` | `conflict_confirmed` | 0.2222 | yes | 1 |

The zero pass rate is expected: the offline policy is a small scripted heuristic,
not a model, and it does not know which scenario is being scored. Status
accuracy is high because the policy reports `conflict_confirmed` whenever it
finds deterministic flags. ID precision/recall show that it cites plausible but
incomplete evidence. Read these numbers as "the harness and policy still behave
the same", never as model quality.

## Stage 1 single-pass (offline)

| Metric | Value |
| --- | --- |
| packet estimated tokens | 198,346 |
| findings | 2 |
| category recall | 0.50 |
| missing-gap recall | 1.00 |
| mean per-scenario ID recall | 0.4667 |
| ID precision / recall / F1 | 0.6667 / 0.5000 / 0.5714 |
| latency | 3.28 ms |

Per-scenario Stage 1 detail:

| Scenario | Expected IDs | Matched | ID recall | Category linked | Linked findings |
| --- | --- | --- | --- | --- | --- |
| `SCEN-1-BOM-CASCADE` | 5 | 3 | 0.6000 | yes | 2 |
| `SCEN-2-RFQ-SPEC-CONFLICT` | 3 | 1 | 0.3333 | no | 1 |

Offline Stage 1 findings are derived from packet pre-checks and unverified
certificate text, so they are deterministic and only exercise the scoring path.

## Multi-seed sweep

Seeds `42,43` produce identical summary metrics (`pass_rate_mean=0.0`,
`avg_id_f1_mean=0.2929`, std `0.0`). This is expected: the planted scenarios do
not vary with the seed (only filler log content does), so a zero standard
deviation here says nothing about the variance of a live model. The sweep is
useful with `--live` and a real model.

## Refreshing

Regenerate after an intentional behavior change and update this file in the same
commit:

```bash
SUBQ_OFFLINE=1 python scripts/run_eval.py --live --stage1 --seeds 42,43 \
  --scenario-count 2 --max-steps 4 --no-history --report-out /tmp/baseline.json
```
