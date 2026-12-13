# SubQ Savant Operations Co-Pilot & HITL Console

A three-stage supply chain operations co-pilot built for the **SubQ Contextmax** competition:

1. **Stage 1 — Detached Single-Pass Discovery (`subq-savant-1.4`):** Generates or loads a procedural multi-table operations fixture (`items`, `balances`, `orders`, `logs`, and `injected_scenarios`), builds a full context packet without chunking or RAG, and executes a background single-pass audit persisted to `data/jobs_store.json`.
2. **Stage 2 — Bounded LangGraph Verification (`max_steps=5`):** Investigates a selected single-pass finding or direct planted scenario using read-only dataset tools (`src/agent_tools.py`), records each tool hop, and grounds cited IDs against dataset records.
3. **Stage 3 — Conditional Human-in-the-Loop (HITL) Gate:** Automatically flags when human review is required (such as `insufficient_data`, remaining evidence/certificate gaps, `conflict_confirmed`, or confidence below `HITL_CONFIDENCE_THRESHOLD`) vs. optional, persists operator verdicts (`true_positive`, `false_positive`, `insufficient_data`, `executed`) to `data/runs_store.json`, and gates every drafted write action behind an explicit approve/reject decision.

Every stage also runs in **offline demo mode** (`SUBQ_OFFLINE=1`) with a deterministic backend, so the full UI, agent loop, eval harness, and tests work without an API key.

## Quick Start

1. **Install dependencies and configure `.env`:**
   - Install dependencies: `pip install -r requirements.txt pytest`
   - Copy `.env.example` to `.env` and add `SUBQ_API_KEY` (plus optional `SUBQ_BASE_URL` and `SUBQ_MODEL`). `.env` loads automatically without needing manual shell `export` commands.

2. **Generate a dataset and run the eval scoreboard:**
   - Generate fixture: `python -m scripts.generate_dataset --seed 42 --target-input-tokens 1400000 --out data/synthetic_ops.json`
   - Run evaluation: `python -m scripts.run_eval --dataset data/synthetic_ops.json --report-out data/eval_report.json` (offline mock by default; add `--live` to call the model across planted scenarios, or use `SUBQ_OFFLINE=1 ... --live` for the deterministic offline agent)
   - The scoreboard reports pass rate, status accuracy, ID precision/recall/F1, hops, tokens, latency, cost (set `SUBQ_COST_PER_1M_INPUT`/`OUTPUT` to price tokens), confidence calibration (Brier score), and per-category breakdowns. History is appended to `data/eval_history.json` (`--no-history` to skip) and surfaced in the UI and `/api/eval/history`.

3. **Run offline unit tests:**
   - Run pytest: `python -m pytest -v`

4. **Start the web console:**
   - Launch server: `uvicorn src.app:app --reload --port 8000` (or `make run`)
   - Offline demo (no API key): `SUBQ_OFFLINE=1 uvicorn src.app:app --reload --port 8000` (or `make offline`)
   - Open `http://127.0.0.1:8000` to launch a detached single-pass job, watch live progress over SSE, expand findings, run bounded LangGraph verification hops, inspect grounded IDs in the evidence viewer, approve/reject drafted actions, ask follow-ups, and log HITL verdicts.
   - Container: `make docker` (or `docker build -t supplychain-copilot . && docker run --rm -p 8000:8000 supplychain-copilot`).

## Dataset Transparency & Reproducibility

> **Note on Data Provenance:** Operational records, supplier email threads, OCR certificate extracts, and historical logs are **deterministically generated synthetic fixtures** (`scripts/generate_dataset.py`) created for reproducible long-context benchmarking and live demos—not proprietary customer ERP data.

- **Deterministic Ground Truth:** Planted scenarios (`injected_scenarios`) encode known multi-hop failure modes—BOM cascades, RFQ vs. compliance/spec conflicts, cross-warehouse stock imbalances, missing/unverified inspection records (`insufficient_data`), chronological log conflicts, and deep-tail log needles—so accuracy and record-ID recall can be measured objectively.
- **Reproducible Scale:** Any reviewer can regenerate fixtures with a fixed seed (`--seed 42`), inspect or scale token volume (`--target-input-tokens`), and verify behavior deterministically.
- **Batch / Shift Cadence:** Multi-million-token single-pass audits run asynchronously in background threads so browser disconnects never drop an in-flight job.

