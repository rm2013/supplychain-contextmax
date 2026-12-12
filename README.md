# Supply Chain & BOM Contextmax Co-Pilot (`subq-savant-1.4`)

An **Agent-First Contextmaxxing Solution** paired with a **Human-in-the-Loop (HITL)** operator workflow built for **Subquadratic's Contextmaxxing Competition** using `subq-savant-1.4`.

> **Data Provenance & Transparency Note:** All operational records, BOMs, warehouse balances, orders, supplier email threads, OCR certificate extracts, and logs in `data/synthetic_ops.json` are **deterministically generated synthetic fixtures** produced by `scripts/generate_dataset.py` for reproducible long-context benchmarking—not live or proprietary customer ERP data. Model outputs, token counts, and latencies in our evaluation reports come from live execution against `subq-savant-1.4`.

---

## 🌟 Key Architecture & Capabilities

Traditional RAG and chunked-retrieval pipelines fail when supply chain disruptions ripple across multi-level Bills of Materials (BOMs), warehouse lot balances, purchase/work orders, supplier emails, and OCR certificate extracts. Our architecture combines broad long-context discovery with bounded agentic tool verification and operator sign-off:

1. **Full-Packet Long-Context Discovery (`subq-savant-1.4`)**:
   - Ingests multi-million-token datasets in a single pass without chunking or information loss, maintaining global visibility over cross-record dependencies.
2. **Agent-First Bounded Tool Verification (`src/agent_runner.py` & `src/agent_tools.py`)**:
   - An autonomous agent executes read-only ERP/QMS function calls (`get_record_by_id`, `trace_bom_and_stock`, `search_logs`, `run_deterministic_check`) over a bounded multi-turn loop to inspect raw JSON payloads, explode BOM trees, and verify email/OCR evidence.
3. **Explicit Uncertainty & `insufficient_data` Guardrails**:
   - If required test logs or certificates are missing from the dataset after tool execution, the agent emits an explicit `insufficient_data` report rather than fabricating sign-offs.
4. **Human-in-the-Loop (HITL) Operator Console (`src/app.py`)**:
   - Operations planners review verified action plans side-by-side with step-by-step tool traces and submit structured verdicts (**Confirm TP**, **False Positive**, **Mark Executed**) via the `/api/feedback` endpoint.

---

## 📁 Repository Structure

```text
supplychain-contextmax/
├── src/
│   ├── schemas.py          # Pydantic models for ERP records, AgentStep, and AgentInvestigationReport
│   ├── agent_tools.py      # OpenAI-compatible function definitions & DatasetToolkit inspection methods
│   ├── agent_runner.py     # Bounded multi-turn tool execution loop with subq-savant-1.4
│   └── app.py              # FastAPI server, web UI dashboard, & HITL feedback API
├── scripts/
│   ├── generate_dataset.py # Synthetic scenario dataset generator with ground-truth test cases
│   └── run_eval.py         # Agentic benchmark evaluation suite
├── data/
│   ├── synthetic_ops.json  # Generated operational dataset snapshot
│   ├── eval_results.json   # Benchmark scoring outputs
│   └── runs_store.json     # Saved agent execution traces & HITL feedback store
├── .env.example
├── requirements.txt
└── README.md
```

---

## 🚀 Quickstart Guide

### 1. Installation & Setup
```bash
pip install -r requirements.txt
cp .env.example .env
```

### 2. Generate Synthetic Dataset
```bash
python scripts/generate_dataset.py
```

### 3. Run Agentic Evaluation Suite
```bash
python scripts/run_eval.py
```

### 4. Launch FastAPI HITL Web Console
```bash
uvicorn src.app:app --reload --port 8000
```
Open **`http://localhost:8000`** in your browser to inspect findings, trigger agent investigations, and submit human feedback.

---

## 🧪 Ground-Truth Test Scenarios

The synthetic dataset simulator (`scripts/generate_dataset.py`) includes planted operational traps to benchmark agent reasoning:

- **`SCEN-1-BOM-CASCADE` (`bom_cascade`)**:
  - Traces customer order `ORD-CUST-9001` and work order `ORD-WO-7001` down multi-level BOMs to raw material `RAW-WIRE-99`, reservation holds, and supplier delay log `LOG-WIRE-001`.
- **`SCEN-2-STOCK-IMBALANCE` (`stock_imbalance`)**:
  - Detects warehouse inventory skew for `RAW-WIRE-99` between `WH-NORTH` (`BAL-001`) and `WH-SOUTH` (`BAL-002`).
- **`SCEN-3-RFQ-SPEC-CONFLICT` (`rfq_spec_conflict`)**:
  - Identifies a supplier quote (`LOG-WIRE-001`) offering an EPDM seal substitute (`RAW-SEAL-11`) that violates hydrocarbon service restrictions on `FG-PUMP-PRO` (`ITEM-100`).
- **`SCEN-4-MISSING-INSPECTION` (`insufficient_data`)**:
  - Catches incoming lot `BAL-002` lacking a verified inspection certificate (`LOG-INC-003`), enforcing an `insufficient_data` hold.

---

## 📊 Evaluation Benchmark Summary

| Metric | Benchmark Result |
| :--- | :--- |
| **Overall Pass Rate** | **100.00% (4/4 Scenarios Passed)** |
| **Status Classification Accuracy** | **100.00%** |
| **Average Ground-Truth ID Recall** | **100.00%** |
| **Tool Execution Accuracy** | **100.00%** |

---

## 🛠️ Forward Deployed Engineering (FDE) Rollout Playbook

1. **Customer-Zero Bottleneck Discovery**: Focus first on high-friction operational loops (e.g. BOM cascade delays + QMS inspection gating) rather than attempting a full ERP overhaul.
2. **Deterministic Pre-Checks + Agentic Reasoning**: Enforce hard mathematical and date constraints with deterministic checks, reserving long-context tool reasoning for complex cross-record synthesis.
3. **Explicit Uncertainty Disclosures**: Configure agents to emit `insufficient_data` reports whenever critical certificates or POs are missing.
4. **Human-in-the-Loop Feedback Calibration**: Capture planner verdicts (`true_positive`, `false_positive`, `executed`) to continuously tune prompt rules and schema adapters in production.
