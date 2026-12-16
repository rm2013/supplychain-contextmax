# SubQ Savant Operations Co-Pilot & HITL Console

A three-stage supply chain operations co-pilot built for the **SubQ Contextmax** competition:

1. **Stage 1 - Detached Single-Pass Discovery (`subq-savant-1.4`):** Generates or loads a procedural multi-table operations fixture (`items`, `balances`, `orders`, `logs`, and `injected_scenarios`), builds a full context packet without chunking or RAG, and executes a background single-pass audit persisted to `data/jobs_store.json`.
2. **Stage 2 - Bounded LangGraph Verification (`max_steps=5`):** Investigates a selected single-pass finding or planted scenario using read-only dataset tools (`src/agent_tools.py`), records every tool hop, and grounds cited IDs against dataset records. IDs merely observed in tool output are reported separately from the model's verified citations.
3. **Stage 3 - Conditional Human-in-the-Loop (HITL) Gate:** Routes to human review when evidence is insufficient, gaps remain, a conflict is confirmed, tool hops failed, no grounded IDs support a "verified" claim, confidence is missing, or confidence is below `HITL_CONFIDENCE_THRESHOLD`. It is fail-closed. Operator verdicts (`true_positive`, `false_positive`, `insufficient_data`, `executed`) are persisted and readable, and every drafted write action is gated behind an explicit approve/reject decision with an enforced state machine.

Every stage also runs in **offline demo mode** (`SUBQ_OFFLINE=1`) with a deterministic backend, so the full UI, agent loop, eval harness, and tests work without an API key.

## Quick Start

1. **Install dependencies and configure `.env`:**
   - `make install-dev` (or `pip install -r requirements.txt -r requirements-dev.txt`)
   - `cp .env.example .env` and add `SUBQ_API_KEY` (plus optional `SUBQ_BASE_URL` and `SUBQ_MODEL`). `.env` loads automatically.

2. **Run the tests and quality gates:**
   - `make test` (pytest), `make lint` (ruff), `make typecheck` (mypy), `make coverage`

3. **Generate a dataset and run evaluation:**
   - `make dataset` or `python -m scripts.generate_dataset --seed 42 --target-input-tokens 1400000 --out data/synthetic_ops.json`
   - `make eval` - fixture-smoke harness self-test (not model evidence)
   - `make eval-offline` - deterministic offline agent + Stage 1 single-pass scoring
   - `make eval-live` - real model agent + Stage 1 scoring (needs a key)
   - Reports include pass rate, status accuracy, ID precision/recall/F1, hops, tokens, latency, cost, Brier scores, HITL false-clear counts, per-category breakdowns, and Stage 1 metrics. History is appended to `data/eval_history.json` and surfaced in the UI and `/api/eval/history`.

4. **Benchmark long-context scaling:**
   - `make benchmark` (defaults to ~1M tokens) or `python scripts/benchmark_context.py --sizes 10000,100000,1000000 --single-pass`
   - Measures dataset generation, packet assembly, RSS, and optional single-pass latency. Full-size runs depend on the deployed provider limit; the app's request cap is `CONSOLE_MAX_TARGET_INPUT_TOKENS` (default 4M).

5. **Start the web console:**
   - `make run` or `uvicorn src.app:app --reload --port 8000`
   - Offline demo: `make offline` (`SUBQ_OFFLINE=1`)
   - Open `http://127.0.0.1:8000`: launch a detached single-pass job, watch SSE progress, expand findings, run bounded verification, inspect grounded IDs, approve/reject actions, ask follow-ups, browse run history, and log HITL verdicts.
   - Container: `make docker`.

## Access, Limits & Deployment

- **Auth:** With no token configured, only loopback clients may call the API. Set `CONSOLE_API_TOKEN` for remote/Docker access. The browser console accepts `/?token=<token>` once, stores it in a `console_token` cookie, and strips it from the URL. Programmatic clients can send `X-API-Token`, `Authorization: Bearer`, or the cookie; SSE can use `?token=`.
- **Limits:** Per-client rate limits (`CONSOLE_RATE_LIMIT_PER_MINUTE=120`, expensive endpoints `20`), a `CONSOLE_MAX_BODY_BYTES=1048576` body cap, and input caps for dataset generation.
- **Jobs:** Background jobs run in a bounded in-process pool (`CONSOLE_JOB_WORKERS=2`), support cancellation, and use heartbeat leases so a second worker does not kill a sibling's running job at startup. They are **not durable**: a restart loses in-flight work and expired leases are reconciled to `failed`.
- **Observability:** `X-Request-ID` on every response, method/path/status/latency logs, JSON logging via `LOG_FORMAT=json`, and `GET /api/metrics` for request counts, errors, latency, memory, and effective security settings.
- **Persistence:** JSON stores with atomic writes, cross-process locks, bounded retention, and corrupt-file quarantine (`.corrupt`). This is a single-node design, not a database.

## Project Structure