## Project Structure

- `src/app.py`: FastAPI entry point, `.env` loader, request-ID/latency middleware, template and static file serving
- `src/storage.py`: JSON persistence for `jobs_store.json`, `runs_store.json`, and dataset files (atomic writes, cross-process locks, bounded stores; runtime files under `data/` are gitignored and regenerable)
- `src/env_loader.py`: shared `.env` loading, SubQ API key/base URL/model resolution, offline mode, and HITL confidence threshold
- `src/guards.py`: prompt-injection detection and untrusted-data wrapping for logs, emails, OCR text, and tool output
- `src/offline_backend.py`: deterministic chat-completions stand-in used when `SUBQ_OFFLINE=1`
- `src/job_manager.py`: Detached background single-pass worker and status updates
- `src/savant_runner.py`: `subq-savant-1.4` client, JSON repair, validation, finding dedupe/ranking, and offline assessment
- `src/packet_builder.py`: Full-packet assembler, trust boundaries, injection scan, and deterministic pre-checks
- `src/agent_runner.py`: Bounded LangGraph verification runner, allow-list enforcement, ID grounding, token usage, and injection flags
- `src/agent_tools.py`: Read-only lookup, BOM/stock trace, log search, deterministic checks, and dry-run action proposals
- `src/schemas.py`: Pydantic models for dataset records, findings, assessments, and action proposals
- `src/routes/jobs.py`: `/api/jobs/single-pass`, `/api/jobs`, `/api/jobs/{job_id}`, SSE `/api/jobs/{job_id}/stream`, and `/api/runs/generate`
- `src/routes/investigations.py`: `/api/dataset`, `/api/runs/investigate`, `/api/records/{record_id}` evidence viewer, `/api/runs/{run_id}/followup`, and conditional HITL evaluation
- `src/routes/actions.py`: `/api/actions` plus approve/reject endpoints for drafted actions
- `src/routes/system.py`: `/api/health`, `/api/eval/history`, and `/api/eval/report`
- `src/routes/feedback.py`: `/api/feedback` operator sign-off persistence
- `scripts/generate_dataset.py`: Procedural supply chain dataset and planted scenario generator
- `scripts/run_eval.py`: Eval scoreboard (precision/recall/F1, hops, tokens, latency, cost, calibration, per-category, history)
- `templates/index.html`: Console UI markup (vendored Bootstrap, no CDN dependency)
- `static/styles.css`: Console dark theme styling
- `static/app.js`: SSE job progress with polling fallback, findings, hop trace, evidence viewer, action approvals, follow-up chat, eval trend, and HITL controls
- `Makefile`, `Dockerfile`, `.github/workflows/ci.yml`: Local tasks, container build, and CI (tests + mock/offline eval)
- `tests/`: Pytest unit and endpoint test suite

## Safety & Robustness

- **Untrusted data, never instructions:** Supplier emails, OCR extracts, log details, and tool output are wrapped in `<UNTRUSTED_DATA>` delimiters and scanned for injection patterns. The packet includes explicit trust boundaries and an injection scan; the agent prompt states that tool output is data only.
- **No autonomous writes:** The only write-shaped tool drafts an action with a before/after dry-run diff. It is never executed by the agent; an operator must approve or reject it, and even approval only records the decision (no ERP write in this demo).
- **Deterministic grounding:** Cited IDs are validated against dataset records, findings are deduped/ranked by severity x confidence, and HITL is mandatory when evidence gaps, conflicts, or low confidence remain.
- **Run provenance:** Jobs and runs record the dataset SHA-256, prompt version, model, and offline-mode flag; API responses carry an `X-Request-ID` and the server logs method/path/status/latency.
- **Durable state:** JSON stores use atomic writes, cross-process locks, and bounded retention; interrupted background jobs are reconciled as failed on startup.

## Demo & Submission Checklist

- **Demo Walkthrough (~2–3 min):** Show `.env` auto-loading, starting a detached single-pass job and syncing status, keeping findings collapsible above the fold while inspecting bounded LangGraph verification hops and grounded IDs, and submitting a Stage 3 HITL verdict saved in `data/runs_store.json`.
- **Pre-Publish Check:** Confirm `.env` is gitignored with no secrets committed, all unit tests pass (`python -m pytest -v`), and both your public repo and demo post are ready before submitting.
