from __future__ import annotations

import json
import os
import time
from typing import Any, Literal
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

# Fallback imports
try:
    from src.schemas import OperationsDataset, Finding, AgentInvestigationReport
    from src.agent_tools import DatasetToolkit
    from src.agent_runner import run_finding_investigation
    from scripts.generate_dataset import generate_synthetic_dataset
except ImportError:
    from src.schemas import OperationsDataset, Finding, AgentInvestigationReport
    from src.agent_tools import DatasetToolkit
    from src.agent_runner import run_finding_investigation
    from scripts.generate_dataset import generate_synthetic_dataset

app = FastAPI(
    title="SubQ Savant Operations Co-Pilot & HITL Console",
    description="Agentic contextmaxxing inspection & human-in-the-loop decision console.",
    version="1.4.0",
)

RUNS_STORE_PATH = "data/runs_store.json"
DATASET_PATH = "data/synthetic_dataset.json"


def load_runs_store() -> dict[str, Any]:
    if os.path.exists(RUNS_STORE_PATH):
        try:
            with open(RUNS_STORE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"runs": [], "feedback_records": []}


def save_runs_store(data: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(RUNS_STORE_PATH), exist_ok=True)
    with open(RUNS_STORE_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def get_current_dataset() -> OperationsDataset:
    if not os.path.exists(DATASET_PATH):
        ds = generate_synthetic_dataset(scenario_count=4)
        os.makedirs(os.path.dirname(DATASET_PATH), exist_ok=True)
        with open(DATASET_PATH, "w", encoding="utf-8") as f:
            f.write(ds.model_dump_json(indent=2))
        return ds

    with open(DATASET_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
        return OperationsDataset.model_validate(data)


class FeedbackRequest(BaseModel):
    run_id: str
    scenario_id: str
    finding_id: str | None = None
    operator_id: str = "op_planner_1"
    verdict: Literal["true_positive", "false_positive", "insufficient_data", "executed"]
    override_reason: str | None = None
    notes: str | None = None


class InvestigateRequest(BaseModel):
    scenario_id: str | None = None
    finding: dict[str, Any] | None = None
    max_steps: int = 5


@app.get("/api/dataset")
def api_get_dataset():
    ds = get_current_dataset()
    return {
        "scenario_id": ds.scenario_id,
        "as_of_date": ds.as_of_date,
        "items_count": len(ds.items),
        "balances_count": len(ds.balances),
        "orders_count": len(ds.orders),
        "logs_count": len(ds.logs),
        "injected_scenarios": ds.injected_scenarios,
    }


@app.post("/api/runs/generate")
def api_generate_run():
    ds = generate_synthetic_dataset(scenario_count=4)
    os.makedirs(os.path.dirname(DATASET_PATH), exist_ok=True)
    with open(DATASET_PATH, "w", encoding="utf-8") as f:
        f.write(ds.model_dump_json(indent=2))
    return {"status": "success", "message": "Synthetic dataset refreshed.", "scenario_id": ds.scenario_id}


@app.post("/api/runs/investigate")
def api_investigate_finding(req: InvestigateRequest):
    ds = get_current_dataset()

    target_scen = None
    if req.scenario_id:
        target_scen = next((s for s in ds.injected_scenarios if s["id"] == req.scenario_id), None)

    finding_data = req.finding
    if not finding_data and target_scen:
        finding_data = {
            "finding_id": f"FIND-{target_scen['id']}",
            "category": target_scen.get("expected_category", "bom_cascade"),
            "summary": f"Investigation requested for {target_scen['id']}",
            "cited_ids": target_scen.get("expected_ids", []),
        }

    start_time = time.time()
    result = run_finding_investigation(ds, finding=finding_data, max_steps=req.max_steps)
    latency_ms = round((time.time() - start_time) * 1000, 2)

    run_record = {
        "run_id": f"RUN-{int(time.time()*1000)}",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "scenario_id": req.scenario_id,
        "finding": finding_data,
        "investigation": result,
        "latency_ms": latency_ms,
    }

    store = load_runs_store()
    store["runs"].append(run_record)
    save_runs_store(store)

    return run_record


@app.post("/api/feedback")
def api_submit_feedback(fb: FeedbackRequest):
    store = load_runs_store()
    record = {
        "feedback_id": f"FB-{int(time.time()*1000)}",
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "run_id": fb.run_id,
        "scenario_id": fb.scenario_id,
        "finding_id": fb.finding_id,
        "operator_id": fb.operator_id,
        "verdict": fb.verdict,
        "override_reason": fb.override_reason,
        "notes": fb.notes,
    }
    store["feedback_records"].append(record)
    save_runs_store(store)
    return {"status": "success", "message": "HITL operator feedback saved.", "feedback_id": record["feedback_id"]}


@app.get("/", response_class=HTMLResponse)
def get_console_ui():
    html_content = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>SubQ Savant Operations Co-Pilot & HITL Console</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>
        body { background-color: #0f172a; color: #e2e8f0; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; }
        .card { background-color: #1e293b; border: 1px solid #334155; color: #e2e8f0; margin-bottom: 1rem; }
        .card-header { background-color: #0f172a; border-bottom: 1px solid #334155; font-weight: 600; }
        .badge-verified { background-color: #059669; }
        .badge-insufficient { background-color: #d97706; }
        .badge-conflict { background-color: #dc2626; }
        .step-box { background-color: #0f172a; border-left: 4px solid #3b82f6; padding: 0.75rem; margin-bottom: 0.75rem; border-radius: 4px; }
        .json-box { background-color: #020617; color: #38bdf8; padding: 0.75rem; border-radius: 6px; font-family: monospace; font-size: 0.85rem; max-height: 250px; overflow-y: auto; }
        .btn-hitl { font-weight: 600; text-transform: uppercase; font-size: 0.75rem; letter-spacing: 0.5px; }
    </style>
</head>
<body class="p-4">
    <div class="container-fluid">
        <header class="d-flex justify-content-between align-items-center mb-4 pb-3 border-bottom border-secondary">
            <div>
                <h2 class="fw-bold text-white m-0">⚡ SubQ Savant Operations Co-Pilot</h2>
                <small class="text-secondary">Agentic Contextmaxxing & Human-in-the-Loop (HITL) Decision Console</small>
            </div>
            <div>
                <span class="badge bg-primary px-3 py-2 fs-6">Model: subq-savant-1.4 (Prompt Caching Active)</span>
            </div>
        </header>

        <div class="row">
            <!-- Left Panel: Scenarios & Data Packet -->
            <div class="col-md-4">
                <div class="card">
                    <div class="card-header d-flex justify-content-between align-items-center">
                        <span>📋 Planted Scenarios</span>
                        <button onclick="refreshDataset()" class="btn btn-sm btn-outline-light">Refresh Dataset</button>
                    </div>
                    <div class="card-body" id="scenarios-container">
                        <div class="spinner-border text-primary" role="status"><span class="visually-hidden">Loading...</span></div>
                    </div>
                </div>

                <div class="card">
                    <div class="card-header">📊 Dataset Packet Stats</div>
                    <div class="card-body" id="dataset-stats">
                        <small class="text-muted">Loading dataset metadata...</small>
                    </div>
                </div>
            </div>

            <!-- Right Panel: Agent Execution Trace & HITL Review -->
            <div class="col-md-8">
                <div class="card">
                    <div class="card-header d-flex justify-content-between align-items-center">
                        <span>🤖 Agent Investigation Trace & Evidence</span>
                        <span id="run-status-badge" class="badge bg-secondary">Idle</span>
                    </div>
                    <div class="card-body">
                        <div id="investigation-output">
                            <p class="text-muted text-center py-5">Select a scenario on the left to trigger the Agentic Tool Investigation workflow.</p>
                        </div>
                    </div>
                </div>

                <!-- HITL Decision Card -->
                <div class="card d-none" id="hitl-card">
                    <div class="card-header bg-dark text-warning fw-bold">
                        🛡️ Human-in-the-Loop (HITL) Sign-off & Feedback
                    </div>
                    <div class="card-body">
                        <p class="small text-secondary mb-3">Review the verified agent investigation trace above and submit your operational verdict to calibrate downstream telemetry.</p>
                        <div class="mb-3">
                            <label class="form-label text-light small">Override / Operator Notes:</label>
                            <input type="text" id="hitl-notes" class="form-control bg-dark text-light border-secondary" placeholder="Optional notes for FDE calibration log...">
                        </div>
                        <div class="d-flex gap-2">
                            <button onclick="submitFeedback('true_positive')" class="btn btn-success btn-hitl flex-fill">✅ Approve Action Plan (True Positive)</button>
                            <button onclick="submitFeedback('insufficient_data')" class="btn btn-warning btn-hitl flex-fill">⚠️ Request More Data (Missing Certs)</button>
                            <button onclick="submitFeedback('false_positive')" class="btn btn-danger btn-hitl flex-fill">❌ Reject Plan (False Positive)</button>
                            <button onclick="submitFeedback('executed')" class="btn btn-primary btn-hitl flex-fill">🚀 Mark Executed</button>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    </div>

    <script>
        let currentRun = null;

        async function loadDataset() {
            const res = await fetch('/api/dataset');
            const data = await res.json();
            
            document.getElementById('dataset-stats').innerHTML = `
                <div class="row text-center">
                    <div class="col"><h4 class="m-0 text-info">${data.items_count}</h4><small class="text-secondary">Items/BOMs</small></div>
                    <div class="col"><h4 class="m-0 text-info">${data.balances_count}</h4><small class="text-secondary">Lot Balances</small></div>
                    <div class="col"><h4 class="m-0 text-info">${data.orders_count}</h4><small class="text-secondary">Orders</small></div>
                    <div class="col"><h4 class="m-0 text-info">${data.logs_count}</h4><small class="text-secondary">Quality Logs</small></div>
                </div>
                <hr class="border-secondary">
                <small class="text-secondary">As-of Date: <strong>${data.as_of_date}</strong> | Scenario ID: <code>${data.scenario_id}</code></small>
            `;

            let html = '';
            data.injected_scenarios.forEach(scen => {
                html += `
                    <div class="p-3 mb-2 rounded bg-dark border border-secondary">
                        <div class="d-flex justify-content-between align-items-center mb-1">
                            <strong class="text-light">${scen.id}</strong>
                            <span class="badge bg-outline-info text-info border border-info">${scen.expected_category}</span>
                        </div>
                        <p class="small text-secondary mb-2">Expected Status: <code>${scen.expected_status}</code></p>
                        <button onclick="runInvestigation('${scen.id}')" class="btn btn-sm btn-primary w-100 fw-bold">⚡ Run Agent Investigation</button>
                    </div>
                `;
            });
            document.getElementById('scenarios-container').innerHTML = html;
        }

        async function refreshDataset() {
            document.getElementById('scenarios-container').innerHTML = '<div class="spinner-border text-primary" role="status"></div>';
            await fetch('/api/runs/generate', { method: 'POST' });
            await loadDataset();
        }

        async function runInvestigation(scenarioId) {
            document.getElementById('run-status-badge').className = 'badge bg-warning text-dark';
            document.getElementById('run-status-badge').innerText = 'Investigating...';
            document.getElementById('investigation-output').innerHTML = `
                <div class="text-center py-5">
                    <div class="spinner-border text-primary mb-3" role="status"></div>
                    <p class="text-light">SubQ Savant Agent executing multi-turn tool reasoning over context packet...</p>
                </div>
            `;
            document.getElementById('hitl-card').classList.add('d-none');

            const res = await fetch('/api/runs/investigate', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ scenario_id: scenarioId, max_steps: 5 })
            });
            currentRun = await res.json();
            
            const inv = currentRun.investigation;
            const report = inv.report || {};
            const steps = inv.steps || [];

            let badgeClass = 'badge-verified';
            if (report.status === 'insufficient_data') badgeClass = 'badge-insufficient';
            if (report.status === 'conflict_confirmed') badgeClass = 'badge-conflict';

            document.getElementById('run-status-badge').className = `badge ${badgeClass} text-white px-3 py-2`;
            document.getElementById('run-status-badge').innerText = `Status: ${report.status || 'Complete'}`;

            let stepsHtml = '';
            steps.forEach(s => {
                stepsHtml += `
                    <div class="step-box">
                        <div class="d-flex justify-content-between align-items-center mb-1">
                            <strong class="text-primary">Step ${s.step}: Tool Call <code>${s.tool_name}()</code></strong>
                        </div>
                        <p class="small text-secondary mb-1"><strong>Arguments:</strong> <code>${JSON.stringify(s.arguments)}</code></p>
                        <p class="small text-light mb-0"><strong>Observation:</strong> ${s.observation_summary}</p>
                    </div>
                `;
            });

            let actionHtml = '';
            (report.action_plan || []).forEach(act => {
                actionHtml += `<li class="small text-light">${act}</li>`;
            });

            let gapsHtml = '';
            (report.remaining_data_gaps || []).forEach(gap => {
                gapsHtml += `<li class="small text-warning">${gap}</li>`;
            });

            document.getElementById('investigation-output').innerHTML = `
                <div class="mb-3">
                    <h5 class="text-light mb-1">Root Cause Summary</h5>
                    <p class="p-2 rounded bg-dark border border-secondary text-info small mb-3">${report.root_cause || 'No root cause identified.'}</p>
                </div>

                <div class="mb-3">
                    <h6 class="text-secondary">Agent Tool Call Execution Trace (${steps.length} steps)</h6>
                    ${stepsHtml}
                </div>

                <div class="row mb-3">
                    <div class="col-md-6">
                        <div class="p-3 bg-dark rounded border border-secondary">
                            <h6 class="text-success mb-2">Recommended Action Plan</h6>
                            <ol class="ps-3 mb-0">${actionHtml || '<li class="small text-muted">None specified</li>'}</ol>
                        </div>
                    </div>
                    <div class="col-md-6">
                        <div class="p-3 bg-dark rounded border border-secondary">
                            <h6 class="text-warning mb-2">Remaining Data Gaps</h6>
                            <ul class="ps-3 mb-0">${gapsHtml || '<li class="small text-muted">No data gaps reported.</li>'}</ul>
                        </div>
                    </div>
                </div>

                <div>
                    <h6 class="text-secondary">Verified Record Citations</h6>
                    <div class="json-box">${JSON.stringify(report.verified_cited_ids || [], null, 2)}</div>
                </div>
            `;

            document.getElementById('hitl-card').classList.remove('d-none');
        }

        async function submitFeedback(verdict) {
            if (!currentRun) return;
            const notes = document.getElementById('hitl-notes').value;
            
            const res = await fetch('/api/feedback', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    run_id: currentRun.run_id,
                    scenario_id: currentRun.scenario_id,
                    operator_id: "op_planner_1",
                    verdict: verdict,
                    notes: notes
                })
            });
            const fb = await res.json();
            alert(`HITL Decision Recorded successfully! Feedback ID: ${fb.feedback_id}`);
        }

        loadDataset();
    </script>
</body>
</html>
"""
    return HTMLResponse(content=html_content)
