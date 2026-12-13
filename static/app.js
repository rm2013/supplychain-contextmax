let currentRun = null;
let currentFindings = [];
let activeJobId = null;
let pollTimer = null;

function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

async function loadDataset() {
    const res = await fetch('/api/dataset');
    if (!res.ok) {
        const errText = await res.text();
        document.getElementById('dataset-stats').innerHTML =
            `<div class="text-danger small">Failed to load dataset (${escapeHtml(res.status)}): ${escapeHtml(errText)}</div>`;
        return;
    }
    const data = await res.json();

    document.getElementById('dataset-stats').innerHTML = `
        <div class="row text-center">
            <div class="col"><h4 class="m-0 text-info">${escapeHtml(data.items_count)}</h4><small class="text-secondary">Items/BOMs</small></div>
            <div class="col"><h4 class="m-0 text-info">${escapeHtml(data.balances_count)}</h4><small class="text-secondary">Lot Balances</small></div>
            <div class="col"><h4 class="m-0 text-info">${escapeHtml(data.orders_count)}</h4><small class="text-secondary">Orders</small></div>
            <div class="col"><h4 class="m-0 text-info">${escapeHtml(data.logs_count)}</h4><small class="text-secondary">Quality Logs</small></div>
        </div>
        <hr class="border-secondary">
        <div class="small text-secondary">
            Est. Packet: <strong class="text-light">~${Number(data.estimated_packet_tokens || 0).toLocaleString()} tokens</strong><br>
            As-of Date: <strong class="text-light">${escapeHtml(data.as_of_date)}</strong> &bull; Packet ID: <code>${escapeHtml(data.scenario_id)}</code>
        </div>
    `;

    const scenarios = data.injected_scenarios || [];
    document.getElementById('scenarios-container').innerHTML = scenarios.length
        ? scenarios.map(scen => `
            <div class="p-3 mb-2 rounded bg-dark border border-secondary">
                <div class="d-flex justify-content-between align-items-center mb-1">
                    <strong class="text-light">${escapeHtml(scen.id)}</strong>
                    <span class="badge text-info border border-info">${escapeHtml(scen.expected_category || 'scenario')}</span>
                </div>
                <p class="small text-secondary mb-2">Expected Status: <code>${escapeHtml(scen.expected_status || 'n/a')}</code></p>
                <button type="button" onclick="runInvestigation({ scenarioId: '${escapeHtml(scen.id)}' })" class="btn btn-sm btn-primary w-100 fw-bold">Run Agent Verification</button>
            </div>
        `).join('')
        : '<p class="small text-secondary mb-0">No planted scenarios found in current dataset.</p>';
}

async function refreshDatasetQuick() {
    await fetch('/api/runs/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ seed: 42, extra_logs: 400, scenario_count: 4, regenerate_dataset: true })
    });
    await loadDataset();
}

async function startSinglePassJob() {
    const seed = parseInt(document.getElementById('job-seed').value || '42', 10);
    const extraLogs = parseInt(document.getElementById('job-extra-logs').value || '400', 10);
    const scenarioCount = parseInt(document.getElementById('job-scenarios').value || '4', 10);
    const targetRaw = document.getElementById('job-target-tokens').value.trim();
    const targetInputTokens = targetRaw ? parseInt(targetRaw, 10) : null;
    const regenerateDataset = document.getElementById('job-regen').checked;

    const res = await fetch('/api/jobs/single-pass', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            seed: seed,
            extra_logs: extraLogs,
            scenario_count: scenarioCount,
            target_input_tokens: targetInputTokens,
            regenerate_dataset: regenerateDataset
        })
    });
    const job = await res.json();
    activeJobId = job.job_id;
    renderJobStatus(job);
    startPolling();
}

function startPolling() {
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(pollJobs, 5000);
}

async function pollJobs() {
    const res = await fetch('/api/jobs');
    if (!res.ok) return;
    const data = await res.json();
    const jobs = data.jobs || [];
    if (!jobs.length) return;

    const targetJob = activeJobId
        ? (jobs.find(j => j.job_id === activeJobId) || jobs[0])
        : jobs[0];

    activeJobId = targetJob.job_id;
    renderJobStatus(targetJob);

    if (targetJob.status !== 'running' && pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
    }
    if (targetJob.status === 'completed') {
        await loadDataset();
        renderSinglePassFindings(targetJob);
    }
}

