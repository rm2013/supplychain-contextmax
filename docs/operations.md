# Operations Runbook

How to run, configure, and troubleshoot the SubQ Savant Operations Co-Pilot &
HITL Console. For component design see `docs/architecture.md`; for evaluation
methodology see `docs/evaluation.md`.

> Runtime state lives under `data/` and is regenerable. Back it up before an
> upgrade if you care about past runs or operator decisions.

## 1. Local development

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
make install-dev                # or: pip install -r requirements.txt -r requirements-dev.txt

cp .env.example .env            # then edit, or keep offline mode
make offline                    # deterministic demo, no API key
# or: make run                  # live mode, requires SUBQ_API_KEY
```

Open <http://127.0.0.1:8000>. Useful commands:

```bash
make test        # pytest
make lint        # ruff check + format check
make typecheck   # mypy src scripts
make coverage    # pytest with coverage gate
make eval        # fixture/mock eval smoke test
make eval-offline # offline live agent + Stage 1 single-pass eval (no key)
make eval-live   # live agent + Stage 1 eval (needs a key)
make benchmark   # dataset generation + packet assembly timing
```

## 2. Docker

The image runs as an unprivileged user (`appuser`, uid 10001) on
`python:3.12-slim-bookworm`. `.env` is excluded from the build; pass
configuration at runtime.

```bash
docker build -t supplychain-copilot .

# Named volume: Docker initializes it with the image's /app/data ownership.
docker volume create supplychain-data
docker run --rm -p 8000:8000 \
  --env-file .env \
  -v supplychain-data:/app/data \
  supplychain-copilot
