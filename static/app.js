'use strict';

/* ------------------------------------------------------------------ */
/* State                                                              */
/* ------------------------------------------------------------------ */
let currentRun = null;
let currentFindings = [];
let activeJobId = null;
let pollTimer = null;
let jobSource = null;
let runHistoryRuns = [];
let runHistoryOffset = 0;
let runHistoryTotal = 0;
let runHistoryLoading = false;

/* ------------------------------------------------------------------ */
/* HTML safety                                                        */
/* ------------------------------------------------------------------ */
function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;')
        .replace(/`/g, '&#96;');
}

/* ------------------------------------------------------------------ */
/* API token bootstrap                                                */
/* ------------------------------------------------------------------ */
/* Opening the console once as /?token=... stores the token in a       */
/* same-origin cookie (sent by fetch and EventSource) and removes it    */
/* from the address bar so it does not leak into history or logs.       */
(function bootstrapConsoleToken() {
    try {
        const url = new URL(window.location.href);
        const token = url.searchParams.get('token');
        if (!token) return;
        const secure = window.location.protocol === 'https:' ? '; Secure' : '';
        document.cookie =
            'console_token=' +
            encodeURIComponent(token) +
            '; path=/; SameSite=Strict' +
            secure;
        url.searchParams.delete('token');
        window.history.replaceState({}, document.title, url.toString());
    } catch (err) {
        /* token bootstrap is best-effort; the API will answer 401 if absent */
    }
})();

/* ------------------------------------------------------------------ */
/* Fetch helpers: every network call resolves or throws a readable    */
/* Error; callers render it visibly.                                   */
/* ------------------------------------------------------------------ */
async function fetchJson(url, options) {
    const opts = options || {};
    let response;
    try {
        response = await fetch(url, opts);
    } catch (err) {
        const reason = err && err.message ? err.message : String(err);
        throw new Error('Network error while contacting ' + url + ': ' + reason);
    }

    let raw = '';
    try {
        raw = await response.text();
    } catch (err) {
        raw = '';
    }

    let payload = null;
    if (raw) {
        try {
            payload = JSON.parse(raw);
        } catch (err) {
            payload = null;
        }
    }

    if (!response.ok) {
        const detail = (payload && (payload.detail || payload.message)) || raw || response.statusText || ('HTTP ' + response.status);
        const detailText = typeof detail === 'string' ? detail : JSON.stringify(detail);
        throw new Error('HTTP ' + response.status + ' from ' + url + ': ' + detailText);
    }
    return payload;
}

function postJson(url, body) {
    const options = {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' }
    };
    if (body !== undefined) {
        options.body = JSON.stringify(body);
    }
    return fetchJson(url, options);
}

/* ------------------------------------------------------------------ */
/* Small rendering helpers                                            */
/* ------------------------------------------------------------------ */
function errorMessage(err) {
    return err && err.message ? err.message : String(err);
}

function formatConfidence(value) {
    const num = Number(value);
    return Number.isFinite(num) ? num.toFixed(2) : 'n/a';
}

function asArray(value) {
    return Array.isArray(value) ? value : [];
}

function setRunBadge(text, classes) {
    const badge = document.getElementById('run-status-badge');
    if (!badge) return;
    badge.className = 'badge ' + classes;
    badge.innerText = text;
}

function setFeedbackConfirmation(message, isError) {
    const el = document.getElementById('feedback-confirmation');
    if (!el) return;
    el.className = 'small mt-2 ' + (isError ? 'text-danger' : 'text-info');
    el.innerText = message;
}

function showJobError(message) {
    const box = document.getElementById('job-status-box');
    if (!box) return;
    const line = document.createElement('div');
    line.className = 'text-danger small mt-1';
    line.setAttribute('role', 'alert');
    line.textContent = message;
    box.appendChild(line);
}

function hideInvestigationPanels() {
    ['hitl-card', 'approval-card', 'followup-card'].forEach(function (id) {
        const el = document.getElementById(id);
        if (el) el.classList.add('d-none');
    });
}

/* ------------------------------------------------------------------ */
/* Dataset + planted scenarios                                        */
/* ------------------------------------------------------------------ */
async function loadDataset() {
    const stats = document.getElementById('dataset-stats');
    try {
        const data = (await fetchJson('/api/dataset')) || {};
        if (stats) {
            stats.innerHTML = `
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
                </div>`;
        }
        renderScenarios(asArray(data.injected_scenarios));
    } catch (err) {
        if (stats) {
            stats.innerHTML = `<div class="text-danger small" role="alert">Failed to load dataset: ${escapeHtml(errorMessage(err))}</div>`;
        }
        renderScenarios([], err);
    }
}

function renderScenarios(scenarios, error) {
    const container = document.getElementById('scenarios-container');
    if (!container) return;
    if (error) {
        container.innerHTML = `<p class="small text-danger mb-0" role="alert">Scenarios unavailable: ${escapeHtml(errorMessage(error))}</p>`;
        return;
    }
    const list = Array.isArray(scenarios) ? scenarios : [];
    if (!list.length) {
        container.innerHTML = '<p class="small text-secondary mb-0">No planted scenarios found in the current dataset.</p>';
        return;
    }
    container.innerHTML = list.map(function (scen) {
        const scenario = scen || {};
        return `
            <div class="p-3 mb-2 rounded bg-dark border border-secondary">
                <div class="d-flex justify-content-between align-items-center gap-2 mb-1">
                    <strong class="text-light">${escapeHtml(scenario.id)}</strong>
                    <span class="badge text-info border border-info">${escapeHtml(scenario.expected_category || 'scenario')}</span>
                </div>
                <p class="small text-secondary mb-2">Expected status: <code>${escapeHtml(scenario.expected_status || 'n/a')}</code></p>
                <button type="button" class="btn btn-sm btn-primary w-100 fw-bold" data-action="investigate-scenario" data-scenario-id="${escapeHtml(scenario.id || '')}">Run Agent Verification</button>
            </div>`;
    }).join('');
}

async function refreshDatasetQuick() {
    try {
        await postJson('/api/runs/generate', { seed: 42, extra_logs: 400, scenario_count: 4 });
        await loadDataset();
    } catch (err) {
        const stats = document.getElementById('dataset-stats');
        if (stats) {
            stats.insertAdjacentHTML(
                'afterbegin',
                `<div class="text-danger small mb-1" role="alert">Dataset refresh failed: ${escapeHtml(errorMessage(err))}</div>`
            );
        }
    }
}

/* ------------------------------------------------------------------ */
/* Detached single-pass job                                           */
/* ------------------------------------------------------------------ */
async function startSinglePassJob() {
    const seedInput = document.getElementById('job-seed');
    const extraLogsInput = document.getElementById('job-extra-logs');
    const scenariosInput = document.getElementById('job-scenarios');
    const targetInput = document.getElementById('job-target-tokens');
    const regenInput = document.getElementById('job-regen');

    const seed = parseInt((seedInput && seedInput.value) || '42', 10);
    const extraLogs = parseInt((extraLogsInput && extraLogsInput.value) || '400', 10);
    const scenarioCount = parseInt((scenariosInput && scenariosInput.value) || '4', 10);
    const targetRaw = targetInput ? targetInput.value.trim() : '';
    const targetInputTokens = targetRaw ? Number(targetRaw) : null;
    const regenerateDataset = !!(regenInput && regenInput.checked);

    if (!Number.isFinite(seed) || !Number.isFinite(extraLogs) || !Number.isFinite(scenarioCount)) {
        showJobError('Seed, extra logs, and scenarios must be numeric.');
        return;
    }
    if (targetInputTokens !== null && (!Number.isFinite(targetInputTokens) || targetInputTokens <= 0)) {
        showJobError('Target input tokens must be a positive number when provided.');
        return;
    }

    try {
        const job = await postJson('/api/jobs/single-pass', {
            seed: seed,
            extra_logs: extraLogs,
            scenario_count: scenarioCount,
            target_input_tokens: targetInputTokens,
            regenerate_dataset: regenerateDataset
        });
        activeJobId = job.job_id;
        renderJobStatus(job);
        subscribeJob(activeJobId);
    } catch (err) {
        showJobError('Could not start job: ' + errorMessage(err));
    }
}

function isTerminalJobStatus(status) {
    return ['completed', 'failed', 'cancelled'].indexOf(String(status || '')) !== -1;
}

function closeJobStream() {
    if (jobSource) {
        jobSource.close();
        jobSource = null;
    }
}

function subscribeJob(jobId) {
    if (!window.EventSource) {
        startPolling();
        return;
    }
    closeJobStream();
    try {
        jobSource = new EventSource('/api/jobs/' + encodeURIComponent(jobId) + '/stream');
    } catch (err) {
        startPolling();
        return;
    }

    jobSource.addEventListener('job', function (ev) {
        let job = null;
        try {
            job = JSON.parse(ev.data);
        } catch (err) {
            return;
        }
        renderJobStatus(job);
        if (isTerminalJobStatus(job.status)) {
            closeJobStream();
            pollJobs();
        }
    });
    jobSource.addEventListener('done', function () {
        closeJobStream();
        pollJobs();
    });
    jobSource.onerror = function () {
        closeJobStream();
        startPolling();
    };
}

function startPolling() {
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(function () {
        pollJobs();
    }, 5000);
}

async function pollJobs() {
    let data;
    try {
        data = await fetchJson('/api/jobs');
    } catch (err) {
        showJobError('Job status refresh failed: ' + errorMessage(err));
        return;
    }

    const jobs = asArray(data && data.jobs);
    if (!jobs.length) return;

    const targetJob = activeJobId
        ? (jobs.find(function (j) { return j.job_id === activeJobId; }) || jobs[0])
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
        loadRunHistory({ reset: true });
    }
}

function renderJobStatus(job) {
    const box = document.getElementById('job-status-box');
    if (!box || !job) return;

    const status = String(job.status || 'unknown');
    const statusColor = status === 'completed'
        ? 'text-success'
        : (status === 'failed' || status === 'cancelled' ? 'text-danger' : 'text-warning');

    box.innerHTML = `
        <div><strong>Job:</strong> <code>${escapeHtml(job.job_id)}</code> &bull; <span class="${statusColor} fw-bold">${escapeHtml(status)}</span></div>
        <div><strong>Phase:</strong> <code>${escapeHtml(job.phase)}</code></div>
        <div class="mt-1 text-light">${escapeHtml(job.progress_note || '')}</div>
        ${job.elapsed_seconds != null ? `<div class="mt-1 text-secondary">Elapsed: ${escapeHtml(job.elapsed_seconds)}s</div>` : ''}`;

    const cancelBtn = document.getElementById('cancel-job-btn');
    if (cancelBtn) {
        cancelBtn.disabled = !(activeJobId && status === 'running');
    }
}

async function cancelActiveJob() {
    if (!activeJobId) {
        showJobError('No active job to cancel.');
        return;
    }
    const btn = document.getElementById('cancel-job-btn');
    if (btn) btn.disabled = true;
    try {
        const job = await postJson('/api/jobs/' + encodeURIComponent(activeJobId) + '/cancel');
        closeJobStream();
        if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }
        renderJobStatus(job || { job_id: activeJobId, status: 'cancelled', phase: 'cancelled' });
        await pollJobs();
    } catch (err) {
        showJobError('Cancel failed: ' + errorMessage(err));
        if (btn) btn.disabled = false;
    }
}

/* ------------------------------------------------------------------ */
/* Single-pass findings                                               */
/* ------------------------------------------------------------------ */
/* Mirrors SEVERITY_RANK / dedupe_and_rank_findings in src/savant_runner.py
   so the UI shows the same score the backend sorted by. */
const SEVERITY_RANK = { low: 1, medium: 2, high: 3, critical: 4 };
const SEVERITY_BADGE = {
    critical: 'bg-danger text-white',
    high: 'bg-warning text-dark',
    medium: 'bg-info text-dark',
    low: 'bg-secondary text-white'
};

function findingConfidence(f) {
    const value = Number(f && f.confidence);
    if (!Number.isFinite(value)) return 0;
    return Math.max(0, Math.min(1, value));
}

function findingScore(f) {
    const severity = String((f && f.severity) || '').toLowerCase();
    const rank = SEVERITY_RANK[severity] || 0;
    return rank * Math.max(findingConfidence(f), 0.01);
}

function renderSinglePassFindings(job) {
    const assessment = job.assessment || {};
    const findings = asArray(assessment.findings);
    currentFindings = findings;

    const card = document.getElementById('single-pass-findings-card');
    const body = document.getElementById('single-pass-findings-body');
    const meta = document.getElementById('single-pass-meta');
    const collapseEl = document.getElementById('singlePassFindingsCollapse');
    const toggleBtn = document.getElementById('toggle-findings-btn');

    const usage = job.usage || {};
    if (meta) {
        meta.innerText = `${findings.length} findings | In: ${Number(usage.input_tokens || 0).toLocaleString()} | Out: ${Number(usage.output_tokens || 0).toLocaleString()}`;
    }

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

    const findingsHtml = findings.map(function (f, idx) {
        const severity = String(f.severity || 'unknown').toLowerCase();
        const severityClass = SEVERITY_BADGE[severity] || 'bg-secondary text-white';
        const confidence = findingConfidence(f);
        const score = findingScore(f);
        return `
            <div class="p-2 mb-2 rounded bg-dark border border-secondary d-flex justify-content-between align-items-start gap-2">
                <div>
                    <strong class="text-light">${escapeHtml(f.finding_id || ('F-' + (idx + 1)))}</strong>
                    <span class="badge ${severityClass} ms-1" title="Severity">${escapeHtml(severity)}</span>
                    <span class="badge bg-dark border border-secondary text-light ms-1" title="Model's self-reported confidence">conf ${Math.round(confidence * 100)}%</span>
                    <span class="badge bg-dark border border-info text-info ms-1" title="Severity rank x confidence: the backend's sort key">score ${score.toFixed(2)}</span>
                    <span class="badge text-warning border border-warning ms-1">${escapeHtml(f.category || 'finding')}</span>
                    <div class="small text-secondary mt-1">${escapeHtml(f.summary || '')}</div>
                </div>
                <button type="button" class="btn btn-sm btn-outline-primary" data-action="investigate-finding" data-index="${idx}" data-scenario-id="${escapeHtml(job.scenario_id || '')}">Verify with Agent</button>
            </div>`;
    }).join('');

    if (body) {
        body.innerHTML = `
            <p class="small text-info mb-2"><strong>Executive Brief:</strong> ${escapeHtml(assessment.executive_brief || '')}</p>
            ${findingsHtml || '<p class="small text-secondary">No findings array in assessment.</p>'}
        `;
    }
    if (card) card.classList.remove('d-none');
}

function investigateFindingByIndex(idx, scenarioId) {
    const findingObj = currentFindings[idx] || null;
    runInvestigation({ scenarioId: scenarioId || null, finding: findingObj });
}

/* ------------------------------------------------------------------ */
/* Stage 2 + HITL rendering (shared by live runs and history)          */
/* ------------------------------------------------------------------ */
async function runInvestigation(options) {
    const opts = options || {};
    const output = document.getElementById('investigation-output');
    setRunBadge('Running Hops...', 'bg-warning text-dark');
    setFeedbackConfirmation('', false);
    if (output) {
        output.innerHTML = `
            <div class="text-center py-5">
                <div class="spinner-border text-primary mb-3" role="status"></div>
                <p class="text-light">Executing bounded LangGraph verification hops over dataset tools...</p>
            </div>`;
    }
    hideInvestigationPanels();

    try {
        const record = await postJson('/api/runs/investigate', {
            scenario_id: opts.scenarioId || null,
            finding: opts.finding || null,
            max_steps: 5
        });
        currentRun = record;
        renderInvestigation(record);
        loadRunHistory({ reset: true });
    } catch (err) {
        renderInvestigationError(err);
    }
}

function renderInvestigationError(err) {
    setRunBadge('Run Failed', 'bg-danger text-white');
    hideInvestigationPanels();
    const output = document.getElementById('investigation-output');
    if (output) {
        output.innerHTML = `<div class="alert alert-danger small mb-0" role="alert"><strong>Investigation failed:</strong> ${escapeHtml(errorMessage(err))}</div>`;
    }
}

function renderInvestigation(record) {
    const output = document.getElementById('investigation-output');
    const inv = record.investigation || {};
    const report = inv.report || {};
    const traceItems = Array.isArray(inv.tool_trace) ? inv.tool_trace : asArray(inv.steps);
    const summaryText = report.summary || report.root_cause || 'No summary returned.';
    const planItems = Array.isArray(report.recommended_plan) ? report.recommended_plan : asArray(report.action_plan);
    const gapItems = Array.isArray(report.remaining_gaps) ? report.remaining_gaps : asArray(report.remaining_data_gaps);
    const citedIds = asArray(report.verified_cited_ids);
    const statusVal = report.status || 'insufficient_data';

    let badgeClass = 'badge-verified';
    if (statusVal === 'insufficient_data') badgeClass = 'badge-insufficient';
    if (statusVal === 'conflict_confirmed') badgeClass = 'badge-conflict';
    setRunBadge(
        `Status: ${statusVal} (${inv.steps_used != null ? inv.steps_used : traceItems.length}/${inv.max_steps || 5} hops)`,
        badgeClass + ' text-white px-3 py-2'
    );

    const stepsHtml = traceItems.length
        ? traceItems.map(function (s, idx) {
            const step = s || {};
            const stepNum = step.step || (idx + 1);
            const toolName = step.tool || step.tool_name || 'tool';
            const argsText = typeof step.arguments === 'string' ? step.arguments : JSON.stringify(step.arguments || {});
            const obsText = step.result_preview || step.observation_summary || '';
            return `
                <div class="step-box">
                    <div class="d-flex justify-content-between align-items-center mb-1 gap-2">
                        <strong class="text-info">Hop ${escapeHtml(stepNum)}: <code>${escapeHtml(toolName)}()</code></strong>
                        <span class="badge bg-dark border border-secondary text-light">Step ${escapeHtml(stepNum)} / ${escapeHtml(inv.max_steps || 5)}</span>
                    </div>
                    <p class="small text-secondary mb-1"><strong>Arguments:</strong> <code>${escapeHtml(argsText)}</code></p>
                    <p class="small text-light mb-0"><strong>Observation:</strong> ${escapeHtml(obsText)}</p>
                </div>`;
        }).join('')
        : '<p class="small text-secondary">No tool hops recorded in this run.</p>';

    const actionHtml = planItems.length
        ? planItems.map(function (act) { return `<li class="small text-light mb-1">${escapeHtml(act)}</li>`; }).join('')
        : '<li class="small text-secondary">No recommended plan items returned.</li>';

    const gapsHtml = gapItems.length
        ? gapItems.map(function (gap) { return `<li class="small text-warning mb-1">${escapeHtml(gap)}</li>`; }).join('')
        : '<li class="small text-success">No remaining data gaps reported.</li>';

    if (output) {
        output.innerHTML = `
            <div class="mb-2 small text-secondary">
                Run <code>${escapeHtml(record.run_id || 'n/a')}</code>
                ${record.timestamp ? ` &bull; ${escapeHtml(record.timestamp)}` : ''}
                ${record.scenario_id ? ` &bull; scenario ${escapeHtml(record.scenario_id)}` : ''}
                ${record.parent_run_id ? ` &bull; follow-up of ${escapeHtml(record.parent_run_id)}` : ''}
            </div>
            <div class="mb-3">
                <h5 class="text-light mb-1">Verification Summary (${escapeHtml(record.latency_ms)} ms)</h5>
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
                <div class="mb-1">${citedIds.length
                    ? citedIds.map(function (id) {
                        return `<button type="button" class="badge bg-dark border border-info text-info me-1 mb-1" data-action="open-evidence" data-record-id="${escapeHtml(id)}">${escapeHtml(id)}</button>`;
                    }).join('')
                    : '<span class="text-secondary small">No grounded IDs returned.</span>'}</div>
            </div>`;
    }

    renderApprovals(record.proposed_actions || []);

    const followupCard = document.getElementById('followup-card');
    if (followupCard) followupCard.classList.remove('d-none');
    const followupOut = document.getElementById('followup-output');
    if (followupOut) followupOut.innerHTML = '';

    const hitlCard = document.getElementById('hitl-card');
    const hitlBadge = document.getElementById('hitl-gate-badge');
    const hitlBanner = document.getElementById('hitl-banner');
    if (record.hitl_required) {
        if (hitlBadge) { hitlBadge.className = 'badge bg-warning text-dark'; hitlBadge.innerText = 'HITL Triggered'; }
        if (hitlBanner) { hitlBanner.className = 'alert alert-warning py-2 px-3 small mb-3'; }
    } else {
        if (hitlBadge) { hitlBadge.className = 'badge bg-success text-white'; hitlBadge.innerText = 'HITL Optional (Clear)'; }
        if (hitlBanner) { hitlBanner.className = 'alert alert-success py-2 px-3 small mb-3'; }
    }
    if (hitlBanner) {
        hitlBanner.innerText = record.hitl_reason || 'Review verification output and submit operator verdict.';
    }
    const notesInput = document.getElementById('hitl-notes');
    if (notesInput) notesInput.value = '';
    setFeedbackConfirmation('', false);
    renderRunFeedback(record.feedback || []);
    if (hitlCard) hitlCard.classList.remove('d-none');
}

/* ------------------------------------------------------------------ */
/* Approvals                                                          */
/* ------------------------------------------------------------------ */
function renderApprovals(actions) {
    const card = document.getElementById('approval-card');
    const container = document.getElementById('approval-container');
    const errorBox = document.getElementById('approval-error');
    if (!card || !container) return;
    if (errorBox) errorBox.textContent = '';

    const list = Array.isArray(actions) ? actions : [];
    if (!list.length) {
        card.classList.add('d-none');
        container.innerHTML = '';
        return;
    }

    container.innerHTML = list.map(function (a) {
        const action = a || {};
        const dry = action.dry_run || {};
        const status = String(action.status || 'pending_approval');
        const statusClass = status === 'approved'
            ? 'bg-success'
            : (status === 'rejected' ? 'bg-danger' : 'bg-warning text-dark');
        const pending = status === 'pending_approval';
        const buttons = pending
            ? `<div class="d-flex gap-2">
                    <button type="button" class="btn btn-sm btn-success" data-action="decide-action" data-proposal-id="${escapeHtml(action.proposal_id || '')}" data-decision="approve">Approve</button>
                    <button type="button" class="btn btn-sm btn-outline-danger" data-action="decide-action" data-proposal-id="${escapeHtml(action.proposal_id || '')}" data-decision="reject">Reject</button>
               </div>`
            : '<span class="small text-secondary">Decision recorded.</span>';
        return `
            <div class="p-2 mb-2 rounded bg-dark border border-secondary">
                <div class="d-flex justify-content-between align-items-center gap-2">
                    <strong class="text-light">${escapeHtml(action.proposal_id)}</strong>
                    <span class="badge ${statusClass}">${escapeHtml(status)}</span>
                </div>
                <div class="small text-secondary mb-1">${escapeHtml(action.action_type)} &bull; ${escapeHtml(action.sku)} &bull; qty ${escapeHtml(action.quantity)}</div>
                <div class="small text-info mb-2">${escapeHtml(action.rationale || '')}</div>
                <div class="row g-2 mb-2">
                    <div class="col-md-6"><div class="small text-secondary">Before</div><pre class="json-box mb-0">${escapeHtml(JSON.stringify(dry.before || {}, null, 2))}</pre></div>
                    <div class="col-md-6"><div class="small text-secondary">After (dry run)</div><pre class="json-box mb-0">${escapeHtml(JSON.stringify(dry.after || {}, null, 2))}</pre></div>
                </div>
                <div class="small text-warning mb-2">Diff: ${escapeHtml(JSON.stringify(dry.diff || {}))}</div>
                <div class="small text-secondary mb-2">Side effects: ${escapeHtml(asArray(dry.side_effects).join(' '))}</div>
                ${buttons}
            </div>`;
    }).join('');
    card.classList.remove('d-none');
}

async function decideAction(proposalId, decision) {
    const notesInput = document.getElementById('hitl-notes');
    const note = notesInput ? notesInput.value : '';
    const normalized = decision === 'approve' ? 'approve' : 'reject';
    const errorBox = document.getElementById('approval-error');
    if (errorBox) errorBox.textContent = '';

    try {
        const data = await postJson(
            '/api/actions/' + encodeURIComponent(proposalId) + '/' + normalized,
            { approved_by: 'op_planner_1', note: note }
        );
        if (currentRun) {
            currentRun.proposed_actions = (currentRun.proposed_actions || []).map(function (a) {
                return a.proposal_id === proposalId ? Object.assign({}, a, data || {}) : a;
            });
            renderApprovals(currentRun.proposed_actions);
        }
        loadRunHistory({ reset: true });
    } catch (err) {
        if (errorBox) {
            errorBox.textContent = 'Action ' + normalized + ' failed: ' + errorMessage(err);
        }
    }
}

/* ------------------------------------------------------------------ */
/* Follow-up                                                          */
/* ------------------------------------------------------------------ */
async function submitFollowup() {
    if (!currentRun || !currentRun.run_id) {
        const out = document.getElementById('followup-output');
        if (out) out.innerHTML = '<span class="text-warning">Run an investigation first.</span>';
        return;
    }
    const input = document.getElementById('followup-question');
    const question = input ? input.value.trim() : '';
    if (!question) return;

    const out = document.getElementById('followup-output');
    if (out) out.innerHTML = '<span class="text-warning">Running bounded follow-up...</span>';

    try {
        const data = await postJson(
            '/api/runs/' + encodeURIComponent(currentRun.run_id) + '/followup',
            { question: question, max_steps: 4 }
        );
        currentRun = data;
        renderInvestigation(data);
        const report = (data.investigation || {}).report || {};
        if (out) {
            out.innerHTML = `
                <div class="p-2 rounded bg-dark border border-secondary">
                    <strong class="text-info">${escapeHtml(data.followup_question || question)}</strong>
                    <div class="text-light mt-1">${escapeHtml(report.summary || 'No summary returned.')}</div>
                    <div class="text-secondary mt-1">Status: ${escapeHtml(report.status)} &bull; confidence ${escapeHtml(report.confidence)}</div>
                </div>`;
        }
        if (input) input.value = '';
        loadRunHistory({ reset: true });
    } catch (err) {
        if (out) out.innerHTML = `<span class="text-danger">Follow-up failed: ${escapeHtml(errorMessage(err))}</span>`;
    }
}

/* ------------------------------------------------------------------ */
/* Evidence viewer                                                    */
/* ------------------------------------------------------------------ */
async function openEvidence(recordId) {
    const id = String(recordId || '').trim();
    const input = document.getElementById('evidence-record-id');
    if (input) input.value = id;
    if (!id) return;

    const out = document.getElementById('evidence-output');
    if (out) out.innerHTML = '<span class="text-warning">Loading evidence...</span>';

    try {
        const datasetSha =
            currentRun && currentRun.provenance ? currentRun.provenance.dataset_sha256 || '' : '';
        const url =
            '/api/records/' +
            encodeURIComponent(id) +
            (datasetSha ? '?dataset_sha=' + encodeURIComponent(datasetSha) : '');
        const data = (await fetchJson(url)) || {};
        const matches = asArray(data.matches).map(function (m) {
            return `<pre class="json-box mb-1">${escapeHtml(JSON.stringify(m, null, 2))}</pre>`;
        }).join('');

        const conflictItems = asArray(data.conflicts);
        const conflicts = conflictItems.length
            ? conflictItems.map(function (c) {
                const values = Array.isArray(c.values) ? c.values : [];
                const text = values.map(function (v) {
                    const entry = v || {};
                    return String(entry.record_type) + ':' + String(entry.value);
                }).join(' vs ');
                return `<div class="alert alert-warning py-1 px-2 mb-1"><strong>${escapeHtml(c.field)}</strong>: ${escapeHtml(text)}</div>`;
            }).join('')
            : '<div class="text-success small mb-1">No conflicting values across matched records.</div>';

        const logs = asArray(data.logs).map(function (l) {
            const log = l || {};
            return `<div class="border-start border-secondary ps-2 mb-1"><code>${escapeHtml(log.log_id)}</code> ${escapeHtml(log.log_type)}: ${escapeHtml(log.details)}</div>`;
        }).join('') || '<span class="text-secondary">No related logs.</span>';

        if (out) {
            out.innerHTML = `
                <div class="mb-2"><strong class="text-light">${escapeHtml(id)}</strong> &bull; ${data.found ? '<span class="text-success">found</span>' : '<span class="text-warning">not found</span>'}</div>
                ${conflicts}
                ${matches || '<div class="text-secondary small">No matching records.</div>'}
                <hr class="border-secondary">
                <div class="text-secondary mb-1">Related logs</div>
                ${logs}`;
        }
    } catch (err) {
        if (out) {
            out.innerHTML = `<span class="text-danger">Evidence lookup failed: ${escapeHtml(errorMessage(err))}</span>`;
        }
    }
}

/* ------------------------------------------------------------------ */
/* Operator feedback                                                  */
/* ------------------------------------------------------------------ */
function renderRunFeedback(items) {
    const el = document.getElementById('run-feedback-list');
    if (!el) return;
    const list = Array.isArray(items) ? items : [];
    if (!list.length) {
        el.innerHTML = '<span class="text-secondary">No operator feedback recorded for this run.</span>';
        return;
    }
    el.innerHTML = list.map(function (fb) {
        const record = fb || {};
        const verdict = String(record.verdict || 'unknown');
        const verdictClass = verdict === 'true_positive'
            ? 'bg-success'
            : (verdict === 'false_positive' ? 'bg-danger' : (verdict === 'executed' ? 'bg-primary' : 'bg-warning text-dark'));
        return `
            <div class="feedback-item">
                <span class="badge ${verdictClass}">${escapeHtml(verdict)}</span>
                <span class="text-secondary">${escapeHtml(record.timestamp || '')} &bull; ${escapeHtml(record.operator_id || 'operator')}</span>
                ${record.notes ? `<div class="text-light">${escapeHtml(record.notes)}</div>` : ''}
                ${record.override_reason ? `<div class="text-warning">Override: ${escapeHtml(record.override_reason)}</div>` : ''}
            </div>`;
    }).join('');
}

async function loadRunFeedback(runId) {
    const el = document.getElementById('run-feedback-list');
    try {
        const data = await fetchJson('/api/feedback?run_id=' + encodeURIComponent(runId));
        const items = asArray(data && data.feedback);
        renderRunFeedback(items);
        if (currentRun && currentRun.run_id === runId) currentRun.feedback = items;
        return items;
    } catch (err) {
        if (el) {
            el.innerHTML = `<div class="text-danger" role="alert">Failed to load feedback: ${escapeHtml(errorMessage(err))}</div>`;
        }
        return [];
    }
}

async function submitFeedback(verdict) {
    if (!currentRun || !currentRun.run_id) {
        setFeedbackConfirmation('No run selected.', true);
        return;
    }
    const notesInput = document.getElementById('hitl-notes');
    const notes = notesInput ? notesInput.value : '';
    const findingId = (currentRun.finding && currentRun.finding.finding_id) || null;

    try {
        const fb = await postJson('/api/feedback', {
            run_id: currentRun.run_id,
            scenario_id: currentRun.scenario_id || null,
            finding_id: findingId,
            operator_id: 'op_planner_1',
            verdict: verdict,
            notes: notes
        });
        const feedbackId = (fb && fb.feedback_id) || 'n/a';
        setFeedbackConfirmation(`Saved verdict "${verdict}" (${feedbackId}) for ${currentRun.run_id}.`, false);
        if (notesInput) notesInput.value = '';
        await loadRunFeedback(currentRun.run_id);
        loadRunHistory({ reset: true });
    } catch (err) {
        setFeedbackConfirmation('Feedback failed: ' + errorMessage(err), true);
    }
}

/* ------------------------------------------------------------------ */
/* Run history                                                        */
/* ------------------------------------------------------------------ */
function sortedRuns() {
    return runHistoryRuns.slice().sort(function (a, b) {
        const ta = String(a.timestamp || '');
        const tb = String(b.timestamp || '');
        if (ta !== tb) return tb.localeCompare(ta);
        return String(b.run_id || '').localeCompare(String(a.run_id || ''));
    });
}

function renderRunHistory() {
    const container = document.getElementById('run-history');
    if (!container) return;
    const runs = sortedRuns();
    if (!runs.length) {
        container.innerHTML = '<p class="small text-secondary mb-0">No investigation runs recorded yet.</p>';
        return;
    }

    const rows = runs.map(function (run) {
        const record = run || {};
        const hitl = record.hitl_required === true;
        const active = currentRun && currentRun.run_id === record.run_id;
        const statusClass = hitl ? 'bg-warning text-dark' : 'bg-success text-white';
        const feedbackCount = Number(record.feedback_count || 0);
        return `
            <button type="button" class="run-history-item${active ? ' is-active' : ''}" data-action="load-run" data-run-id="${escapeHtml(record.run_id || '')}">
                <span class="d-flex justify-content-between align-items-center gap-2">
                    <code class="text-info">${escapeHtml(record.run_id || 'n/a')}</code>
                    <span class="badge ${statusClass}">${hitl ? 'HITL' : 'Clear'}</span>
                </span>
                <span class="d-block small text-secondary">${escapeHtml(record.timestamp || '')}${record.scenario_id ? ' &bull; ' + escapeHtml(record.scenario_id) : ''}</span>
                <span class="d-block small text-light">${escapeHtml(record.summary || 'No summary.')}</span>
                <span class="d-block small text-secondary">Status: ${escapeHtml(record.status || 'n/a')} &bull; Confidence: ${escapeHtml(formatConfidence(record.confidence))} &bull; Feedback: ${Number.isFinite(feedbackCount) ? feedbackCount : 0}</span>
            </button>`;
    }).join('');

    const more = runHistoryOffset < runHistoryTotal
        ? `<button type="button" class="btn btn-sm btn-outline-info w-100 mt-2" data-action="load-more-runs">Load More (${runHistoryOffset}/${runHistoryTotal})</button>`
        : '';

    container.innerHTML = rows + more;
}

async function loadRunHistory(options) {
    const opts = options || {};
    const reset = !!opts.reset;
    if (runHistoryLoading) return;
    runHistoryLoading = true;

    const container = document.getElementById('run-history');
    if (reset) {
        runHistoryRuns = [];
        runHistoryOffset = 0;
        runHistoryTotal = 0;
        if (container) container.innerHTML = '<small class="text-secondary">Loading runs...</small>';
    }

    try {
        const data = await fetchJson('/api/runs?limit=20&offset=' + runHistoryOffset);
        const runs = (data && Array.isArray(data.runs)) ? data.runs : [];
        const total = Number(data && data.total);

        if (reset) runHistoryRuns = [];
        const seen = new Set(runHistoryRuns.map(function (r) { return String(r.run_id || ''); }));
        runs.forEach(function (run) {
            if (!run || typeof run !== 'object') return;
            const id = String(run.run_id || '');
            if (!id || seen.has(id)) return;
            seen.add(id);
            runHistoryRuns.push(run);
        });

        const consumed = runs.length;
        runHistoryOffset += consumed;
        runHistoryTotal = Number.isFinite(total) ? total : runHistoryOffset;
        renderRunHistory();
    } catch (err) {
        if (container) {
            const html = `<div class="text-danger small" role="alert">Failed to load run history: ${escapeHtml(errorMessage(err))}</div>`;
            if (reset) {
                container.innerHTML = html;
            } else {
                container.insertAdjacentHTML('beforeend', html);
            }
        }
    } finally {
        runHistoryLoading = false;
    }
}

async function loadRunDetail(runId) {
    if (!runId) return;
    setRunBadge('Loading Run...', 'bg-secondary text-white');
    try {
        const detail = await fetchJson('/api/runs/' + encodeURIComponent(runId));
        if (!detail || typeof detail !== 'object') {
            throw new Error('Empty run detail returned for ' + runId);
        }
        currentRun = detail;
        renderInvestigation(detail);
        if (Array.isArray(detail.feedback)) {
            renderRunFeedback(detail.feedback);
        } else {
            await loadRunFeedback(runId);
        }
        renderRunHistory();
    } catch (err) {
        renderInvestigationError(err);
    }
}

/* ------------------------------------------------------------------ */
/* Health + eval trend                                                */
/* ------------------------------------------------------------------ */
async function loadHealth() {
    const badge = document.getElementById('health-badge');
    if (!badge) return;
    try {
        const data = (await fetchJson('/api/health')) || {};
        badge.className = 'badge px-3 py-2 stage-pill ' + (data.offline_mode ? 'bg-warning text-dark' : 'bg-success text-white');
        badge.innerText = (data.offline_mode ? 'Offline Demo' : 'Live Model') + ' \u2022 ' + data.model;
        badge.title = 'Confidence gate ' + data.confidence_threshold + ' \u2022 jobs ' + data.jobs_count + ' \u2022 runs ' + data.runs_count;
    } catch (err) {
        badge.className = 'badge bg-danger px-3 py-2 stage-pill';
        badge.innerText = 'Health unavailable';
        badge.title = errorMessage(err);
    }
}

async function loadEvalHistory() {
    const el = document.getElementById('eval-trend');
    if (!el) return;
    try {
        const data = await fetchJson('/api/eval/history');
        const reports = asArray(data.reports).slice(-5).reverse();
        if (!reports.length) {
            el.innerHTML = '<small class="text-secondary">No eval runs recorded. Run <code>python scripts/run_eval.py</code>.</small>';
            return;
        }
        el.innerHTML = `
            <div class="table-responsive">
                <table class="table table-sm table-dark align-middle mb-0">
                    <thead><tr><th>When</th><th>Mode</th><th>Pass</th><th>F1</th><th>Brier</th></tr></thead>
                    <tbody>${reports.map(function (r) {
                        return `
                            <tr>
                                <td class="small text-secondary">${escapeHtml((r.timestamp || '').slice(5, 16))}</td>
                                <td><span class="badge bg-dark border border-info text-info">${escapeHtml(r.mode)}</span></td>
                                <td>${Math.round((r.pass_rate || 0) * 100)}%</td>
                                <td>${Math.round((r.avg_id_f1 || 0) * 100)}%</td>
                                <td>${Number(r.brier_score || 0).toFixed(3)}</td>
                            </tr>`;
                    }).join('')}</tbody>
                </table>
            </div>`;
    } catch (err) {
        el.innerHTML = '<small class="text-danger">Eval history unavailable.</small>';
    }
}

/* ------------------------------------------------------------------ */
/* Event delegation: no inline handlers anywhere in the markup        */
/* ------------------------------------------------------------------ */
const ACTIONS = {
    'start-job': function () { return startSinglePassJob(); },
    'sync-jobs': function () { return pollJobs(); },
    'cancel-job': function () { return cancelActiveJob(); },
    'refresh-dataset': function () { return refreshDatasetQuick(); },
    'refresh-runs': function () { return loadRunHistory({ reset: true }); },
    'load-more-runs': function () { return loadRunHistory(); },
    'investigate-scenario': function (el) {
        return runInvestigation({ scenarioId: el.dataset.scenarioId || null, finding: null });
    },
    'investigate-finding': function (el) {
        return investigateFindingByIndex(Number(el.dataset.index), el.dataset.scenarioId || '');
    },
    'open-evidence': function (el) { return openEvidence(el.dataset.recordId || ''); },
    'inspect-evidence': function () {
        const input = document.getElementById('evidence-record-id');
        return openEvidence(input ? input.value : '');
    },
    'decide-action': function (el) {
        return decideAction(el.dataset.proposalId || '', el.dataset.decision || '');
    },
    'submit-feedback': function (el) { return submitFeedback(el.dataset.verdict || ''); },
    'ask-followup': function () { return submitFollowup(); },
    'load-run': function (el) { return loadRunDetail(el.dataset.runId || ''); }
};

document.addEventListener('click', function (event) {
    const target = event.target instanceof Element ? event.target.closest('[data-action]') : null;
    if (!target) return;
    const handler = ACTIONS[target.dataset.action];
    if (!handler) return;
    event.preventDefault();
    try {
        const result = handler(target);
        if (result && typeof result.catch === 'function') {
            result.catch(function (err) { console.error(err); });
        }
    } catch (err) {
        console.error(err);
    }
});

document.addEventListener('keydown', function (event) {
    if (event.key !== 'Enter') return;
    const target = event.target;
    if (!target) return;
    if (target.id === 'followup-question') {
        event.preventDefault();
        submitFollowup();
    } else if (target.id === 'evidence-record-id') {
        event.preventDefault();
        openEvidence(target.value);
    }
});

/* ------------------------------------------------------------------ */
/* Boot                                                               */
/* ------------------------------------------------------------------ */
document.addEventListener('DOMContentLoaded', function () {
    loadDataset();
    pollJobs();
    loadHealth();
    loadEvalHistory();
    loadRunHistory({ reset: true });
});