function renderJobStatus(job) {
    const statusColor = job.status === 'completed'
        ? 'text-success'
        : (job.status === 'failed' ? 'text-danger' : 'text-warning');
    document.getElementById('job-status-box').innerHTML = `
        <div><strong>Job:</strong> <code>${escapeHtml(job.job_id)}</code> &bull; <span class="${statusColor} fw-bold">${escapeHtml(job.status)}</span></div>
        <div><strong>Phase:</strong> <code>${escapeHtml(job.phase)}</code></div>
        <div class="mt-1 text-light">${escapeHtml(job.progress_note || '')}</div>
        ${job.elapsed_seconds != null ? `<div class="mt-1 text-secondary">Elapsed: ${escapeHtml(job.elapsed_seconds)}s</div>` : ''}
    `;
}

function renderSinglePassFindings(job) {
    const assessment = job.assessment || {};
    const findings = assessment.findings || [];
    currentFindings = findings;

    const card = document.getElementById('single-pass-findings-card');
    const body = document.getElementById('single-pass-findings-body');
    const meta = document.getElementById('single-pass-meta');
    const collapseEl = document.getElementById('singlePassFindingsCollapse');
    const toggleBtn = document.getElementById('toggle-findings-btn');

    const usage = job.usage || {};
    meta.innerText = `${findings.length} findings | In: ${Number(usage.input_tokens || 0).toLocaleString()} | Out: ${Number(usage.output_tokens || 0).toLocaleString()}`;

    if (collapseEl && window.bootstrap && window.bootstrap.Collapse) {
        const inst = window.bootstrap.Collapse.getOrCreateInstance(collapseEl, { toggle: false });
        inst.hide();
    } else if (collapseEl) {
        collapseEl.classList.remove('show');
    }
    if (toggleBtn) {
        toggleBtn.setAttribute('aria-expanded', 'false');
        toggleBtn.innerText = `Show Findings (${findings.length})`;
    }

    const findingsHtml = findings.map((f, idx) => `
        <div class="p-2 mb-2 rounded bg-dark border border-secondary d-flex justify-content-between align-items-start gap-2">
            <div>
                <strong class="text-light">${escapeHtml(f.finding_id || `F-${idx + 1}`)}</strong>
                <span class="badge text-warning border border-warning ms-1">${escapeHtml(f.category || 'finding')}</span>
                <div class="small text-secondary mt-1">${escapeHtml(f.summary || '')}</div>
            </div>
            <button type="button" onclick="investigateFindingByIndex(${idx}, '${escapeHtml(job.scenario_id || '')}')" class="btn btn-sm btn-outline-primary">Verify with Agent</button>
        </div>
    `).join('');

    body.innerHTML = `
        <p class="small text-info mb-2"><strong>Executive Brief:</strong> ${escapeHtml(assessment.executive_brief || '')}</p>
        ${findingsHtml || '<p class="small text-secondary">No findings array in assessment.</p>'}
    `;
    card.classList.remove('d-none');
}

function investigateFindingByIndex(idx, scenarioId) {
    const findingObj = currentFindings[idx] || null;
    runInvestigation({ scenarioId: scenarioId || null, finding: findingObj });
}

