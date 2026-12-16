# Architecture

This document describes how the SubQ Savant Operations Co-Pilot is put
together: the FastAPI app, the JSON-backed state, the background single-pass
job, the bounded LangGraph verification loop, the offline backend, and the
human-in-the-loop (HITL) gate.

The code is the authoritative source. File references below point at the
current layout; behavior that is described as "designed" may still be under
active hardening.

## System overview

```mermaid
flowchart LR
    UI["Browser console<br/>templates/index.html + static/app.js"]
    API["FastAPI app<br/>src/app.py"]
    ROUTES["Routes<br/>jobs · investigations · actions · system · feedback"]
    JM["Job manager<br/>in-process worker pool"]
    PB["Packet builder<br/>src/packet_builder.py"]
    SR["Savant runner<br/>single-pass assessment"]
    LG["LangGraph bounded<br/>verification loop"]
    AT["Read-only tools<br/>src/agent_tools.py"]
    HG["HITL gate<br/>src/hitl.py"]
    LIVE["SubQ API<br/>subq-savant-1.4"]
    OFF["Offline backend<br/>src/offline_backend.py"]
    DS[("dataset JSON")]
    JS[("jobs store")]
    RS[("runs store")]
    AS[("actions store")]
    EH[("eval history")]

    UI -->|"HTTP / SSE"| API
    API --> ROUTES
    ROUTES --> JM
    ROUTES --> LG
    ROUTES --> AS
    ROUTES --> RS
    ROUTES --> EH
    JM --> PB
    JM --> SR
    PB --> DS
    SR --> LIVE
    SR --> OFF
    JM --> JS
    JM --> RS
    LG --> AT
    LG --> HG
    AT --> DS
    LG --> LIVE
    LG --> OFF
    HG --> RS
```

## Components

| Component | Location | Responsibility |
| --- | --- | --- |
| FastAPI app | `src/app.py` | App/lifespan, request-ID and latency middleware, optional token auth/rate limits/body-size limits, static and template serving |
| Jobs routes | `src/routes/jobs.py` | Start/cancel single-pass jobs, list/fetch jobs, SSE progress stream, synchronous dataset regeneration |
| Investigation routes | `src/routes/investigations.py` | Dataset metadata, bounded agent investigation, run history/detail, evidence viewer, follow-up runs |
| Action routes | `src/routes/actions.py` | List/fetch drafted actions and record approve/reject decisions |
| System routes | `src/routes/system.py` | Health, in-process metrics, eval history, latest eval report |
| Feedback routes | `src/routes/feedback.py` | Persist and read operator HITL verdicts |
| Storage | `src/storage.py` | JSON persistence, atomic writes, cross-process locks, bounded stores, dataset helpers |
| Job manager | `src/job_manager.py` | Background single-pass worker: dataset, packet, model call, job/run records |
| Savant runner | `src/savant_runner.py` | Stage 1 prompt, live/offline call, JSON repair, Pydantic validation, finding dedupe/ranking |
| Packet builder | `src/packet_builder.py` | Serialize the whole dataset into one context packet; trust boundaries, injection scan, deterministic pre-checks |
| Agent runner | `src/agent_runner.py` | LangGraph state machine, tool allow-list, bounded hops, ID grounding, usage accounting |
| Agent tools | `src/agent_tools.py` | Read-only record lookup, BOM/stock trace, log search, deterministic checks, dry-run action proposals |
| HITL gate | `src/hitl.py` | Rules that decide whether an investigation needs human review |
| Guards | `src/guards.py` | Heuristic prompt-injection scanning and `<UNTRUSTED_DATA>` wrapping |
| Offline backend | `src/offline_backend.py` | Deterministic chat-completions stand-in used when `SUBQ_OFFLINE=1` |
| Env loader | `src/env_loader.py` | `.env` loading and resolution of API key, base URL, model, offline mode, thresholds |
| Schemas | `src/schemas.py` | Pydantic models for dataset records, findings, reports, and action proposals |
| Dataset generator | `scripts/generate_dataset.py` | Deterministic synthetic operations fixture with planted scenarios |
| Eval harness | `scripts/run_eval.py` | Scores investigations against planted scenarios and writes history/report |

## Data model

The dataset (`OperationsDataset` in `src/schemas.py`) is a single JSON document
with `items` (including multi-level BOM components), `balances`, `orders`,
`logs` (with optional supplier email threads and OCR certificate text),
`injected_scenarios` (ground truth for evaluation), and an `as_of_date`.

The dataset is deliberately small in record *types* and large in record
*volume*: filler logs let the generator scale the packet to millions of tokens
so the single-pass stage can be exercised against a long context.

## End-to-end data flow

### Stage 1 - detached single-pass discovery

1. `POST /api/jobs/single-pass` validates the request, writes a `queued` job
   record to `jobs_store.json`, and submits the work to the in-process worker
   pool (`src/job_manager.py`).
2. The worker optionally regenerates the dataset (writing
   `data/synthetic_dataset.json`), records provenance (dataset SHA-256, prompt
   version, model, offline flag), and builds the full packet.
3. `src/savant_runner.py` sends the packet to the SubQ API (or the offline
   backend), repairs common JSON defects, validates the result into
   `SavantAssessment`, and dedupes/ranks findings by severity x confidence.
4. The job record is updated with phase/progress/usage/assessment, and a run
   record is appended to `runs_store.json`.