```

> **Token note for Docker/browser use.** Requests arriving through a published
> port are not loopback, so either set `CONSOLE_API_TOKEN` or the API returns
> `401`. The console reads a token from `/?token=<token>` once, stores it in a
> `console_token` cookie, and strips it from the URL. Alternatively send the
> `X-API-Token`/Bearer header from your own client.

A bind mount works too, but the host directory must be writable by uid 10001:

```bash
mkdir -p data
sudo chown -R 10001:10001 data
docker run --rm -p 8000:8000 --env-file .env -v "$PWD/data:/app/data" supplychain-copilot
```

The image has a `HEALTHCHECK` against `/api/health`.

## 3. Configuration

Environment variables are read from the process environment and from `.env`
(loaded by `src/env_loader.py`). `.env.example` is the authoritative template;
the tables below describe the current contract.

### 3.1 Security and access

| Variable | Default | Semantics |
| --- | --- | --- |
| `CONSOLE_API_TOKEN` | unset/empty | When set, every `/api` route **except `/api/health`** requires this token, supplied as `X-API-Token: <token>`, `Authorization: Bearer <token>`, cookie `console_token`, or `?token=` (SSE fallback). |
| `CONSOLE_ALLOW_INSECURE_REMOTE` | `0` | When no token is set, non-loopback clients are rejected unless this is explicitly `1`. |
| `CONSOLE_RATE_LIMIT_PER_MINUTE` | `120` | Per-client sliding-window limit for non-loopback API requests (`0` disables). |
| `CONSOLE_EXPENSIVE_RATE_LIMIT_PER_MINUTE` | `20` | Same, for `POST /api/jobs/single-pass`, `/api/runs/generate`, `/api/runs/investigate`, and `*/followup` (`0` disables). |
| `CONSOLE_MAX_BODY_BYTES` | `1048576` | Rejects larger request bodies via `Content-Length` (`0` disables). |

Notes:

- Rate limits apply **only to non-loopback clients**. Requests from
  `127.0.0.1`/`::1` are not rate limited. `0` disables each limit.
- A request carrying `X-Forwarded-For`/`X-Real-IP`/`Forwarded` is never treated
  as loopback, even when the proxy connects from localhost. **Set
  `CONSOLE_API_TOKEN` whenever a reverse proxy is in front of the app**, because
  a local proxy otherwise makes every remote client look local.
- The token query parameter exists because browser `EventSource` cannot set
  headers. Query strings can end up in logs and browser history, so prefer the
  header or cookie where the client supports it.
- `CONSOLE_ALLOW_INSECURE_REMOTE=1` is intended only for trusted networks. The
  default posture is "open on localhost, closed elsewhere without a token".
- Cookie-authenticated `POST`/`PUT`/`PATCH`/`DELETE` requests must carry a
  same-origin `Origin` (or `Referer`) header; otherwise they receive `403`.
- Body-size enforcement relies on `Content-Length`; a chunked request without
  that header is not covered by this check.

### 3.2 Job runtime and SSE

| Variable | Default | Semantics |
| --- | --- | --- |
| `CONSOLE_JOB_WORKERS` | `2` | Bounded worker pool for background single-pass jobs. |
| `CONSOLE_JOB_LEASE_SECONDS` | `900` | At startup, only running jobs whose heartbeat is older than this are reconciled to failed (multi-worker safe). |
| `CONSOLE_SSE_POLL_SECONDS` | `1.0` | Job-store poll interval per SSE stream. |
| `CONSOLE_SSE_HEARTBEAT_SECONDS` | `15` | SSE keep-alive comment interval. |
| `CONSOLE_INVESTIGATION_DEADLINE_SECONDS` | `600` | Wall-clock budget for one Stage 2 investigation; checked between model/tool steps (an in-flight call is not interrupted). |

### 3.3 Input caps

| Variable | Default | Semantics |
| --- | --- | --- |
| `CONSOLE_MAX_TARGET_INPUT_TOKENS` | `4000000` | Upper bound accepted for `target_input_tokens`. |
| `CONSOLE_MAX_EXTRA_LOGS` | `100000` | Upper bound accepted for `extra_logs`. |
| `CONSOLE_MAX_SCENARIO_COUNT` | `50` | Upper bound accepted for `scenario_count`. |

Requests above these bounds are rejected by the API. They exist to keep a
single request from exhausting memory or disk.

### 3.4 Logging

| Variable | Default | Semantics |
| --- | --- | --- |
| `LOG_LEVEL` | `INFO` | Root log level (for example `DEBUG`, `INFO`, `WARNING`). |
| `LOG_FORMAT` | `text` | `text` or `json`. Use `json` when shipping logs to a collector. |

### 3.5 Model and evaluation settings

| Variable | Default | Semantics |
| --- | --- | --- |
| `SUBQ_API_KEY` | unset | Required for live model calls; ignored in offline mode. |
| `SUBQ_BASE_URL` | `https://api.subq.ai/v1` | OpenAI-compatible base URL. |
| `SUBQ_MODEL` | `subq-savant-1.4` | Model name used by both stages. |
| `SUBQ_OFFLINE` | `0` | `1`/`true`/`yes`/`on` selects the deterministic offline backend. |
| `HITL_CONFIDENCE_THRESHOLD` | `0.6` | Reports below this confidence require human review (clamped to 0-1). |
| `SUBQ_COST_PER_1M_INPUT` | `0` | USD per 1M input tokens for eval cost estimates. |
| `SUBQ_COST_PER_1M_OUTPUT` | `0` | USD per 1M output tokens for eval cost estimates. |
| `SUBQ_HTTP_RETRIES` | `2` | Retry count for transient model API errors (429/5xx/transport) with capped exponential backoff. |

Notes:

- `SUBQ_API_BASE` is accepted as an alias and takes precedence over
  `SUBQ_BASE_URL` when both are set. Legacy `subq_API_KEY` and `OPENAI_API_KEY`
  are also consulted as key fallbacks by `src/env_loader.py`; prefer
  `SUBQ_API_KEY` so it is clear which provider the key belongs to.
- Cost is reported as `0` unless the pricing variables are set.

## 4. Health and readiness

`GET /api/health` is exempt from token auth and is used by the Docker
healthcheck:

```bash
curl -s http://127.0.0.1:8000/api/health | python -m json.tool
```

It reports `status`, `offline_mode`, `model`, `confidence_threshold`,
`dataset_present`, `jobs_count`, `active_jobs`, `runs_count`, `feedback_count`,
`uptime_seconds`, and `timestamp`.