- `src/app.py`: FastAPI entry point, security/limit middleware, request-ID/latency logging, metrics, static/template serving
- `src/security.py`: token auth, loopback-only default, rate limiting, body-size limits
- `src/metrics.py`, `src/logging_config.py`: in-process metrics and text/JSON logging
- `src/hitl.py`: shared fail-closed HITL gate used by the API and eval harness
- `src/storage.py`: JSON persistence, atomic writes, locks, bounded stores, dataset helpers, cached summaries
- `src/env_loader.py`: `.env` loading and SubQ/offline/threshold/retry settings
- `src/guards.py`: normalized prompt-injection scanning and untrusted-data wrapping
- `src/offline_backend.py`: deterministic chat-completions stand-in for offline mode
- `src/job_manager.py`: bounded background worker pool, cancellation, heartbeats, single-pass job
- `src/savant_runner.py`: `subq-savant-1.4` client, JSON repair/validation, finding dedupe/ranking, offline assessment
- `src/packet_builder.py`: full-packet assembly, trust boundaries, injection scan, deterministic pre-checks (stock, overdue, expiry, BOM shortages)
- `src/agent_runner.py`: bounded LangGraph runner, tool allow-list, grounding, observed-vs-verified IDs, token usage, retries
- `src/agent_tools.py`: read-only lookup, multi-level BOM/stock trace, log search, deterministic checks, dry-run actions
- `src/schemas.py`: Pydantic models for dataset records, findings, assessments, reports, and actions
- `src/routes/`: jobs (start/list/get/cancel/SSE/generate), investigations (dataset/investigate/run history/evidence/follow-up), actions (list/get/approve/reject), system (health/metrics/eval), feedback (submit/list)
- `scripts/generate_dataset.py`: deterministic fixture and planted-scenario generator
- `scripts/run_eval.py`: honest eval harness (fixture smoke, live agent, Stage 1, HITL metrics, thresholds)
- `scripts/benchmark_context.py`: long-context packet benchmark
- `templates/index.html`, `static/app.js`, `static/styles.css`: console UI (vendored Bootstrap, no CDN, CSP, no inline handlers)
- `docs/`: architecture, operations runbook, evaluation methodology, schema mapping
- `tests/`: pytest unit, endpoint, and regression suite
- `Makefile`, `Dockerfile`, `.github/workflows/ci.yml`, `pyproject.toml`: tasks, container, CI (3.12/3.13, ruff, mypy, coverage gate, offline evals, benchmark), tooling config

## Dataset Transparency & Reproducibility

> **Data provenance:** Operational records, supplier email threads, OCR certificate extracts, and historical logs are **deterministically generated synthetic fixtures** (`scripts/generate_dataset.py`) for reproducible long-context benchmarking and demos - not proprietary customer ERP data.

- **Deterministic ground truth:** Planted scenarios encode known multi-hop failure modes - BOM cascades, RFQ vs. compliance/spec conflicts, cross-warehouse stock imbalances, missing/unverified inspection records, chronological log conflicts, and a deep-tail log needle - so accuracy and record-ID recall can be measured objectively.
- **Reproducible scale:** Regenerate fixtures with a fixed seed, scale the token target, and pin the as-of date. The target is honored by the generator; the provider's context limit is the real ceiling.
- **Ground truth is never sent to the agent:** Evaluation scores against `injected_scenarios` only after a run. The UI shows them to the human operator.

## Safety & Robustness

- **Untrusted data, never instructions:** Log details, supplier emails, OCR extracts, and tool output are wrapped in `<UNTRUSTED_DATA>` delimiters. Delimiter variants are neutralized case-insensitively, hidden/bidi characters are stripped before scanning, and instruction-like text is flagged. This is a heuristic defense, not a guarantee.
- **No autonomous writes:** The only write-shaped tool drafts an action with a before/after dry-run diff. The agent never executes it; an operator must approve or reject, and even approval only records the decision (no ERP write in this demo). Approved actions cannot be re-decided.
- **Fail-closed HITL:** Missing confidence, missing grounded evidence, failed hops, or zero hops force review instead of auto-clearing.
- **Deterministic grounding:** Cited IDs are validated against dataset records, findings are deduped/ranked, and observed IDs are never promoted to verified ones.
- **Run provenance:** Jobs and runs record the dataset SHA-256, prompt version, model, and offline-mode flag. The three newest datasets are snapshotted under `data/dataset_snapshots/`, and the evidence viewer resolves a run's IDs against its own snapshot when available. API responses carry `X-Request-ID`.
- **Durable state within a process:** Atomic writes, cross-process locks, bounded retention, corrupt-store quarantine, heartbeats, and lease-based reconciliation.

## Known Limitations

- Jobs are in-process and not durable across restarts; horizontal scaling is out of scope.
- JSON stores are single-node and bounded by record count, not bytes.
- Dataset snapshots are bounded to the three newest versions; older run citations fall back to the current dataset.
- The injection guard is pattern-based; there is no end-to-end injection eval.
- Eval samples are small and the offline backend is a policy, not a model.
- The image has not been validated against a real ERP or a production identity provider.

## Documentation

- `docs/architecture.md` - components, data flow, trust boundaries, persistence
- `docs/operations.md` - configuration, Docker, health, backup, troubleshooting
- `docs/evaluation.md` - modes, metrics, ground-truth handling, limitations
- `docs/eval_baseline.md` - committed offline baseline and how to refresh it
- `docs/schema_mapping.md` - ERP-to-dataset mapping guide for Forward Deployed Engineers

## Demo & Submission Checklist

- **Demo walkthrough (~2-3 min):** show `.env` auto-loading, start a detached single-pass job and watch SSE, expand a finding, run bounded verification, inspect grounded IDs, approve/reject a drafted action, submit a HITL verdict, and open run history.
- **Pre-publish check:** `.env` is gitignored with no secrets committed, `make test lint typecheck coverage` passes, the offline eval and benchmark run, and the repo and demo post are ready.