async function runInvestigation({ scenarioId = null, finding = null }) {
    const badge = document.getElementById('run-status-badge');
    const output = document.getElementById('investigation-output');

    badge.className = 'badge bg-warning text-dark';
    badge.innerText = 'Running Hops...';
    document.getElementById('feedback-confirmation').innerText = '';
    output.innerHTML = `
        <div class="text-center py-5">
            <div class="spinner-border text-primary mb-3" role="status"></div>
            <p class="text-light">Executing bounded LangGraph verification hops over dataset tools...</p>
        </div>
    `;
    document.getElementById('hitl-card').classList.add('d-none');

    let res;
    try {
        res = await fetch('/api/runs/investigate', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ scenario_id: scenarioId, finding: finding, max_steps: 5 })
        });
    } catch (err) {
        badge.className = 'badge bg-danger text-white';
        badge.innerText = 'Network Error';
        output.innerHTML = `<div class="alert alert-danger small mb-0">Failed to reach /api/runs/investigate: ${escapeHtml(err)}</div>`;
        return;
    }

    if (!res.ok) {
        const errText = await res.text();
        badge.className = 'badge bg-danger text-white';
        badge.innerText = `Error ${res.status}`;
        output.innerHTML = `<div class="alert alert-danger small mb-0"><strong>Investigation failed (${escapeHtml(res.status)}):</strong> ${escapeHtml(errText)}</div>`;
        return;
    }

    currentRun = await res.json();

    const inv = currentRun.investigation || {};
    const report = inv.report || {};
    const traceItems = inv.tool_trace || inv.steps || [];
    const summaryText = report.summary || report.root_cause || 'No summary returned.';
    const planItems = report.recommended_plan || report.action_plan || [];
    const gapItems = report.remaining_gaps || report.remaining_data_gaps || [];
    const citedIds = report.verified_cited_ids || [];
    const statusVal = report.status || 'insufficient_data';

    let badgeClass = 'badge-verified';
    if (statusVal === 'insufficient_data') badgeClass = 'badge-insufficient';
    if (statusVal === 'conflict_confirmed') badgeClass = 'badge-conflict';

    badge.className = `badge ${badgeClass} text-white px-3 py-2`;
    badge.innerText = `Status: ${statusVal} (${inv.steps_used ?? traceItems.length}/${inv.max_steps || 5} hops)`;

    const stepsHtml = traceItems.length
        ? traceItems.map((s, idx) => {
            const stepNum = s.step || (idx + 1);
            const toolName = s.tool || s.tool_name || 'tool';
            const argsText = typeof s.arguments === 'string' ? s.arguments : JSON.stringify(s.arguments || {});
            const obsText = s.result_preview || s.observation_summary || '';
            return `
                <div class="step-box">
                    <div class="d-flex justify-content-between align-items-center mb-1">
                        <strong class="text-info">Hop ${escapeHtml(stepNum)}: <code>${escapeHtml(toolName)}()</code></strong>
                        <span class="badge bg-dark border border-secondary text-light">Step ${escapeHtml(stepNum)} / ${escapeHtml(inv.max_steps || 5)}</span>
                    </div>
                    <p class="small text-secondary mb-1"><strong>Arguments:</strong> <code>${escapeHtml(argsText)}</code></p>
                    <p class="small text-light mb-0"><strong>Observation:</strong> ${escapeHtml(obsText)}</p>
                </div>
            `;
        }).join('')
        : '<p class="small text-secondary">No tool hops recorded in this run.</p>';

    const actionHtml = planItems.length
        ? planItems.map(act => `<li class="small text-light mb-1">${escapeHtml(act)}</li>`).join('')
        : '<li class="small text-secondary">No recommended plan items returned.</li>';

    const gapsHtml = gapItems.length
        ? gapItems.map(gap => `<li class="small text-warning mb-1">${escapeHtml(gap)}</li>`).join('')
        : '<li class="small text-success">No remaining data gaps reported.</li>';

    output.innerHTML = `
        <div class="mb-3">
            <h5 class="text-light mb-1">Verification Summary (${escapeHtml(currentRun.latency_ms)} ms)</h5>
            <p class="p-2 rounded bg-dark border border-secondary text-info small mb-3">${escapeHtml(summaryText)}</p>
        </div>

        <div class="mb-3">
            <h6 class="text-secondary">Bounded Hop Trace (${traceItems.length} hops)</h6>
            ${stepsHtml}
        </div>

        <div class="row mb-3">
            <div class="col-md-6">
                <div class="p-3 bg-dark rounded border border-secondary h-100">
                    <h6 class="text-success mb-2">Recommended Plan</h6>
                    <ol class="ps-3 mb-0">${actionHtml}</ol>
                </div>
            </div>
            <div class="col-md-6">
                <div class="p-3 bg-dark rounded border border-secondary h-100">
                    <h6 class="text-warning mb-2">Remaining Gaps</h6>
                    <ul class="ps-3 mb-0">${gapsHtml}</ul>
                </div>
            </div>
        </div>

        <div>
            <h6 class="text-secondary">Grounded Dataset IDs (<code>verified_cited_ids</code>)</h6>
            <div class="json-box">${escapeHtml(JSON.stringify(citedIds, null, 2))}</div>
        </div>
    `;

    const hitlCard = document.getElementById('hitl-card');
    const hitlBadge = document.getElementById('hitl-gate-badge');
    const hitlBanner = document.getElementById('hitl-banner');
    if (currentRun.hitl_required) {
        hitlBadge.className = 'badge bg-warning text-dark';
        hitlBadge.innerText = 'HITL Triggered';
        hitlBanner.className = 'alert alert-warning py-2 px-3 small mb-3';
    } else {
        hitlBadge.className = 'badge bg-success text-white';
        hitlBadge.innerText = 'HITL Optional (Clear)';
        hitlBanner.className = 'alert alert-success py-2 px-3 small mb-3';
    }
    hitlBanner.innerText = currentRun.hitl_reason || 'Review verification output and submit operator verdict.';
    hitlCard.classList.remove('d-none');
}

async function submitFeedback(verdict) {
    if (!currentRun) return;
    const notes = document.getElementById('hitl-notes').value;
    const findingId = (currentRun.finding && currentRun.finding.finding_id) || null;

    const res = await fetch('/api/feedback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            run_id: currentRun.run_id,
            scenario_id: currentRun.scenario_id,
            finding_id: findingId,
            operator_id: "op_planner_1",
            verdict: verdict,
            notes: notes
        })
    });
    const fb = await res.json();
    document.getElementById('feedback-confirmation').innerText =
        `Saved verdict "${verdict}" (${fb.feedback_id}) to runs store.`;
}

loadDataset();
pollJobs();