A `200` means the process is alive and serving. It does **not** prove that the
model provider is reachable, that the dataset JSON is valid, or that a job will
succeed. Check `dataset_present`, the app logs, and a small offline job when in
doubt.

## 5. Data files and retention

Everything under `data/` is gitignored and regenerable. Retention is by record
count (newest kept), not by age.

| Path | Written by | Contents | Retention |
| --- | --- | --- | --- |
| `data/synthetic_dataset.json` | dataset generation | Current dataset snapshot | Overwritten; size grows with the token budget (~4 bytes/token of JSON) |
| `data/dataset_snapshots/<sha>.json` | investigations | Content-addressed copies of datasets used by runs | 3 newest snapshots |
| `data/jobs_store.json` | single-pass jobs | Job status, phase, usage, assessment, provenance | 500 newest jobs |
| `data/runs_store.json` | investigations, feedback | Investigation runs and `feedback_records` | 500 runs + 500 feedback records |
| `data/actions_store.json` | action proposals/decisions | Drafted actions and operator decisions | 200 newest actions |
| `data/eval_history.json` | eval harness | Compact eval summaries | 100 newest reports |
| `data/eval_report.json` | eval harness | Latest full eval report | Overwritten |
| `data/benchmark_report.json` | benchmark script | Latest long-context timing report | Overwritten |
| `data/.*.lock` | storage layer | Advisory lock files | Persistent; safe to leave |

Operational notes:

- The current dataset is global: regenerating it changes what new
  investigations use. Runs record the dataset SHA-256 in `provenance` and the
  three newest datasets are snapshotted, so the evidence viewer can resolve an
  old run's IDs against its own snapshot. Older runs fall back to the current
  dataset; keep a dataset copy if you need exact reproduction beyond that.
- Stores are bounded by count, not bytes. Each run embeds tool results, so the
  runs store can grow to hundreds of MB before the cap is reached. Monitor disk.
- Writes are atomic (temp file + rename) and serialized by thread and file locks.
  Do not delete `.lock` files while the app is running.
- If a store file is unreadable/corrupt, it is renamed to `<store>.corrupt` and
  the app continues from an empty store. **Stop the app before it writes**,
  inspect the `.corrupt` file, restore a backup, and only then restart.

## 6. Backup and restore

```bash
# Stop the app first for a consistent snapshot.
tar -czf data-backup-$(date +%Y%m%d-%H%M%S).tgz data/

# Restore (app stopped):
tar -xzf data-backup-YYYYMMDD-HHMMSS.tgz
```

For the Docker named volume:

```bash
docker run --rm -v supplychain-data:/data -v "$PWD":/backup alpine \
  tar -czf /backup/data-backup.tgz -C / data
```

Keep dataset snapshots alongside run backups if you need reproducible audits.