5. The browser follows progress over SSE (`/api/jobs/{job_id}/stream`) or falls
   back to polling `/api/jobs`. Because the work is in a background thread, a
   browser disconnect does not cancel it.

### Stage 2 - bounded LangGraph verification

1. `POST /api/runs/investigate` loads the current dataset and builds a target
   query plus context hint from a finding or planted scenario.
2. `src/agent_runner.py` compiles a `StateGraph` with three nodes:
   `agent_step` (model call with tool schemas), `run_tools` (allow-listed,
   read-only dispatch), and `finalize_report` (JSON synthesis).
3. The loop is bounded by `max_steps` (route-level clamp 1-10, default 5). Each
   tool hop is recorded with arguments, a result preview, and an injection-risk
   flag.
4. `finalize_report` asks for a structured `AgentInvestigationReport`, then
   filters `verified_cited_ids` to IDs that actually exist in the dataset.
5. The route evaluates the HITL gate, extracts any drafted action proposals into
   `actions_store.json`, and appends the run (including provenance and latency)
   to `runs_store.json`.
6. A follow-up (`POST /api/runs/{run_id}/followup`) runs the same bounded loop
   with the parent report as context and links the new run to its parent.

### Stage 3 - conditional HITL

1. The gate (`src/hitl.py`, applied in `src/routes/investigations.py`) decides
   whether human review is required: insufficient evidence, remaining gaps,
   confirmed conflict, failed tool hops, missing confidence, ungrounded
   citations, or confidence below `HITL_CONFIDENCE_THRESHOLD`. It is
   fail-closed: anything unrecognized requires review.
2. The operator submits a verdict through `POST /api/feedback`
   (`true_positive`, `false_positive`, `insufficient_data`, `executed`), stored
   in the `feedback_records` section of `runs_store.json`.
3. Drafted actions are approved or rejected through the action routes. Approval
   only records the decision; there is no ERP write in this repository.

## Trust boundaries

Untrusted content includes supplier emails, OCR certificate extracts, free-text
log details, tool output, and all model output.

- `src/guards.py` scans for instruction-like patterns and wraps email/OCR text
  in `<UNTRUSTED_DATA>` delimiters, escaping forged delimiters. This is a
  heuristic defense, not a guarantee.
- The packet includes an explicit trust-boundary section and an injection scan
  summary. The agent system prompt states that tool output is data, never
  instructions.
- Tool calls are restricted to a schema-declared allow-list.
- Model output is parsed into Pydantic models; cited IDs are grounded against
  the dataset, and IDs merely observed in tool output are reported separately
  (`observed_ids`) rather than promoted to verified citations.
- Write-shaped behavior is limited to `propose_action`, which returns a dry-run
  diff and never executes. A human must approve or reject it.

## Persistence and concurrency

State is stored as JSON files under `data/` (all gitignored and regenerable):

| File | Contents | Bound |
| --- | --- | --- |
| `synthetic_dataset.json` | Current dataset snapshot | None (size follows the token budget) |
| `dataset_snapshots/<sha>.json` | Content-addressed copies for run auditability | 3 newest |
| `jobs_store.json` | Job status, phase, assessment, provenance | 500 newest jobs |
| `runs_store.json` | Investigation runs and operator feedback records | 500 runs + 500 feedback |
| `actions_store.json` | Drafted actions and decisions | 200 newest |
| `eval_history.json` | Compact eval summaries | 100 newest |
| `eval_report.json` | Latest full eval report | Overwritten |

Writes go through a temporary file plus `os.replace` so readers never see
partial JSON. Writers take a per-store thread lock and, on POSIX, an advisory
`flock` on a sidecar `.lock` file. Stores are trimmed to their newest records.
This is a deliberate single-node design; it is not a database and does not
provide multi-tenancy.

## Offline backend

When `SUBQ_OFFLINE=1`, model calls are replaced by
`src/offline_backend.py`:

- The agent path replays a small scripted policy over the read-only tools
  (run deterministic checks, trace a SKU, look up cited IDs, optionally draft an
  action), so the full LangGraph loop, grounding, HITL gate, and UI still work.
- The single-pass path derives findings from packet pre-checks and unverified
  certificate text (`_offline_packet_assessment` in `src/savant_runner.py`).

Offline output is deterministic and useful for demos, tests, and CI. It says
nothing about live model quality.

## Deployment shape

- Single Uvicorn process by default; the Docker image runs as an unprivileged
  user (`uid 10001`) on `python:3.12-slim-bookworm`.
- No CDN dependency: Bootstrap is vendored under `static/vendor/`.
- Optional `CONSOLE_API_TOKEN` authentication, per-client rate limits, and body
  size limits are controlled by environment variables (see
  `docs/operations.md`).
- Background jobs are in-process. See the limitation note in
  `docs/operations.md` before scaling to multiple processes.

## Known limitations

- No durable job queue or retry: an in-flight job is lost on restart and is
  reconciled to `failed` after its lease expires.
- JSON stores are single-node and bounded by record count, not disk size.
- The prompt-injection guard is pattern-based.
- The model can be wrong; HITL is a safety net, not a proof.
- There is no real ERP integration or autonomous write path by design.
- Evaluation coverage is described honestly in `docs/evaluation.md`; the
  long-context single-pass stage has an eval mode and a benchmark harness, but
  full 4M-token runs are not part of CI.
