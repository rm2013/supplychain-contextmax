# SubQ Savant Operations Co-Pilot & HITL Console

A three-stage supply chain operations co-pilot built for the **SubQ Contextmax** competition:

1. **Stage 1 — Detached Single-Pass Discovery (`subq-savant-1.4`):** Generates or loads a procedural multi-table operations fixture (`items`, `balances`, `orders`, `logs`, and `injected_scenarios`), builds a full context packet without chunking or RAG, and executes a background single-pass audit persisted to `data/jobs_store.json`.
2. **Stage 2 — Bounded LangGraph Verification (`max_steps=5`):** Investigates a selected single-pass finding or direct planted scenario using read-only dataset tools (`src/agent_tools.py`), records each tool hop, and grounds cited IDs against dataset records.
3. **Stage 3 — Conditional Human-in-the-Loop (HITL) Gate:** Automatically flags when human review is required (such as `insufficient_data`, remaining evidence/certificate gaps, or `conflict_confirmed`) vs. optional, and persists operator verdicts (`true_positive`, `false_positive`, `insufficient_data`, `executed`) to `data/runs_store.json`.

## Quick Start

1. **Install dependencies and configure `.env`:**
   - Install dependencies: `pip install -r requirements.txt pytest httpx`
   - Copy `.env.example` to `.env` and add `SUBQ_API_KEY` (plus optional `SUBQ_BASE_URL` and `SUBQ_MODEL`). `.env` loads automatically without needing manual shell `export` commands.

2. **Generate a dataset and run CLI evaluation:**
   - Generate fixture: `python -m scripts.generate_dataset --seed 42 --target-input-tokens 1400000 --out data/synthetic_ops.json`
   - Run evaluation: `python -m scripts.run_eval --dataset data/synthetic_ops.json --report-out data/eval_report.json`

3. **Run offline unit tests:**
   - Run pytest: `python -m pytest -v`

4. **Start the web console:**
   - Launch server: `uvicorn src.app:app --reload --port 8000`
   - Open `[http://127.0.0.1:8000](http://127.0.0.1:8000)` to launch a detached single-pass job, expand findings when needed, run bounded LangGraph verification hops, and log HITL verdicts.

## Dataset Transparency & Reproducibility

> **Note on Data Provenance:** Operational records, supplier email threads, OCR certificate extracts, and historical logs are **deterministically generated synthetic fixtures** (`scripts/generate_dataset.py`) created for reproducible long-context benchmarking and live demos—not proprietary customer ERP data.

- **Deterministic Ground Truth:** Planted scenarios (`injected_scenarios`) encode known multi-hop failure modes—BOM cascades, RFQ vs. compliance/spec conflicts, cross-warehouse stock imbalances, missing/unverified inspection records (`insufficient_data`), chronological log conflicts, and deep-tail log needles—so accuracy and record-ID recall can be measured objectively.
- **Reproducible Scale:** Any reviewer can regenerate fixtures with a fixed seed (`--seed 42`), inspect or scale token volume (`--target-input-tokens`), and verify behavior deterministically.
- **Batch / Shift Cadence:** Multi-million-token single-pass audits run asynchronously in background threads so browser disconnects never drop an in-flight job.

## Project Structure

- `src/app.py`: FastAPI entry point, `.env` loader, template and static file serving
- `src/storage.py`: JSON persistence for `jobs_store.json`, `runs_store.json`, and dataset files
- `src/job_manager.py`: Detached background single-pass worker and status updates
- `src/savant_runner.py`: Direct `.env` reader, `subq-savant-1.4` client, JSON repair, and validation
- `src/packet_builder.py`: Full-packet assembler and deterministic pre-checks
- `src/agent_runner.py`: Bounded LangGraph verification runner and ID grounding
- `src/agent_tools.py`: Read-only lookup, BOM/stock trace, log search, and deterministic checks
- `src/schemas.py`: Pydantic models for dataset records, findings, and assessments
- `src/routes/jobs.py`: `/api/jobs/single-pass`, `/api/jobs`, `/api/jobs/{job_id}`, and `/api/runs/generate`
- `src/routes/investigations.py`: `/api/dataset`, `/api/runs/investigate`, and conditional HITL evaluation
- `src/routes/feedback.py`: `/api/feedback` operator sign-off persistence
- `scripts/generate_dataset.py`: Procedural supply chain dataset and planted scenario generator
- `scripts/run_eval.py`: Single-pass evaluation and scenario ID-recall scorer
- `templates/index.html`: Console UI markup
- `static/styles.css`: Console dark theme styling
- `static/app.js`: Job polling, collapsible findings, hop trace, and HITL controls
- `tests/`: Pytest unit and endpoint test suite

## Demo & Submission Checklist

- **Demo Walkthrough (~2–3 min):** Show `.env` auto-loading, starting a detached single-pass job and syncing status, keeping findings collapsible above the fold while inspecting bounded LangGraph verification hops and grounded IDs, and submitting a Stage 3 HITL verdict saved in `data/runs_store.json`.
- **Pre-Publish Check:** Confirm `.env` is gitignored with no secrets committed, all unit tests pass (`python -m pytest -v`), and both your public repo and demo post are ready before submitting.