## 7. Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `RuntimeError: Missing SUBQ_API_KEY` | Live mode without a key | Set `SUBQ_API_KEY` in `.env`/environment, or use `SUBQ_OFFLINE=1`. |
| `401` on `/api/*` | `CONSOLE_API_TOKEN` is set and the client did not send it, or a non-loopback client has no token | Send `X-API-Token`, a Bearer token, the `console_token` cookie, or `?token=`; `/api/health` stays open. |
| `401` from a remote browser with no token | Non-loopback client rejected | Set `CONSOLE_API_TOKEN` (recommended) or, only on a trusted network, `CONSOLE_ALLOW_INSECURE_REMOTE=1`. |
| `403` on a cookie-authenticated `POST` | Missing or cross-origin `Origin` header | Use the console UI (same origin) or send an explicit same-origin `Origin`; header/Bearer auth is exempt. |
| `429 Too Many Requests` | Per-minute limit hit | Wait for the window, raise `CONSOLE_RATE_LIMIT_PER_MINUTE`/`CONSOLE_EXPENSIVE_RATE_LIMIT_PER_MINUTE`, or set them to `0` to disable (not recommended on shared networks). |
| `413` request too large | Body exceeds `CONSOLE_MAX_BODY_BYTES` | Send a smaller request or raise the limit. |
| `422` on job/investigate creation | A value exceeds an input cap | Lower `target_input_tokens`/`extra_logs`/`scenario_count`, or raise the matching `CONSOLE_MAX_*` cap. |
| Job stuck in `running` | Worker busy, model call slow, or process died | Check app logs and `/api/jobs/{id}`. After a restart, jobs with a heartbeat older than `CONSOLE_JOB_LEASE_SECONDS` are marked failed; resubmit. |
| Job shows `failed`, phase `interrupted` | Server restarted while the job ran | Expected: in-process jobs are not durable. Resubmit. |
| SSE progress not updating | Proxy buffering, stream closed, or job store not changing | The UI falls back to polling. Check `CONSOLE_SSE_POLL_SECONDS`, disable proxy buffering, and watch the `heartbeat` comments. |
| Evidence viewer cannot find an old run's IDs | Dataset was regenerated and the run's snapshot was pruned (only 3 are kept) | Regenerate the same fixture (fixed seed) or restore the snapshot; compare `provenance.dataset_sha256`. |
| `Permission denied` writing `/app/data` in Docker | Bind mount not owned by uid 10001 | `sudo chown -R 10001:10001 data`, or use a named volume. |
| `Address already in use` | Port 8000 occupied | Stop the other process or use `--port <n>`/`-p <n>:8000`. |
| Single-pass assessment is empty with a JSON-parse note | Model output was truncated or not JSON | Check the job's `progress_note`/`missing_data_gaps`, provider latency, and `max_output_tokens`; retry. |
| `/api/dataset` returns 500 | Corrupt or schema-invalid dataset JSON | Restore a backup or delete `data/synthetic_dataset.json` to regenerate the default fixture. |
| Store appears empty after a crash | Unreadable JSON was quarantined as `<store>.corrupt` | Stop the app, inspect/restore the `.corrupt` file or a backup, restart. |

## 8. Deployment limitation: single-process job runtime

> **Job runtime limitation.** Background single-pass jobs execute in an
> in-process worker pool (`CONSOLE_JOB_WORKERS`, default 2). This is not a
> durable queue: a restart or crash loses in-flight work, and stale `running`
> jobs are reconciled to `failed` once their heartbeat is older than
> `CONSOLE_JOB_LEASE_SECONDS`. The documented deployment is one application
> process. Multiple processes can share the JSON store and are reconciled
> safely by lease, but there is no job ownership, retry, or cancellation across
> processes, and the stores are not a database. Horizontal scaling and durable
> job execution are out of scope.

Cancellation is cooperative: it is checked between phases and tool steps, not
inside an in-flight model call. Stopping the process therefore waits for any
active call to return (or for the platform's stop grace period to expire), so
size `docker stop --time`/Kubernetes `terminationGracePeriodSeconds` accordingly.

If you need higher throughput, prefer one process with a larger
`CONSOLE_JOB_WORKERS` value and enough memory for concurrent packets, or run
separate instances with separate data directories.

## 9. Logging and observability

- `LOG_LEVEL` and `LOG_FORMAT` control verbosity and encoding.
- API responses carry `X-Request-ID`; the server logs method, path, status, and
  latency with the same ID.
- Uvicorn access logs plus the `supplychain.api` logger are the main signals.
  `GET /api/metrics` exposes in-process request totals, error count, average
  latency, memory, per-route counts, and the effective security settings
  (protect it with `CONSOLE_API_TOKEN` like the rest of the API). There is no
  distributed tracing; use your platform's log and container metrics.
- The model API key, operator notes, and untrusted record text can appear in
  logs or stores at debug level. Treat logs as sensitive and avoid enabling
  `DEBUG` in shared deployments.

## 10. Upgrades

1. Back up `data/`.
2. Update the checkout and reinstall dependencies
   (`pip install -r requirements.txt`, plus `requirements-dev.txt` for tooling).
3. Regenerate `data/synthetic_dataset.json` if the dataset schema changed
   (`python -m scripts.generate_dataset --seed 42 ...`).
4. Restart the app and check `/api/health` and the logs.
5. JSON stores have no migration framework; if a store shape changes, export or
   archive the old file rather than relying on automatic conversion.
