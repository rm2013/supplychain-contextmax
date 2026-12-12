# Supply Chain & BOM Contextmax Co-Pilot (`subq-savant-1.4`)

An evaluation harness, single-pass long-context auditor, and FastAPI operator console built for **Subquadratic's Contextmaxxing Competition** using `subq-savant-1.4`.

> **Data Provenance Note:** All operational records, BOMs, warehouse balances, orders, supplier email threads, OCR certificate extracts, Slack notes, and long-tail ERP logs in the generated fixtures are **deterministically generated synthetic data** created by `scripts/generate_dataset.py` for reproducible long-context benchmarking and stress-testing—not live or proprietary customer ERP data. All model outputs, token counts, and latencies below come from live API calls to `subq-savant-1.4`.

---

## Why Single-Pass Long Context (`subq-savant-1.4`)

In discrete manufacturing, operational blockers rarely sit in a single table or log entry:
- **Multi-hop BOM & schedule cascades:** A customer order (`ORD-CUST-9001`) and build work order (`ORD-WO-7001`) depend on a subassembly (`ITM-SUB-20`), which consumes a raw material (`ITM-RAW-99`) whose stock is reserved (`BAL-003`) and whose delivery has slipped.
- **Cross-record policy & spec conflicts:** A lower-cost, faster RFQ quote (`LOG-RFQ-002` on `RAW-SEAL-11` / EPDM) can conflict with item compliance or operating/fluid constraints (`ITM-RAW-11` / `FG-PUMP-PRO`).
- **Chronological supersession & unstructured evidence:** Newer supplier emails or incident updates can supersede earlier expedite notes, while OCR scans of certificates of analysis (COAs) or Slack escalations may contain low-confidence or unverified details.
- **Deep-tail recall & explicit uncertainty (`insufficient_data`):** Key delays or missing compliance/master-data records can appear deep in a long log stream or be absent altogether; rather than guessing, the output schema (`SavantAssessment`) requires structured findings, exact `cited_ids`, and `missing_data_gaps`.

---

## System Architecture

1. **Schemas (`src/schemas.py`):** Defines Pydantic models for `ItemRecord` (with `BomComponent` trees and alternate SKUs), `InventoryBalance`, `OrderRecord`, `SupplierQualityLog` (including optional `supplier_email_thread` and `ocr_extracted_cert`), `OperationsDataset`, and `SavantAssessment` (`executive_brief`, `findings`, `missing_data_gaps`).
2. **Deterministic Pre-Checks & Packet Assembly (`src/packet_builder.py`):** Runs `compute_deterministic_flags()` for exact arithmetic/date checks (such as negative available stock and past-due/ETA items) and assembles all sections—items/BOMs, balances, orders, and formatted supplier/quality logs—into a single text packet without chunking or RAG retrieval.
3. **Single-Pass Savant Runner (`src/savant_runner.py`):** Sends the assembled packet to `subq-savant-1.4` via the OpenAI-compatible client (`SUBQ_BASE_URL` defaulting to `https://api.subq.ai/v1`, `max_output_tokens=16384`), strips optional code fences, normalizes fields, and validates output against `SavantAssessment`.
4. **Operator Console & Feedback API (`src/app.py`):** Provides a web UI and JSON endpoints (`POST /api/generate`, `POST /api/runs`, `GET /api/runs/{run_id}`, and `POST /api/feedback`) to inspect multi-hop traces, missing-data gaps, and operator verdicts (`true_positive`, `false_positive`, `insufficient_data`, `executed`).

---

## Project Layout

```text
├── src/
│   ├── schemas.py          # Pydantic schemas for dataset records and SavantAssessment
│   ├── packet_builder.py   # Deterministic pre-checks + single-pass context packet assembly
│   ├── savant_runner.py    # SubQ OpenAI-compatible client runner (subq-savant-1.4)
│   └── app.py              # FastAPI web UI & endpoints (/api/generate, /api/runs, /api/feedback)
├── scripts/
│   ├── generate_dataset.py # Seeded synthetic ERP/BOM/inventory/order/log generator
│   └── run_eval.py         # End-to-end single-pass evaluation across planted scenarios
├── docs/
│   └── schema_mapping.md   # ERP normalization / FDE onboarding mapping notes
├── requirements.txt
├── .env.example
└── README.md
